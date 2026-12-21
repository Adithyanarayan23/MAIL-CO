"""Gmail OAuth routes: consent URL, callback and connection status."""

from __future__ import annotations

import html as html_lib
import json
import logging
import os

from flask import Blueprint, jsonify, make_response, request
from google_auth_oauthlib.flow import Flow
from googleapiclient.errors import HttpError

from backend import config
from backend.gmail_service import (
    CredentialLockTimeoutError,
    CredentialPersistenceError,
    OAuthScopeMismatchError,
    OAuthStateCapacityError,
    _consume_oauth_state,
    _store_oauth_state,
    classify_oauth_exception,
    get_gmail_service,
    persist_gmail_credentials,
    verify_granted_oauth_scopes,
)
from backend.security import _request_origin_is_trusted, resolve_trusted_frontend_origin

logger = logging.getLogger(__name__)
bp = Blueprint("gmail", __name__)


def _apply_bounded_oauth_session_timeout(flow: Flow, timeout_seconds: float) -> None:
    """Apply a default HTTP timeout to a real requests/OAuth2Session without breaking mocks."""
    session = getattr(flow, "oauth2session", None)
    if session is None or type(session).__module__.startswith("unittest.mock"):
        return
    orig_request = getattr(session, "request", None)
    if not callable(orig_request) or getattr(orig_request, "_mailco_bounded", False):
        return
    bound_timeout = max(0.1, float(timeout_seconds))

    def _bounded_request(method, url, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = bound_timeout
        return orig_request(method, url, **kwargs)

    _bounded_request._mailco_bounded = True  # type: ignore[attr-defined]
    session.request = _bounded_request


def _callback_wants_html() -> bool:
    """Return True when a browser navigated to /api/gmail/callback expecting an HTML page."""
    accept = (request.headers.get("Accept") or "").lower()
    return "text/html" in accept and "application/json" not in accept


def _build_oauth_callback_html_response(
    *,
    success: bool,
    status_code: int = 200,
    error_code: str | None = None,
    message: str | None = None,
) -> object:
    """Build a no-store, no-referrer HTML OAuth callback page for popup postMessage or redirect.

    Security invariants:
        - `targetOrigin` is validated against `ALLOWED_ORIGINS` (never `"*"` or request-derived).
        - No OAuth tokens, authorization codes, or states are embedded in the HTML or URL.
    """
    trusted_origin = resolve_trusted_frontend_origin()
    payload: dict[str, object] = {
        "type": "gmail_connected" if success else "gmail_oauth_error",
        "success": bool(success),
    }
    if error_code:
        payload["code"] = error_code
    if message:
        payload["error"] = message

    safe_frontend_url = json.dumps(trusted_origin)
    safe_payload = json.dumps(payload)
    visible_text = html_lib.escape(
        message
        or (
            "Gmail connected successfully! Redirecting..."
            if success
            else "Gmail authorization failed."
        )
    )
    redirect_clause = (
        "  window.location.href = targetOrigin;"
        if success
        else "  setTimeout(function() { window.location.href = targetOrigin; }, 1500);"
    )
    html_doc = (
        "<html><body><script>"
        f"var targetOrigin = {safe_frontend_url};"
        f"var oauthResult = {safe_payload};"
        "if (window.opener && !window.opener.closed) {"
        "  window.opener.postMessage(oauthResult, targetOrigin);"
        "  window.close();"
        "} else {"
        f"{redirect_clause}"
        "}"
        f"</script><p>{visible_text}</p></body></html>"
    )
    response = make_response(html_doc, status_code)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _oauth_callback_error_response(
    error_message: str,
    status_code: int,
    *,
    error_code: str | None = None,
) -> object:
    """Return an HTML postMessage/redirect page for browser navigations, or JSON for API clients."""
    if _callback_wants_html():
        return _build_oauth_callback_html_response(
            success=False,
            status_code=status_code,
            error_code=error_code,
            message=error_message,
        )
    body: dict[str, object] = {"error": error_message}
    if error_code:
        body["code"] = error_code
    response = make_response(jsonify(body), status_code)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@bp.route("/api/gmail/auth", methods=["GET"])
def gmail_auth():
    """Initiate Google OAuth 2.0 PKCE flow for trusted frontend origins only."""
    if not _request_origin_is_trusted():
        return jsonify({"error": "Untrusted request origin"}), 403

    try:
        if not os.path.exists(config.CLIENT_SECRETS_FILE):
            error_msg = (
                "Gmail API credentials not found. Please:\n"
                "1. Go to Google Cloud Console\n"
                "2. Enable Gmail API\n"
                "3. Create OAuth 2.0 credentials\n"
                "4. Download as 'client_secret.json'\n"
                "5. Place 'client_secret.json' in the MAIL-CO project root folder"
            )
            return jsonify({"error": error_msg}), 400

        # Use fixed server-side redirect_uri rather than deriving from request.host_url.
        redirect_uri = config.GMAIL_REDIRECT_URI

        flow = Flow.from_client_secrets_file(
            config.CLIENT_SECRETS_FILE,
            scopes=config.SCOPES,
            redirect_uri=redirect_uri,
        )

        authorization_url, state = flow.authorization_url(
            access_type="offline",
            prompt="consent",
        )
        _store_oauth_state(state, getattr(flow, "code_verifier", None), redirect_uri)

        return jsonify({"auth_url": authorization_url, "state": state})
    except OAuthStateCapacityError:
        logger.warning("Gmail OAuth state capacity reached (category=oauth_state_capacity_exceeded)")
        resp = jsonify(
            {
                "error": (
                    "Too many pending Gmail authorization requests. "
                    "Please complete or wait for existing attempts to expire."
                ),
                "retryAfterSeconds": 60,
            }
        )
        resp.headers["Retry-After"] = "60"
        return resp, 429
    except FileNotFoundError:
        return (
            jsonify(
                {
                    "error": (
                        "Gmail OAuth client_secret.json was not found. "
                        "Please place client_secret.json in the project root."
                    )
                }
            ),
            400,
        )
    except Exception as exc:
        logger.error(
            "Failed to initiate Gmail authentication (category=%s)",
            classify_oauth_exception(exc),
        )
        return (
            jsonify(
                {
                    "error": (
                        "Failed to initiate Gmail authentication. "
                        "Verify client_secret.json configuration."
                    )
                }
            ),
            500,
        )


@bp.route("/api/gmail/callback", methods=["GET"])
def gmail_callback():
    """Complete OAuth 2.0 PKCE code exchange, verify scopes, atomically save credentials, and redirect.

    Supports both popup OAuth flows (via window.opener.postMessage with exact validated origin)
    and full-window navigation redirects without exposing OAuth tokens in URLs or logs.
    """
    try:
        code = request.args.get("code")
        state = request.args.get("state")
        error = request.args.get("error")

        if error is not None:
            # Consume pending state on provider error so denied flows immediately free their slot.
            if state:
                _consume_oauth_state(state)
            if error == "access_denied":
                logger.info("Gmail OAuth consent declined by user (category=oauth_access_denied)")
                return _oauth_callback_error_response(
                    "Gmail authorization was cancelled or denied.",
                    400,
                    error_code="access_denied",
                )
            logger.warning("Gmail OAuth callback returned provider error (category=oauth_provider_error)")
            return _oauth_callback_error_response("Gmail authorization failed.", 400)

        if not isinstance(code, str) or not code.strip() or any(c in code for c in ("\r", "\n", "\x00")):
            return _oauth_callback_error_response("Authorization code not provided", 400)

        pending = _consume_oauth_state(state)
        if pending is None:
            return _oauth_callback_error_response("Invalid or expired OAuth state", 400)

        fixed_redirect_uri = config.GMAIL_REDIRECT_URI
        if pending.get("redirect_uri") != fixed_redirect_uri:
            logger.warning("Gmail OAuth redirect_uri mismatch (category=oauth_redirect_mismatch)")
            return _oauth_callback_error_response("Invalid OAuth redirect configuration", 400)

        if not os.path.exists(config.CLIENT_SECRETS_FILE):
            return _oauth_callback_error_response(
                "Gmail OAuth client_secret.json was not found. "
                "Please place client_secret.json in the project root.",
                400,
            )

        flow = Flow.from_client_secrets_file(
            config.CLIENT_SECRETS_FILE,
            scopes=config.SCOPES,
            state=state,
            redirect_uri=fixed_redirect_uri,
        )
        # Restore the PKCE verifier generated in /api/gmail/auth before exchanging the code.
        if pending.get("code_verifier"):
            flow.code_verifier = pending["code_verifier"]

        _apply_bounded_oauth_session_timeout(flow, config.GMAIL_REFRESH_TIMEOUT_SECONDS)
        token_response = flow.fetch_token(code=code)
        creds = flow.credentials
        creds_json = creds.to_json()

        verify_granted_oauth_scopes(
            creds,
            request.args.get("scope"),
            config.SCOPES,
            creds_json=creds_json,
            token_response=token_response,
        )

        persist_gmail_credentials(creds_json)

        return _build_oauth_callback_html_response(success=True, status_code=200)
    except OAuthScopeMismatchError:
        logger.warning("Gmail OAuth scope mismatch rejected (category=oauth_scope_mismatch)")
        return _oauth_callback_error_response(
            "Granted Gmail permissions did not match required scopes. "
            "Please approve Gmail access and try again.",
            400,
            error_code="scope_mismatch",
        )
    except CredentialLockTimeoutError:
        logger.warning("Gmail credential lock timeout in callback (category=credential_lock_timeout)")
        return _oauth_callback_error_response(
            "Gmail credential store is busy. Please try again shortly.",
            503,
        )
    except CredentialPersistenceError as exc:
        logger.error(
            "Failed to persist Gmail credentials (category=%s)",
            classify_oauth_exception(exc),
        )
        return _oauth_callback_error_response("Failed to save Gmail credentials.", 500)
    except Exception as exc:
        logger.error(
            "Failed to complete Gmail authentication (category=%s)",
            classify_oauth_exception(exc),
        )
        return _oauth_callback_error_response("Failed to complete Gmail authentication.", 500)


@bp.route("/api/gmail/status", methods=["GET"])
def gmail_status():
    """Verify live Gmail API connectivity and return {'connected': bool, 'email': str}."""
    service = get_gmail_service()
    if service:
        try:
            profile = service.users().getProfile(userId="me").execute()
            return jsonify({"connected": True, "email": profile.get("emailAddress", "")})
        except (HttpError, OSError, ValueError):
            return jsonify({"connected": False})
    return jsonify({"connected": False})
