"""Shared validation and formatting helpers: UTC timestamps, IANA timezones,
spreadsheet cell cleaning, header-injection sanitization and email validation.
"""

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd

from backend.email_security import (
    EmailValidationError,
    validate_email_address,
    validate_header_text,
)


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
    Never echoes caller-supplied `tz_name` in error messages.
    """
    if not isinstance(tz_name, str):
        raise ValueError("scheduledTimezone must be a valid timezone string")
    cleaned = tz_name.strip()
    if (
        not cleaned
        or cleaned.startswith("/")
        or cleaned.startswith("\\")
        or ".." in cleaned
        or "\\" in cleaned
    ):
        raise ValueError("Invalid timezone identifier")
    if cleaned.upper() == "UTC":
        return "UTC"
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError, OSError):
        raise ValueError("Invalid timezone identifier")
    return cleaned


def _parse_aware_utc_timestamp(
    raw_value: Any, field_name: str = "scheduledAt"
) -> tuple[datetime, datetime]:
    """Parse an ISO-8601 timestamp requiring both date/time and an explicit UTC offset or 'Z'.

    Returns:
        Tuple of (utc_normalized_datetime, original_offset_aware_datetime).

    Raises:
        ValueError: If raw_value is missing, date-only, malformed, or timezone-naive
        (without echoing raw_value).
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
        raise ValueError(f"Invalid ISO-8601 timestamp for {field_name}")

    if parsed_dt.tzinfo is None or parsed_dt.utcoffset() is None:
        raise ValueError(
            f"{field_name} must be timezone-aware (include explicit UTC offset or 'Z')"
        )

    return parsed_dt.astimezone(timezone.utc), parsed_dt


def _format_file_size(file_size: int) -> str:
    """Format a raw byte count into a human-readable B, KB, or MB string."""
    if file_size < 1024:
        return f"{file_size} B"
    if file_size < 1024 * 1024:
        return f"{file_size / 1024:.1f} KB"
    return f"{file_size / (1024 * 1024):.2f} MB"


def _clean_cell_value(val: Any) -> str:
    """Convert a spreadsheet cell or JSON field into a string trimmed of outer spaces/tabs.

    Preserves internal or trailing CR/LF characters so downstream header validators reject
    line-break injection payloads explicitly instead of silently stripping them.
    """
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except Exception:
        pass
    return str(val).strip(" \t")


def _sanitize_header_text(val: Any) -> str:
    """Validate single-line header text, rejecting CR/LF or control characters with ValueError.

    Tightened from silent line-break replacement so header injection attempts fail closed.
    """
    if val is None:
        return ""
    return validate_header_text(str(val), field_name="Header")


def _normalize_header(col_name: Any) -> str:
    """Normalize a spreadsheet column header by trimming, lowercasing, and collapsing inner
    whitespace.
    """
    if col_name is None:
        return ""
    return " ".join(str(col_name).strip().lower().split())


def _is_valid_recipient_email(email_addr: str) -> bool:
    """Validate single bare RFC 5321/5322 email structure and reject CR/LF/control injection."""
    try:
        validate_email_address(email_addr, field_name="Recipient email")
        return True
    except EmailValidationError:
        return False
