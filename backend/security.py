"""Local API protection: Host validation (DNS rebinding), Origin/Referer checks,
the per-process CSRF token endpoint, OAuth log redaction, and JSON error handlers.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
from typing import Any
from urllib.parse import urlsplit

from flask import Blueprint, Flask, jsonify, request

from backend.rate_limit import check_request_rate_limit

bp = Blueprint("security", __name__)
logger = logging.getLogger(__name__)


ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
DEFAULT_TRUSTED_FRONTEND_ORIGIN = "http://localhost:3000"

# Host headers accepted on /api/* (blocks DNS-rebinding attacks).
ALLOWED_HOSTS = {"localhost", "localhost:5001", "127.0.0.1", "127.0.0.1:5001"}

# Per-process CSRF token. The frontend fetches it from GET /api/session and sends it in the
# X-MailCo-Token header on every state-changing request. The scheduler calls
# execute_campaign_send() directly in Python, so it never needs this token.
SESSION_CSRF_TOKEN = secrets.token_urlsafe(32)
CSRF_HEADER_NAME = "X-MailCo-Token"
_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Patterns scrubbed from Werkzeug access logs and OAuth/transport debug logs.
# Negative lookahead `(?!%(?:\([^)]+\))?[#0\- +]?(?:\d+|\*)?(?:\.(?:\d+|\*))?[hlL]?[diouxXeEfFgGcrsab])`
# preserves printf-style placeholders (`%s`, `%(code)s`) in unformatted `record.msg` template strings!
_PRINTF_SPEC_LOOKAHEAD = (
    r"(?!%(?:\([^)]+\))?[#0\- +]?(?:\d+|\*)?(?:\.(?:\d+|\*))?[hlL]?[diouxXeEfFgGcrsab])"
)
_OAUTH_CALLBACK_QUERY_RE = re.compile(
    r"(/api/gmail/callback)\?" + _PRINTF_SPEC_LOOKAHEAD + r"[^\s\"'\x1b]+"
)
_SENSITIVE_PARAM_RE = re.compile(
    r"((?:[?&]|%3[fF]|%26|^|\b)"
    r"(?:code|state|access_token|refresh_token|client_secret|code_verifier|id_token)"
    r"(?:=|%3[dD]))"
    + _PRINTF_SPEC_LOOKAHEAD
    + r"[^&\s\"'\x1b]+"
)
_SENSITIVE_JSON_FIELD_RE = re.compile(
    r'([\'"]?(?:access_token|refresh_token|client_secret|code|code_verifier|id_token|token)[\'"]?'
    r"\s*:\s*[\'\"])"
    + _PRINTF_SPEC_LOOKAHEAD
    + r"[^\'\"]*([\'\"])"
)
_BEARER_TOKEN_RE = re.compile(
    r"(\bBearer(?:\s+|\+|[%][2][0])+)" + _PRINTF_SPEC_LOOKAHEAD + r"[A-Za-z0-9._~+/-]+=*",
    re.IGNORECASE,
)


def _redact_log_value(value: Any) -> Any:
    """Recursively scrub strings inside dict/list/tuple log arguments and structured extras."""
    if isinstance(value, str):
        return redact_oauth_secrets_in_text(value)
    if isinstance(value, tuple):
        return tuple(_redact_log_value(item) for item in value)
    if isinstance(value, list):
        return [_redact_log_value(item) for item in value]
    if isinstance(value, dict):
        redacted_dict: dict[Any, Any] = {}
        for k, v in value.items():
            key_lower = k.lower() if isinstance(k, str) else ""
            if key_lower in {
                "access_token",
                "refresh_token",
                "client_secret",
                "code",
                "code_verifier",
                "id_token",
                "token",
                "state",
            } and isinstance(v, str):
                redacted_dict[k] = "[REDACTED]"
            else:
                redacted_dict[k] = _redact_log_value(v)
        return redacted_dict
    return value


def redact_oauth_secrets_in_text(text: str) -> str:
    """Scrub OAuth callback query strings, URL/percent-encoded params, JSON/repr tokens, and Bearer headers."""
    redacted = _OAUTH_CALLBACK_QUERY_RE.sub(r"\1?[REDACTED]", text)
    redacted = _SENSITIVE_PARAM_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _SENSITIVE_JSON_FIELD_RE.sub(r"\1[REDACTED]\2", redacted)
    redacted = _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", redacted)
    return redacted


_STANDARD_LOG_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "module",
        "msecs",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


class OAuthCallbackAccessLogFilter(logging.Filter):
    """Logging filter that strips OAuth query strings and tokens from Werkzeug & descendant library logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Format msg % args first when args are present so secrets substituted via `%s`
        # into sensitive parameter positions (`client_secret=%s`, `Bearer %s`, `/callback?%s`)
        # are scrubbed cleanly without breaking printf placeholder counts.
        if record.args and isinstance(record.msg, str):
            try:
                formatted_msg = record.getMessage()
            except Exception:
                record.msg = redact_oauth_secrets_in_text(record.msg)
                if isinstance(record.args, tuple):
                    record.args = _redact_log_value(record.args)
                elif isinstance(record.args, dict):
                    record.args = _redact_log_value(record.args)
            else:
                record.msg = redact_oauth_secrets_in_text(formatted_msg)
                record.args = None
        elif isinstance(record.msg, str):
            record.msg = redact_oauth_secrets_in_text(record.msg)
        elif isinstance(record.msg, (dict, list, tuple)):
            record.msg = _redact_log_value(record.msg)

        for attr_name in list(record.__dict__.keys()):
            if attr_name not in _STANDARD_LOG_RECORD_ATTRS and not attr_name.startswith("_"):
                record.__dict__[attr_name] = _redact_log_value(record.__dict__[attr_name])
        return True


def _ensure_filter_on_handler(
    handler: logging.Handler, shared_filter: OAuthCallbackAccessLogFilter
) -> None:
    if not any(isinstance(f, OAuthCallbackAccessLogFilter) for f in handler.filters):
        handler.addFilter(shared_filter)


def install_oauth_log_redaction_filter(app: Flask | None = None) -> OAuthCallbackAccessLogFilter:
    """Attach OAuthCallbackAccessLogFilter idempotently to Werkzeug, Google/OAuth loggers, and active handlers.

    Python's `logging` module runs `Logger.filters` ONLY on the originating logger, NOT on ancestor
    loggers during propagation. Attaching to both known library loggers (including descendants) AND
    active handlers ensures descendant loggers (`urllib3.connectionpool`, `requests_oauthlib.oauth2_session`,
    `google.auth.transport.requests`, `google_auth_httplib2`, etc.) are scrubbed before emission
    without modifying root log levels, propagation, or formatting.
    """
    target_logger_names = (
        "werkzeug",
        "google.auth",
        "google.auth.transport.requests",
        "google.oauth2",
        "google_auth_oauthlib",
        "google_auth_oauthlib.flow",
        "google_auth_httplib2",
        "googleapiclient",
        "urllib3",
        "urllib3.connectionpool",
        "requests_oauthlib",
        "requests_oauthlib.oauth2_session",
        "oauthlib",
        "backend",
    )
    target_loggers: list[Any] = [logging.getLogger(name) for name in target_logger_names]
    if app is not None:
        target_loggers.append(app.logger)

    root_logger = logging.getLogger()
    shared_filter: OAuthCallbackAccessLogFilter | None = None
    for lg in [*target_loggers, root_logger]:
        existing = next(
            (f for f in lg.filters if isinstance(f, OAuthCallbackAccessLogFilter)),
            None,
        )
        if existing is not None:
            shared_filter = existing
            break
    if shared_filter is None:
        for h in root_logger.handlers:
            existing = next(
                (f for f in h.filters if isinstance(f, OAuthCallbackAccessLogFilter)),
                None,
            )
            if existing is not None:
                shared_filter = existing
                break
    if shared_filter is None:
        shared_filter = OAuthCallbackAccessLogFilter()

    for lg in target_loggers:
        if not any(isinstance(f, OAuthCallbackAccessLogFilter) for f in lg.filters):
            lg.addFilter(shared_filter)
        for h in getattr(lg, "handlers", ()):
            _ensure_filter_on_handler(h, shared_filter)

    for h in root_logger.handlers:
        _ensure_filter_on_handler(h, shared_filter)

    return shared_filter


def _origin_of(url: str | None) -> str | None:
    """Return 'scheme://host[:port]' for url, or None when url is empty or malformed."""
    if not url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def _request_origin_is_trusted() -> bool:
    """Return True if Origin (preferred) or Referer's origin is in ALLOWED_ORIGINS.

    Browsers omit Origin on some same-origin GETs, so Referer is used as a fallback.
    At least one of the two headers must be present.
    """
    origin = request.headers.get("Origin")
    if origin:
        return origin in ALLOWED_ORIGINS
    referer_origin = _origin_of(request.headers.get("Referer"))
    return referer_origin is not None and referer_origin in ALLOWED_ORIGINS


def resolve_trusted_frontend_origin(configured_url: str | None = None) -> str:
    """Validate FRONTEND_URL against ALLOWED_ORIGINS, falling back to DEFAULT_TRUSTED_FRONTEND_ORIGIN.

    Never returns '*' or an unapproved origin so OAuth callback redirects and window.opener.postMessage
    targets cannot be hijacked via environment misconfiguration.
    """
    raw = configured_url if configured_url is not None else os.getenv("FRONTEND_URL", "")
    candidate = (raw or "").strip().rstrip("/")
    if candidate and candidate in ALLOWED_ORIGINS:
        return candidate
    return DEFAULT_TRUSTED_FRONTEND_ORIGIN


_SENSITIVE_NO_STORE_PREFIXES = (
    "/api/session",
    "/api/gmail",
    "/api/emails",
    "/api/drafts",
)
_NO_REFERRER_PATHS = frozenset({"/api/session", "/api/gmail/callback"})


@bp.before_app_request
def _enforce_local_api_security():
    """Validate Host, Origin/Referer, CSRF token, and endpoint rate limits on /api/* requests.

    Ordering guarantee:
        1. OPTIONS preflights are skipped so Flask-CORS can answer them.
        2. Untrusted Host headers are rejected (DNS rebinding).
        3. State-changing methods require a trusted Origin/Referer and valid X-MailCo-Token.
        4. GET /api/gmail/auth requires a trusted Origin/Referer BEFORE rate limiting so a
           cross-origin web page cannot burn the local user's OAuth rate-limit budget.
        5. Endpoint-specific rate limits run AFTER Host/Origin/CSRF checks and BEFORE request
           body size reads, JSON/multipart parsing, network calls, or storage mutations.
    """
    if not request.path.startswith("/api/"):
        return None
    if request.method == "OPTIONS":
        return None
    host = (request.host or "").lower()
    if host not in ALLOWED_HOSTS:
        return jsonify({"error": "Untrusted Host header"}), 403
    if request.method in _STATE_CHANGING_METHODS:
        if not _request_origin_is_trusted():
            return jsonify({"error": "Untrusted request origin"}), 403
        supplied = request.headers.get(CSRF_HEADER_NAME, "")
        if not supplied or not secrets.compare_digest(supplied, SESSION_CSRF_TOKEN):
            return jsonify({"error": "Missing or invalid CSRF token"}), 403
        return check_request_rate_limit(request)

    if request.path.rstrip("/") == "/api/gmail/auth":
        if not _request_origin_is_trusted():
            return jsonify({"error": "Untrusted request origin"}), 403

    return check_request_rate_limit(request)


@bp.after_app_request
def _apply_global_security_headers(response):
    """Attach centralized HTTP security headers to all Flask responses (including error paths).

    Deliberate omissions (documented compatibility & security constraints):
        - No `Cross-Origin-Opener-Policy`: breaks `window.opener.postMessage` with the Gmail OAuth popup.
        - No frontend document-level `Referrer-Policy: no-referrer`: `_request_origin_is_trusted()`
          uses `Referer` as a fallback when browsers omit `Origin`; `no-referrer` is scoped strictly
          to `/api/session` and `/api/gmail/callback` responses.
        - No untested `Content-Security-Policy` that could break inline OAuth callback scripts or Vite HMR.
    """
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")

    norm_path = (request.path or "").rstrip("/") or "/"
    if any(
        norm_path == prefix or norm_path.startswith(prefix + "/")
        for prefix in _SENSITIVE_NO_STORE_PREFIXES
    ):
        response.headers["Cache-Control"] = "no-store"

    if norm_path in _NO_REFERRER_PATHS:
        response.headers["Referrer-Policy"] = "no-referrer"

    return response


@bp.route("/api/session", methods=["GET"])
def get_session_token():
    """Return the per-process CSRF token to trusted local frontend origins only."""
    if not _request_origin_is_trusted():
        return jsonify({"error": "Untrusted request origin"}), 403
    response = jsonify({"token": SESSION_CSRF_TOKEN})
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@bp.app_errorhandler(404)
def not_found_error(error):
    """Return a clean JSON 404 response without echoing requested paths."""
    return jsonify({"error": "Requested endpoint was not found."}), 404


@bp.app_errorhandler(405)
def method_not_allowed_error(error):
    """Return a clean JSON 405 response for unsupported HTTP methods."""
    return jsonify({"error": "HTTP method not allowed for this endpoint."}), 405


@bp.app_errorhandler(413)
def request_entity_too_large(error):
    """Convert Werkzeug 413 RequestEntityTooLarge exceptions into a clean JSON error payload."""
    return jsonify({"error": "File too large. Maximum allowed upload size is 16 MB."}), 413


@bp.app_errorhandler(500)
def internal_server_error(error):
    """Return a sanitized JSON 500 response without leaking internal exception messages."""
    logger.error("Unhandled server error (%s)", type(error).__name__)
    return jsonify({"error": "Internal server error."}), 500
