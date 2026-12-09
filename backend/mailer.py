"""Outbound SMTP delivery over Gmail SMTP SSL (port 465)."""

import os
import smtplib
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from backend import config
from backend.helpers import _sanitize_header_text


def send_email_smtp(
    receiver_email: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
) -> None:
    """Send a single plain-text email (with optional file attachment) over Gmail SMTP SSL.

    Raises:
        RuntimeError: If SENDER_EMAIL or APP_PASSWORD is not configured.
        FileNotFoundError: If attachment_path is specified but missing on disk.
        smtplib.SMTPException / OSError: On authentication or network transport failure.
    """
    sender_email, app_password, sender_name = config._get_smtp_credentials()
    if not sender_email or not app_password:
        raise RuntimeError("Email credentials not configured")

    msg = MIMEMultipart()
    msg["From"] = f"{sender_name} <{sender_email}>"
    msg["To"] = receiver_email
    msg["Subject"] = _sanitize_header_text(subject)
    msg.attach(MIMEText(body, "plain"))

    if attachment_path is not None:
        if not os.path.isfile(attachment_path):
            raise FileNotFoundError("Requested attachment file was not found")
        with open(attachment_path, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header(
            "Content-Disposition", f'attachment; filename="{Path(attachment_path).name}"'
        )
        msg.attach(part)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(sender_email, app_password)
        server.sendmail(sender_email, receiver_email, msg.as_string())
