"""Campaign record helpers: per-recipient delivery records and
aggregate delivery statistics.
"""

import time
from datetime import datetime
from typing import Any


def _upsert_campaign_recipient_record(
    campaign: dict[str, Any],
    recipient_email: str,
    status: str,
    resume_attached: bool = False,
    error_msg: str | None = None,
) -> dict[str, Any]:
    """Insert or update a recipient's delivery record without duplicating rows or overwriting
    'sent'.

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
    """Recompute stats['sent'] and stats['failed'] from unique recipient outcomes in
    campaign['emails'].
    """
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

    stats = campaign.setdefault(
        "stats", {"total": 0, "sent": 0, "failed": 0, "opened": 0, "replied": 0}
    )
    if total_valid_count is not None:
        stats["total"] = total_valid_count
    stats["sent"] = len(sent_keys)
    stats["failed"] = len(failed_keys)
    return len(sent_keys), len(failed_keys)
