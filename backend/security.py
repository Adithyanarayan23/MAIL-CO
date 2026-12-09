"""Local API protection: Host validation (DNS rebinding), Origin/Referer checks,
the per-process CSRF token endpoint, and JSON error handlers.
"""

import secrets
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, request

bp = Blueprint("security", __name__)


ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

# Host headers accepted on /api/* (blocks DNS-rebinding attacks).
ALLOWED_HOSTS = {"localhost", "localhost:5001", "127.0.0.1", "127.0.0.1:5001"}

# Per-process CSRF token. The frontend fetches it from GET /api/session and sends it in the
# X-MailCo-Token header on every state-changing request. The scheduler calls
# execute_campaign_send() directly in Python, so it never needs this token.
SESSION_CSRF_TOKEN = secrets.token_urlsafe(32)
CSRF_HEADER_NAME = "X-MailCo-Token"
_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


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


@bp.before_app_request
def _enforce_local_api_security():
    """Validate Host, Origin/Referer and CSRF token on /api/* requests.

    - OPTIONS preflights are skipped so Flask-CORS can answer them.
    - Untrusted Host headers are rejected (DNS rebinding).
    - State-changing methods require a trusted Origin/Referer and a valid X-MailCo-Token.
    """
    if not request.path.startswith("/api/"):
        return None
    if request.method == "OPTIONS":
        return None
    host = (request.host or "").lower()
    if host not in ALLOWED_HOSTS:
        return jsonify({"error": "Untrusted Host header"}), 403
    if request.method not in _STATE_CHANGING_METHODS:
        return None
    if not _request_origin_is_trusted():
        return jsonify({"error": "Untrusted request origin"}), 403
    supplied = request.headers.get(CSRF_HEADER_NAME, "")
    if not supplied or not secrets.compare_digest(supplied, SESSION_CSRF_TOKEN):
        return jsonify({"error": "Missing or invalid CSRF token"}), 403
    return None


@bp.route("/api/session", methods=["GET"])
def get_session_token():
    """Return the per-process CSRF token to trusted local frontend origins only."""
    if not _request_origin_is_trusted():
        return jsonify({"error": "Untrusted request origin"}), 403
    response = jsonify({"token": SESSION_CSRF_TOKEN})
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.app_errorhandler(413)
def request_entity_too_large(error):
    """Convert Werkzeug 413 RequestEntityTooLarge exceptions into a clean JSON error payload."""
    return jsonify({"error": "File too large. Maximum allowed upload size is 16 MB."}), 413
