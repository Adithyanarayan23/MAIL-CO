"""SQLite schema DDL registry, timestamp & identity validators, and structural verifier.

Responsibilities:
    - Define MAIL-CO's immutable SQLite application_id (`0x4D4C434F` / `'MLCO'`), minimum
      supported SQLite engine version (`3.37.0` for `STRICT` tables), and versioned DDL
      migrations (`SCHEMA_MIGRATIONS`).
    - Enforce deterministic LF-normalized SHA-256 checksums across platforms.
    - Provide calendar-validated fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ` UTC timestamp
      helpers and collision-proof valid/invalid recipient identity normalization.
    - Validate structural integrity of an initialized MAIL-CO database (tables, columns,
      types, nullability, PKs, indexes, triggers, foreign keys, and critical CHECK/UNIQUE
      clauses) without silently repairing or adopting unrelated databases.
"""

from __future__ import annotations

import dataclasses
import email.utils
import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

# Minimum SQLite version required for STRICT table enforcement (shipped in Python 3.11+).
MIN_SQLITE_VERSION_INFO: tuple[int, int, int] = (3, 37, 0)

# Fixed 31-bit big-endian ASCII identifier `'MLCO'` (0x4D4C434F = 1296843599) stored in
# the SQLite database header (`PRAGMA application_id`).
MAILCO_APPLICATION_ID: int = 0x4D4C434F

# Maximum IEEE-754 / JavaScript safe integer (2^53 - 1), matching config.MAX_JSON_INT_ABS.
MAX_SAFE_CAMPAIGN_ID: int = (1 << 53) - 1

# Fixed-width 27-character canonical UTC timestamp pattern (`YYYY-MM-DDTHH:MM:SS.ffffffZ`).
CANONICAL_UTC_GLOB: str = (
    "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
    "T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]Z"
)
_CANONICAL_UTC_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\.(\d{6})Z$"
)

# Prefix reserved exclusively for invalid legacy recipient `email_normalized` keys so
# escaped invalid labels can never collide with legitimate RFC 5321 recipient addresses.
INVALID_RECIPIENT_NORM_PREFIX: str = "invalid:"


def normalize_sql_for_checksum(sql_text: str) -> str:
    """Normalize SQL text line endings to LF and strip outer whitespace for checksum hashing."""
    return sql_text.replace("\r\n", "\n").replace("\r", "\n").strip()


@dataclasses.dataclass(frozen=True)
class MigrationSpec:
    """Immutable forward-only SQLite schema migration specification."""

    version: int
    name: str
    statements: tuple[str, ...]

    def __post_init__(self) -> None:
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 1:
            raise ValueError("MigrationSpec.version must be a positive integer >= 1")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("MigrationSpec.name must be a non-empty string")
        if not isinstance(self.statements, tuple) or not self.statements:
            raise ValueError("MigrationSpec.statements must be a non-empty tuple of SQL strings")

    @property
    def checksum(self) -> str:
        """Compute deterministic 64-char lowercase hex SHA-256 over LF-normalized statements."""
        canonical_payload = "\n".join(
            normalize_sql_for_checksum(stmt) for stmt in self.statements
        )
        return hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()


# =====================================================================
# SECTION 01: Timestamp Validation & Canonical Formatting
# =====================================================================


def format_canonical_utc_timestamp(dt: datetime) -> str:
    """Format a timezone-aware datetime into fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ`.

    Rejects naive datetime instances so unknown historical timezone offsets are never guessed.
    """
    if not isinstance(dt, datetime):
        raise TypeError("Expected a datetime.datetime instance")
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Cannot format timezone-naive datetime as canonical UTC")
    dt_utc = dt.astimezone(timezone.utc)
    if dt_utc.year < 1 or dt_utc.year > 9999:
        raise ValueError("Timestamp year out of supported 4-digit ISO-8601 range")
    return f"{dt_utc.year:04d}-{dt_utc.month:02d}-{dt_utc.day:02d}T{dt_utc.hour:02d}:{dt_utc.minute:02d}:{dt_utc.second:02d}.{dt_utc.microsecond:06d}Z"


def utc_now_canonical() -> str:
    """Return the current UTC instant as fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ` (27 chars)."""
    return format_canonical_utc_timestamp(datetime.now(timezone.utc))


def validate_canonical_utc_timestamp(value: Any, *, field_name: str = "timestamp") -> str:
    """Validate both exact 27-char `YYYY-MM-DDTHH:MM:SS.ffffffZ` layout and real calendar/clock bounds."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a canonical UTC timestamp string")
    if len(value) != 27:
        raise ValueError(
            f"{field_name} must use fixed-width 27-character format YYYY-MM-DDTHH:MM:SS.ffffffZ"
        )
    match = _CANONICAL_UTC_RE.match(value)
    if match is None:
        raise ValueError(
            f"{field_name} must match fixed-width UTC format YYYY-MM-DDTHH:MM:SS.ffffffZ"
        )
    year, month, day, hour, minute, second, microsecond = (int(g) for g in match.groups())
    try:
        parsed = datetime(
            year,
            month,
            day,
            hour,
            minute,
            second,
            microsecond,
            tzinfo=timezone.utc,
        )
    except ValueError as exc:
        raise ValueError(f"{field_name} contains an invalid calendar date or time") from exc
    return format_canonical_utc_timestamp(parsed)


def try_normalize_aware_timestamp_to_canonical_utc(raw_value: str | None) -> str | None:
    """Convert an aware ISO-8601 or RFC 2822 timestamp to canonical 27-char UTC, or None if unsafe.

    Safety Rules:
        - Never guesses historical timezone offsets: timezone-naive strings return `None`.
        - Invalid calendar dates, malformed strings, or blank strings return `None`.
    """
    if not isinstance(raw_value, str):
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None

    # 1. Try ISO-8601 requiring both date/time separator and explicit offset or trailing Z/z.
    if ("T" in cleaned or "t" in cleaned or " " in cleaned) and not cleaned.startswith("-"):
        iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith(("Z", "z")) else cleaned
        try:
            parsed_iso = datetime.fromisoformat(iso_candidate)
            if parsed_iso.tzinfo is not None and parsed_iso.utcoffset() is not None:
                return format_canonical_utc_timestamp(parsed_iso)
        except ValueError:
            pass

    # 2. Try RFC 2822 email Date header requiring an explicit timezone offset (`parsedate_tz`).
    try:
        parsed_tuple = email.utils.parsedate_tz(cleaned)
        if parsed_tuple is not None and parsed_tuple[9] is not None:
            parsed_rfc = email.utils.parsedate_to_datetime(cleaned)
            if parsed_rfc is not None and parsed_rfc.tzinfo is not None and parsed_rfc.utcoffset() is not None:
                return format_canonical_utc_timestamp(parsed_rfc)
    except (TypeError, ValueError, IndexError, OverflowError):
        pass

    return None


# =====================================================================
# SECTION 02: Recipient Identity & Invalid-Label Namespace Protection
# =====================================================================


def escape_control_chars_for_recipient_label(raw_label: str) -> str:
    """Escape CR, LF, NUL, and control characters so invalid labels never persist raw control bytes."""
    out: list[str] = []
    for ch in raw_label:
        code = ord(ch)
        if ch == "\r":
            out.append("\\r")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\x00":
            out.append("\\x00")
        elif code < 0x20 or code == 0x7F or (0x80 <= code <= 0x9F) or ch in ("\u2028", "\u2029"):
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out).strip()


def build_recipient_identity(
    raw_email: str | None,
    *,
    is_valid_email: bool,
    fallback_ordinal: int = 0,
) -> tuple[str, str, str]:
    """Derive `(display_email, email_normalized, email_domain)` with disjoint valid/invalid namespaces.

    Guarantees:
        - Valid emails (`is_valid_email=True`): trimmed display address, lowercase `email_normalized`
          (strictly forbidden from starting with `'invalid:'`), and lowercase `email_domain`.
        - Invalid legacy entries (`is_valid_email=False`): control-escaped human-readable diagnostic
          `display_email` (or `<invalid-recipient-{ordinal + 1}>`), `email_normalized` namespaced as
          `'invalid:{ordinal}:{escaped_lower}'` so it can never collide with a valid recipient or
          silently merge distinct invalid rows, and `email_domain = ''`.
    """
    if fallback_ordinal < 0 or isinstance(fallback_ordinal, bool):
        raise ValueError("fallback_ordinal must be a non-negative integer")

    if is_valid_email:
        if not isinstance(raw_email, str) or not raw_email.strip():
            raise ValueError("Valid recipient email must be a non-empty string")
        if any(ch in raw_email for ch in ("\r", "\n", "\x00")):
            raise ValueError("Valid recipient email cannot contain CR, LF, or NUL characters")
        display = raw_email.strip()
        normalized = display.lower()
        if normalized.startswith(INVALID_RECIPIENT_NORM_PREFIX):
            raise ValueError("Valid recipient email cannot use reserved 'invalid:' namespace")
        if "@" not in normalized:
            raise ValueError("Valid recipient email must contain '@'")
        _, _, domain = normalized.rpartition("@")
        if not domain:
            raise ValueError("Valid recipient email must contain a non-empty domain")
        return display, normalized, domain

    candidate = escape_control_chars_for_recipient_label(raw_email or "")
    display = candidate if candidate else f"<invalid-recipient-{fallback_ordinal + 1}>"
    normalized = f"{INVALID_RECIPIENT_NORM_PREFIX}{fallback_ordinal}:{display.lower()}"
    return display, normalized, ""


# =====================================================================
# SECTION 03: Version 1 SQLite Schema DDL (`0001_initial_foundation`)
# =====================================================================

_V1_STATEMENTS: tuple[str, ...] = (
    f"""CREATE TABLE schema_migrations (
    version     INTEGER PRIMARY KEY CHECK (version >= 1),
    name        TEXT    NOT NULL UNIQUE CHECK (length(trim(name)) > 0),
    checksum    TEXT    NOT NULL CHECK (length(checksum) = 64 AND NOT (checksum GLOB '*[^0-9a-f]*')),
    applied_at  TEXT    NOT NULL CHECK (
        length(applied_at) = 27
        AND applied_at GLOB '{CANONICAL_UTC_GLOB}'
    )
) STRICT""",
    f"""CREATE TABLE migration_metadata (
    key         TEXT PRIMARY KEY CHECK (length(trim(key)) > 0),
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL CHECK (
        length(updated_at) = 27
        AND updated_at GLOB '{CANONICAL_UTC_GLOB}'
    )
) STRICT""",
    f"""CREATE TABLE deleted_campaign_ids (
    campaign_id             INTEGER PRIMARY KEY CHECK (campaign_id >= 1 AND campaign_id <= {MAX_SAFE_CAMPAIGN_ID}),
    campaign_name_snapshot  TEXT    NULL CHECK (campaign_name_snapshot IS NULL OR length(trim(campaign_name_snapshot)) > 0),
    deleted_at              TEXT    NOT NULL CHECK (
        length(deleted_at) = 27
        AND deleted_at GLOB '{CANONICAL_UTC_GLOB}'
    )
) STRICT""",
    f"""CREATE TABLE campaigns (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT CHECK (id >= 1 AND id <= {MAX_SAFE_CAMPAIGN_ID}),
    name                  TEXT    NOT NULL CHECK (length(trim(name)) > 0),
    status                TEXT    NOT NULL DEFAULT 'draft'
                          CHECK (
                              status IN ('draft', 'scheduled', 'queued', 'sending', 'completed', 'failed', 'cancelled')
                              AND (status != 'queued' OR queued_at IS NOT NULL)
                          ),
    send_mode             TEXT    NOT NULL DEFAULT 'manual'
                          CHECK (send_mode IN ('manual', 'scheduled')),
    attach_resume         INTEGER NOT NULL DEFAULT 0 CHECK (attach_resume IN (0, 1)),
    resume_attached       INTEGER NULL     CHECK (resume_attached IS NULL OR resume_attached IN (0, 1)),
    scheduled_at          TEXT    NULL,
    scheduled_at_utc      TEXT    NULL CHECK (
        scheduled_at_utc IS NULL OR (
            length(scheduled_at_utc) = 27
            AND scheduled_at_utc GLOB '{CANONICAL_UTC_GLOB}'
        )
    ),
    scheduled_timezone    TEXT    NULL,
    scheduled_created_at  TEXT    NULL,
    queued_at             TEXT    NULL CHECK (
        queued_at IS NULL OR (
            length(queued_at) = 27
            AND queued_at GLOB '{CANONICAL_UTC_GLOB}'
        )
    ),
    queue_source          TEXT    NULL
                          CHECK (queue_source IS NULL OR queue_source IN ('manual', 'scheduler', 'retry')),
    claimed_at            TEXT    NULL,
    claimed_at_utc        TEXT    NULL CHECK (
        claimed_at_utc IS NULL OR (
            length(claimed_at_utc) = 27
            AND claimed_at_utc GLOB '{CANONICAL_UTC_GLOB}'
        )
    ),
    claim_token           TEXT    NULL,
    cancel_requested      INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
    attempt_count         INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    partial_failure       INTEGER NOT NULL DEFAULT 0 CHECK (partial_failure IN (0, 1)),
    recovery_reason       TEXT    NULL
                          CHECK (recovery_reason IS NULL OR recovery_reason IN (
                              'interrupted_sending', 'interrupted_queued', 'legacy_json_interrupted_sending'
                          )),
    last_error            TEXT    NULL,
    legacy_opened_count   INTEGER NOT NULL DEFAULT 0 CHECK (legacy_opened_count >= 0),
    legacy_replied_count  INTEGER NOT NULL DEFAULT 0 CHECK (legacy_replied_count >= 0),
    created_at            TEXT    NOT NULL CHECK (length(trim(created_at)) > 0),
    updated_at            TEXT    NOT NULL CHECK (
        length(updated_at) = 27
        AND updated_at GLOB '{CANONICAL_UTC_GLOB}'
    ),
    started_at            TEXT    NULL,
    completed_at          TEXT    NULL,
    cancelled_at          TEXT    NULL,
    failed_at             TEXT    NULL,
    misfired_at           TEXT    NULL
) STRICT""",
    """CREATE TRIGGER trg_deleted_campaign_ids_reject_active
BEFORE INSERT ON deleted_campaign_ids
FOR EACH ROW
WHEN EXISTS (SELECT 1 FROM campaigns WHERE id = NEW.campaign_id)
BEGIN
    SELECT RAISE(ABORT, 'Active campaign ID cannot be marked deleted');
END""",
    """CREATE TRIGGER trg_deleted_campaign_ids_no_overwrite
BEFORE INSERT ON deleted_campaign_ids
FOR EACH ROW
WHEN EXISTS (SELECT 1 FROM deleted_campaign_ids WHERE campaign_id = NEW.campaign_id)
BEGIN
    SELECT RAISE(ABORT, 'Deleted campaign tombstone already exists and cannot be overwritten');
END""",
    """CREATE TRIGGER trg_deleted_campaign_ids_no_update
BEFORE UPDATE ON deleted_campaign_ids
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'Deleted campaign tombstones are immutable');
END""",
    """CREATE TRIGGER trg_deleted_campaign_ids_no_delete
BEFORE DELETE ON deleted_campaign_ids
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'Deleted campaign tombstones cannot be deleted');
END""",
    """CREATE TRIGGER trg_campaigns_prevent_deleted_id_reuse
BEFORE INSERT ON campaigns
FOR EACH ROW
WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM deleted_campaign_ids WHERE campaign_id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'Deleted campaign ID cannot be reused');
END""",
    """CREATE TRIGGER trg_campaigns_prevent_existing_id_replace
BEFORE INSERT ON campaigns
FOR EACH ROW
WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM campaigns WHERE id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'Campaign ID already exists; INSERT OR REPLACE is not permitted');
END""",
    """CREATE TRIGGER trg_campaigns_prevent_auto_deleted_id_reuse
AFTER INSERT ON campaigns
FOR EACH ROW
WHEN EXISTS (SELECT 1 FROM deleted_campaign_ids WHERE campaign_id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'Deleted campaign ID cannot be reused');
END""",
    """CREATE TRIGGER trg_campaigns_immutable_id
BEFORE UPDATE OF id ON campaigns
FOR EACH ROW
WHEN OLD.id != NEW.id
BEGIN
    SELECT RAISE(ABORT, 'Campaign ID is immutable');
END""",
    """CREATE TRIGGER trg_campaigns_record_deleted_id
AFTER DELETE ON campaigns
FOR EACH ROW
BEGIN
    INSERT INTO deleted_campaign_ids (campaign_id, campaign_name_snapshot, deleted_at)
    VALUES (OLD.id, OLD.name, strftime('%Y-%m-%dT%H:%M:%f000Z', 'now'));
END""",
    f"""CREATE TABLE campaign_recipients (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id          INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    is_listed_recipient  INTEGER NOT NULL DEFAULT 1 CHECK (is_listed_recipient IN (0, 1)),
    position_index       INTEGER NULL CHECK (
        (is_listed_recipient = 1 AND position_index IS NOT NULL AND position_index >= 0)
        OR (is_listed_recipient = 0 AND position_index IS NULL)
    ),
    email                TEXT    NOT NULL CHECK (
        length(trim(email)) > 0
        AND instr(email, char(13)) = 0
        AND instr(email, char(10)) = 0
        AND instr(email, char(0)) = 0
    ),
    email_normalized     TEXT    NOT NULL CHECK (
        length(trim(email_normalized)) > 0
        AND NOT (email_normalized GLOB '*[A-Z]*')
        AND email_normalized = trim(email_normalized)
        AND instr(email_normalized, char(13)) = 0
        AND instr(email_normalized, char(10)) = 0
        AND instr(email_normalized, char(0)) = 0
    ),
    email_domain         TEXT    NOT NULL DEFAULT '' CHECK (NOT (email_domain GLOB '*[A-Z]*')),
    is_valid_email       INTEGER NOT NULL DEFAULT 1 CHECK (is_valid_email IN (0, 1)),
    name                 TEXT    NOT NULL DEFAULT '',
    company              TEXT    NOT NULL DEFAULT '',
    position             TEXT    NOT NULL DEFAULT '',
    industry             TEXT    NOT NULL DEFAULT '',
    location             TEXT    NOT NULL DEFAULT '',
    status               TEXT    NOT NULL DEFAULT 'pending'
                         CHECK (
                             status IN ('pending', 'in_flight', 'sent', 'failed', 'uncertain')
                             AND (is_listed_recipient = 1 OR status IN ('sent', 'failed', 'uncertain'))
                         ),
    attempt_count        INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    claimed_at           TEXT    NULL CHECK (
        claimed_at IS NULL OR (
            length(claimed_at) = 27
            AND claimed_at GLOB '{CANONICAL_UTC_GLOB}'
        )
    ),
    sent_at              TEXT    NULL,
    resume_attached      INTEGER NOT NULL DEFAULT 0 CHECK (resume_attached IN (0, 1)),
    error_message        TEXT    NULL,
    resolved_at          TEXT    NULL CHECK (
        resolved_at IS NULL OR (
            length(resolved_at) = 27
            AND resolved_at GLOB '{CANONICAL_UTC_GLOB}'
        )
    ),
    resolution           TEXT    NULL
                         CHECK (resolution IS NULL OR resolution IN ('manual_mark_sent', 'manual_allow_resend')),
    legacy_delivery_id   INTEGER NULL CHECK (
        legacy_delivery_id IS NULL OR (legacy_delivery_id >= 1 AND legacy_delivery_id <= {MAX_SAFE_CAMPAIGN_ID})
    ),
    smtp_message_id      TEXT    NULL,
    gmail_message_id     TEXT    NULL,
    gmail_thread_id      TEXT    NULL,
    opened_at            TEXT    NULL CHECK (
        opened_at IS NULL OR (
            length(opened_at) = 27
            AND opened_at GLOB '{CANONICAL_UTC_GLOB}'
        )
    ),
    replied_at           TEXT    NULL CHECK (
        replied_at IS NULL OR (
            length(replied_at) = 27
            AND replied_at GLOB '{CANONICAL_UTC_GLOB}'
        )
    ),
    CHECK (
        (is_valid_email = 1 AND NOT (email_normalized GLOB 'invalid:*'))
        OR (
            is_valid_email = 0
            AND email_normalized GLOB 'invalid:*'
            AND email_domain = ''
            AND status IN ('pending', 'failed')
            AND claimed_at IS NULL
            AND resolution IS NULL
            AND resolved_at IS NULL
        )
    ),
    UNIQUE (campaign_id, email_normalized),
    UNIQUE (campaign_id, position_index)
) STRICT""",
    f"""CREATE TABLE emails (
    row_id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    email_id                TEXT    NOT NULL CHECK (length(trim(email_id)) > 0),
    email_id_is_int         INTEGER NOT NULL DEFAULT 0 CHECK (email_id_is_int IN (0, 1)),
    gmail_id                TEXT    NULL CHECK (gmail_id IS NULL OR length(trim(gmail_id)) > 0),
    thread_id               TEXT    NULL,
    folder                  TEXT    NOT NULL CHECK (folder IN ('inbox', 'sent', 'drafts')),
    sender                  TEXT    NOT NULL DEFAULT '',
    address                 TEXT    NOT NULL DEFAULT '',
    recipient_to            TEXT    NULL,
    subject                 TEXT    NOT NULL DEFAULT '(no subject)',
    body                    TEXT    NOT NULL DEFAULT '',
    preview                 TEXT    NOT NULL DEFAULT '',
    display_time            TEXT    NOT NULL DEFAULT '',
    raw_date                TEXT    NULL,
    sort_timestamp_utc      TEXT    NULL CHECK (
        sort_timestamp_utc IS NULL OR (
            length(sort_timestamp_utc) = 27
            AND sort_timestamp_utc GLOB '{CANONICAL_UTC_GLOB}'
        )
    ),
    is_read                 INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    is_starred              INTEGER NOT NULL DEFAULT 0 CHECK (is_starred IN (0, 1)),
    campaign_id             INTEGER NULL REFERENCES campaigns(id) ON DELETE SET NULL,
    original_campaign_id    INTEGER NULL CHECK (
        original_campaign_id IS NULL
        OR (original_campaign_id >= 1 AND original_campaign_id <= {MAX_SAFE_CAMPAIGN_ID})
    ),
    campaign_name_snapshot  TEXT    NULL CHECK (
        campaign_name_snapshot IS NULL OR length(trim(campaign_name_snapshot)) > 0
    ),
    attachments_json        TEXT    NULL,
    error_message           TEXT    NULL,
    created_at              TEXT    NOT NULL CHECK (
        length(created_at) = 27
        AND created_at GLOB '{CANONICAL_UTC_GLOB}'
    ),
    CHECK (email_id_is_int = 0 OR (email_id GLOB '[0-9]*' AND NOT (email_id GLOB '*[^0-9]*'))),
    CHECK (
        campaign_id IS NULL OR (
            original_campaign_id IS NOT NULL
            AND original_campaign_id = campaign_id
        )
    ),
    UNIQUE (folder, email_id)
) STRICT""",
    "CREATE INDEX idx_campaigns_status_scheduled_utc ON campaigns(status, scheduled_at_utc, id)",
    "CREATE INDEX idx_campaigns_status_queued_at ON campaigns(status, queued_at, id)",
    "CREATE INDEX idx_campaign_recipients_status ON campaign_recipients(campaign_id, status, position_index)",
    "CREATE INDEX idx_campaign_recipients_email ON campaign_recipients(email_normalized)",
    "CREATE INDEX idx_campaign_recipients_domain ON campaign_recipients(email_domain)",
    "CREATE INDEX idx_campaign_recipients_thread ON campaign_recipients(gmail_thread_id) WHERE gmail_thread_id IS NOT NULL",
    "CREATE UNIQUE INDEX idx_emails_folder_gmail_id_unique ON emails(folder, gmail_id) WHERE gmail_id IS NOT NULL",
    "CREATE INDEX idx_emails_gmail_id ON emails(gmail_id) WHERE gmail_id IS NOT NULL",
    "CREATE INDEX idx_emails_email_id ON emails(email_id)",
    "CREATE INDEX idx_emails_folder_rowid ON emails(folder, row_id DESC)",
    "CREATE INDEX idx_emails_starred_rowid ON emails(is_starred, row_id DESC) WHERE is_starred = 1",
    "CREATE INDEX idx_emails_campaign_id ON emails(campaign_id) WHERE campaign_id IS NOT NULL",
    "CREATE INDEX idx_emails_original_campaign_id ON emails(original_campaign_id) WHERE original_campaign_id IS NOT NULL",
    "CREATE INDEX idx_emails_thread_id ON emails(thread_id) WHERE thread_id IS NOT NULL",
)

MIGRATION_0001_INITIAL_FOUNDATION = MigrationSpec(
    version=1,
    name="0001_initial_foundation",
    statements=_V1_STATEMENTS,
)

SCHEMA_MIGRATIONS: tuple[MigrationSpec, ...] = (MIGRATION_0001_INITIAL_FOUNDATION,)
CURRENT_SCHEMA_VERSION: int = SCHEMA_MIGRATIONS[-1].version


# =====================================================================
# SECTION 04: Expected Structural Metadata & Deep Schema Verification
# =====================================================================

# (col_name, declared_type, notnull_int, pk_int)
EXPECTED_TABLE_COLUMNS: dict[str, tuple[tuple[str, str, int, int], ...]] = {
    "schema_migrations": (
        ("version", "INTEGER", 0, 1),
        ("name", "TEXT", 1, 0),
        ("checksum", "TEXT", 1, 0),
        ("applied_at", "TEXT", 1, 0),
    ),
    "migration_metadata": (
        ("key", "TEXT", 1, 1),
        ("value", "TEXT", 1, 0),
        ("updated_at", "TEXT", 1, 0),
    ),
    "deleted_campaign_ids": (
        ("campaign_id", "INTEGER", 0, 1),
        ("campaign_name_snapshot", "TEXT", 0, 0),
        ("deleted_at", "TEXT", 1, 0),
    ),
    "campaigns": (
        ("id", "INTEGER", 0, 1),
        ("name", "TEXT", 1, 0),
        ("status", "TEXT", 1, 0),
        ("send_mode", "TEXT", 1, 0),
        ("attach_resume", "INTEGER", 1, 0),
        ("resume_attached", "INTEGER", 0, 0),
        ("scheduled_at", "TEXT", 0, 0),
        ("scheduled_at_utc", "TEXT", 0, 0),
        ("scheduled_timezone", "TEXT", 0, 0),
        ("scheduled_created_at", "TEXT", 0, 0),
        ("queued_at", "TEXT", 0, 0),
        ("queue_source", "TEXT", 0, 0),
        ("claimed_at", "TEXT", 0, 0),
        ("claimed_at_utc", "TEXT", 0, 0),
        ("claim_token", "TEXT", 0, 0),
        ("cancel_requested", "INTEGER", 1, 0),
        ("attempt_count", "INTEGER", 1, 0),
        ("partial_failure", "INTEGER", 1, 0),
        ("recovery_reason", "TEXT", 0, 0),
        ("last_error", "TEXT", 0, 0),
        ("legacy_opened_count", "INTEGER", 1, 0),
        ("legacy_replied_count", "INTEGER", 1, 0),
        ("created_at", "TEXT", 1, 0),
        ("updated_at", "TEXT", 1, 0),
        ("started_at", "TEXT", 0, 0),
        ("completed_at", "TEXT", 0, 0),
        ("cancelled_at", "TEXT", 0, 0),
        ("failed_at", "TEXT", 0, 0),
        ("misfired_at", "TEXT", 0, 0),
    ),
    "campaign_recipients": (
        ("id", "INTEGER", 0, 1),
        ("campaign_id", "INTEGER", 1, 0),
        ("is_listed_recipient", "INTEGER", 1, 0),
        ("position_index", "INTEGER", 0, 0),
        ("email", "TEXT", 1, 0),
        ("email_normalized", "TEXT", 1, 0),
        ("email_domain", "TEXT", 1, 0),
        ("is_valid_email", "INTEGER", 1, 0),
        ("name", "TEXT", 1, 0),
        ("company", "TEXT", 1, 0),
        ("position", "TEXT", 1, 0),
        ("industry", "TEXT", 1, 0),
        ("location", "TEXT", 1, 0),
        ("status", "TEXT", 1, 0),
        ("attempt_count", "INTEGER", 1, 0),
        ("claimed_at", "TEXT", 0, 0),
        ("sent_at", "TEXT", 0, 0),
        ("resume_attached", "INTEGER", 1, 0),
        ("error_message", "TEXT", 0, 0),
        ("resolved_at", "TEXT", 0, 0),
        ("resolution", "TEXT", 0, 0),
        ("legacy_delivery_id", "INTEGER", 0, 0),
        ("smtp_message_id", "TEXT", 0, 0),
        ("gmail_message_id", "TEXT", 0, 0),
        ("gmail_thread_id", "TEXT", 0, 0),
        ("opened_at", "TEXT", 0, 0),
        ("replied_at", "TEXT", 0, 0),
    ),
    "emails": (
        ("row_id", "INTEGER", 0, 1),
        ("email_id", "TEXT", 1, 0),
        ("email_id_is_int", "INTEGER", 1, 0),
        ("gmail_id", "TEXT", 0, 0),
        ("thread_id", "TEXT", 0, 0),
        ("folder", "TEXT", 1, 0),
        ("sender", "TEXT", 1, 0),
        ("address", "TEXT", 1, 0),
        ("recipient_to", "TEXT", 0, 0),
        ("subject", "TEXT", 1, 0),
        ("body", "TEXT", 1, 0),
        ("preview", "TEXT", 1, 0),
        ("display_time", "TEXT", 1, 0),
        ("raw_date", "TEXT", 0, 0),
        ("sort_timestamp_utc", "TEXT", 0, 0),
        ("is_read", "INTEGER", 1, 0),
        ("is_starred", "INTEGER", 1, 0),
        ("campaign_id", "INTEGER", 0, 0),
        ("original_campaign_id", "INTEGER", 0, 0),
        ("campaign_name_snapshot", "TEXT", 0, 0),
        ("attachments_json", "TEXT", 0, 0),
        ("error_message", "TEXT", 0, 0),
        ("created_at", "TEXT", 1, 0),
    ),
}

# Critical DDL substrings (whitespace-collapsed lowercase) that must remain present on each table.
EXPECTED_TABLE_DDL_CLAUSES: dict[str, tuple[str, ...]] = {
    "schema_migrations": (") strict", "unique", "not (checksum glob '*[^0-9a-f]*')"),
    "migration_metadata": (") strict",),
    "deleted_campaign_ids": (") strict", "campaign_id >= 1"),
    "campaigns": (
        ") strict",
        "autoincrement",
        "status != 'queued' or queued_at is not null",
        "resume_attached is null or resume_attached in (0, 1)",
    ),
    "campaign_recipients": (
        ") strict",
        "references campaigns(id) on delete cascade",
        "is_valid_email = 1 and not (email_normalized glob 'invalid:*')",
        "status in ('pending', 'failed')",
        "unique (campaign_id, email_normalized)",
        "unique (campaign_id, position_index)",
    ),
    "emails": (
        ") strict",
        "references campaigns(id) on delete set null",
        "original_campaign_id is not null and original_campaign_id = campaign_id",
        "unique (folder, email_id)",
    ),
}

# index_name -> (table_name, is_unique, indexed_columns_tuple, is_partial)
EXPECTED_INDEXES: dict[str, tuple[str, bool, tuple[str, ...], bool]] = {
    "idx_campaigns_status_scheduled_utc": (
        "campaigns",
        False,
        ("status", "scheduled_at_utc", "id"),
        False,
    ),
    "idx_campaigns_status_queued_at": (
        "campaigns",
        False,
        ("status", "queued_at", "id"),
        False,
    ),
    "idx_campaign_recipients_status": (
        "campaign_recipients",
        False,
        ("campaign_id", "status", "position_index"),
        False,
    ),
    "idx_campaign_recipients_email": (
        "campaign_recipients",
        False,
        ("email_normalized",),
        False,
    ),
    "idx_campaign_recipients_domain": (
        "campaign_recipients",
        False,
        ("email_domain",),
        False,
    ),
    "idx_campaign_recipients_thread": (
        "campaign_recipients",
        False,
        ("gmail_thread_id",),
        True,
    ),
    "idx_emails_folder_gmail_id_unique": (
        "emails",
        True,
        ("folder", "gmail_id"),
        True,
    ),
    "idx_emails_gmail_id": (
        "emails",
        False,
        ("gmail_id",),
        True,
    ),
    "idx_emails_email_id": (
        "emails",
        False,
        ("email_id",),
        False,
    ),
    "idx_emails_folder_rowid": (
        "emails",
        False,
        ("folder", "row_id"),
        False,
    ),
    "idx_emails_starred_rowid": (
        "emails",
        False,
        ("is_starred", "row_id"),
        True,
    ),
    "idx_emails_campaign_id": (
        "emails",
        False,
        ("campaign_id",),
        True,
    ),
    "idx_emails_original_campaign_id": (
        "emails",
        False,
        ("original_campaign_id",),
        True,
    ),
    "idx_emails_thread_id": (
        "emails",
        False,
        ("thread_id",),
        True,
    ),
}

# trigger_name -> (target_table, normalized_sql_fragment)
EXPECTED_TRIGGERS: dict[str, tuple[str, str]] = {
    "trg_deleted_campaign_ids_reject_active": (
        "deleted_campaign_ids",
        "active campaign id cannot be marked deleted",
    ),
    "trg_deleted_campaign_ids_no_overwrite": (
        "deleted_campaign_ids",
        "deleted campaign tombstone already exists and cannot be overwritten",
    ),
    "trg_deleted_campaign_ids_no_update": (
        "deleted_campaign_ids",
        "deleted campaign tombstones are immutable",
    ),
    "trg_deleted_campaign_ids_no_delete": (
        "deleted_campaign_ids",
        "deleted campaign tombstones cannot be deleted",
    ),
    "trg_campaigns_prevent_deleted_id_reuse": (
        "campaigns",
        "deleted campaign id cannot be reused",
    ),
    "trg_campaigns_prevent_existing_id_replace": (
        "campaigns",
        "insert or replace is not permitted",
    ),
    "trg_campaigns_prevent_auto_deleted_id_reuse": (
        "campaigns",
        "after insert on campaigns",
    ),
    "trg_campaigns_immutable_id": (
        "campaigns",
        "campaign id is immutable",
    ),
    "trg_campaigns_record_deleted_id": (
        "campaigns",
        "insert into deleted_campaign_ids",
    ),
}

# table_name -> tuple of (from_col, ref_table, to_col, on_delete_upper)
EXPECTED_FOREIGN_KEYS: dict[str, tuple[tuple[str, str, str, str], ...]] = {
    "campaign_recipients": (("campaign_id", "campaigns", "id", "CASCADE"),),
    "emails": (("campaign_id", "campaigns", "id", "SET NULL"),),
}

# Auto-unique column tuples expected on tables via SQLite implicit `sqlite_autoindex_*`.
EXPECTED_AUTO_UNIQUE_CONSTRAINTS: dict[str, tuple[tuple[str, ...], ...]] = {
    "schema_migrations": (("name",),),
    "campaign_recipients": (
        ("campaign_id", "email_normalized"),
        ("campaign_id", "position_index"),
    ),
    "emails": (("folder", "email_id"),),
}


def _collapse_sql(raw_sql: str | None) -> str:
    """Collapse arbitrary whitespace in DDL text to single spaces and lowercase for matching."""
    if not raw_sql:
        return ""
    return " ".join(raw_sql.lower().split())


def verify_migration_registry_integrity(migrations: tuple[MigrationSpec, ...]) -> None:
    """Verify the Python migration registry is non-empty and strictly contiguous starting at 1."""
    if not migrations:
        raise ValueError("Migration registry cannot be empty")
    seen_names: set[str] = set()
    for idx, spec in enumerate(migrations, start=1):
        if spec.version != idx:
            raise ValueError(
                f"Migration registry versions must be contiguous starting at 1 (expected {idx}, got {spec.version})"
            )
        if spec.name in seen_names:
            raise ValueError(f"Duplicate migration name in registry: {spec.name}")
        seen_names.add(spec.name)


def inspect_schema_integrity_problems(
    conn: sqlite3.Connection,
    *,
    migrations: tuple[MigrationSpec, ...] = SCHEMA_MIGRATIONS,
    check_v1_objects: bool = True,
) -> list[str]:
    """Return a list of structural or migration-history discrepancies (empty list == valid).

    Never modifies the database. Caller translates non-empty problems into
    `UnsupportedSchemaVersionError`.
    """
    verify_migration_registry_integrity(migrations)
    expected_max_version = migrations[-1].version
    problems: list[str] = []

    app_id = int(conn.execute("PRAGMA application_id").fetchone()[0])
    if app_id != MAILCO_APPLICATION_ID:
        problems.append(
            f"Unexpected SQLite application_id {app_id} (expected MAIL-CO application_id {MAILCO_APPLICATION_ID})"
        )
        return problems

    user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if user_version < 1 or user_version > expected_max_version:
        problems.append(
            f"Unsupported SQLite user_version {user_version} (supported: 1..{expected_max_version})"
        )
        return problems

    master_rows = conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    ).fetchall()
    tables_sql: dict[str, str] = {}
    indexes_sql: dict[str, tuple[str, str]] = {}
    triggers_sql: dict[str, tuple[str, str]] = {}

    for row in master_rows:
        obj_type, obj_name, tbl_name, obj_sql = row[0], row[1], row[2], row[3] or ""
        if obj_type == "table":
            tables_sql[obj_name] = obj_sql
        elif obj_type == "index":
            indexes_sql[obj_name] = (tbl_name, obj_sql)
        elif obj_type == "trigger":
            triggers_sql[obj_name] = (tbl_name, obj_sql)

    if "schema_migrations" not in tables_sql:
        problems.append("Missing required table 'schema_migrations'")
        return problems

    # Validate applied migration rows against the immutable registry up to user_version.
    try:
        applied_rows = conn.execute(
            "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version ASC"
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        problems.append(f"Unable to query schema_migrations ({type(exc).__name__})")
        return problems

    if len(applied_rows) != user_version:
        problems.append(
            f"schema_migrations row count ({len(applied_rows)}) does not match user_version ({user_version})"
        )
        return problems

    for spec, applied in zip(migrations[:user_version], applied_rows):
        v_num, v_name, v_checksum, v_applied_at = applied[0], applied[1], applied[2], applied[3]
        if v_num != spec.version:
            problems.append(
                f"Non-contiguous migration history: expected version {spec.version}, found {v_num}"
            )
        if v_name != spec.name:
            problems.append(
                f"Migration v{spec.version} name mismatch: expected '{spec.name}', found '{v_name}'"
            )
        if v_checksum != spec.checksum:
            problems.append(
                f"Migration v{spec.version} ('{spec.name}') checksum mismatch against immutable DDL"
            )
        try:
            validate_canonical_utc_timestamp(v_applied_at, field_name="schema_migrations.applied_at")
        except ValueError as exc:
            problems.append(str(exc))

    if not check_v1_objects:
        return problems

    # 1. Verify required v1 tables, STRICT declaration, columns/types/nullability/PKs, and CHECKs.
    for table_name, expected_cols in EXPECTED_TABLE_COLUMNS.items():
        if table_name not in tables_sql:
            problems.append(f"Missing required table '{table_name}'")
            continue

        collapsed_ddl = _collapse_sql(tables_sql[table_name])
        for clause in EXPECTED_TABLE_DDL_CLAUSES.get(table_name, ()):
            if clause not in collapsed_ddl:
                problems.append(
                    f"Table '{table_name}' DDL is missing required constraint or STRICT clause: {clause}"
                )

        info_rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        actual_cols = tuple(
            (str(r[1]), str(r[2]).upper(), int(r[3]), int(r[5])) for r in info_rows
        )
        if actual_cols != expected_cols:
            problems.append(
                f"Table '{table_name}' column layout mismatch (expected {len(expected_cols)} exact typed columns)"
            )

    # 2. Verify required explicit indexes (table, uniqueness, column sequence, partial WHERE).
    for idx_name, (expected_tbl, expected_unique, expected_idx_cols, expected_partial) in EXPECTED_INDEXES.items():
        if idx_name not in indexes_sql:
            problems.append(f"Missing required index '{idx_name}'")
            continue
        actual_tbl, idx_sql = indexes_sql[idx_name]
        if actual_tbl != expected_tbl:
            problems.append(
                f"Index '{idx_name}' attached to '{actual_tbl}' instead of '{expected_tbl}'"
            )
            continue

        idx_list = conn.execute(f"PRAGMA index_list({expected_tbl})").fetchall()
        meta = next((r for r in idx_list if r[1] == idx_name), None)
        if meta is None:
            problems.append(f"Index '{idx_name}' missing from PRAGMA index_list({expected_tbl})")
            continue
        actual_unique = bool(meta[2])
        actual_partial = bool(meta[4])
        if actual_unique != expected_unique:
            problems.append(
                f"Index '{idx_name}' uniqueness mismatch (expected unique={expected_unique})"
            )
        if actual_partial != expected_partial:
            problems.append(
                f"Index '{idx_name}' partial-index mismatch (expected partial={expected_partial})"
            )
        if expected_partial and " where " not in _collapse_sql(idx_sql):
            problems.append(f"Partial index '{idx_name}' missing WHERE clause")

        idx_cols = tuple(
            str(r[2]) for r in conn.execute(f"PRAGMA index_info({idx_name})").fetchall()
        )
        if idx_cols != expected_idx_cols:
            problems.append(
                f"Index '{idx_name}' columns {idx_cols} do not match expected {expected_idx_cols}"
            )

    # 3. Verify table-level / column-level UNIQUE constraints backed by SQLite autoindexes.
    for tbl_name, expected_unique_sets in EXPECTED_AUTO_UNIQUE_CONSTRAINTS.items():
        if tbl_name not in tables_sql:
            continue
        idx_list = conn.execute(f"PRAGMA index_list({tbl_name})").fetchall()
        unique_col_tuples: set[tuple[str, ...]] = set()
        for idx_row in idx_list:
            if bool(idx_row[2]):  # unique == 1
                idx_name = str(idx_row[1])
                cols = tuple(
                    str(c[2]) for c in conn.execute(f"PRAGMA index_info({idx_name})").fetchall()
                )
                unique_col_tuples.add(cols)
        for req_unique in expected_unique_sets:
            if req_unique not in unique_col_tuples:
                problems.append(
                    f"Table '{tbl_name}' missing required UNIQUE constraint on {req_unique}"
                )

    # 4. Verify required triggers.
    for trg_name, (expected_tbl, expected_fragment) in EXPECTED_TRIGGERS.items():
        if trg_name not in triggers_sql:
            problems.append(f"Missing required trigger '{trg_name}'")
            continue
        actual_tbl, trg_sql = triggers_sql[trg_name]
        if actual_tbl != expected_tbl:
            problems.append(
                f"Trigger '{trg_name}' attached to '{actual_tbl}' instead of '{expected_tbl}'"
            )
        if expected_fragment not in _collapse_sql(trg_sql):
            problems.append(f"Trigger '{trg_name}' definition has been altered")

    # 5. Verify required foreign keys and ON DELETE behaviors.
    for tbl_name, expected_fks in EXPECTED_FOREIGN_KEYS.items():
        if tbl_name not in tables_sql:
            continue
        fk_rows = conn.execute(f"PRAGMA foreign_key_list({tbl_name})").fetchall()
        actual_fks = {
            (str(r[3]), str(r[2]), str(r[4]), str(r[6]).upper()) for r in fk_rows
        }
        for req_fk in expected_fks:
            if req_fk not in actual_fks:
                problems.append(
                    f"Table '{tbl_name}' missing required foreign key {req_fk}"
                )

    return problems
