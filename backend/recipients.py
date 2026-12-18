"""Recipient normalization: header alias mapping, header-security validation, and
case-insensitive de-duplication with non-destructive backfilling.
"""

from typing import Any

from backend import config
from backend.email_security import (
    HeaderValidationError,
    reject_forbidden_header_chars,
    validate_email_address,
    validate_header_text,
)
from backend.helpers import (
    _clean_cell_value,
    _normalize_header,
)


def _normalize_recipient_entry(
    entry: Any,
    *,
    strict_email: bool = False,
) -> dict[str, str] | None:
    """Normalize a raw dict row or plain email string into canonical recipient fields.

    Canonical output keys: 'email', 'name', 'company', 'position', 'industry', 'location'.
    Combines 'first name' + 'last name' automatically when a single full-name column is absent.

    Security behavior:
        - Always raises HeaderValidationError if any email or metadata field contains CR/LF,
          NUL, or forbidden control characters (never silently strips line breaks).
        - When strict_email=True, raises HeaderValidationError on malformed email addresses;
          when strict_email=False (e.g., spreadsheet rows with blank cells), skips empty/non-email
          rows that contain no control-character injection.
    """
    if isinstance(entry, dict):
        normalized_map = {}
        for k, v in entry.items():
            norm_k = _normalize_header(k)
            cleaned_v = _clean_cell_value(v)
            if cleaned_v:
                reject_forbidden_header_chars(
                    cleaned_v,
                    field_name=f"Recipient field '{norm_k or 'value'}'",
                )
            if norm_k and cleaned_v and norm_k not in normalized_map:
                normalized_map[norm_k] = cleaned_v

        if not normalized_map:
            if strict_email:
                raise HeaderValidationError("Recipient email is required")
            return None

        def pick(field: str) -> str:
            for alias in config.RECIPIENT_HEADER_ALIASES[field]:
                if normalized_map.get(alias):
                    return normalized_map[alias]
            return ""

        raw_email = pick("email")
        if not raw_email:
            if strict_email:
                raise HeaderValidationError("Recipient email is required")
            return None

        try:
            email_addr = validate_email_address(raw_email, field_name="Recipient email")
        except HeaderValidationError:
            if strict_email:
                raise
            return None

        name_val = pick("name")
        if not name_val:
            first = normalized_map.get("first name", "")
            last = normalized_map.get("last name", "")
            name_val = " ".join(part for part in (first, last) if part)

        return {
            "email": email_addr,
            "name": validate_header_text(name_val, field_name="Recipient name"),
            "company": validate_header_text(pick("company"), field_name="Recipient company"),
            "position": validate_header_text(pick("position"), field_name="Recipient position"),
            "industry": validate_header_text(pick("industry"), field_name="Recipient industry"),
            "location": validate_header_text(pick("location"), field_name="Recipient location"),
        }

    if isinstance(entry, str):
        reject_forbidden_header_chars(entry, field_name="Recipient email")
        email_candidate = _clean_cell_value(entry)
        if not email_candidate:
            if strict_email:
                raise HeaderValidationError("Recipient email is required")
            return None
        try:
            email_addr = validate_email_address(email_candidate, field_name="Recipient email")
        except HeaderValidationError:
            if strict_email:
                raise
            return None
        return {
            "email": email_addr,
            "name": "",
            "company": "",
            "position": "",
            "industry": "",
            "location": "",
        }

    if strict_email:
        raise HeaderValidationError("Invalid recipient entry format")
    return None


def _normalize_recipients_list(
    raw_recipients: Any,
    *,
    strict_email: bool = False,
) -> list[dict[str, str]]:
    """Normalize and case-insensitively deduplicate recipients while backfilling blank fields.

    Why non-destructive backfilling is used:
        When a user enters a manual email line and later uploads a CSV containing rich metadata
        for that same address (or vice versa), backfilling empty fields preserves first-seen
        ordering without losing company/role personalization data.
    """
    if not isinstance(raw_recipients, list):
        if strict_email:
            raise HeaderValidationError("Recipients must be a list")
        return []

    by_email = {}
    ordered_keys = []
    for item in raw_recipients:
        if isinstance(item, str) and not item.strip(" \t") and "\r" not in item and "\n" not in item:
            continue
        parsed = _normalize_recipient_entry(item, strict_email=strict_email)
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
