"""Compose routes: one-off email sending and attachment uploads."""

import os
import smtplib
import time
from datetime import datetime
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from flask import Blueprint, jsonify, request
from werkzeug.utils import secure_filename

from backend import config
from backend.storage import STORAGE_LOCK, load_emails, save_emails

bp = Blueprint("compose", __name__)


@bp.route("/api/email/send", methods=["POST"])
def send_single_email():
    """Send a single multipart/form-data email from the compose modal with optional file uploads.

    Validates CR/LF injection on To/Subject, transmits via SMTP SSL outside STORAGE_LOCK,
    and prepends the sent email record to emails.json['sent'].
    """
    try:
        sender_email, app_password, sender_name = config._get_smtp_credentials(
            default_sender_name="MAIL-CO User"
        )

        if not sender_email or not app_password:
            return jsonify({"error": "Email credentials not configured in .env"}), 400

        data = request.form
        to_email = (data.get("to") or "").strip()
        subject = (data.get("subject") or "").strip()
        body = data.get("body") or ""

        if not to_email or not subject:
            return jsonify({"error": "Recipient and Subject are required"}), 400

        # Reject CR/LF characters to prevent arbitrary SMTP header injection
        if (
            "@" not in to_email
            or any(ch in to_email for ch in ("\r", "\n"))
            or any(ch in subject for ch in ("\r", "\n"))
        ):
            return jsonify({"error": "Invalid recipient email or subject"}), 400

        # Create message
        msg = MIMEMultipart()
        msg["From"] = f"{sender_name} <{sender_email}>"
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        # Handle file attachments
        if "files" in request.files:
            files = request.files.getlist("files")
            for file in files:
                if file and file.filename:
                    filename = secure_filename(file.filename)
                    if not filename:
                        continue
                    part = MIMEBase("application", "octet-stream")
                    part.set_payload(file.read())
                    encoders.encode_base64(part)
                    part.add_header(
                        "Content-Disposition",
                        f'attachment; filename="{filename}"',
                    )
                    msg.attach(part)

        # Send email via SMTP outside STORAGE_LOCK so slow network I/O never blocks storage readers
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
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
                "body": body,
            }
            emails_data.setdefault("sent", []).insert(0, new_email)
            save_emails(emails_data)

        return jsonify({"success": True, "message": "Email sent successfully"})

    except Exception as e:
        return jsonify({"error": f"Failed to send email: {str(e)}"}), 500


@bp.route("/api/compose/send", methods=["POST"])
def send_composed_email():
    """Send a JSON-payload compose email referencing pre-uploaded attachment paths.

    Enforces directory containment on attachment paths (must reside inside UPLOAD_FOLDER
    or RESUME_FOLDER) to prevent arbitrary local file exfiltration, and saves failed sends
    into emails.json['drafts'] for recovery.
    """
    data = request.json or {}
    to = data.get("to", "")
    subject = data.get("subject", "")
    body = data.get("body", "")
    attachments = data.get("attachments", [])  # Array of file paths

    if not to or not subject:
        return jsonify({"error": "To and Subject are required"}), 400

    sender_email, app_password, sender_name = config._get_smtp_credentials()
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
            allowed_dirs = (
                os.path.abspath(config.UPLOAD_FOLDER),
                os.path.abspath(config.RESUME_FOLDER),
            )
            if not any(resolved_path.startswith(d + os.sep) for d in allowed_dirs):
                return jsonify({"error": "Invalid attachment path"}), 400
            if os.path.exists(resolved_path) and os.path.isfile(resolved_path):
                with open(resolved_path, "rb") as f:
                    part = MIMEBase("application", "octet-stream")
                    part.set_payload(f.read())
                encoders.encode_base64(part)
                part.add_header(
                    "Content-Disposition", f'attachment; filename="{Path(resolved_path).name}"'
                )
                msg.attach(part)

        # Send email (outside STORAGE_LOCK)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender_email, app_password)
            server.sendmail(sender_email, to, msg.as_string())

        # Save to sent folder atomically
        with STORAGE_LOCK:
            emails_data = load_emails()
            sent_email = {
                "id": int(time.time() * 1000),
                "subject": subject,
                "sender": sender_name,
                "email": to,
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

    except Exception as e:
        # Save to drafts on failure atomically
        with STORAGE_LOCK:
            emails_data = load_emails()
            draft = {
                "id": int(time.time() * 1000),
                "subject": subject,
                "to": to,
                "body": body,
                "attachments": attachments,
                "time": datetime.now().strftime("%b %d, %Y"),
                "folder": "drafts",
                "error": str(e),
            }
            emails_data.setdefault("drafts", []).insert(0, draft)
            save_emails(emails_data)

        return jsonify({"error": f"Failed to send email: {str(e)}"}), 500


@bp.route("/api/compose/upload", methods=["POST"])
def upload_compose_attachment():
    """Upload and sanitize an attachment file for the JSON compose endpoint into UPLOAD_FOLDER."""
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    if not file or not file.filename or file.filename.strip() == "":
        return jsonify({"error": "No file selected"}), 400

    try:
        filename = secure_filename(file.filename)
        if not filename:
            return jsonify({"error": "Invalid filename"}), 400
        filepath = os.path.join(config.UPLOAD_FOLDER, f"compose_{int(time.time())}_{filename}")
        file.save(filepath)

        return jsonify({"success": True, "filepath": filepath, "filename": filename})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
