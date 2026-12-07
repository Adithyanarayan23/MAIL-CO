# ============================================================
# SECTION 01: IMPORTS AND DEPENDENCIES
# ============================================================
# PURPOSE:
# Centralize all Python standard-library, third-party framework, Google API,
# and OS-specific file-locking imports used across the MAIL-CO backend.
#
# RESPONSIBILITIES:
# - Load Flask, CORS, Werkzeug, Pandas, Jinja2, and python-dotenv modules.
# - Load SMTP, MIME, OAuth 2.0, and Gmail v1 API client libraries.
# - Select platform-appropriate non-blocking file locking (msvcrt on Windows, fcntl on POSIX).
# ============================================================

from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from werkzeug.utils import secure_filename
import pandas as pd
from jinja2 import TemplateError, TemplateSyntaxError, Undefined
from jinja2.sandbox import SandboxedEnvironment, SecurityError
import logging
import secrets
from urllib.parse import urlsplit
import smtplib
import time
import random
import os
import re
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from dotenv import load_dotenv, dotenv_values
from pathlib import Path
import atexit
import copy
import json
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if os.name == 'nt':
    import msvcrt
else:
    import fcntl
# Removed Gemini imports
# Removed PyPDF2 import
# Removed scraping imports
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import base64
from email import message_from_bytes
import email.utils


# ============================================================
# SECTION 02: APPLICATION CONFIGURATION
# ============================================================
# PURPOSE:
# Load environment variables and provide runtime-safe configuration resolvers
# for outbound SMTP credentials and scheduled campaign misfire grace thresholds.
#
# RESPONSIBILITIES:
# - Initialize process environment from .env at startup via load_dotenv().
# - Resolve SMTP credentials dynamically so .env edits apply without server restarts
# - while still honoring in-memory test overrides (unittest.mock.patch.object).
# - Parse and clamp SCHEDULE_MISFIRE_GRACE_SECONDS safely with a 3600-second default.
# ============================================================

# Load environment variables
load_dotenv()

# Email configuration
SENDER_EMAIL = os.getenv("SENDER_EMAIL")
APP_PASSWORD = os.getenv("APP_PASSWORD")
SENDER_NAME = os.getenv("SENDER_NAME", "Adithya Narayan")
# Snapshot import-time values so _get_smtp_credentials() can distinguish intentional
# runtime monkeypatches in unit tests from unmodified import-time defaults.
_IMPORT_TIME_SENDER_EMAIL = SENDER_EMAIL
_IMPORT_TIME_APP_PASSWORD = APP_PASSWORD
_IMPORT_TIME_SENDER_NAME = SENDER_NAME


def _get_smtp_credentials(default_sender_name: str = "Adithya Narayan") -> tuple[str | None, str | None, str]:
    """Retrieve SMTP credentials dynamically from .env or environment while honoring runtime overrides.

    Responsibilities:
        - Detect in-memory test overrides by comparing globals against import-time snapshots.
        - Re-read .env and os.environ on demand so users can configure credentials without restarting Flask.

    Args:
        default_sender_name: Fallback display name when SENDER_NAME is unset.

    Returns:
        Tuple of (sender_email_or_none, app_password_or_none, resolved_sender_name).
    """
    env_file_vals = dotenv_values(".env") if os.path.exists(".env") else {}

    if SENDER_EMAIL != _IMPORT_TIME_SENDER_EMAIL:
        sender_email = SENDER_EMAIL
    else:
        sender_email = env_file_vals.get("SENDER_EMAIL") or os.getenv("SENDER_EMAIL") or SENDER_EMAIL

    if APP_PASSWORD != _IMPORT_TIME_APP_PASSWORD:
        app_password = APP_PASSWORD
    else:
        app_password = env_file_vals.get("APP_PASSWORD") or os.getenv("APP_PASSWORD") or APP_PASSWORD

    if SENDER_NAME != _IMPORT_TIME_SENDER_NAME:
        sender_name = SENDER_NAME
    else:
        sender_name = env_file_vals.get("SENDER_NAME") or os.getenv("SENDER_NAME") or default_sender_name

    return (
        (sender_email or "").strip() or None,
        (app_password or "").strip() or None,
        (sender_name or "").strip() or default_sender_name,
    )


# Removed Gemini AI configuration
# GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
# if GEMINI_API_KEY:
#     genai.configure(api_key=GEMINI_API_KEY)


def _parse_non_negative_int(raw_value: Any, default: int = 3600) -> int:
    """Safely parse a non-negative integer configuration value, falling back to default on invalid input.

    Explicitly rejects booleans because bool is a subclass of int in Python (int(True) == 1).
    """
    if raw_value is None or isinstance(raw_value, bool):
        return default
    try:
        parsed = int(str(raw_value).strip())
        return parsed if parsed >= 0 else default
    except (ValueError, TypeError):
        return default


# Scheduled campaign misfire handling configuration:
# Scheduled campaigns overdue within SCHEDULE_MISFIRE_GRACE_SECONDS (default 3600s / 1 hour) execute normally;
# campaigns overdue beyond this grace window are marked 'failed' rather than unexpectedly sending hours late.
SCHEDULE_MISFIRE_GRACE_SECONDS = _parse_non_negative_int(
    os.getenv("SCHEDULE_MISFIRE_GRACE_SECONDS"),
    default=3600,
)
_IMPORT_TIME_MISFIRE_GRACE_SECONDS = SCHEDULE_MISFIRE_GRACE_SECONDS


def _get_misfire_grace_seconds() -> int:
    """Resolve SCHEDULE_MISFIRE_GRACE_SECONDS safely from runtime overrides, os.environ, or .env."""
    if SCHEDULE_MISFIRE_GRACE_SECONDS != _IMPORT_TIME_MISFIRE_GRACE_SECONDS:
        return _parse_non_negative_int(SCHEDULE_MISFIRE_GRACE_SECONDS, default=3600)
    env_val = os.getenv("SCHEDULE_MISFIRE_GRACE_SECONDS")
    if env_val is not None and str(env_val).strip() != "":
        return _parse_non_negative_int(env_val, default=3600)
    if os.path.exists(".env"):
        dotenv_val = dotenv_values(".env").get("SCHEDULE_MISFIRE_GRACE_SECONDS")
        if dotenv_val is not None and str(dotenv_val).strip() != "":
            return _parse_non_negative_int(dotenv_val, default=3600)
    return _parse_non_negative_int(SCHEDULE_MISFIRE_GRACE_SECONDS, default=3600)


# ============================================================
# SECTION 03: GLOBAL CONSTANTS AND SHARED STATE
# ============================================================
# PURPOSE:
# Define filesystem paths, SMTP throttling intervals, Gmail OAuth scopes,
# spreadsheet column alias tables, and process-wide thread synchronization locks.
#
# RESPONSIBILITIES:
# - Ensure required local runtime directories (uploads/, resumes/, drafts/) exist.
# - Provide STORAGE_LOCK (reentrant RLock) for thread-safe JSON persistence.
# - Hold singleton background scheduler thread, stop event, and lockfile references.
# ============================================================

# Storage paths and scheduler interval constants
UPLOAD_FOLDER = 'uploads'
RESUME_FOLDER = 'resumes'
CAMPAIGNS_FILE = 'campaigns.json'
EMAILS_FILE = 'emails.json'
EMAIL_TEMPLATE_FILE = 'email_template.txt'
SCHEDULER_LOCK_FILE = 'scheduler.lock'
SCHEDULER_POLL_INTERVAL_SECONDS = 5
DRAFTS_FOLDER = 'drafts'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(RESUME_FOLDER, exist_ok=True)
# Removed scraping constants
os.makedirs(DRAFTS_FOLDER, exist_ok=True)

# Email sending throttle configuration
DELAY_SECONDS_MIN = 4
DELAY_SECONDS_MAX = 8
BATCH_SIZE = 100
BATCH_BREAK_SECONDS = 300

# Gmail API OAuth scopes and credential file paths
# gmail.modify covers getProfile, messages.list/get and label changes (STARRED/UNREAD).
# Outbound mail uses SMTP, so gmail.send is not required.
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
CLIENT_SECRETS_FILE = 'client_secret.json'  # User needs to create this from Google Cloud Console
CREDENTIALS_FILE = 'gmail_credentials.json'

# Canonical header alias mapping for CSV/Excel recipient imports
RECIPIENT_HEADER_ALIASES = {
    "email": [
        "email",
        "email address",
        "e-mail",
        "e-mail address",
        "mail",
        "recipient email",
        "contact email",
    ],
    "name": [
        "name",
        "full name",
        "recruiter name",
        "contact name",
        "recipient name",
        "person",
    ],
    "company": [
        "company",
        "company name",
        "organization",
        "organisation",
        "employer",
        "firm",
    ],
    "position": [
        "position",
        "role",
        "job title",
        "title",
        "target role",
        "designation",
    ],
    "industry": [
        "industry",
        "sector",
        "domain",
        "vertical",
    ],
    "location": [
        "location",
        "city",
        "country",
        "address",
        "region",
        "office",
    ],
}

# Shared reentrant lock protecting local JSON read-modify-write operations.
# RLock (rather than Lock) is required because transactional endpoints acquire STORAGE_LOCK
# across compound read-modify-write blocks that call load_*() and save_*() internally.
STORAGE_LOCK = threading.RLock()

logger = logging.getLogger(__name__)

# Shared sandboxed Jinja2 environment. Default Undefined keeps rendering identical to the
# previous jinja2.Template behavior while blocking unsafe attribute access.
_SANDBOXED_JINJA_ENV = SandboxedEnvironment(undefined=Undefined, autoescape=False)

# Pending Gmail OAuth flows keyed by state: {code_verifier, redirect_uri, created_at}.
OAUTH_STATE_TTL_SECONDS = 600
_OAUTH_PENDING_STATES: dict[str, dict[str, Any]] = {}
_OAUTH_STATE_LOCK = threading.Lock()

# Singleton background scheduler lifecycle state protected by _SCHEDULER_STATE_LOCK
_SCHEDULER_STATE_LOCK = threading.Lock()
_SCHEDULER_THREAD = None
_SCHEDULER_STOP_EVENT = None
_SCHEDULER_FILE_LOCK = None


# ============================================================
# SECTION 04: FLASK APPLICATION INITIALIZATION
# ============================================================
# PURPOSE:
# Instantiate the Flask web application, configure global request limits,
# and expose the baseline service health check endpoint.
#
# RESPONSIBILITIES:
# - Create the Flask app object and enforce a 16 MB maximum upload payload limit.
# - Serve GET /api/health for lightweight server readiness checks.
# ============================================================

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16 MB max upload size


@app.route('/api/health', methods=['GET'])
def health():
    """Return HTTP 200 readiness payload confirming the Flask API server is reachable."""
    return jsonify({"status": "ok"})


# ============================================================
# SECTION 05: CORS AND REQUEST MIDDLEWARE
# ============================================================
# PURPOSE:
# Restrict cross-origin API access to trusted local frontend dev/preview ports
# and normalize framework-level request limit errors into JSON responses.
#
# RESPONSIBILITIES:
# - Configure Flask-CORS on /api/* for local Vite/React origins (ports 3000, 3001, 5173).
# - Return structured JSON HTTP 413 responses when uploads exceed MAX_CONTENT_LENGTH.
# ============================================================

ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
CORS(
    app,
    resources={r"/api/*": {"origins": ALLOWED_ORIGINS}},
    allow_headers=["Content-Type", "X-MailCo-Token"],
)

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


@app.before_request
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


@app.route("/api/session", methods=["GET"])
def get_session_token():
    """Return the per-process CSRF token to trusted local frontend origins only."""
    if not _request_origin_is_trusted():
        return jsonify({"error": "Untrusted request origin"}), 403
    response = jsonify({"token": SESSION_CSRF_TOKEN})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(413)
def request_entity_too_large(error):
    """Convert Werkzeug 413 RequestEntityTooLarge exceptions into a clean JSON error payload."""
    return jsonify({"error": "File too large. Maximum allowed upload size is 16 MB."}), 413


# ============================================================
# SECTION 06: JSON STORAGE AND PERSISTENCE
# ============================================================
# PURPOSE:
# Provide crash-safe, thread-synchronized read and write primitives for
# campaigns.json and emails.json without requiring an external database.
#
# RESPONSIBILITIES:
# - Write JSON atomically via sibling temporary files, os.fsync(), and os.replace().
# - Clean up temporary .tmp files reliably if serialization or disk I/O fails.
# - Guard all load/save helpers with STORAGE_LOCK to prevent concurrent thread corruption.
# ============================================================


def _atomic_write_json(filepath: str, data: Any) -> None:
    """Atomically write JSON data to filepath using a sibling temporary file and os.replace().

    Why sibling mkstemp + fsync + os.replace:
        - Creating the temp file in parent_dir guarantees it resides on the same mounted
          filesystem/volume as target_path, which is required for os.replace() to be atomic
          on both Windows NTFS and POSIX filesystems.
        - Flushing Python buffers and calling os.fsync() before os.replace() prevents
          zero-byte or half-written JSON files if the process crashes mid-write.
    """
    target_path = os.path.abspath(filepath)
    parent_dir = os.path.dirname(target_path) or "."
    os.makedirs(parent_dir, exist_ok=True)

    fd, temp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(target_path)}.",
        suffix=".tmp",
        dir=parent_dir,
    )
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as tmp_file:
            json.dump(data, tmp_file, indent=2)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(temp_path, target_path)
    except Exception:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        raise


def load_campaigns() -> list[dict[str, Any]]:
    """Load and return the persisted campaign list from CAMPAIGNS_FILE under STORAGE_LOCK."""
    with STORAGE_LOCK:
        if os.path.exists(CAMPAIGNS_FILE):
            with open(CAMPAIGNS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        return []


def save_campaigns(campaigns: list[dict[str, Any]]) -> None:
    """Atomically persist the full campaign list to CAMPAIGNS_FILE under STORAGE_LOCK."""
    with STORAGE_LOCK:
        _atomic_write_json(CAMPAIGNS_FILE, campaigns)


def load_emails() -> dict[str, list[dict[str, Any]]]:
    """Load emails dictionary ('inbox', 'sent', 'drafts') from EMAILS_FILE under STORAGE_LOCK."""
    with STORAGE_LOCK:
        if os.path.exists(EMAILS_FILE):
            with open(EMAILS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {"inbox": [], "sent": [], "drafts": []}


def save_emails(emails_data: dict[str, list[dict[str, Any]]]) -> None:
    """Atomically persist the emails dictionary to EMAILS_FILE under STORAGE_LOCK."""
    with STORAGE_LOCK:
        _atomic_write_json(EMAILS_FILE, emails_data)


# ============================================================
# SECTION 07: COMMON VALIDATION AND HELPERS
# ============================================================
# PURPOSE:
# Provide stateless utility functions for UTC/timezone handling, byte-size formatting,
# spreadsheet cell sanitization, and email address validation.
#
# RESPONSIBILITIES:
# - Enforce explicit timezone offsets on scheduled ISO-8601 timestamps and normalize to UTC.
# - Validate IANA timezone names via zoneinfo while blocking path-traversal strings.
# - Sanitize NaN/None spreadsheet values and block CRLF SMTP header-injection characters.
# ============================================================


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def _format_utc_iso(dt: datetime) -> str:
    """Format a timezone-aware datetime into a canonical UTC ISO-8601 string ending with 'Z'."""
    dt_utc = dt.astimezone(timezone.utc)
    if dt_utc.microsecond:
        return dt_utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_timezone_identifier(tz_name: Any) -> str:
    """Validate an IANA timezone identifier against Python's zoneinfo database.

    Blocks leading slashes, backslashes, and '..' segments because ZoneInfo on some
    platforms resolves relative file paths against system TZDIR directories.
    """
    if not isinstance(tz_name, str):
        raise ValueError("scheduledTimezone must be a valid timezone string")
    cleaned = tz_name.strip()
    if not cleaned or cleaned.startswith("/") or cleaned.startswith("\\") or ".." in cleaned or "\\" in cleaned:
        raise ValueError(f"Invalid timezone identifier: {tz_name}")
    if cleaned.upper() == "UTC":
        return "UTC"
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError, OSError):
        raise ValueError(f"Invalid timezone identifier: {cleaned}")
    return cleaned


def _parse_aware_utc_timestamp(raw_value: Any, field_name: str = "scheduledAt") -> tuple[datetime, datetime]:
    """Parse an ISO-8601 timestamp requiring both date/time and an explicit UTC offset or 'Z'.

    Returns:
        Tuple of (utc_normalized_datetime, original_offset_aware_datetime).

    Raises:
        ValueError: If raw_value is missing, date-only, malformed, or timezone-naive.
    """
    if not isinstance(raw_value, str):
        raise ValueError(f"{field_name} must be an ISO-8601 timestamp string")
    cleaned = raw_value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty")
    if "T" not in cleaned and "t" not in cleaned and " " not in cleaned:
        raise ValueError(f"{field_name} must include both date and time with an explicit timezone")

    iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith(("Z", "z")) else cleaned
    try:
        parsed_dt = datetime.fromisoformat(iso_candidate)
    except ValueError:
        raise ValueError(f"Invalid ISO-8601 timestamp for {field_name}: {raw_value}")

    if parsed_dt.tzinfo is None or parsed_dt.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware (include explicit UTC offset or 'Z')")

    return parsed_dt.astimezone(timezone.utc), parsed_dt


def _format_file_size(file_size: int) -> str:
    """Format a raw byte count into a human-readable B, KB, or MB string."""
    if file_size < 1024:
        return f"{file_size} B"
    if file_size < 1024 * 1024:
        return f"{file_size / 1024:.1f} KB"
    return f"{file_size / (1024 * 1024):.2f} MB"


def _clean_cell_value(val: Any) -> str:
    """Convert a spreadsheet cell or JSON field into a trimmed string, coercing None/NaN to ''."""
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except Exception:
        pass
    return str(val).strip()


def _sanitize_header_text(val: Any) -> str:
    """Replace CR/LF with a single space and collapse repeated whitespace.

    Used on recipient fields and rendered Subject lines to prevent header injection.
    """
    if val is None:
        return ""
    no_crlf = str(val).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return " ".join(no_crlf.split())


def _normalize_header(col_name: Any) -> str:
    """Normalize a spreadsheet column header by trimming, lowercasing, and collapsing inner whitespace."""
    if col_name is None:
        return ""
    return " ".join(str(col_name).strip().lower().split())


def _is_valid_recipient_email(email_addr: str) -> bool:
    """Validate basic local@domain.tld structure and reject CR/LF/whitespace SMTP header injection."""
    if not email_addr or "@" not in email_addr:
        return False
    if any(ch in email_addr for ch in ("\r", "\n", " ", "\t")):
        return False
    local_part, _, domain_part = email_addr.partition("@")
    return bool(local_part and domain_part and "." in domain_part)


# ============================================================
# SECTION 08: SMTP AND EMAIL DELIVERY
# ============================================================
# PURPOSE:
# Handle direct outbound email transmission over Gmail SMTP SSL (port 465)
# for both campaign delivery and one-off compose messages.
#
# RESPONSIBILITIES:
# - Assemble multipart MIME messages with plain-text bodies and base64 attachments.
# - Perform network SMTP operations strictly outside STORAGE_LOCK.
# - Persist sent compose messages (and failed compose drafts) atomically to emails.json.
# ============================================================


def send_email_smtp(
    receiver_email: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
) -> None:
    """Send a single plain-text email (with optional file attachment) over Gmail SMTP SSL.

    Raises:
        RuntimeError: If SENDER_EMAIL or APP_PASSWORD is not configured.
        FileNotFoundError: If attachment_path is specified but missing on disk.
        smtplib.SMTPException / OSError: On authentication or network transport failure.
    """
    sender_email, app_password, sender_name = _get_smtp_credentials()
    if not sender_email or not app_password:
        raise RuntimeError("Email credentials not configured")

    msg = MIMEMultipart()
    msg["From"] = f"{sender_name} <{sender_email}>"
    msg["To"] = receiver_email
    msg["Subject"] = _sanitize_header_text(subject)
    msg.attach(MIMEText(body, "plain"))

    if attachment_path is not None:
        if not os.path.isfile(attachment_path):
            raise FileNotFoundError("Requested attachment file was not found")
        with open(attachment_path, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f'attachment; filename="{Path(attachment_path).name}"')
        msg.attach(part)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(sender_email, app_password)
        server.sendmail(sender_email, receiver_email, msg.as_string())


@app.route('/api/email/send', methods=['POST'])
def send_single_email():
    """Send a single multipart/form-data email from the compose modal with optional file uploads.

    Validates CR/LF injection on To/Subject, transmits via SMTP SSL outside STORAGE_LOCK,
    and prepends the sent email record to emails.json['sent'].
    """
    try:
        sender_email, app_password, sender_name = _get_smtp_credentials(default_sender_name="MAIL-CO User")

        if not sender_email or not app_password:
            return jsonify({"error": "Email credentials not configured in .env"}), 400

        data = request.form
        to_email = (data.get('to') or '').strip()
        subject = (data.get('subject') or '').strip()
        body = data.get('body') or ''

        if not to_email or not subject:
            return jsonify({"error": "Recipient and Subject are required"}), 400

        # Reject CR/LF characters to prevent arbitrary SMTP header injection
        if '@' not in to_email or any(ch in to_email for ch in ('\r', '\n')) or any(ch in subject for ch in ('\r', '\n')):
            return jsonify({"error": "Invalid recipient email or subject"}), 400

        # Create message
        msg = MIMEMultipart()
        msg['From'] = f"{sender_name} <{sender_email}>"
        msg['To'] = to_email
        msg['Subject'] = subject
        msg.attach(MIMEText(body, 'plain'))

        # Handle file attachments
        if 'files' in request.files:
            files = request.files.getlist('files')
            for file in files:
                if file and file.filename:
                    filename = secure_filename(file.filename)
                    if not filename:
                        continue
                    part = MIMEBase('application', 'octet-stream')
                    part.set_payload(file.read())
                    encoders.encode_base64(part)
                    part.add_header(
                        'Content-Disposition',
                        f'attachment; filename="{filename}"',
                    )
                    msg.attach(part)

        # Send email via SMTP outside STORAGE_LOCK so slow network I/O never blocks storage readers
        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
            server.login(sender_email, app_password)
            server.send_message(msg)

        # Save to local storage (emails.json) atomically under lock
        with STORAGE_LOCK:
            emails_data = load_emails()
            new_email = {
                "id": f"sent_{int(time.time()*1000)}",
                "sender": "Me",
                "email": to_email,
                "subject": subject,
                "preview": body[:50] + "..." if len(body) > 50 else body,
                "time": datetime.now().strftime("%I:%M %p"),
                "date": datetime.now().isoformat(),
                "read": True,
                "starred": False,
                "folder": "sent",
                "body": body
            }
            emails_data.setdefault('sent', []).insert(0, new_email)
            save_emails(emails_data)

        return jsonify({"success": True, "message": "Email sent successfully"})

    except Exception as e:
        return jsonify({"error": f"Failed to send email: {str(e)}"}), 500


@app.route('/api/compose/send', methods=['POST'])
def send_composed_email():
    """Send a JSON-payload compose email referencing pre-uploaded attachment paths.

    Enforces directory containment on attachment paths (must reside inside UPLOAD_FOLDER
    or RESUME_FOLDER) to prevent arbitrary local file exfiltration, and saves failed sends
    into emails.json['drafts'] for recovery.
    """
    data = request.json or {}
    to = data.get('to', '')
    subject = data.get('subject', '')
    body = data.get('body', '')
    attachments = data.get('attachments', [])  # Array of file paths

    if not to or not subject:
        return jsonify({"error": "To and Subject are required"}), 400

    sender_email, app_password, sender_name = _get_smtp_credentials()
    if not sender_email or not app_password:
        return jsonify({"error": "Email credentials not configured"}), 500

    try:
        # Create email message
        msg = MIMEMultipart()
        msg["From"] = f"{sender_name} <{sender_email}>"
        msg["To"] = to
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        # Validate attachment containment inside UPLOAD_FOLDER / RESUME_FOLDER before reading
        for attachment_path in attachments:
            if not attachment_path:
                continue
            resolved_path = os.path.abspath(attachment_path)
            allowed_dirs = (os.path.abspath(UPLOAD_FOLDER), os.path.abspath(RESUME_FOLDER))
            if not any(resolved_path.startswith(d + os.sep) for d in allowed_dirs):
                return jsonify({"error": "Invalid attachment path"}), 400
            if os.path.exists(resolved_path) and os.path.isfile(resolved_path):
                with open(resolved_path, "rb") as f:
                    part = MIMEBase("application", "octet-stream")
                    part.set_payload(f.read())
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", f'attachment; filename="{Path(resolved_path).name}"')
                msg.attach(part)

        # Send email (outside STORAGE_LOCK)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender_email, app_password)
            server.sendmail(sender_email, to, msg.as_string())

        # Save to sent folder atomically
        with STORAGE_LOCK:
            emails_data = load_emails()
            sent_email = {
                'id': int(time.time() * 1000),
                'subject': subject,
                'sender': sender_name,
                'email': to,
                'body': body,
                'preview': body[:100] + '...' if len(body) > 100 else body,
                'time': datetime.now().strftime('%b %d, %Y'),
                'date': datetime.now().isoformat(),
                'folder': 'sent',
                'read': True,
                'starred': False
            }
            emails_data.setdefault('sent', []).insert(0, sent_email)
            save_emails(emails_data)

        return jsonify({"success": True, "message": "Email sent successfully"})

    except Exception as e:
        # Save to drafts on failure atomically
        with STORAGE_LOCK:
            emails_data = load_emails()
            draft = {
                'id': int(time.time() * 1000),
                'subject': subject,
                'to': to,
                'body': body,
                'attachments': attachments,
                'time': datetime.now().strftime('%b %d, %Y'),
                'folder': 'drafts',
                'error': str(e)
            }
            emails_data.setdefault('drafts', []).insert(0, draft)
            save_emails(emails_data)

        return jsonify({"error": f"Failed to send email: {str(e)}"}), 500


@app.route('/api/compose/upload', methods=['POST'])
def upload_compose_attachment():
    """Upload and sanitize an attachment file for the JSON compose endpoint into UPLOAD_FOLDER."""
    if 'file' not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files['file']
    if not file or not file.filename or file.filename.strip() == '':
        return jsonify({"error": "No file selected"}), 400

    try:
        filename = secure_filename(file.filename)
        if not filename:
            return jsonify({"error": "Invalid filename"}), 400
        filepath = os.path.join(UPLOAD_FOLDER, f"compose_{int(time.time())}_{filename}")
        file.save(filepath)

        return jsonify({
            "success": True,
            "filepath": filepath,
            "filename": filename
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ============================================================
# SECTION 09: CAMPAIGN MANAGEMENT
# ============================================================
# PURPOSE:
# Expose CRUD and aggregate analytics endpoints for outreach campaigns,
# supporting both immediate draft campaigns and timezone-aware scheduled campaigns.
#
# RESPONSIBILITIES:
# - List all campaigns, fetch individual campaign details, and compute funnel analytics.
# - Create draft or UTC-normalized scheduled campaigns with collision-free millisecond IDs.
# - Guard campaign deletion with a 409 Conflict check when a campaign is actively sending.
# ============================================================


@app.route('/api/campaigns', methods=['GET'])
def get_campaigns():
    """Return the full list of persisted campaigns as JSON."""
    campaigns = load_campaigns()
    return jsonify(campaigns)


@app.route('/api/campaigns', methods=['POST'])
def create_campaign():
    """Create and persist a new draft campaign or future scheduled campaign.

    Inputs (JSON body):
        - name (str, required): Non-empty campaign display name.
        - recipients (list, required): Structured recipient dicts or email strings.
        - attachResume (bool, optional): Whether to attach the active PDF resume at send time.
        - scheduledAt (str, optional): Timezone-aware ISO-8601 future timestamp.
        - scheduledTimezone (str, optional): Valid IANA timezone identifier for UI display.

    Returns:
        HTTP 201 with created campaign object, or HTTP 400 on validation errors.
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    campaign_name = _clean_cell_value(data.get("name"))
    if not campaign_name:
        return jsonify({"error": "Campaign name is required"}), 400

    normalized_recipients = _normalize_recipients_list(data.get("recipients", []))
    if not normalized_recipients:
        return jsonify({"error": "At least one valid recipient email is required"}), 400

    has_scheduled_at = "scheduledAt" in data and data.get("scheduledAt") is not None
    raw_scheduled_tz = data.get("scheduledTimezone") if "scheduledTimezone" in data else None
    has_non_empty_tz = raw_scheduled_tz is not None and (
        not isinstance(raw_scheduled_tz, str) or raw_scheduled_tz.strip() != ""
    )

    if has_non_empty_tz and not has_scheduled_at:
        return jsonify({"error": "scheduledAt is required when scheduledTimezone is provided"}), 400

    is_scheduled = False
    scheduled_at_utc_iso = None
    resolved_timezone = None
    scheduled_created_utc_iso = None

    if has_scheduled_at:
        try:
            scheduled_utc, original_dt = _parse_aware_utc_timestamp(
                data.get("scheduledAt"),
                field_name="scheduledAt",
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        if raw_scheduled_tz is not None:
            try:
                resolved_timezone = _validate_timezone_identifier(raw_scheduled_tz)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
        else:
            offset = original_dt.utcoffset()
            resolved_timezone = (
                "UTC"
                if offset is not None and offset.total_seconds() == 0
                else (original_dt.tzname() or "UTC")
            )

        now_utc = _utc_now()
        if scheduled_utc <= now_utc:
            return jsonify({"error": "Scheduled time must be in the future"}), 400

        is_scheduled = True
        scheduled_at_utc_iso = _format_utc_iso(scheduled_utc)
        scheduled_created_utc_iso = _format_utc_iso(now_utc)

    # Hold STORAGE_LOCK across load -> unique ID generation -> append -> save so concurrent
    # POST /api/campaigns requests cannot collide on the same millisecond timestamp ID
    # or overwrite each other's newly created campaigns.
    with STORAGE_LOCK:
        campaigns = load_campaigns()
        existing_ids = {c.get("id") for c in campaigns if isinstance(c, dict)}
        campaign_id = int(time.time() * 1000)
        while campaign_id in existing_ids:
            campaign_id += 1

        new_campaign = {
            "id": campaign_id,
            "name": campaign_name,
            "recipients": normalized_recipients,
            "attachResume": bool(data.get("attachResume", False)),
            "status": "scheduled" if is_scheduled else "draft",
            "createdAt": datetime.now().isoformat(),
            "emails": [],
            "stats": {
                "total": len(normalized_recipients),
                "sent": 0,
                "failed": 0,
                "opened": 0,
                "replied": 0
            }
        }

        if is_scheduled:
            new_campaign.update({
                "sendMode": "scheduled",
                "scheduledAt": scheduled_at_utc_iso,
                "scheduledTimezone": resolved_timezone,
                "scheduledCreatedAt": scheduled_created_utc_iso,
                "startedAt": None,
                "completedAt": None,
                "cancelledAt": None,
                "cancelRequested": False,
                "attemptCount": 0,
                "lastError": None,
            })

        campaigns.append(new_campaign)
        save_campaigns(campaigns)

    return jsonify(new_campaign), 201


@app.route('/api/campaigns/<int:campaign_id>', methods=['GET'])
def get_campaign(campaign_id: int):
    """Return a single campaign by numeric ID, or HTTP 404 if not found."""
    campaigns = load_campaigns()
    campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
    if campaign:
        return jsonify(campaign)
    return jsonify({"error": "Campaign not found"}), 404


@app.route('/api/campaigns/<int:campaign_id>', methods=['DELETE'])
def delete_campaign(campaign_id: int):
    """Delete a campaign by ID unless it is actively sending (returns HTTP 409 if sending)."""
    with STORAGE_LOCK:
        campaigns = load_campaigns()
        target = next((c for c in campaigns if c.get("id") == campaign_id), None)
        if target and target.get("status") == "sending":
            return jsonify({
                "error": "Cannot delete a campaign while it is actively sending. Cancel it first."
            }), 409
        campaigns = [c for c in campaigns if c.get("id") != campaign_id]
        save_campaigns(campaigns)
    return jsonify({"success": True})


@app.route('/api/analytics', methods=['GET'])
def get_analytics():
    """Aggregate and return overall campaign totals and open/reply percentage rates."""
    campaigns = load_campaigns()

    total_campaigns = len(campaigns)
    total_sent = sum(c.get("stats", {}).get("sent", 0) for c in campaigns)
    total_opened = sum(c.get("stats", {}).get("opened", 0) for c in campaigns)
    total_replied = sum(c.get("stats", {}).get("replied", 0) for c in campaigns)

    return jsonify({
        "totalCampaigns": total_campaigns,
        "totalSent": total_sent,
        "totalOpened": total_opened,
        "totalReplied": total_replied,
        "openRate": (total_opened / total_sent * 100) if total_sent > 0 else 0,
        "replyRate": (total_replied / total_sent * 100) if total_sent > 0 else 0
    })


# ============================================================
# SECTION 10: CAMPAIGN EXECUTION AND SENDING
# ============================================================
# PURPOSE:
# Implement the shared, idempotent 3-phase campaign execution pipeline used by
# both manual immediate sends (POST /send) and the background scheduler.
#
# RESPONSIBILITIES:
# - Track per-recipient delivery outcomes idempotently so retries never double-send.
# - Validate preflight prerequisites and claim campaigns atomically under STORAGE_LOCK.
# - Render Jinja2 templates, send via SMTP, honor cooperative cancellation, and throttle outside STORAGE_LOCK.
# ============================================================


def _upsert_campaign_recipient_record(
    campaign: dict[str, Any],
    recipient_email: str,
    status: str,
    resume_attached: bool = False,
    error_msg: str | None = None,
) -> dict[str, Any]:
    """Insert or update a recipient's delivery record without duplicating rows or overwriting 'sent'.

    Why 'sent' is immutable once recorded:
        Preserving an existing 'sent' record guarantees recipient-level idempotency across
        partial-failure retries and ensures previously delivered recipients are never downgraded.
    """
    emails_log = campaign.setdefault("emails", [])
    target_key = recipient_email.strip().lower()
    now_iso = datetime.now().isoformat()

    existing_idx = None
    for idx, rec in enumerate(emails_log):
        if isinstance(rec, dict) and (rec.get("recipient") or "").strip().lower() == target_key:
            existing_idx = idx
            break

    if existing_idx is not None and emails_log[existing_idx].get("status") == "sent":
        return emails_log[existing_idx]

    record_id = (
        emails_log[existing_idx].get("id")
        if existing_idx is not None and emails_log[existing_idx].get("id") is not None
        else int(time.time() * 1000) + len(emails_log) + 1
    )

    if status == "sent":
        new_record = {
            "id": record_id,
            "recipient": recipient_email,
            "status": "sent",
            "resumeAttached": bool(resume_attached),
            "sentAt": now_iso,
        }
    else:
        new_record = {
            "id": record_id,
            "recipient": recipient_email,
            "status": "failed",
            "error": str(error_msg or "Unknown error"),
            "sentAt": now_iso,
        }

    if existing_idx is not None:
        emails_log[existing_idx] = new_record
    else:
        emails_log.append(new_record)

    return new_record


def _recompute_campaign_delivery_stats(
    campaign: dict[str, Any],
    total_valid_count: int | None = None,
) -> tuple[int, int]:
    """Recompute stats['sent'] and stats['failed'] from unique recipient outcomes in campaign['emails']."""
    emails_log = [rec for rec in campaign.get("emails", []) if isinstance(rec, dict)]
    sent_keys = {
        (rec.get("recipient") or "").strip().lower()
        for rec in emails_log
        if rec.get("status") == "sent" and rec.get("recipient")
    }
    failed_keys = {
        (rec.get("recipient") or "").strip().lower()
        for rec in emails_log
        if rec.get("status") == "failed" and rec.get("recipient")
    } - sent_keys

    stats = campaign.setdefault("stats", {"total": 0, "sent": 0, "failed": 0, "opened": 0, "replied": 0})
    if total_valid_count is not None:
        stats["total"] = total_valid_count
    stats["sent"] = len(sent_keys)
    stats["failed"] = len(failed_keys)
    return len(sent_keys), len(failed_keys)


def execute_campaign_send(
    campaign_id: int,
    _claim_token: str | None = None,
    _execution_source: str = "manual",
) -> tuple[dict[str, Any], int]:
    """Shared 3-phase campaign execution pipeline for immediate Send Now and scheduled runs.

    Architecture & Concurrency Design:
        - Phase 1 (under STORAGE_LOCK): Validates claim ownership, cancellation flags, SMTP
          credentials, Jinja2 template syntax, active PDF resume (when attachResume=True), and
          pending unsent recipients; transitions status to 'sending' and persists immediately.
        - Phase 2 (outside STORAGE_LOCK): Renders personalized templates, sends via SMTP,
          checks cooperative cancelRequested flags between recipients, and sleeps throttle
          intervals without holding STORAGE_LOCK. Briefly acquires STORAGE_LOCK after each
          recipient to flush delivery state and Sent folder entries to disk.
        - Phase 3 (under STORAGE_LOCK): Clears claimToken, recomputes canonical delivery counts,
          and persists terminal status ('cancelled', 'failed', or 'completed').

    Args:
        campaign_id: Numeric ID of the campaign to execute.
        _claim_token: UUID hex token proving pre-claimed ownership when called by the scheduler.
        _execution_source: 'scheduler' persists status='failed' on any preflight failure so bad
            campaigns are never retried endlessly; 'manual' keeps 'draft' on missing resume.

    Returns:
        Tuple of (response_dict, http_status_code).
    """
    sender_email, app_password, sender_name = _get_smtp_credentials()
    template_path = EMAIL_TEMPLATE_FILE

    # Phase 1: Atomically validate preflight requirements and claim campaign under STORAGE_LOCK (no network I/O)
    with STORAGE_LOCK:
        campaigns = load_campaigns()
        campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
        if not campaign:
            return {"error": "Campaign not found"}, 404

        if campaign.get("status") == "cancelled" or campaign.get("cancelRequested"):
            campaign["status"] = "cancelled"
            campaign["cancelledAt"] = campaign.get("cancelledAt") or _format_utc_iso(_utc_now())
            campaign["cancelRequested"] = False
            campaign["claimToken"] = None
            _recompute_campaign_delivery_stats(campaign)
            save_campaigns(campaigns)
            if _execution_source == "scheduler":
                return {
                    "success": True,
                    "cancelled": True,
                    "status": "cancelled",
                    "sent": 0,
                    "skipped": 0,
                    "failed": campaign.get("stats", {}).get("failed", 0),
                    "campaign": copy.deepcopy(campaign),
                }, 200
            return {"error": "Campaign has been cancelled", "status": "cancelled"}, 409

        # Verify claimToken so a scheduler worker can proceed on its own pre-claimed 'sending'
        # campaign while any concurrent HTTP POST /send or rival worker receives 409 Conflict.
        if _claim_token is not None:
            if campaign.get("status") != "sending" or campaign.get("claimToken") != _claim_token:
                return {"error": "Campaign execution claim is no longer active"}, 409
        else:
            if campaign.get("status") == "sending":
                return {"error": "Campaign is already currently sending"}, 409

        def _fail_preflight(err_msg: str, status_code: int, force_failed_status: bool = False):
            """Persist preflight error details and mark scheduled runs 'failed' to prevent retry storms."""
            campaign["lastError"] = err_msg
            campaign["claimToken"] = None
            if _execution_source == "scheduler" or force_failed_status:
                campaign["status"] = "failed"
                campaign["failedAt"] = _format_utc_iso(_utc_now())
            save_campaigns(campaigns)
            return {"error": err_msg, "campaign": copy.deepcopy(campaign)}, status_code

        if _execution_source == "scheduler":
            try:
                _parse_aware_utc_timestamp(campaign.get("scheduledAt"), field_name="scheduledAt")
                if campaign.get("scheduledTimezone") is not None:
                    _validate_timezone_identifier(campaign.get("scheduledTimezone"))
            except ValueError as exc:
                return _fail_preflight(f"Invalid scheduling metadata: {exc}", 400, force_failed_status=True)

        if not sender_email or not app_password:
            return _fail_preflight("Email credentials not configured", 500)

        if not os.path.isfile(template_path):
            return _fail_preflight("Email template not found", 500)

        try:
            with open(template_path, "r", encoding="utf-8") as f:
                raw_template = f.read()
            if not raw_template or not raw_template.strip():
                return _fail_preflight("Email template is empty", 500)
            template = _SANDBOXED_JINJA_ENV.from_string(raw_template)
        except (OSError, TemplateError) as exc:
            return _fail_preflight(f"Invalid or unreadable email template: {exc}", 500)

        attach_resume_enabled = bool(campaign.get("attachResume", False))
        resume_path = None
        if attach_resume_enabled:
            resume_path = _get_active_resume_path()
            if not resume_path:
                err_msg = (
                    "Resume attachment is enabled for this campaign, but no resume is currently uploaded. "
                    "Please upload a PDF resume in Profile & Resume first."
                )
                return _fail_preflight(err_msg, 400)

        # Normalize & deduplicate campaign recipients while preserving structured fields
        raw_recipients_list = campaign.get("recipients")
        if not isinstance(raw_recipients_list, list):
            raw_recipients_list = []

        valid_recipients = []
        seen_recipient_keys = set()
        for raw_rec in raw_recipients_list:
            parsed = _normalize_recipient_entry(raw_rec)
            if not parsed:
                continue
            key = parsed["email"].lower()
            if key not in seen_recipient_keys:
                seen_recipient_keys.add(key)
                valid_recipients.append(parsed)

        if not valid_recipients:
            return _fail_preflight("Campaign has no valid recipients to send", 400, force_failed_status=True)

        # Skip recipients already recorded as 'sent' so retries only target failed/unsent addresses
        already_sent_keys = {
            (rec.get("recipient") or "").strip().lower()
            for rec in campaign.get("emails", [])
            if isinstance(rec, dict) and rec.get("status") == "sent" and rec.get("recipient")
        }
        pending_recipients = [
            rec for rec in valid_recipients if rec["email"].lower() not in already_sent_keys
        ]
        skipped_count = len(valid_recipients) - len(pending_recipients)

        if not pending_recipients:
            total_sent, total_failed = _recompute_campaign_delivery_stats(campaign, len(valid_recipients))
            campaign["status"] = "completed"
            campaign["completedAt"] = campaign.get("completedAt") or datetime.now().isoformat()
            campaign["partialFailure"] = False
            campaign["lastError"] = None
            campaign["claimToken"] = None
            campaign["cancelRequested"] = False
            save_campaigns(campaigns)
            return {
                "success": True,
                "sent": 0,
                "skipped": skipped_count,
                "failed": total_failed,
                "resumeAttached": bool(campaign.get("resumeAttached", bool(resume_path))),
                "campaign": copy.deepcopy(campaign),
            }, 200

        campaign["status"] = "sending"
        if _claim_token is None:
            campaign["claimToken"] = uuid.uuid4().hex
            campaign["startedAt"] = datetime.now().isoformat()
            campaign["attemptCount"] = int(campaign.get("attemptCount", 0) or 0) + 1
        elif not campaign.get("startedAt"):
            campaign["startedAt"] = datetime.now().isoformat()
        campaign["lastError"] = None
        _recompute_campaign_delivery_stats(campaign, len(valid_recipients))
        save_campaigns(campaigns)

    # Phase 2: Execute SMTP sends OUTSIDE STORAGE_LOCK so locks are never held across network/sleep
    newly_sent_count = 0
    last_error_msg = None
    stopped_by_cancel = False

    for idx, parsed_recipient in enumerate(pending_recipients):
        # Cooperative cancellation check before sending next recipient
        with STORAGE_LOCK:
            campaigns_check = load_campaigns()
            live_campaign = next((c for c in campaigns_check if c.get("id") == campaign_id), None)
            if live_campaign is None:
                return {"error": "Campaign was deleted during execution"}, 404
            if live_campaign.get("cancelRequested") or live_campaign.get("status") == "cancelled":
                stopped_by_cancel = True

        if stopped_by_cancel:
            break

        email_addr = parsed_recipient["email"]
        name = _sanitize_header_text(parsed_recipient["name"])
        company = _sanitize_header_text(parsed_recipient["company"])
        position = _sanitize_header_text(parsed_recipient["position"])
        industry = _sanitize_header_text(parsed_recipient["industry"])
        location = _sanitize_header_text(parsed_recipient["location"])

        # Only populate non-empty recipient keys so Jinja2 `default('...', true)` fallbacks
        # trigger cleanly without leaking email usernames into greetings or company names.
        context = {
            "interest": "AI and Web Development",
            "skills": "Python, Machine Learning, and Web Development",
            "resume_attached": bool(resume_path),
        }
        if name:
            context["name"] = name
            context["Name"] = name
        if company:
            context["company_name"] = company
            context["company"] = company
            context["Company"] = company
        if position:
            context["position"] = position
            context["Position"] = position
        if industry:
            context["industry"] = industry
            context["Industry"] = industry
        if location:
            context["location"] = location
            context["Location"] = location

        try:
            rendered = template.render(**context)
            if "\n\n" in rendered:
                subject_line, body = rendered.split("\n\n", 1)
            else:
                parts = rendered.split("\n", 1)
                subject_line = parts[0]
                body = parts[1] if len(parts) > 1 else ""

            subject = _sanitize_header_text(subject_line.replace("Subject:", ""))

            send_email_smtp(email_addr, subject, body, resume_path)
            newly_sent_count += 1

            # Persist recipient 'sent' status immediately after SMTP returns to minimize
            # the crash window where an email was delivered but not yet logged on disk.
            cancel_requested_during_send = False
            with STORAGE_LOCK:
                campaigns = load_campaigns()
                target_campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
                if target_campaign is not None:
                    _upsert_campaign_recipient_record(
                        target_campaign,
                        email_addr,
                        status="sent",
                        resume_attached=bool(resume_path),
                    )
                    _recompute_campaign_delivery_stats(target_campaign, len(valid_recipients))
                    cancel_requested_during_send = bool(
                        target_campaign.get("cancelRequested") or target_campaign.get("status") == "cancelled"
                    )
                    save_campaigns(campaigns)

                emails_data = load_emails()
                sent_list = emails_data.setdefault('sent', [])
                sent_email = {
                    'id': int(time.time() * 1000) + len(sent_list) + 1,
                    'subject': subject,
                    'sender': sender_name,
                    'email': email_addr,
                    'body': body,
                    'preview': body[:100] + '...' if len(body) > 100 else body,
                    'time': datetime.now().strftime('%b %d, %Y'),
                    'date': datetime.now().isoformat(),
                    'folder': 'sent',
                    'read': True,
                    'starred': False,
                    'campaign_id': campaign_id
                }
                sent_list.insert(0, sent_email)
                save_emails(emails_data)

            if idx < len(pending_recipients) - 1:
                # Break before sleeping if cancellation arrived while SMTP was in flight
                if cancel_requested_during_send:
                    stopped_by_cancel = True
                    break
                # Throttle only when additional pending recipients remain (outside STORAGE_LOCK)
                wait = random.uniform(DELAY_SECONDS_MIN, DELAY_SECONDS_MAX)
                time.sleep(wait)

        except Exception as e:
            last_error_msg = str(e)
            cancel_requested_during_error = False
            with STORAGE_LOCK:
                campaigns = load_campaigns()
                target_campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
                if target_campaign is not None:
                    _upsert_campaign_recipient_record(
                        target_campaign,
                        email_addr,
                        status="failed",
                        error_msg=last_error_msg,
                    )
                    _recompute_campaign_delivery_stats(target_campaign, len(valid_recipients))
                    cancel_requested_during_error = bool(
                        target_campaign.get("cancelRequested") or target_campaign.get("status") == "cancelled"
                    )
                    save_campaigns(campaigns)

            if idx < len(pending_recipients) - 1 and cancel_requested_during_error:
                stopped_by_cancel = True
                break

    # Phase 3: Finalize campaign status and statistics under STORAGE_LOCK
    with STORAGE_LOCK:
        campaigns = load_campaigns()
        target_campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
        if not target_campaign:
            return {"error": "Campaign was deleted during execution"}, 404

        target_campaign["claimToken"] = None
        total_sent, total_failed = _recompute_campaign_delivery_stats(target_campaign, len(valid_recipients))
        target_campaign["resumeAttached"] = bool(resume_path) if total_sent > 0 else False

        is_cancelled = stopped_by_cancel or (
            (target_campaign.get("cancelRequested") or target_campaign.get("status") == "cancelled")
            and (total_sent + total_failed) < len(valid_recipients)
        )

        if is_cancelled:
            target_campaign["status"] = "cancelled"
            target_campaign["cancelledAt"] = target_campaign.get("cancelledAt") or _format_utc_iso(_utc_now())
            target_campaign["cancelRequested"] = False
            target_campaign["partialFailure"] = bool(total_failed > 0)
            save_campaigns(campaigns)
            final_snapshot = copy.deepcopy(target_campaign)
            return {
                "success": True,
                "cancelled": True,
                "status": "cancelled",
                "sent": newly_sent_count,
                "skipped": skipped_count,
                "failed": total_failed,
                "resumeAttached": target_campaign["resumeAttached"],
                "campaign": final_snapshot,
            }, 200

        target_campaign["cancelRequested"] = False

        if total_sent == 0 and total_failed > 0:
            target_campaign["status"] = "failed"
            target_campaign["failedAt"] = _format_utc_iso(_utc_now())
            target_campaign["partialFailure"] = False
            target_campaign["lastError"] = (
                f"Failed to send to all {total_failed} recipient(s). Last error: {last_error_msg}"
            )
            save_campaigns(campaigns)
            return {
                "success": False,
                "error": target_campaign["lastError"],
                "sent": 0,
                "skipped": skipped_count,
                "failed": total_failed,
                "resumeAttached": False,
                "campaign": copy.deepcopy(target_campaign),
            }, 500

        target_campaign["status"] = "completed"
        target_campaign["completedAt"] = datetime.now().isoformat()
        if total_failed > 0:
            target_campaign["partialFailure"] = True
            target_campaign["lastError"] = (
                f"Partial failure: {total_failed} of {len(valid_recipients)} recipient(s) failed. "
                f"Last error: {last_error_msg}"
            )
        else:
            target_campaign["partialFailure"] = False
            target_campaign["lastError"] = None

        save_campaigns(campaigns)
        final_snapshot = copy.deepcopy(target_campaign)

    return {
        "success": True,
        "partialFailure": bool(total_failed > 0),
        "sent": newly_sent_count,
        "skipped": skipped_count,
        "failed": total_failed,
        "resumeAttached": bool(resume_path),
        "campaign": final_snapshot,
    }, 200


@app.route('/api/campaigns/<int:campaign_id>/send', methods=['POST'])
def send_campaign(campaign_id: int):
    """Trigger immediate synchronous campaign execution via the shared execute_campaign_send pipeline."""
    result, status_code = execute_campaign_send(campaign_id)
    return jsonify(result), status_code


# ============================================================
# SECTION 11: SCHEDULED CAMPAIGN MANAGEMENT
# ============================================================
# PURPOSE:
# Manage scheduled campaign cancellation, cross-process OS lockfile ownership,
# interrupted send recovery, misfire expiration, and deterministic scheduler ticks.
#
# RESPONSIBILITIES:
# - Support immediate cancellation of 'scheduled' campaigns and cooperative stop of 'sending' runs.
# - Prevent duplicate scheduler loops across processes using OS kernel file locks.
# - Mark interrupted 'sending' campaigns as 'failed' on startup without blind resending.
# - Claim due campaigns atomically and enforce SCHEDULE_MISFIRE_GRACE_SECONDS.
# ============================================================


@app.route('/api/campaigns/<int:campaign_id>/cancel', methods=['POST'])
def cancel_campaign(campaign_id: int):
    """Cancel a 'scheduled' campaign immediately or request cooperative stop on a 'sending' campaign.

    Returns:
        - HTTP 200 with status='cancelled' if campaign was 'scheduled'.
        - HTTP 200 with status='sending' and cancelRequested=True if campaign is actively sending.
        - HTTP 404 if campaign does not exist.
        - HTTP 409 Conflict if campaign is already 'completed', 'cancelled', 'failed', or 'draft'.
    """
    with STORAGE_LOCK:
        campaigns = load_campaigns()
        campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
        if not campaign:
            return jsonify({"error": "Campaign not found"}), 404

        current_status = campaign.get("status")

        if current_status == "scheduled":
            campaign["status"] = "cancelled"
            campaign["cancelledAt"] = _format_utc_iso(_utc_now())
            campaign["cancelRequested"] = False
            campaign["claimToken"] = None
            _recompute_campaign_delivery_stats(campaign)
            save_campaigns(campaigns)
            return jsonify({
                "success": True,
                "status": "cancelled",
                "cancelRequested": False,
                "campaign": copy.deepcopy(campaign),
            }), 200

        if current_status == "sending":
            campaign["cancelRequested"] = True
            _recompute_campaign_delivery_stats(campaign)
            save_campaigns(campaigns)
            return jsonify({
                "success": True,
                "status": "sending",
                "cancelRequested": True,
                "message": "Cancellation requested; campaign will stop before sending the next recipient.",
                "campaign": copy.deepcopy(campaign),
            }), 200

        if current_status == "completed":
            return jsonify({
                "error": "Campaign is already completed and cannot be cancelled",
                "status": "completed",
            }), 409

        return jsonify({
            "error": f"Campaign in '{current_status}' status cannot be cancelled",
            "status": current_status,
        }), 409


class SchedulerFileLock:
    """Cross-process non-blocking OS lockfile supporting Windows (msvcrt) and POSIX (fcntl).

    Why OS-level descriptor locking instead of PID files:
        Kernel locks bound to an open file descriptor are automatically released by the OS
        if the owning process crashes or is killed, eliminating stale lockfile deadlocks.
        On Windows, msvcrt.locking locks mandatory byte range [0, 1) without O_TRUNC so a
        rival process probing the file never raises truncation errors or corrupts the lock.
    """

    def __init__(self, filepath: str) -> None:
        """Initialize lockfile wrapper with resolved absolute filepath and closed descriptor state."""
        self.filepath = os.path.abspath(filepath)
        self._fd = None

    @property
    def is_acquired(self) -> bool:
        """Return True if this instance currently holds an open, locked file descriptor."""
        return self._fd is not None

    def acquire(self) -> bool:
        """Attempt non-blocking exclusive ownership of the lockfile; return False on contention."""
        if self._fd is not None:
            return True

        parent_dir = os.path.dirname(self.filepath) or "."
        os.makedirs(parent_dir, exist_ok=True)

        fd = None
        try:
            fd = os.open(self.filepath, os.O_RDWR | os.O_CREAT, 0o666)
            if os.name == 'nt':
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fd = fd
            return True
        except OSError:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            return False

    def release(self) -> None:
        """Unlock and close the underlying OS file descriptor idempotently."""
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            if os.name == 'nt':
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass


def recover_interrupted_campaigns() -> list[Any]:
    """Transition campaigns stranded in 'sending' state from an interrupted process to 'failed'.

    Why interrupted sends are marked 'failed' rather than auto-resumed:
        If the backend crashed or was terminated mid-campaign, silently resuming hours later
        could surprise-send outreach outside intended windows. Marking 'failed' while preserving
        already-sent recipient records gives the user accurate visibility and safe manual retry.
    """
    recovered_ids = []
    now_iso = _format_utc_iso(_utc_now())

    with STORAGE_LOCK:
        campaigns = load_campaigns()
        modified = False
        for campaign in campaigns:
            if not isinstance(campaign, dict):
                continue
            if campaign.get("status") == "sending":
                _recompute_campaign_delivery_stats(campaign)
                campaign["status"] = "failed"
                campaign["failedAt"] = now_iso
                campaign["claimToken"] = None
                campaign["cancelRequested"] = False
                campaign["lastError"] = (
                    "Campaign execution was interrupted before completion (backend stopped or restarted while sending). "
                    "Previously sent recipients were preserved and not automatically resent."
                )
                recovered_ids.append(campaign.get("id"))
                modified = True

        if modified:
            save_campaigns(campaigns)

    return recovered_ids


def _coerce_utc_now(now_utc: datetime | str | None = None) -> datetime:
    """Coerce an optional test timestamp (ISO string or aware datetime) or default to _utc_now()."""
    if now_utc is None:
        return _utc_now()
    if isinstance(now_utc, str):
        parsed_utc, _ = _parse_aware_utc_timestamp(now_utc, field_name="now_utc")
        return parsed_utc
    if isinstance(now_utc, datetime):
        if now_utc.tzinfo is None or now_utc.utcoffset() is None:
            raise ValueError("now_utc datetime must be timezone-aware")
        return now_utc.astimezone(timezone.utc)
    raise TypeError("now_utc must be None, a timezone-aware datetime, or an ISO-8601 string")


def run_scheduler_tick_once(now_utc: datetime | str | None = None) -> dict[str, list[Any]]:
    """Evaluate all 'scheduled' campaigns, expire misfires, and claim/execute due campaigns one by one.

    Concurrency & Fault-Isolation Guarantees:
        - Scans and claims one due campaign per STORAGE_LOCK acquisition, writing status='sending'
          and a unique claimToken to disk before releasing STORAGE_LOCK.
        - Invokes execute_campaign_send() outside STORAGE_LOCK inside a per-campaign try/except
          so a failure in one campaign never aborts subsequent due campaigns in the same tick.

    Returns:
        Summary dict listing campaign IDs under 'claimed', 'completed', 'cancelled', 'failed', and 'misfired'.
    """
    effective_now = _coerce_utc_now(now_utc)
    effective_now_iso = _format_utc_iso(effective_now)
    grace_seconds = _get_misfire_grace_seconds()

    summary = {
        "claimed": [],
        "completed": [],
        "cancelled": [],
        "failed": [],
        "misfired": [],
    }

    while True:
        claimed_id = None
        claim_token = None

        with STORAGE_LOCK:
            campaigns = load_campaigns()
            dirty = False

            scheduled_candidates = [
                c for c in campaigns
                if isinstance(c, dict) and c.get("status") == "scheduled"
            ]
            scheduled_candidates.sort(key=lambda c: (str(c.get("scheduledAt") or ""), c.get("id") or 0))

            for campaign in scheduled_candidates:
                cid = campaign.get("id")

                if campaign.get("cancelRequested"):
                    campaign["status"] = "cancelled"
                    campaign["cancelledAt"] = campaign.get("cancelledAt") or effective_now_iso
                    campaign["cancelRequested"] = False
                    campaign["claimToken"] = None
                    _recompute_campaign_delivery_stats(campaign)
                    summary["cancelled"].append(cid)
                    dirty = True
                    continue

                try:
                    due_utc, _ = _parse_aware_utc_timestamp(
                        campaign.get("scheduledAt"),
                        field_name="scheduledAt",
                    )
                    if campaign.get("scheduledTimezone") is not None:
                        _validate_timezone_identifier(campaign.get("scheduledTimezone"))
                except ValueError as exc:
                    campaign["status"] = "failed"
                    campaign["failedAt"] = effective_now_iso
                    campaign["claimToken"] = None
                    campaign["lastError"] = f"Invalid scheduling metadata: {exc}"
                    summary["failed"].append(cid)
                    dirty = True
                    continue

                if due_utc > effective_now:
                    continue

                overdue_seconds = (effective_now - due_utc).total_seconds()
                if overdue_seconds > grace_seconds:
                    campaign["status"] = "failed"
                    campaign["failedAt"] = effective_now_iso
                    campaign["misfiredAt"] = effective_now_iso
                    campaign["claimToken"] = None
                    campaign["lastError"] = (
                        f"Scheduled campaign misfired: overdue by {int(overdue_seconds)}s, "
                        f"which exceeds SCHEDULE_MISFIRE_GRACE_SECONDS ({grace_seconds}s)."
                    )
                    summary["misfired"].append(cid)
                    summary["failed"].append(cid)
                    dirty = True
                    continue

                # Atomically claim this due campaign before releasing STORAGE_LOCK
                claim_token = uuid.uuid4().hex
                claimed_id = cid
                campaign["status"] = "sending"
                campaign["claimToken"] = claim_token
                campaign["claimedAt"] = effective_now_iso
                campaign["startedAt"] = datetime.now().isoformat()
                campaign["attemptCount"] = int(campaign.get("attemptCount", 0) or 0) + 1
                campaign["lastError"] = None
                dirty = True
                break

            if dirty:
                save_campaigns(campaigns)

        if claimed_id is None:
            break

        summary["claimed"].append(claimed_id)

        # Execute claimed campaign outside STORAGE_LOCK; isolate unexpected exceptions per campaign
        try:
            result, _status_code = execute_campaign_send(
                claimed_id,
                _claim_token=claim_token,
                _execution_source="scheduler",
            )
            final_campaign = result.get("campaign") if isinstance(result, dict) else None
            final_status = (
                final_campaign.get("status")
                if isinstance(final_campaign, dict)
                else (result.get("status") if isinstance(result, dict) else None)
            )
            if final_status == "completed":
                summary["completed"].append(claimed_id)
            elif final_status == "cancelled":
                summary["cancelled"].append(claimed_id)
            else:
                summary["failed"].append(claimed_id)
        except Exception as exc:
            with STORAGE_LOCK:
                campaigns = load_campaigns()
                target = next((c for c in campaigns if c.get("id") == claimed_id), None)
                if target is not None:
                    target["status"] = "failed"
                    target["failedAt"] = _format_utc_iso(_utc_now())
                    target["claimToken"] = None
                    target["lastError"] = f"Unexpected scheduler execution error: {exc}"
                    save_campaigns(campaigns)
            summary["failed"].append(claimed_id)

    return summary


# ============================================================
# SECTION 12: RECIPIENT UPLOAD AND PARSING
# ============================================================
# PURPOSE:
# Parse uploaded CSV/Excel contact sheets and normalize heterogeneous column headers
# into deduplicated, structured recipient objects for personalized outreach.
#
# RESPONSIBILITIES:
# - Map varied column aliases (E-Mail, Employer, Role, First+Last Name, etc.) to canonical keys.
# - Deduplicate recipients case-insensitively while backfilling missing optional metadata.
# - Validate and parse .csv and .xlsx uploads via POST /api/recipients/upload.
# ============================================================


def _normalize_recipient_entry(entry: Any) -> dict[str, str] | None:
    """Normalize a raw dict row or plain email string into canonical recipient fields, or None if invalid.

    Canonical output keys: 'email', 'name', 'company', 'position', 'industry', 'location'.
    Combines 'first name' + 'last name' automatically when a single full-name column is absent.
    """
    if isinstance(entry, dict):
        normalized_map = {}
        for k, v in entry.items():
            norm_k = _normalize_header(k)
            cleaned_v = _clean_cell_value(v)
            if norm_k and cleaned_v and norm_k not in normalized_map:
                normalized_map[norm_k] = cleaned_v

        def pick(field: str) -> str:
            for alias in RECIPIENT_HEADER_ALIASES[field]:
                if normalized_map.get(alias):
                    return normalized_map[alias]
            return ""

        email_addr = pick("email")
        if not _is_valid_recipient_email(email_addr):
            return None

        name_val = pick("name")
        if not name_val:
            first = normalized_map.get("first name", "")
            last = normalized_map.get("last name", "")
            name_val = " ".join(part for part in (first, last) if part)

        return {
            "email": email_addr,
            "name": _sanitize_header_text(name_val),
            "company": _sanitize_header_text(pick("company")),
            "position": _sanitize_header_text(pick("position")),
            "industry": _sanitize_header_text(pick("industry")),
            "location": _sanitize_header_text(pick("location")),
        }

    if isinstance(entry, str):
        email_addr = _clean_cell_value(entry)
        if not _is_valid_recipient_email(email_addr):
            return None
        return {
            "email": email_addr,
            "name": "",
            "company": "",
            "position": "",
            "industry": "",
            "location": "",
        }

    return None


def _normalize_recipients_list(raw_recipients: Any) -> list[dict[str, str]]:
    """Normalize and case-insensitively deduplicate recipients while backfilling blank fields.

    Why non-destructive backfilling is used:
        When a user enters a manual email line and later uploads a CSV containing rich metadata
        for that same address (or vice versa), backfilling empty fields preserves first-seen
        ordering without losing company/role personalization data.
    """
    if not isinstance(raw_recipients, list):
        return []

    by_email = {}
    ordered_keys = []
    for item in raw_recipients:
        parsed = _normalize_recipient_entry(item)
        if not parsed:
            continue
        key = parsed["email"].lower()
        if key not in by_email:
            by_email[key] = parsed
            ordered_keys.append(key)
        else:
            existing = by_email[key]
            for field in ("name", "company", "position", "industry", "location"):
                if not existing[field] and parsed[field]:
                    existing[field] = parsed[field]

    return [by_email[k] for k in ordered_keys]


@app.route('/api/recipients/upload', methods=['POST'])
def upload_recipients():
    """Accept a CSV or Excel (.xlsx) file upload and return normalized recipients."""
    if 'file' not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files['file']
    if not file or not file.filename or file.filename.strip() == '':
        return jsonify({"error": "No file selected"}), 400

    try:
        filename = secure_filename(file.filename)
        lower_name = filename.lower()
        if not filename or not lower_name.endswith(('.csv', '.xlsx')):
            return jsonify({"error": "Unsupported file type. Use CSV or Excel files."}), 400

        filepath = os.path.join(UPLOAD_FOLDER, filename)
        file.save(filepath)

        if os.path.getsize(filepath) == 0:
            os.remove(filepath)
            return jsonify({"error": "Uploaded file is empty."}), 400

        # Read CSV or Excel
        try:
            if lower_name.endswith('.csv'):
                df = pd.read_csv(filepath)
            elif lower_name.endswith('.xlsx'):
                df = pd.read_excel(filepath, engine='openpyxl')
            else:
                return jsonify({"error": "Unsupported file type. Use CSV or Excel files."}), 400
        except Exception as e:
            return jsonify({"error": f"Error reading file: {str(e)}"}), 400

        # Extract and normalize structured recipients using header alias mapping
        raw_rows = df.to_dict(orient='records')
        recipients = _normalize_recipients_list(raw_rows)

        return jsonify({
            "success": True,
            "recipients": recipients,
            "count": len(recipients)
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# Email scraping functions
# Scraping functions removed


# ============================================================
# SECTION 13: EMAIL TEMPLATE MANAGEMENT
# ============================================================
# PURPOSE:
# Manage reading, updating, and extracting static search patterns from
# the Jinja2 outreach template (email_template.txt).
#
# RESPONSIBILITIES:
# - Strip dynamic Jinja2 {{ ... }} expressions from Subject lines to form Gmail search queries.
# - Serve GET /api/template and POST /api/template for the frontend template editor.
# ============================================================


def extract_template_subject_pattern() -> str:
    """Extract static keywords from the template's Subject line for Gmail inbox reply matching.

    Gmail's search syntax does not evaluate Jinja2 variables, so {{ ... }} placeholders and
    punctuation are stripped to leave the literal subject stem (falling back to 'Internship Application').
    """
    try:
        with open(EMAIL_TEMPLATE_FILE, "r", encoding="utf-8") as f:
            template_content = f.read()
        # Extract subject line (first line after "Subject:")
        if "Subject:" in template_content:
            subject_line = template_content.split("Subject:")[1].split("\n")[0].strip()
            # Remove template variables to create pattern
            # Gmail search doesn't support regex, so we just use the static parts
            clean_subject = re.sub(r'\{\{.*?\}\}', ' ', subject_line)
            # Remove special characters that might confuse search
            clean_subject = re.sub(r'[^\w\s-]', ' ', clean_subject)
            # Remove extra whitespace
            pattern = ' '.join(clean_subject.split())
            return pattern
    except OSError:
        pass
    return "Internship Application"


_TEMPLATE_SAMPLE_RECIPIENT = {
    "interest": "AI and Web Development",
    "skills": "Python, Machine Learning, and Web Development",
    "name": "Sample Name",
    "Name": "Sample Name",
    "company_name": "Sample Company",
    "company": "Sample Company",
    "Company": "Sample Company",
    "position": "Sample Position",
    "Position": "Sample Position",
    "industry": "Sample Industry",
    "Industry": "Sample Industry",
    "location": "Sample Location",
    "Location": "Sample Location",
}


def _validate_template_source(content: Any) -> str | None:
    """Return an error message if content is not a valid, renderable template, else None.

    Checks syntax (reporting the exact line number) and trial-renders with sample recipient
    data, with and without a resume attached, to catch sandbox and runtime errors.
    """
    if not isinstance(content, str):
        return "Template content must be a string"
    try:
        template = _SANDBOXED_JINJA_ENV.from_string(content)
    except TemplateSyntaxError as exc:
        return f"Template syntax error on line {exc.lineno}: {exc.message}"
    for resume_attached in (True, False):
        try:
            template.render(**_TEMPLATE_SAMPLE_RECIPIENT, resume_attached=resume_attached)
        except SecurityError as exc:
            return f"Template uses a disallowed operation: {exc}"
        except (TemplateError, TypeError, ValueError, ArithmeticError) as exc:
            return f"Template failed to render with sample data: {exc}"
    return None


@app.route('/api/template', methods=['GET'])
def get_template():
    """Return the current Jinja2 outreach email template text from EMAIL_TEMPLATE_FILE."""
    template_path = EMAIL_TEMPLATE_FILE
    try:
        if os.path.exists(template_path):
            with open(template_path, 'r', encoding='utf-8') as f:
                content = f.read()
            return jsonify({"success": True, "content": content})
        else:
            return jsonify({"success": True, "content": ""})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/template', methods=['POST'])
def save_template():
    """Overwrite EMAIL_TEMPLATE_FILE with updated Jinja2 template text from the editor."""
    data = request.json or {}
    content = data.get('content', '')
    template_path = EMAIL_TEMPLATE_FILE
    validation_error = _validate_template_source(content)
    if validation_error:
        return jsonify({"error": validation_error}), 400
    try:
        with open(template_path, 'w', encoding='utf-8') as f:
            f.write(content)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ============================================================
# SECTION 14: RESUME MANAGEMENT
# ============================================================
# PURPOSE:
# Enforce a single-active-PDF resume lifecycle with strict directory containment,
# PDF magic-byte verification, atomic replacement, and consistent file metadata.
#
# RESPONSIBILITIES:
# - Prevent path traversal and non-PDF uploads using secure_filename and %PDF- header checks.
# - Stage uploads via sibling temp files so failed uploads never wipe an existing active resume.
# - Remove superseded or orphaned PDFs so _get_active_resume_path() is always unambiguous.
# ============================================================

# AI functions removed
# def extract_text_from_pdf(pdf_path):
#     """Extract text from PDF file"""
#     try:
#         with open(pdf_path, 'rb') as file:
#             pdf_reader = PyPDF2.PdfReader(file)
#             text = ""
#             for page in pdf_reader.pages:
#                 text += page.extract_text()
#             return text
#     except Exception as e:
#         print(f"Error extracting PDF: {e}")
#         return ""

# def extract_resume_metadata_with_gemini(pdf_path):
#     """Extract resume metadata using Gemini AI"""
#     if not GEMINI_API_KEY:
#         return {
#             "name": "Not available",
#             "education": "Not available",
#             "skills": [],
#             "projects": [],
#             "interests": "Not available"
#         }
    
#     try:
#         # Extract text from PDF
#         resume_text = extract_text_from_pdf(pdf_path)
        
#         if not resume_text:
#             return None
        
#         # Use Gemini to extract metadata
#         model = genai.GenerativeModel('gemini-pro')
#         prompt = f"""Extract the following information from this resume text and return as JSON:
# {{
#     "name": "Full name",
#     "education": "College/University, Year, Major/Degree",
#     "skills": ["skill1", "skill2", ...],
#     "projects": ["project1 description", "project2 description", ...],
#     "interests": "Career interests or professional interests"
# }}

# Resume text:
# {resume_text[:3000]}

# Return only valid JSON, no additional text."""
        
#         response = model.generate_content(prompt)
#         result_text = response.text.strip()
        
#         response = model.generate_content(prompt)
#         result_text = response.text.strip()
        
#         # Robust JSON cleaning
#         try:
#             # Find the first '{' and last '}'
#             start_idx = result_text.find('{')
#             end_idx = result_text.rfind('}')
            
#             if start_idx != -1 and end_idx != -1:
#                 json_str = result_text[start_idx:end_idx+1]
#                 metadata = json.loads(json_str)
#             else:
#                 # If no JSON braces found, force empty structure
#                 raise ValueError("No JSON found in response")
                
#             return metadata
#         except Exception as e:
#             print(f"JSON parsing error: {str(e)}\nRaw text: {result_text}")
#             return {
#                 "name": "Extraction Failed",
#                 "education": "Could not extract",
#                 "skills": ["Manual entry required"],
#                 "projects": [],
#                 "interests": "Please upload again or edit manually"
#             }
#     except Exception as e:
#         print(f"Error extracting metadata with Gemini: {e}")
#         return {
#             "name": "Error extracting",
#             "education": "Error extracting",
#             "skills": [],
#             "projects": [],
#             "interests": "Error extracting"
#         }


def _resolve_safe_resume_path(filename: str | None) -> str | None:
    """Sanitize filename, require a .pdf extension, and verify path stays inside RESUME_FOLDER."""
    safe_name = secure_filename(filename or "")
    if not safe_name or not safe_name.lower().endswith('.pdf'):
        return None
    resume_dir = os.path.abspath(RESUME_FOLDER)
    candidate = os.path.abspath(os.path.join(resume_dir, safe_name))
    if not candidate.startswith(resume_dir + os.sep):
        return None
    return candidate


def _list_resume_files() -> list[str]:
    """Return absolute paths of all valid .pdf files strictly contained in RESUME_FOLDER."""
    resume_dir = os.path.abspath(RESUME_FOLDER)
    if not os.path.isdir(resume_dir):
        return []
    files = []
    for entry in os.listdir(resume_dir):
        if not entry.lower().endswith('.pdf'):
            continue
        full_path = os.path.abspath(os.path.join(resume_dir, entry))
        if full_path.startswith(resume_dir + os.sep) and os.path.isfile(full_path):
            files.append(full_path)
    return files


def _get_active_resume_path() -> str | None:
    """Return the absolute path to the newest active PDF resume in RESUME_FOLDER, or None."""
    resumes = _list_resume_files()
    if not resumes:
        return None
    return max(resumes, key=os.path.getmtime)


@app.route('/api/resume/upload', methods=['POST'])
def upload_resume():
    """Validate and atomically store a new active PDF resume, removing any prior resume PDFs.

    Why normcase comparison is used during cleanup:
        Windows NTFS is case-insensitive; re-uploading 'resume.pdf' over 'RESUME.PDF' writes
        to the same underlying file, so os.path.normcase() prevents deleting the just-saved file.
    """
    if 'file' not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files['file']
    if not file or not file.filename or file.filename.strip() == '':
        return jsonify({"error": "No file selected"}), 400

    target_path = _resolve_safe_resume_path(file.filename)
    if not target_path:
        return jsonify({"error": "Invalid file type. Only PDF allowed"}), 400

    # Verify PDF magic header bytes (%PDF-) before modifying existing files
    header = file.stream.read(5)
    file.stream.seek(0)
    if header != b'%PDF-':
        return jsonify({"error": "Invalid PDF file content"}), 400

    os.makedirs(RESUME_FOLDER, exist_ok=True)
    temp_path = os.path.abspath(os.path.join(RESUME_FOLDER, f".upload_{int(time.time() * 1000)}.tmp"))
    try:
        file.save(temp_path)
        file_size = os.path.getsize(temp_path)
        if file_size == 0:
            os.remove(temp_path)
            return jsonify({"error": "Uploaded PDF file is empty"}), 400

        os.replace(temp_path, target_path)
    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise

    # Enforce single active resume: remove any previous PDF resumes in RESUME_FOLDER
    target_norm = os.path.normcase(target_path)
    for existing_path in _list_resume_files():
        if os.path.normcase(existing_path) != target_norm:
            try:
                os.remove(existing_path)
            except OSError:
                pass

    filename = os.path.basename(target_path)
    file_size = os.path.getsize(target_path)
    uploaded_at = datetime.fromtimestamp(os.path.getmtime(target_path)).isoformat()

    return jsonify({
        "success": True,
        "name": filename,
        "filename": filename,
        "filepath": os.path.join(RESUME_FOLDER, filename),
        "size": _format_file_size(file_size),
        "uploadedAt": uploaded_at,
        "metadata": None
    })


@app.route('/api/resume', methods=['GET'])
def get_resume():
    """Return metadata (filename, formatted byte size, filesystem uploadedAt) for the active PDF resume."""
    active_path = _get_active_resume_path()
    if active_path:
        filename = os.path.basename(active_path)
        file_size = os.path.getsize(active_path)
        uploaded_at = datetime.fromtimestamp(os.path.getmtime(active_path)).isoformat()

        return jsonify({
            "name": filename,
            "filename": filename,
            "filepath": os.path.join(RESUME_FOLDER, filename),
            "size": _format_file_size(file_size),
            "uploadedAt": uploaded_at,
            "metadata": None
        })

    return jsonify({"error": "No resume found"}), 404


@app.route('/api/resume/<filename>', methods=['DELETE'])
def delete_resume(filename: str):
    """Delete the specified PDF resume and purge any remaining orphaned PDFs in RESUME_FOLDER."""
    target_path = _resolve_safe_resume_path(filename)
    if not target_path:
        return jsonify({"error": "Invalid filename"}), 400

    if not os.path.isfile(target_path):
        return jsonify({"error": "File not found"}), 404

    os.remove(target_path)

    # Ensure no older orphaned PDF resumes remain active after deletion
    for remaining_path in _list_resume_files():
        try:
            os.remove(remaining_path)
        except OSError:
            pass

    return jsonify({"success": True})


# ============================================================
# SECTION 15: GMAIL OAUTH AUTHENTICATION
# ============================================================
# PURPOSE:
# Manage the Google OAuth 2.0 web authorization handshake and connection status
# used for read/modify Gmail inbox synchronization.
#
# RESPONSIBILITIES:
# - Generate offline-access Google OAuth consent URLs from client_secret.json.
# - Exchange authorization codes for refreshable credentials stored in gmail_credentials.json.
# - Report live Gmail connection state and authenticated email address via GET /api/gmail/status.
# ============================================================


def _prune_expired_oauth_states(now: float) -> None:
    """Drop pending OAuth states older than OAUTH_STATE_TTL_SECONDS (caller holds lock)."""
    expired = [
        key
        for key, entry in _OAUTH_PENDING_STATES.items()
        if now - entry.get("created_at", 0) > OAUTH_STATE_TTL_SECONDS
    ]
    for key in expired:
        _OAUTH_PENDING_STATES.pop(key, None)


def _store_oauth_state(state: str, code_verifier: str | None, redirect_uri: str) -> None:
    """Remember a pending OAuth flow so the callback can validate state and restore PKCE."""
    now = time.time()
    with _OAUTH_STATE_LOCK:
        _prune_expired_oauth_states(now)
        _OAUTH_PENDING_STATES[state] = {
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "created_at": now,
        }


def _consume_oauth_state(state: str | None) -> dict[str, Any] | None:
    """Pop and return a pending OAuth entry (one-time use), or None if unknown/expired."""
    if not state:
        return None
    now = time.time()
    with _OAUTH_STATE_LOCK:
        entry = _OAUTH_PENDING_STATES.pop(state, None)
        _prune_expired_oauth_states(now)
    if entry is None or now - entry.get("created_at", 0) > OAUTH_STATE_TTL_SECONDS:
        return None
    return entry


@app.route('/api/gmail/auth', methods=['GET'])
def gmail_auth():
    """Initiate Google OAuth 2.0 flow and return the consent screen authorization_url and state."""
    try:
        if not os.path.exists(CLIENT_SECRETS_FILE):
            error_msg = (
                "Gmail API credentials not found. Please:\n"
                "1. Go to Google Cloud Console\n"
                "2. Enable Gmail API\n"
                "3. Create OAuth 2.0 credentials\n"
                "4. Download as 'client_secret.json'\n"
                f"5. Place it in: {os.path.abspath('.')}"
            )
            return jsonify({"error": error_msg}), 400

        redirect_uri = request.host_url.rstrip('/') + '/api/gmail/callback'

        flow = Flow.from_client_secrets_file(
            CLIENT_SECRETS_FILE,
            scopes=SCOPES,
            redirect_uri=redirect_uri
        )

        authorization_url, state = flow.authorization_url(
            access_type='offline',
            include_granted_scopes='true',
            prompt='consent'  # Force consent screen to get refresh token
        )
        _store_oauth_state(state, getattr(flow, "code_verifier", None), redirect_uri)

        return jsonify({
            "auth_url": authorization_url,
            "state": state
        })
    except FileNotFoundError:
        error_msg = f"File not found: {CLIENT_SECRETS_FILE}. Please add client_secret.json to the project root."
        return jsonify({"error": error_msg}), 400
    except Exception as e:
        return jsonify({"error": f"Failed to initiate Gmail authentication: {str(e)}"}), 500


@app.route('/api/gmail/callback', methods=['GET'])
def gmail_callback():
    """Complete OAuth 2.0 code exchange, save gmail_credentials.json, and redirect/notify frontend.

    Supports both popup OAuth flows (via window.opener.postMessage) and full-window navigation
    redirects without exposing raw OAuth tokens in URL query parameters.
    """
    try:
        code = request.args.get('code')
        state = request.args.get('state')
        error = request.args.get('error')

        if error:
            return jsonify({"error": f"Authorization failed: {error}"}), 400

        if not code:
            return jsonify({"error": "Authorization code not provided"}), 400

        pending = _consume_oauth_state(state)
        if pending is None:
            return jsonify({"error": "Invalid or expired OAuth state"}), 400

        if not os.path.exists(CLIENT_SECRETS_FILE):
            return jsonify({"error": f"File not found: {CLIENT_SECRETS_FILE}"}), 400

        redirect_uri = pending["redirect_uri"]

        flow = Flow.from_client_secrets_file(
            CLIENT_SECRETS_FILE,
            scopes=SCOPES,
            state=state,
            redirect_uri=redirect_uri
        )
        # Restore the PKCE verifier generated in /api/gmail/auth before exchanging the code.
        if pending.get("code_verifier"):
            flow.code_verifier = pending["code_verifier"]

        flow.fetch_token(code=code)
        creds = flow.credentials

        # Save credentials
        with open(CREDENTIALS_FILE, 'w') as token:
            token.write(creds.to_json())

        # Redirect / notify frontend with success message without exposing tokens
        frontend_url = os.getenv("FRONTEND_URL", request.host_url.replace(':5001', ':3000').rstrip('/'))
        safe_frontend_url = json.dumps(frontend_url)
        return (
            '<html><body><script>'
            f'var targetOrigin = {safe_frontend_url};'
            'if (window.opener) {'
            '  window.opener.postMessage({type: "gmail_connected", success: true}, targetOrigin);'
            '  window.close();'
            '} else {'
            '  window.location.href = targetOrigin;'
            '}'
            '</script><p>Gmail connected successfully! Redirecting...</p></body></html>',
            200
        )
    except Exception as e:
        return jsonify({"error": f"Failed to complete Gmail authentication: {str(e)}"}), 500


@app.route('/api/gmail/status', methods=['GET'])
def gmail_status():
    """Verify live Gmail API connectivity and return {'connected': bool, 'email': str}."""
    service = get_gmail_service()
    if service:
        try:
            profile = service.users().getProfile(userId='me').execute()
            return jsonify({
                "connected": True,
                "email": profile.get('emailAddress', '')
            })
        except (HttpError, OSError, ValueError):
            return jsonify({"connected": False})
    return jsonify({"connected": False})


# ============================================================
# SECTION 16: GMAIL API AND INBOX SYNCHRONIZATION
# ============================================================
# PURPOSE:
# Construct authenticated Gmail v1 clients (with automatic OAuth token refresh)
# and synchronize outreach-related inbox and sent messages into emails.json.
#
# RESPONSIBILITIES:
# - Refresh expired OAuth access tokens transparently when a refresh_token is available.
# - Query Gmail messages matching the outreach template's static subject stem.
# - Fetch and decode MIME payloads outside STORAGE_LOCK, then merge deduplicated records under lock.
# ============================================================


def get_gmail_service() -> Any:
    """Build and return an authenticated Gmail v1 API Resource, or None if unavailable/unauthenticated.

    Automatically refreshes expired credentials using google.auth.transport.requests.Request
    and persists the refreshed token back to CREDENTIALS_FILE.
    """
    creds = None
    if os.path.exists(CREDENTIALS_FILE):
        try:
            creds = Credentials.from_authorized_user_file(CREDENTIALS_FILE, SCOPES)
        except Exception as e:
            logger.warning("Error loading Gmail credentials file: %s", type(e).__name__)
            return None

    if not creds:
        return None

    if not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                with open(CREDENTIALS_FILE, 'w') as token_file:
                    token_file.write(creds.to_json())
            except Exception as e:
                logger.warning("Error refreshing Gmail credentials: %s", type(e).__name__)
                return None
        else:
            return None

    try:
        service = build('gmail', 'v1', credentials=creds)
        return service
    except Exception as e:
        logger.error("Error building Gmail service: %s", type(e).__name__)
        return None


@app.route('/api/emails/sync', methods=['POST'])
def sync_emails():
    """Synchronize up to 50 Gmail messages matching the template subject pattern into emails.json.

    Why network fetching and local merging are separated:
        Fetching up to 50 full Gmail message payloads over HTTPS can take several seconds;
        performing all Gmail API calls before acquiring STORAGE_LOCK keeps local email/campaign
        endpoints responsive and prevents concurrent star/read toggles from being overwritten.
    """
    service = get_gmail_service()
    if not service:
        return jsonify({"error": "Gmail not connected"}), 401

    try:
        subject_pattern = extract_template_subject_pattern()

        # Search for emails with matching subject
        query = f'subject:"{subject_pattern}"'

        # Get messages
        results = service.users().messages().list(userId='me', q=query, maxResults=50).execute()
        messages = results.get('messages', [])

        new_emails = []
        sent_emails = []

        for msg in messages:
            try:
                message = service.users().messages().get(userId='me', id=msg['id'], format='full').execute()

                headers = message['payload'].get('headers', [])
                subject = next((h['value'] for h in headers if h['name'] == 'Subject'), '')
                sender = next((h['value'] for h in headers if h['name'] == 'From'), '')
                to = next((h['value'] for h in headers if h['name'] == 'To'), '')
                date = next((h['value'] for h in headers if h['name'] == 'Date'), '')

                # Parse date
                try:
                    parsed_date = email.utils.parsedate_to_datetime(date)
                    formatted_date = parsed_date.strftime('%b %d, %Y') if parsed_date else date
                except (TypeError, ValueError):
                    formatted_date = date

                # Extract plain-text body from multipart or single-part base64url Gmail payload
                body = ''
                if 'parts' in message['payload']:
                    for part in message['payload']['parts']:
                        if part['mimeType'] == 'text/plain':
                            data = part['body']['data']
                            body = base64.urlsafe_b64decode(data).decode('utf-8')
                            break
                elif message['payload'].get('body', {}).get('data'):
                    data = message['payload']['body']['data']
                    body = base64.urlsafe_b64decode(data).decode('utf-8')

                # Determine if it's sent or received using Gmail labels
                label_ids = message.get('labelIds', [])
                is_sent = 'SENT' in label_ids

                email_obj = {
                    'id': message['id'],
                    'gmail_id': message['id'],
                    'subject': subject,
                    'sender': sender.split('<')[0].strip() if '<' in sender else sender,
                    'email': sender.split('<')[1].split('>')[0] if '<' in sender else sender,
                    'body': body,
                    'preview': body[:100] + '...' if len(body) > 100 else body,
                    'time': formatted_date,
                    'date': date,
                    'folder': 'sent' if is_sent else 'inbox',
                    'read': 'UNREAD' not in message.get('labelIds', []),
                    'starred': 'STARRED' in message.get('labelIds', []),
                    'threadId': message.get('threadId', '')
                }

                if is_sent:
                    sent_emails.append(email_obj)
                else:
                    new_emails.append(email_obj)

            except Exception as e:
                logger.warning("Error processing message %s: %s", msg.get('id'), e)
                continue

        # Merge with existing emails atomically under lock (avoid holding lock during Gmail network calls)
        with STORAGE_LOCK:
            emails_data = load_emails()
            existing_ids = {e.get('gmail_id') for e in emails_data.get('inbox', []) + emails_data.get('sent', [])}

            for email_obj in new_emails:
                if email_obj['gmail_id'] not in existing_ids:
                    emails_data.setdefault('inbox', []).append(email_obj)
                    existing_ids.add(email_obj['gmail_id'])

            for email_obj in sent_emails:
                if email_obj['gmail_id'] not in existing_ids:
                    emails_data.setdefault('sent', []).append(email_obj)
                    existing_ids.add(email_obj['gmail_id'])

            save_emails(emails_data)

        return jsonify({
            "success": True,
            "synced": len(new_emails) + len(sent_emails),
            "inbox": len(new_emails),
            "sent": len(sent_emails)
        })

    except HttpError as e:
        return jsonify({"error": f"Gmail API error: {str(e)}"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ============================================================
# SECTION 17: EMAIL MANAGEMENT
# ============================================================
# PURPOSE:
# Serve local email folder queries ('inbox', 'sent', 'drafts', 'starred', 'all'),
# persist read/star state transitions, and manage failed-compose drafts.
#
# RESPONSIBILITIES:
# - Normalize heterogeneous email and draft records with safe defaults for UI rendering.
# - Match email records safely across integer campaign-send IDs and string Gmail message IDs.
# - Persist star and read mutations locally under STORAGE_LOCK before best-effort Gmail label sync.
# ============================================================


def _normalize_email_record(item: Any, default_folder: str = 'inbox') -> dict[str, Any] | None:
    """Normalize an email or draft dict so required UI fields (folder, sender, preview, read, starred) exist."""
    if not isinstance(item, dict):
        return None
    normalized = dict(item)
    folder = normalized.get('folder') or default_folder
    normalized['folder'] = folder
    body_text = normalized.get('body') or ''
    normalized['body'] = body_text
    normalized['subject'] = normalized.get('subject') or '(no subject)'
    if not normalized.get('sender'):
        normalized['sender'] = normalized.get('to') or 'Draft' if folder == 'drafts' else 'Unknown'
    if not normalized.get('email'):
        normalized['email'] = normalized.get('to') or ''
    if 'preview' not in normalized or normalized.get('preview') is None:
        normalized['preview'] = (body_text[:100] + '...') if len(body_text) > 100 else body_text
    normalized['read'] = bool(normalized.get('read', folder != 'inbox'))
    normalized['starred'] = bool(normalized.get('starred', False))
    normalized['time'] = normalized.get('time') or ''
    return normalized


def _email_matches_id(email_obj: dict[str, Any], target_id: Any) -> bool:
    """Compare target_id against both 'id' and 'gmail_id' using string coercion.

    Why string coercion is necessary:
        Campaign sends assign integer millisecond IDs, single sends assign 'sent_<ms>' strings,
        and synced Gmail messages use hexadecimal string IDs; URL route parameters always arrive as str.
    """
    target_str = str(target_id)
    item_id = email_obj.get('id')
    gmail_id = email_obj.get('gmail_id')
    return (item_id is not None and str(item_id) == target_str) or (
        gmail_id is not None and str(gmail_id) == target_str
    )


@app.route('/api/emails', methods=['GET'])
def get_emails():
    """Return normalized local emails filtered by query parameter folder ('inbox', 'sent', 'drafts', 'starred', 'all')."""
    folder = (request.args.get('folder') or 'inbox').strip().lower()
    emails_data = load_emails()

    if folder in ('starred', 'all'):
        combined = []
        seen_keys = set()
        for f_name in ('inbox', 'sent', 'drafts'):
            for raw_item in emails_data.get(f_name, []):
                norm_item = _normalize_email_record(raw_item, default_folder=f_name)
                if not norm_item:
                    continue
                if folder == 'starred' and not norm_item.get('starred'):
                    continue
                dedup_key = f"{f_name}:{norm_item.get('gmail_id') or norm_item.get('id')}"
                if dedup_key not in seen_keys:
                    seen_keys.add(dedup_key)
                    combined.append(norm_item)
        return jsonify(combined)

    folder_items = [
        norm_item
        for raw_item in emails_data.get(folder, [])
        for norm_item in (_normalize_email_record(raw_item, default_folder=folder),)
        if norm_item is not None
    ]
    return jsonify(folder_items)


@app.route('/api/emails/<email_id>/star', methods=['POST'])
def toggle_star_email(email_id: str):
    """Toggle an email's starred flag in emails.json and best-effort sync Gmail's STARRED label."""
    with STORAGE_LOCK:
        emails_data = load_emails()

        # Find email across all folders (string/int safe ID comparison)
        matched_emails = []
        gmail_msg_id = None
        for f in ('inbox', 'sent', 'drafts'):
            for e in emails_data.get(f, []):
                if isinstance(e, dict) and _email_matches_id(e, email_id):
                    matched_emails.append(e)
                    if not gmail_msg_id and e.get('gmail_id'):
                        gmail_msg_id = e.get('gmail_id')

        if not matched_emails:
            return jsonify({"error": "Email not found"}), 404

        new_starred = not bool(matched_emails[0].get('starred', False))
        for e in matched_emails:
            e['starred'] = new_starred

        save_emails(emails_data)

    # Update in Gmail outside STORAGE_LOCK if connected
    service = get_gmail_service()
    if service and gmail_msg_id:
        try:
            if new_starred:
                service.users().messages().modify(
                    userId='me',
                    id=gmail_msg_id,
                    body={'addLabelIds': ['STARRED']}
                ).execute()
            else:
                service.users().messages().modify(
                    userId='me',
                    id=gmail_msg_id,
                    body={'removeLabelIds': ['STARRED']}
                ).execute()
        except Exception:
            pass  # Continue even if Gmail update fails

    return jsonify({"success": True, "starred": new_starred})


@app.route('/api/emails/<email_id>/read', methods=['POST'])
def toggle_read_email(email_id: str):
    """Explicitly set (via JSON {'read': bool}) or toggle an email's read state and sync Gmail's UNREAD label."""
    payload = request.get_json(silent=True) or {}

    with STORAGE_LOCK:
        emails_data = load_emails()

        matched_emails = []
        gmail_msg_id = None
        for f in ('inbox', 'sent', 'drafts'):
            for e in emails_data.get(f, []):
                if isinstance(e, dict) and _email_matches_id(e, email_id):
                    matched_emails.append(e)
                    if not gmail_msg_id and e.get('gmail_id'):
                        gmail_msg_id = e.get('gmail_id')

        if not matched_emails:
            return jsonify({"error": "Email not found"}), 404

        if isinstance(payload.get('read'), bool):
            new_read = payload['read']
        else:
            new_read = not bool(matched_emails[0].get('read', False))

        for e in matched_emails:
            e['read'] = new_read

        save_emails(emails_data)

    # Sync UNREAD label in Gmail outside STORAGE_LOCK when connected
    service = get_gmail_service()
    if service and gmail_msg_id:
        try:
            if new_read:
                service.users().messages().modify(
                    userId='me',
                    id=gmail_msg_id,
                    body={'removeLabelIds': ['UNREAD']}
                ).execute()
            else:
                service.users().messages().modify(
                    userId='me',
                    id=gmail_msg_id,
                    body={'addLabelIds': ['UNREAD']}
                ).execute()
        except Exception:
            pass  # Continue even if Gmail update fails

    return jsonify({"success": True, "read": new_read})


@app.route('/api/drafts', methods=['GET'])
def get_drafts():
    """Return all saved draft email records from emails.json['drafts']."""
    emails_data = load_emails()
    return jsonify(emails_data.get('drafts', []))


@app.route('/api/drafts/<draft_id>', methods=['DELETE'])
def delete_draft(draft_id: str):
    """Remove a draft email record matching draft_id from emails.json['drafts'] under STORAGE_LOCK."""
    with STORAGE_LOCK:
        emails_data = load_emails()
        drafts = emails_data.get('drafts', [])
        emails_data['drafts'] = [d for d in drafts if str(d.get('id')) != str(draft_id)]
        save_emails(emails_data)
    return jsonify({"success": True})


# ============================================================
# SECTION 18: APPLICATION STARTUP AND SCHEDULER INITIALIZATION
# ============================================================
# PURPOSE:
# Control reloader-safe background scheduler startup, graceful shutdown,
# and direct Flask development server execution.
#
# RESPONSIBILITIES:
# - Guard against duplicate scheduler threads in Werkzeug's parent file-watcher process.
# - Acquire cross-process scheduler.lock, run startup recovery once, and spawn the 5s daemon loop.
# - Register atexit cleanup and bootstrap the Flask server on port 5001 when executed directly.
# ============================================================


def should_start_scheduler(debug_mode: bool = False, use_reloader: bool | None = None) -> bool:
    """Return True if the current Python process should start the background campaign scheduler.

    Why WERKZEUG_RUN_MAIN is checked in debug mode:
        When Flask's reloader is active, the initial parent process only watches files and spawns
        a child worker with WERKZEUG_RUN_MAIN='true'. Skipping the parent prevents it from holding
        scheduler.lock and starving the actual request-serving child worker.
    """
    if app.config.get("TESTING"):
        return False
    if os.getenv("DISABLE_SCHEDULER", "").strip().lower() in ("1", "true", "yes"):
        return False
    if use_reloader is None:
        use_reloader = bool(debug_mode)
    if debug_mode and use_reloader:
        return os.environ.get("WERKZEUG_RUN_MAIN") == "true"
    return True


def is_scheduler_running() -> bool:
    """Return True if this process owns an acquired SchedulerFileLock and a live scheduler thread."""
    with _SCHEDULER_STATE_LOCK:
        return bool(
            _SCHEDULER_THREAD is not None
            and _SCHEDULER_THREAD.is_alive()
            and _SCHEDULER_FILE_LOCK is not None
            and _SCHEDULER_FILE_LOCK.is_acquired
        )


def start_campaign_scheduler(
    debug_mode: bool = False,
    use_reloader: bool | None = None,
    poll_interval: float | None = None,
    lock_filepath: str | None = None,
) -> bool:
    """Acquire cross-process lock ownership, recover interrupted sends, and start the daemon scheduler thread.

    Returns:
        True if this call started the scheduler thread; False if disabled, already running in-process,
        or another process currently holds scheduler.lock.
    """
    global _SCHEDULER_THREAD, _SCHEDULER_STOP_EVENT, _SCHEDULER_FILE_LOCK

    if not should_start_scheduler(debug_mode=debug_mode, use_reloader=use_reloader):
        return False

    effective_interval = (
        SCHEDULER_POLL_INTERVAL_SECONDS
        if poll_interval is None
        else max(0.05, float(poll_interval))
    )
    effective_lock_path = lock_filepath or SCHEDULER_LOCK_FILE

    with _SCHEDULER_STATE_LOCK:
        if _SCHEDULER_THREAD is not None and _SCHEDULER_THREAD.is_alive():
            return False

        file_lock = SchedulerFileLock(effective_lock_path)
        if not file_lock.acquire():
            return False

        try:
            recover_interrupted_campaigns()
        except Exception:
            file_lock.release()
            raise

        stop_event = threading.Event()
        _SCHEDULER_FILE_LOCK = file_lock
        _SCHEDULER_STOP_EVENT = stop_event

        def _scheduler_loop() -> None:
            """Poll due scheduled campaigns at effective_interval until stop_event is signaled."""
            global _SCHEDULER_FILE_LOCK
            try:
                while not stop_event.is_set():
                    try:
                        run_scheduler_tick_once()
                    except Exception as exc:
                        logger.error(
                            "[Scheduler] Unexpected tick error: %s: %s",
                            type(exc).__name__,
                            exc,
                        )
                    stop_event.wait(effective_interval)
            finally:
                with _SCHEDULER_STATE_LOCK:
                    file_lock.release()
                    if _SCHEDULER_FILE_LOCK is file_lock:
                        _SCHEDULER_FILE_LOCK = None

        scheduler_thread = threading.Thread(
            target=_scheduler_loop,
            name="mailco-campaign-scheduler",
            daemon=True,
        )
        _SCHEDULER_THREAD = scheduler_thread
        scheduler_thread.start()
        return True


def stop_campaign_scheduler(timeout: float = 5.0) -> None:
    """Signal the scheduler loop to exit, join the daemon thread, and release scheduler.lock safely."""
    global _SCHEDULER_THREAD, _SCHEDULER_STOP_EVENT, _SCHEDULER_FILE_LOCK

    with _SCHEDULER_STATE_LOCK:
        thread = _SCHEDULER_THREAD
        stop_event = _SCHEDULER_STOP_EVENT
        file_lock = _SCHEDULER_FILE_LOCK
        if stop_event is not None:
            stop_event.set()

    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=timeout)

    with _SCHEDULER_STATE_LOCK:
        if file_lock is not None:
            file_lock.release()
        if _SCHEDULER_FILE_LOCK is file_lock:
            _SCHEDULER_FILE_LOCK = None
        if _SCHEDULER_THREAD is thread and (thread is None or not thread.is_alive()):
            _SCHEDULER_THREAD = None
            _SCHEDULER_STOP_EVENT = None


atexit.register(stop_campaign_scheduler)

if (
    os.getenv("FLASK_RUN_FROM_CLI", "").strip().lower() == "true"
    or os.getenv("AUTO_START_SCHEDULER", "").strip().lower() in ("1", "true", "yes")
):
    _auto_debug = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    start_campaign_scheduler(debug_mode=_auto_debug)

if __name__ == '__main__':
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    start_campaign_scheduler(debug_mode=debug_mode)
    app.run(host="127.0.0.1", debug=debug_mode, port=5001)
