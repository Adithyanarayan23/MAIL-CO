"""Gmail OAuth routes: consent URL, callback and connection status."""

import json
import os

from flask import Blueprint, jsonify, request
from google_auth_oauthlib.flow import Flow
from googleapiclient.errors import HttpError

from backend import config
from backend.gmail_service import _consume_oauth_state, _store_oauth_state, get_gmail_service

bp = Blueprint("gmail", __name__)


@bp.route("/api/gmail/auth", methods=["GET"])
def gmail_auth():
    """Initiate Google OAuth 2.0 flow and return the consent screen authorization_url and state."""
    try:
        if not os.path.exists(config.CLIENT_SECRETS_FILE):
            error_msg = (
                "Gmail API credentials not found. Please:\n"
                "1. Go to Google Cloud Console\n"
                "2. Enable Gmail API\n"
                "3. Create OAuth 2.0 credentials\n"
                "4. Download as 'client_secret.json'\n"
                f"5. Place it in: {os.path.abspath('.')}"
            )
            return jsonify({"error": error_msg}), 400

        redirect_uri = request.host_url.rstrip("/") + "/api/gmail/callback"

        flow = Flow.from_client_secrets_file(
            config.CLIENT_SECRETS_FILE, scopes=config.SCOPES, redirect_uri=redirect_uri
        )

        authorization_url, state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",  # Force consent screen to get refresh token
        )
        _store_oauth_state(state, getattr(flow, "code_verifier", None), redirect_uri)

        return jsonify({"auth_url": authorization_url, "state": state})
    except FileNotFoundError:
        error_msg = (
            f"File not found: {config.CLIENT_SECRETS_FILE}. "
            "Please add client_secret.json to the project root."
        )
        return jsonify({"error": error_msg}), 400
    except Exception as e:
        return jsonify({"error": f"Failed to initiate Gmail authentication: {str(e)}"}), 500


@bp.route("/api/gmail/callback", methods=["GET"])
def gmail_callback():
    """Complete OAuth 2.0 code exchange, save gmail_credentials.json, and redirect/notify frontend.

    Supports both popup OAuth flows (via window.opener.postMessage) and full-window navigation
    redirects without exposing raw OAuth tokens in URL query parameters.
    """
    try:
        code = request.args.get("code")
        state = request.args.get("state")
        error = request.args.get("error")

        if error:
            return jsonify({"error": f"Authorization failed: {error}"}), 400

        if not code:
            return jsonify({"error": "Authorization code not provided"}), 400

        pending = _consume_oauth_state(state)
        if pending is None:
            return jsonify({"error": "Invalid or expired OAuth state"}), 400

        if not os.path.exists(config.CLIENT_SECRETS_FILE):
            return jsonify({"error": f"File not found: {config.CLIENT_SECRETS_FILE}"}), 400

        redirect_uri = pending["redirect_uri"]

        flow = Flow.from_client_secrets_file(
            config.CLIENT_SECRETS_FILE, scopes=config.SCOPES, state=state, redirect_uri=redirect_uri
        )
        # Restore the PKCE verifier generated in /api/gmail/auth before exchanging the code.
        if pending.get("code_verifier"):
            flow.code_verifier = pending["code_verifier"]

        flow.fetch_token(code=code)
        creds = flow.credentials

        # Save credentials
        with open(config.CREDENTIALS_FILE, "w") as token:
            token.write(creds.to_json())

        # Redirect / notify frontend with success message without exposing tokens
        frontend_url = os.getenv(
            "FRONTEND_URL", request.host_url.replace(":5001", ":3000").rstrip("/")
        )
        safe_frontend_url = json.dumps(frontend_url)
        return (
            "<html><body><script>"
            f"var targetOrigin = {safe_frontend_url};"
            "if (window.opener) {"
            '  window.opener.postMessage({type: "gmail_connected", success: true}, targetOrigin);'
            "  window.close();"
            "} else {"
            "  window.location.href = targetOrigin;"
            "}"
            "</script><p>Gmail connected successfully! Redirecting...</p></body></html>",
            200,
        )
    except Exception as e:
        return jsonify({"error": f"Failed to complete Gmail authentication: {str(e)}"}), 500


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
