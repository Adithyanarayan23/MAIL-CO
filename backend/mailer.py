"""Outbound SMTP delivery over Gmail SMTP SSL (port 465)."""

import smtplib
from email.message import EmailMessage

from backend import config
from backend.email_security import (
    PreparedAttachment,
    build_validated_email_message,
    prepare_path_attachments,
)


def deliver_validated_email_message(
    msg: EmailMessage,
    *,
    sender_email: str,
    app_password: str,
    recipient_email: str,
) -> None:
    """Transmit a pre-validated EmailMessage over Gmail SMTP SSL (port 465)."""
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(sender_email, app_password)
        server.sendmail(sender_email, recipient_email, msg.as_string())


def send_email_smtp(
    receiver_email: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
    *,
    attachments: list[PreparedAttachment] | None = None,
    default_sender_name: str = "Adithya Narayan",
    max_subject_length: int | None = None,
) -> None:
    """Validate headers/attachments, build an EmailMessage(policy=SMTP), and send via Gmail SSL.

    Raises:
        RuntimeError: If SENDER_EMAIL or APP_PASSWORD is not configured.
        EmailValidationError: If From, To, Subject, body, or attachment validation fails
            (including AttachmentNotFoundError / FileNotFoundError when attachment_path is missing).
        smtplib.SMTPException / OSError: On authentication or network transport failure.
    """
    sender_email, app_password, sender_name = config._get_smtp_credentials(
        default_sender_name=default_sender_name
    )
    if not sender_email or not app_password:
        raise RuntimeError("Email credentials not configured")

    resolved_attachments: list[PreparedAttachment] = list(attachments or [])
    if attachment_path is not None:
        resolved_attachments.extend(
            prepare_path_attachments(
                [attachment_path],
                allowed_roots=(config.RESUME_FOLDER, config.UPLOAD_FOLDER),
            )
        )

    msg, clean_sender_email, clean_to = build_validated_email_message(
        sender_name=sender_name,
        sender_email=sender_email,
        recipient_email=receiver_email,
        subject=subject,
        body=body,
        attachments=resolved_attachments,
        require_non_empty_subject=False,
        max_subject_length=max_subject_length,
    )

    deliver_validated_email_message(
        msg,
        sender_email=clean_sender_email,
        app_password=app_password,
        recipient_email=clean_to,
    )
