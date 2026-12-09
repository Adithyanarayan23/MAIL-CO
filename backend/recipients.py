"""Recipient normalization: header alias mapping, sanitization and
case-insensitive de-duplication with non-destructive backfilling.
"""

from typing import Any

from backend import config
from backend.helpers import (
    _clean_cell_value,
    _is_valid_recipient_email,
    _normalize_header,
    _sanitize_header_text,
)


def _normalize_recipient_entry(entry: Any) -> dict[str, str] | None:
    """Normalize a raw dict row or plain email string into canonical recipient fields, or
    None if invalid.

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
            for alias in config.RECIPIENT_HEADER_ALIASES[field]:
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
