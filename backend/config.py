"""Runtime configuration: .env loading, SMTP credential resolution, paths and constants.

Other modules must read values at call time via `from backend import config` and
`config.NAME` so test monkeypatching and .env edits take effect.
"""

import os
from typing import Any

from dotenv import dotenv_values, load_dotenv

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


def _get_smtp_credentials(
    default_sender_name: str = "Adithya Narayan",
) -> tuple[str | None, str | None, str]:
    """Retrieve SMTP credentials dynamically from .env or environment while honoring runtime
    overrides.

    Responsibilities:
        - Detect in-memory test overrides by comparing globals against import-time snapshots.
        - Re-read .env and os.environ on demand so users can configure credentials without
            restarting Flask.

    Args:
        default_sender_name: Fallback display name when SENDER_NAME is unset.

    Returns:
        Tuple of (sender_email_or_none, app_password_or_none, resolved_sender_name).
    """
    env_file_vals = dotenv_values(".env") if os.path.exists(".env") else {}

    if SENDER_EMAIL != _IMPORT_TIME_SENDER_EMAIL:
        sender_email = SENDER_EMAIL
    else:
        sender_email = (
            env_file_vals.get("SENDER_EMAIL") or os.getenv("SENDER_EMAIL") or SENDER_EMAIL
        )

    if APP_PASSWORD != _IMPORT_TIME_APP_PASSWORD:
        app_password = APP_PASSWORD
    else:
        app_password = (
            env_file_vals.get("APP_PASSWORD") or os.getenv("APP_PASSWORD") or APP_PASSWORD
        )

    if SENDER_NAME != _IMPORT_TIME_SENDER_NAME:
        sender_name = SENDER_NAME
    else:
        sender_name = (
            env_file_vals.get("SENDER_NAME") or os.getenv("SENDER_NAME") or default_sender_name
        )

    return (
        (sender_email or "").strip() or None,
        (app_password or "").strip() or None,
        (sender_name or "").strip() or default_sender_name,
    )


def _parse_non_negative_int(raw_value: Any, default: int = 3600) -> int:
    """Safely parse a non-negative integer configuration value, falling back to default on
    invalid input.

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
# Scheduled campaigns overdue within SCHEDULE_MISFIRE_GRACE_SECONDS (default 3600s / 1 hour)
# execute normally;
# campaigns overdue beyond this grace window are marked 'failed' rather than unexpectedly sending
# hours late.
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


# Storage paths and scheduler interval constants
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PRODUCTION_DATABASE_FILE = os.path.abspath(os.path.join(PROJECT_ROOT, "mailco.db"))
DATABASE_FILE = DEFAULT_PRODUCTION_DATABASE_FILE
DB_BUSY_TIMEOUT_MS = 5000

UPLOAD_FOLDER = "uploads"
RESUME_FOLDER = "resumes"
CAMPAIGNS_FILE = "campaigns.json"
EMAILS_FILE = "emails.json"
EMAIL_TEMPLATE_FILE = "email_template.txt"
SCHEDULER_LOCK_FILE = "scheduler.lock"
SCHEDULER_POLL_INTERVAL_SECONDS = 5
DRAFTS_FOLDER = "drafts"

# Email sending throttle configuration
DELAY_SECONDS_MIN = 4
DELAY_SECONDS_MAX = 8
BATCH_SIZE = 100
BATCH_BREAK_SECONDS = 300

# Outbound email attachment security policy
ALLOWED_ATTACHMENT_EXTENSIONS = frozenset(
    {
        ".pdf",
        ".doc",
        ".docx",
        ".txt",
        ".md",
        ".rtf",
        ".png",
        ".jpg",
        ".jpeg",
        ".csv",
        ".xlsx",
        ".ppt",
        ".pptx",
    }
)
MAX_ATTACHMENT_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB per attachment (shared with resume upload)
MAX_TOTAL_ATTACHMENTS_BYTES = 15 * 1024 * 1024  # 15 MB combined attachments per email
MAX_ATTACHMENTS_COUNT = 5

# Recipient spreadsheet upload & payload validation limits (Phase 1, Step 1.3)
MAX_RECIPIENT_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB raw recipient file (.csv / .xlsx)
MAX_RECIPIENT_UPLOAD_REQUEST_BYTES = 5 * 1024 * 1024 + 64 * 1024  # 5 MB file + 64 KB multipart envelope
MAX_RECIPIENT_UPLOAD_ROWS = 5_000  # Non-blank data rows (header excluded)
MAX_SPREADSHEET_COLUMNS = 64
MAX_SPREADSHEET_CELL_CHARS = 2_000
MAX_XLSX_ZIP_MEMBERS = 64
MAX_XLSX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024  # 25 MB total uncompressed archive content
MAX_XLSX_COMPRESSION_RATIO = 100.0  # Applied to entries > 64 KB uncompressed
MAX_XLSX_TOTAL_CELLS = 350_000  # Upper bound on `<c` XML tags across worksheets (5,000 x 64 = 320,000)
MAX_XLSX_SHARED_STRINGS = 50_000  # Upper bound on `<si` shared-string items

MAX_CAMPAIGN_RECIPIENTS = 2_000
MAX_CAMPAIGN_NAME_CHARS = 120
MAX_EMAIL_ADDRESS_CHARS = 254
MAX_RECIPIENT_FIELD_CHARS = 200  # name, company, position, location (new uploads & campaigns)
MAX_RECIPIENT_INDUSTRY_CHARS = 100  # industry (new uploads & campaigns)
MAX_LEGACY_RECIPIENT_FIELD_CHARS = 1_000  # Compatibility cap when sending pre-existing saved campaigns
MAX_EMAIL_SUBJECT_CHARS = 200  # User-facing cap (RFC 5322 hard line cap remains 998)
MAX_EMAIL_BODY_BYTES = 100 * 1024  # 100 KB UTF-8 body
MAX_TEMPLATE_BYTES = 64 * 1024  # 64 KB (65,536 UTF-8 bytes)
MAX_RENDERED_EMAIL_BYTES = 100 * 1024  # 100 KB UTF-8 rendered Subject + Body per recipient
MAX_TEMPLATE_RANGE_ITEMS = 1_000
MAX_TEMPLATE_AST_NODES = 1_500
MAX_TEMPLATE_LOOP_DEPTH = 3
MAX_TEMPLATE_FILTER_WIDTH = 4_000
MAX_SCHEDULE_HORIZON_DAYS = 365
MAX_PATH_ID_CHARS = 128

# In-process endpoint rate-limiting configuration
RATE_LIMIT_MAX_KEYS = 4_096
RATE_LIMIT_DEFAULT_WINDOW_SECONDS = 60.0

# Per-endpoint request body limits
MAX_CAMPAIGN_CREATE_JSON_BYTES = 8 * 1024 * 1024  # 8 MB (fits 2,000 `\uXXXX`-escaped Unicode recipients)
MAX_TEMPLATE_SAVE_JSON_BYTES = 512 * 1024  # 512 KB (fits `\uXXXX`-escaped 64 KB UTF-8 template)
MAX_COMPOSE_SEND_JSON_BYTES = 512 * 1024  # 512 KB (fits `\uXXXX`-escaped 100 KB body + metadata)
MAX_SMALL_JSON_BYTES = 16 * 1024  # 16 KB (read toggle & empty-body POST/DELETE endpoints)
MAX_RESUME_UPLOAD_REQUEST_BYTES = 10 * 1024 * 1024 + 64 * 1024  # 10 MB PDF + 64 KB multipart
MAX_COMPOSE_UPLOAD_REQUEST_BYTES = 10 * 1024 * 1024 + 64 * 1024  # 10 MB attachment + 64 KB multipart
MAX_JSON_DEPTH = 16
MAX_JSON_INT_ABS = (1 << 53) - 1

# Gmail API OAuth scopes and credential file paths
# gmail.modify covers getProfile, messages.list/get and label changes (STARRED/UNREAD).
# Outbound mail uses SMTP, so gmail.send is not required.
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
CLIENT_SECRETS_FILE = "client_secret.json"  # User needs to create this from Google Cloud Console
CREDENTIALS_FILE = "gmail_credentials.json"
GMAIL_REDIRECT_URI = "http://localhost:5001/api/gmail/callback"
MAX_PENDING_OAUTH_STATES = 32
GMAIL_CREDENTIAL_LOCK_TIMEOUT_SECONDS = 10.0
GMAIL_REFRESH_TIMEOUT_SECONDS = 10.0
STALE_TEMP_MIN_AGE_SECONDS = 600.0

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

# Set by the test-suite to keep the scheduler from starting.
TESTING = False
