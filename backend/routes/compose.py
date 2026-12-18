"""Compose routes: one-off email sending and attachment uploads."""

import logging
import time
from datetime import datetime

from flask import Blueprint, jsonify, request

from backend import config
from backend.email_security import (
    EmailValidationError,
    build_validated_email_message,
    is_blank_without_control_chars,
    prepare_path_attachments,
    prepare_stream_attachments,
    store_unique_uploaded_attachment,
)
from backend.mailer import deliver_validated_email_message
from backend.storage import STORAGE_LOCK, load_emails, save_emails

logger = logging.getLogger(__name__)
bp = Blueprint("compose", __name__)


@bp.route("/api/email/send", methods=["POST"])
def send_single_email():
    """Send a single multipart/form-data email from the compose modal with optional file uploads.

    Validates From/To/Subject headers and uploaded attachments via backend.email_security,
    transmits via SMTP SSL outside STORAGE_LOCK, and prepends the sent record to emails.json.
    """
    sender_email, app_password, sender_name = config._get_smtp_credentials(
        default_sender_name="MAIL-CO User"
    )
    if not sender_email or not app_password:
        return jsonify({"error": "Email credentials not configured in .env"}), 400

    data = request.form
    if "files" in data:
        # Reject malformed multipart file headers that Werkzeug demoted from request.files
        # into request.form so an email is never silently sent without its attachment.
        return jsonify({"error": "Invalid attachment upload payload"}), 400
    raw_to = data.get("to")
    raw_subject = data.get("subject")
    body = data.get("body") or ""

    if is_blank_without_control_chars(raw_to) or is_blank_without_control_chars(raw_subject):
        return jsonify({"error": "Recipient and Subject are required"}), 400

    try:
        uploaded_files = request.files.getlist("files") if "files" in request.files else []
        prepared_attachments = prepare_stream_attachments(uploaded_files)
        msg, clean_sender_email, clean_to = build_validated_email_message(
            sender_name=sender_name,
            sender_email=sender_email,
            recipient_email=raw_to,
            subject=raw_subject,
            body=body,
            attachments=prepared_attachments,
            require_non_empty_subject=True,
        )
    except EmailValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    clean_subject = str(msg["Subject"])

    try:
        # Send email via SMTP outside STORAGE_LOCK so slow network I/O never blocks storage readers
        deliver_validated_email_message(
            msg,
            sender_email=clean_sender_email,
            app_password=app_password,
            recipient_email=clean_to,
        )

        # Save to local storage (emails.json) atomically under lock
        with STORAGE_LOCK:
            emails_data = load_emails()
            new_email = {
                "id": f"sent_{int(time.time() * 1000)}",
                "sender": "Me",
                "email": clean_to,
                "subject": clean_subject,
                "preview": body[:50] + "..." if len(body) > 50 else body,
                "time": datetime.now().strftime("%I:%M %p"),
                "date": datetime.now().isoformat(),
                "read": True,
                "starred": False,
                "folder": "sent",
                "body": body,
            }
            emails_data.setdefault("sent", []).insert(0, new_email)
            save_emails(emails_data)

        return jsonify({"success": True, "message": "Email sent successfully"})
    except Exception as exc:
        logger.error("Failed to send single email (%s)", type(exc).__name__)
        return jsonify({"error": "Failed to send email due to a mail delivery error"}), 500


@bp.route("/api/compose/send", methods=["POST"])
def send_composed_email():
    """Send a JSON-payload compose email referencing pre-uploaded attachment paths.

    Uses the centralized email_security validator and builder:
        - Enforces realpath containment inside UPLOAD_FOLDER or RESUME_FOLDER (blocking symlinks).
        - Rejects missing, oversized, or non-allowlisted attachments with HTTP 400.
        - Validates From, To, Subject, and attachment filename headers before SMTP transmission.
        - Saves failed SMTP deliveries into emails.json['drafts'] without leaking raw exceptions.
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON request body"}), 400

    raw_to = data.get("to")
    raw_subject = data.get("subject")
    body = data.get("body") if data.get("body") is not None else ""
    attachments = data.get("attachments", [])

    if not isinstance(body, str):
        return jsonify({"error": "Email body must be a string"}), 400

    if (
        not isinstance(raw_to, str)
        or not isinstance(raw_subject, str)
        or is_blank_without_control_chars(raw_to)
        or is_blank_without_control_chars(raw_subject)
    ):
        return jsonify({"error": "To and Subject are required"}), 400

    sender_email, app_password, sender_name = config._get_smtp_credentials()
    if not sender_email or not app_password:
        return jsonify({"error": "Email credentials not configured"}), 500

    try:
        prepared_attachments = prepare_path_attachments(
            attachments,
            allowed_roots=(config.UPLOAD_FOLDER, config.RESUME_FOLDER),
        )
        msg, clean_sender_email, clean_to = build_validated_email_message(
            sender_name=sender_name,
            sender_email=sender_email,
            recipient_email=raw_to,
            subject=raw_subject,
            body=body,
            attachments=prepared_attachments,
            require_non_empty_subject=True,
        )
    except EmailValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    clean_subject = str(msg["Subject"])

    try:
        deliver_validated_email_message(
            msg,
            sender_email=clean_sender_email,
            app_password=app_password,
            recipient_email=clean_to,
        )

        with STORAGE_LOCK:
            emails_data = load_emails()
            sent_email = {
                "id": int(time.time() * 1000),
                "subject": clean_subject,
                "sender": sender_name,
                "email": clean_to,
                "body": body,
                "preview": body[:100] + "..." if len(body) > 100 else body,
                "time": datetime.now().strftime("%b %d, %Y"),
                "date": datetime.now().isoformat(),
                "folder": "sent",
                "read": True,
                "starred": False,
            }
            emails_data.setdefault("sent", []).insert(0, sent_email)
            save_emails(emails_data)

        return jsonify({"success": True, "message": "Email sent successfully"})
    except Exception as exc:
        logger.error("Failed to send composed email (%s)", type(exc).__name__)
        with STORAGE_LOCK:
            emails_data = load_emails()
            draft = {
                "id": int(time.time() * 1000),
                "subject": clean_subject,
                "to": clean_to,
                "body": body,
                "attachments": attachments,
                "time": datetime.now().strftime("%b %d, %Y"),
                "folder": "drafts",
                "error": "SMTP delivery failed",
            }
            emails_data.setdefault("drafts", []).insert(0, draft)
            save_emails(emails_data)

        return jsonify({"error": "Failed to send email due to a mail delivery error"}), 500


@bp.route("/api/compose/upload", methods=["POST"])
def upload_compose_attachment():
    """Validate and save an attachment for the JSON compose endpoint with a unique readable name."""
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    if not file or is_blank_without_control_chars(file.filename):
        return jsonify({"error": "No file selected"}), 400

    try:
        filepath, display_name = store_unique_uploaded_attachment(file)
        return jsonify({"success": True, "filepath": filepath, "filename": display_name})
    except EmailValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.error("Failed to store compose attachment (%s)", type(exc).__name__)
        return jsonify({"error": "Failed to upload attachment"}), 500
