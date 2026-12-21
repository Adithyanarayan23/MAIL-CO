"""Campaign send pipeline (execute_campaign_send).

Shared by the manual Send Now route and the background scheduler. SMTP work happens
outside STORAGE_LOCK; cancellation is checked cooperatively between recipients.
"""

import copy
import logging
import os
import random
import time
import uuid
from datetime import datetime
from typing import Any

from jinja2 import TemplateError

from backend import config
from backend.campaigns.service import (
    _recompute_campaign_delivery_stats,
    _upsert_campaign_recipient_record,
)
from backend.email_security import (
    EmailValidationError,
    HeaderValidationError,
    build_validated_from_header,
    prepare_path_attachments,
    render_validated_campaign_template,
)
from backend.helpers import (
    _clean_cell_value,
    _format_utc_iso,
    _normalize_header,
    _parse_aware_utc_timestamp,
    _utc_now,
    _validate_timezone_identifier,
)
from backend.mailer import send_email_smtp
from backend.recipients import _normalize_recipient_entry
from backend.resume import _get_active_resume_path
from backend.storage import STORAGE_LOCK, load_campaigns, load_emails, save_campaigns, save_emails
from backend.templates_engine import compile_validated_template

logger = logging.getLogger(__name__)


def _escape_control_chars_for_label(raw_label: str) -> str:
    """Escape control characters in an invalid recipient key so it cannot collide with a valid
    address, collapse to empty on .strip(), or persist raw CR/LF/NUL into campaigns.json.
    """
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


def _extract_raw_recipient_label(raw_rec: Any, index: int) -> str:
    """Derive a non-empty, control-escaped recipient key for error logging when raw_rec fails."""
    fallback = f"<invalid-recipient-{index + 1}>"
    if isinstance(raw_rec, dict):
        normalized_keys = {_normalize_header(k): v for k, v in raw_rec.items()}
        for alias in config.RECIPIENT_HEADER_ALIASES["email"]:
            candidate = _clean_cell_value(normalized_keys.get(alias))
            if candidate:
                escaped = _escape_control_chars_for_label(candidate)
                return escaped or fallback
    elif isinstance(raw_rec, str):
        candidate = _clean_cell_value(raw_rec)
        if candidate:
            escaped = _escape_control_chars_for_label(candidate)
            return escaped or fallback
    return fallback


def execute_campaign_send(
    campaign_id: int,
    _claim_token: str | None = None,
    _execution_source: str = "manual",
) -> tuple[dict[str, Any], int]:
    """Shared 3-phase campaign execution pipeline for immediate Send Now and scheduled runs.

    Architecture & Concurrency Design:
        - Phase 1 (under STORAGE_LOCK): Validates claim ownership, cancellation flags, SMTP
          credentials and From header safety, Jinja2 template syntax, active PDF resume
          containment/size (when attachResume=True), and recipient work items; transitions
          status to 'sending' and persists immediately.
        - Phase 2 (outside STORAGE_LOCK): Validates per-recipient email/template variables and
          final rendered Subject header immediately before sending via SMTP, marking any
          rejected recipient 'failed' with a validation reason while continuing the campaign.
          Checks cooperative cancelRequested flags between recipients and sleeps throttle
          intervals without holding STORAGE_LOCK.
        - Phase 3 (under STORAGE_LOCK): Clears claimToken, recomputes canonical delivery counts,
          and persists terminal status ('cancelled', 'failed', or 'completed').
    """
    sender_email, app_password, sender_name = config._get_smtp_credentials()
    template_path = config.EMAIL_TEMPLATE_FILE

    # Phase 1: Atomically validate preflight requirements and claim campaign under
    # STORAGE_LOCK (no network I/O)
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
            """Persist preflight error details and mark scheduled runs 'failed' to
            prevent retry storms.
            """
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
                return _fail_preflight(
                    f"Invalid scheduling metadata: {exc}", 400, force_failed_status=True
                )

        if not sender_email or not app_password:
            return _fail_preflight("Email credentials not configured", 500)

        try:
            build_validated_from_header(sender_name, sender_email)
        except EmailValidationError as exc:
            return _fail_preflight(str(exc), 400)

        if not os.path.isfile(template_path):
            return _fail_preflight("Email template not found", 500)

        try:
            with open(template_path, "r", encoding="utf-8") as f:
                raw_template = f.read()
            if not raw_template or not raw_template.strip():
                return _fail_preflight("Email template is empty", 500)
            template = compile_validated_template(raw_template)
        except (OSError, TemplateError, RecursionError) as exc:
            logger.warning("Failed to compile email template (%s)", type(exc).__name__)
            return _fail_preflight("Invalid or unreadable email template", 500)

        attach_resume_enabled = bool(campaign.get("attachResume", False))
        resume_path = None
        if attach_resume_enabled:
            resume_path = _get_active_resume_path()
            if not resume_path:
                err_msg = (
                    "Resume attachment is enabled for this campaign, "
                    "but no resume is currently uploaded. "
                    "Please upload a PDF resume in Profile & Resume first."
                )
                return _fail_preflight(err_msg, 400)
            try:
                prepare_path_attachments(
                    [resume_path],
                    allowed_roots=(config.RESUME_FOLDER,),
                )
            except EmailValidationError as exc:
                return _fail_preflight(str(exc), 400)

        # Build deduplicated recipient work items while preserving invalid entries so they are
        # explicitly marked 'failed' with a reason during Phase 2 rather than silently dropped.
        raw_recipients_list = campaign.get("recipients")
        if not isinstance(raw_recipients_list, list):
            raw_recipients_list = []

        work_items: list[dict[str, Any]] = []
        seen_recipient_keys: set[str] = set()
        for raw_idx, raw_rec in enumerate(raw_recipients_list):
            if (
                isinstance(raw_rec, str)
                and not raw_rec.strip(" \t")
                and "\r" not in raw_rec
                and "\n" not in raw_rec
                and "\x00" not in raw_rec
            ):
                continue
            try:
                # Preserve send compatibility for pre-existing saved campaigns whose recipient
                # metadata exceeded the tighter Step 1.3 creation caps while still enforcing
                # strict email syntax and CR/LF/control-character rejection.
                parsed = _normalize_recipient_entry(
                    raw_rec,
                    strict_email=True,
                    enforce_length_limits=False,
                )
                if not parsed:
                    continue
                key = parsed["email"].lower()
                if key not in seen_recipient_keys:
                    seen_recipient_keys.add(key)
                    work_items.append(
                        {
                            "recipient_key": parsed["email"],
                            "dedup_key": key,
                            "parsed": parsed,
                            "validation_error": None,
                        }
                    )
            except EmailValidationError as exc:
                label = _extract_raw_recipient_label(raw_rec, raw_idx)
                key = label.strip().lower() or f"<invalid-recipient-{raw_idx + 1}>"
                if key not in seen_recipient_keys:
                    seen_recipient_keys.add(key)
                    work_items.append(
                        {
                            "recipient_key": label,
                            "dedup_key": key,
                            "parsed": None,
                            "validation_error": str(exc),
                        }
                    )

        if not work_items:
            return _fail_preflight(
                "Campaign has no valid recipients to send", 400, force_failed_status=True
            )

        # Skip recipients already recorded as 'sent' so retries only target failed/unsent addresses
        already_sent_keys = {
            (rec.get("recipient") or "").strip().lower()
            for rec in campaign.get("emails", [])
            if isinstance(rec, dict) and rec.get("status") == "sent" and rec.get("recipient")
        }
        pending_recipients = [
            item for item in work_items if item["dedup_key"] not in already_sent_keys
        ]
        skipped_count = len(work_items) - len(pending_recipients)

        if not pending_recipients:
            total_sent, total_failed = _recompute_campaign_delivery_stats(
                campaign, len(work_items)
            )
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
        _recompute_campaign_delivery_stats(campaign, len(work_items))
        save_campaigns(campaigns)

    # Phase 2: Execute SMTP sends OUTSIDE STORAGE_LOCK so locks are never held across network/sleep
    newly_sent_count = 0
    last_error_msg = None
    stopped_by_cancel = False
    had_validation_failure = False
    had_transport_failure = False

    for idx, work_item in enumerate(pending_recipients):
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

        recipient_label = work_item["recipient_key"]

        try:
            if work_item["validation_error"] is not None:
                raise HeaderValidationError(work_item["validation_error"])

            parsed_recipient = work_item["parsed"]
            email_addr = parsed_recipient["email"]
            recipient_label = email_addr

            name = parsed_recipient["name"]
            company = parsed_recipient["company"]
            position = parsed_recipient["position"]
            industry = parsed_recipient["industry"]
            location = parsed_recipient["location"]

            # Only populate non-empty recipient keys so Jinja2 `default('...', true)` fallbacks
            # trigger cleanly without leaking email usernames into greetings or company names.
            context: dict[str, Any] = {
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

            subject, body = render_validated_campaign_template(
                raw_template,
                template,
                context,
                max_subject_length=998,
            )

            send_email_smtp(
                email_addr,
                subject,
                body,
                resume_path,
                max_subject_length=998,
            )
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
                    _recompute_campaign_delivery_stats(target_campaign, len(work_items))
                    cancel_requested_during_send = bool(
                        target_campaign.get("cancelRequested")
                        or target_campaign.get("status") == "cancelled"
                    )
                    save_campaigns(campaigns)

                emails_data = load_emails()
                sent_list = emails_data.setdefault("sent", [])
                sent_email = {
                    "id": int(time.time() * 1000) + len(sent_list) + 1,
                    "subject": subject,
                    "sender": sender_name,
                    "email": email_addr,
                    "body": body,
                    "preview": body[:100] + "..." if len(body) > 100 else body,
                    "time": datetime.now().strftime("%b %d, %Y"),
                    "date": datetime.now().isoformat(),
                    "folder": "sent",
                    "read": True,
                    "starred": False,
                    "campaign_id": campaign_id,
                }
                sent_list.insert(0, sent_email)
                save_emails(emails_data)

            if idx < len(pending_recipients) - 1:
                # Break before sleeping if cancellation arrived while SMTP was in flight
                if cancel_requested_during_send:
                    stopped_by_cancel = True
                    break
                # Throttle only when additional pending recipients remain (outside STORAGE_LOCK)
                wait = random.uniform(config.DELAY_SECONDS_MIN, config.DELAY_SECONDS_MAX)
                time.sleep(wait)

        except Exception as exc:
            if isinstance(exc, EmailValidationError):
                had_validation_failure = True
                last_error_msg = str(exc)
            elif isinstance(exc, TemplateError):
                had_transport_failure = True
                logger.warning(
                    "Campaign %s template render error (%s)", campaign_id, type(exc).__name__
                )
                last_error_msg = "Email template rendering failed for recipient"
            else:
                had_transport_failure = True
                logger.warning(
                    "Campaign %s SMTP delivery error (%s)", campaign_id, type(exc).__name__
                )
                last_error_msg = "SMTP delivery failed"

            cancel_requested_during_error = False
            with STORAGE_LOCK:
                campaigns = load_campaigns()
                target_campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
                if target_campaign is not None:
                    _upsert_campaign_recipient_record(
                        target_campaign,
                        recipient_label,
                        status="failed",
                        error_msg=last_error_msg,
                    )
                    _recompute_campaign_delivery_stats(target_campaign, len(work_items))
                    cancel_requested_during_error = bool(
                        target_campaign.get("cancelRequested")
                        or target_campaign.get("status") == "cancelled"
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
        total_sent, total_failed = _recompute_campaign_delivery_stats(
            target_campaign, len(work_items)
        )
        target_campaign["resumeAttached"] = bool(resume_path) if total_sent > 0 else False

        is_cancelled = stopped_by_cancel or (
            (target_campaign.get("cancelRequested") or target_campaign.get("status") == "cancelled")
            and (total_sent + total_failed) < len(work_items)
        )

        if is_cancelled:
            target_campaign["status"] = "cancelled"
            target_campaign["cancelledAt"] = target_campaign.get("cancelledAt") or _format_utc_iso(
                _utc_now()
            )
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
            failure_http_status = 400 if (had_validation_failure and not had_transport_failure) else 500
            return {
                "success": False,
                "error": target_campaign["lastError"],
                "sent": 0,
                "skipped": skipped_count,
                "failed": total_failed,
                "resumeAttached": False,
                "campaign": copy.deepcopy(target_campaign),
            }, failure_http_status

        target_campaign["status"] = "completed"
        target_campaign["completedAt"] = datetime.now().isoformat()
        if total_failed > 0:
            target_campaign["partialFailure"] = True
            target_campaign["lastError"] = (
                f"Partial failure: {total_failed} of {len(work_items)} recipient(s) failed. "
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
