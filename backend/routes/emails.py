"""Local email folder routes, Gmail sync, read/star toggles and drafts."""

import base64
import email.utils
import logging
from typing import Any

from flask import Blueprint, jsonify, request
from googleapiclient.errors import HttpError

from backend import config
from backend.gmail_service import get_gmail_service
from backend.payload_validation import (
    PayloadValidationError,
    bounded_bool,
    bounded_string,
    enforce_no_unexpected_body,
    payload_error_response,
    require_json_object,
)
from backend.storage import STORAGE_LOCK, load_emails, save_emails
from backend.templates_engine import extract_template_subject_pattern

logger = logging.getLogger(__name__)
bp = Blueprint("emails", __name__)


@bp.route("/api/emails/sync", methods=["POST"])
def sync_emails():
    """Synchronize up to 50 Gmail messages matching the template subject pattern into emails.json.

    Why network fetching and local merging are separated:
        Fetching up to 50 full Gmail message payloads over HTTPS can take several seconds;
        performing all Gmail API calls before acquiring STORAGE_LOCK keeps local email/campaign
        endpoints responsive and prevents concurrent star/read toggles from being overwritten.
    """
    try:
        enforce_no_unexpected_body(request)
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    service = get_gmail_service()
    if not service:
        return jsonify({"error": "Gmail not connected"}), 401

    try:
        subject_pattern = extract_template_subject_pattern()

        # Search for emails with matching subject
        query = f'subject:"{subject_pattern}"'

        # Get messages
        results = service.users().messages().list(userId="me", q=query, maxResults=50).execute()
        messages = results.get("messages", [])

        new_emails = []
        sent_emails = []

        for msg in messages:
            try:
                message = (
                    service.users()
                    .messages()
                    .get(userId="me", id=msg["id"], format="full")
                    .execute()
                )

                headers = message["payload"].get("headers", [])
                subject = next((h["value"] for h in headers if h["name"] == "Subject"), "")
                sender = next((h["value"] for h in headers if h["name"] == "From"), "")
                date = next((h["value"] for h in headers if h["name"] == "Date"), "")

                # Parse date
                try:
                    parsed_date = email.utils.parsedate_to_datetime(date)
                    formatted_date = parsed_date.strftime("%b %d, %Y") if parsed_date else date
                except (TypeError, ValueError):
                    formatted_date = date

                # Extract plain-text body from multipart or single-part base64url Gmail payload
                body = ""
                if "parts" in message["payload"]:
                    for part in message["payload"]["parts"]:
                        if part["mimeType"] == "text/plain":
                            data = part["body"]["data"]
                            body = base64.urlsafe_b64decode(data).decode("utf-8")
                            break
                elif message["payload"].get("body", {}).get("data"):
                    data = message["payload"]["body"]["data"]
                    body = base64.urlsafe_b64decode(data).decode("utf-8")

                # Determine if it's sent or received using Gmail labels
                label_ids = message.get("labelIds", [])
                is_sent = "SENT" in label_ids

                email_obj = {
                    "id": message["id"],
                    "gmail_id": message["id"],
                    "subject": subject,
                    "sender": sender.split("<")[0].strip() if "<" in sender else sender,
                    "email": sender.split("<")[1].split(">")[0] if "<" in sender else sender,
                    "body": body,
                    "preview": body[:100] + "..." if len(body) > 100 else body,
                    "time": formatted_date,
                    "date": date,
                    "folder": "sent" if is_sent else "inbox",
                    "read": "UNREAD" not in message.get("labelIds", []),
                    "starred": "STARRED" in message.get("labelIds", []),
                    "threadId": message.get("threadId", ""),
                }

                if is_sent:
                    sent_emails.append(email_obj)
                else:
                    new_emails.append(email_obj)

            except Exception as exc:
                logger.warning(
                    "Error processing synced Gmail message %s (%s)",
                    msg.get("id"),
                    type(exc).__name__,
                )
                continue

        # Merge with existing emails atomically under lock (avoid holding lock during
        # Gmail network calls)
        with STORAGE_LOCK:
            emails_data = load_emails()
            existing_ids = {
                e.get("gmail_id")
                for e in emails_data.get("inbox", []) + emails_data.get("sent", [])
            }

            for email_obj in new_emails:
                if email_obj["gmail_id"] not in existing_ids:
                    emails_data.setdefault("inbox", []).append(email_obj)
                    existing_ids.add(email_obj["gmail_id"])

            for email_obj in sent_emails:
                if email_obj["gmail_id"] not in existing_ids:
                    emails_data.setdefault("sent", []).append(email_obj)
                    existing_ids.add(email_obj["gmail_id"])

            save_emails(emails_data)

        return jsonify(
            {
                "success": True,
                "synced": len(new_emails) + len(sent_emails),
                "inbox": len(new_emails),
                "sent": len(sent_emails),
            }
        )

    except HttpError as exc:
        status = getattr(getattr(exc, "resp", None), "status", "unknown")
        logger.warning("Gmail API sync HttpError (status=%s)", status)
        return jsonify({"error": "Gmail API error while synchronizing messages"}), 500
    except Exception as exc:
        logger.error("Unexpected Gmail sync error (%s)", type(exc).__name__)
        return jsonify({"error": "Failed to synchronize emails"}), 500


def _normalize_email_record(item: Any, default_folder: str = "inbox") -> dict[str, Any] | None:
    """Normalize an email or draft dict so required UI fields (folder, sender, preview, read,
    starred) exist.
    """
    if not isinstance(item, dict):
        return None
    normalized = dict(item)
    folder = normalized.get("folder") or default_folder
    normalized["folder"] = folder
    body_text = normalized.get("body") or ""
    normalized["body"] = body_text
    normalized["subject"] = normalized.get("subject") or "(no subject)"
    if not normalized.get("sender"):
        normalized["sender"] = normalized.get("to") or "Draft" if folder == "drafts" else "Unknown"
    if not normalized.get("email"):
        normalized["email"] = normalized.get("to") or ""
    if "preview" not in normalized or normalized.get("preview") is None:
        normalized["preview"] = (body_text[:100] + "...") if len(body_text) > 100 else body_text
    normalized["read"] = bool(normalized.get("read", folder != "inbox"))
    normalized["starred"] = bool(normalized.get("starred", False))
    normalized["time"] = normalized.get("time") or ""
    return normalized


def _email_matches_id(email_obj: dict[str, Any], target_id: Any) -> bool:
    """Compare target_id against both 'id' and 'gmail_id' using string coercion.

    Why string coercion is necessary:
        Campaign sends assign integer millisecond IDs, single sends assign 'sent_<ms>' strings,
        and synced Gmail messages use hexadecimal string IDs; URL route parameters always
        arrive as str.
    """
    target_str = str(target_id)
    item_id = email_obj.get("id")
    gmail_id = email_obj.get("gmail_id")
    return (item_id is not None and str(item_id) == target_str) or (
        gmail_id is not None and str(gmail_id) == target_str
    )


@bp.route("/api/emails", methods=["GET"])
def get_emails():
    """Return normalized local emails filtered by query parameter folder ('inbox', 'sent',
    'drafts', 'starred', 'all').
    """
    folder = (request.args.get("folder") or "inbox").strip().lower()
    emails_data = load_emails()

    if folder in ("starred", "all"):
        combined = []
        seen_keys = set()
        for f_name in ("inbox", "sent", "drafts"):
            for raw_item in emails_data.get(f_name, []):
                norm_item = _normalize_email_record(raw_item, default_folder=f_name)
                if not norm_item:
                    continue
                if folder == "starred" and not norm_item.get("starred"):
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


@bp.route("/api/emails/<email_id>/star", methods=["POST"])
def toggle_star_email(email_id: str):
    """Toggle an email's starred flag in emails.json and best-effort sync Gmail's STARRED label."""
    try:
        enforce_no_unexpected_body(request)
        bounded_string(
            email_id,
            field_name="email_id",
            max_chars=int(config.MAX_PATH_ID_CHARS),
            allow_empty=False,
        )
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    with STORAGE_LOCK:
        emails_data = load_emails()

        # Find email across all folders (string/int safe ID comparison)
        matched_emails = []
        gmail_msg_id = None
        for f in ("inbox", "sent", "drafts"):
            for e in emails_data.get(f, []):
                if isinstance(e, dict) and _email_matches_id(e, email_id):
                    matched_emails.append(e)
                    if not gmail_msg_id and e.get("gmail_id"):
                        gmail_msg_id = e.get("gmail_id")

        if not matched_emails:
            return jsonify({"error": "Email not found"}), 404

        new_starred = not bool(matched_emails[0].get("starred", False))
        for e in matched_emails:
            e["starred"] = new_starred

        save_emails(emails_data)

    # Update in Gmail outside STORAGE_LOCK if connected
    service = get_gmail_service()
    if service and gmail_msg_id:
        try:
            if new_starred:
                service.users().messages().modify(
                    userId="me", id=gmail_msg_id, body={"addLabelIds": ["STARRED"]}
                ).execute()
            else:
                service.users().messages().modify(
                    userId="me", id=gmail_msg_id, body={"removeLabelIds": ["STARRED"]}
                ).execute()
        except Exception:
            pass  # Continue even if Gmail update fails

    return jsonify({"success": True, "starred": new_starred})


@bp.route("/api/emails/<email_id>/read", methods=["POST"])
def toggle_read_email(email_id: str):
    """Explicitly set (via JSON {'read': bool}) or toggle an email's read state and sync
    Gmail's UNREAD label.
    """
    try:
        bounded_string(
            email_id,
            field_name="email_id",
            max_chars=int(config.MAX_PATH_ID_CHARS),
            allow_empty=False,
        )
        payload = require_json_object(
            request,
            max_bytes=int(config.MAX_SMALL_JSON_BYTES),
            allow_empty_body=True,
            allowed_keys={"read"},
        )
        explicit_read: bool | None = None
        if "read" in payload:
            explicit_read = bounded_bool(payload.get("read"), field_name="read")
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    with STORAGE_LOCK:
        emails_data = load_emails()

        matched_emails = []
        gmail_msg_id = None
        for f in ("inbox", "sent", "drafts"):
            for e in emails_data.get(f, []):
                if isinstance(e, dict) and _email_matches_id(e, email_id):
                    matched_emails.append(e)
                    if not gmail_msg_id and e.get("gmail_id"):
                        gmail_msg_id = e.get("gmail_id")

        if not matched_emails:
            return jsonify({"error": "Email not found"}), 404

        if explicit_read is not None:
            new_read = explicit_read
        else:
            new_read = not bool(matched_emails[0].get("read", False))

        for e in matched_emails:
            e["read"] = new_read

        save_emails(emails_data)

    # Sync UNREAD label in Gmail outside STORAGE_LOCK when connected
    service = get_gmail_service()
    if service and gmail_msg_id:
        try:
            if new_read:
                service.users().messages().modify(
                    userId="me", id=gmail_msg_id, body={"removeLabelIds": ["UNREAD"]}
                ).execute()
            else:
                service.users().messages().modify(
                    userId="me", id=gmail_msg_id, body={"addLabelIds": ["UNREAD"]}
                ).execute()
        except Exception:
            pass  # Continue even if Gmail update fails

    return jsonify({"success": True, "read": new_read})


@bp.route("/api/drafts", methods=["GET"])
def get_drafts():
    """Return all saved draft email records from emails.json['drafts']."""
    emails_data = load_emails()
    return jsonify(emails_data.get("drafts", []))


@bp.route("/api/drafts/<draft_id>", methods=["DELETE"])
def delete_draft(draft_id: str):
    """Remove a draft email record matching draft_id from emails.json['drafts'] under
    STORAGE_LOCK.
    """
    try:
        enforce_no_unexpected_body(request)
        bounded_string(
            draft_id,
            field_name="draft_id",
            max_chars=int(config.MAX_PATH_ID_CHARS),
            allow_empty=False,
        )
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    with STORAGE_LOCK:
        emails_data = load_emails()
        drafts = emails_data.get("drafts", [])
        emails_data["drafts"] = [d for d in drafts if str(d.get("id")) != str(draft_id)]
        save_emails(emails_data)
    return jsonify({"success": True})
