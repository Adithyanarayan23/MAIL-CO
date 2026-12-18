"""Phase 1, Step 1.1 security tests: centralized header validation, Unicode/RFC 2231
preservation, realpath attachment containment, symlink-escape blocking, and per-recipient
campaign failure continuation across all sending paths (SMTP mocked, zero live emails).
"""

import email
import email.policy
import io
import json
import os
import smtplib
from datetime import datetime, timedelta, timezone
from unittest import mock

import pytest
from conftest import owner, sym


@pytest.fixture
def fake_smtp(monkeypatch):
    """Mock SMTP_SSL transport, credentials, and inter-recipient delays."""
    cfg = owner("SENDER_EMAIL")
    monkeypatch.setattr(cfg, "SENDER_EMAIL", "me@example.com")
    monkeypatch.setattr(cfg, "APP_PASSWORD", "app-password")
    monkeypatch.setattr(cfg, "SENDER_NAME", "Adithya Narayan")
    monkeypatch.setattr("time.sleep", lambda *_: None)
    smtp_cls = mock.MagicMock()
    monkeypatch.setattr(smtplib, "SMTP_SSL", smtp_cls)
    return smtp_cls.return_value.__enter__.return_value


def _parse_sent_wire_message(fake_smtp, call_index: int = -1):
    """Parse the raw RFC 5322 wire string passed to fake_smtp.sendmail()."""
    raw_msg = fake_smtp.sendmail.call_args_list[call_index][0][2]
    return email.message_from_string(raw_msg, policy=email.policy.default), raw_msg


# ==============================================================================
# 1. Header Injection & Malformed Address Rejection Across Every Sending Path
# ==============================================================================


@pytest.mark.parametrize(
    "bad_to",
    [
        "victim@example.com\r\nBcc: spy@evil.com",
        "victim@example.com\nCc: spy@evil.com",
        "victim@example.com\rBcc: spy@evil.com",
        "victim@example.com\x00@evil.com",
        "not-an-email",
        "two@@example.com",
        "Alice <alice@example.com>, spy@evil.com",
        "user@.invalid.com",
        "user@localhost",
    ],
)
def test_manual_and_legacy_compose_reject_malformed_or_injected_to(
    client, csrf_headers, fake_smtp, bad_to
):
    # Path 1: Manual compose (POST /api/email/send)
    r_manual = client.post(
        "/api/email/send",
        data={"to": bad_to, "subject": "Hello", "body": "Hi"},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_manual.status_code == 400

    # Path 2: Legacy compose (POST /api/compose/send)
    r_legacy = client.post(
        "/api/compose/send",
        json={"to": bad_to, "subject": "Hello", "body": "Hi", "attachments": []},
        headers=csrf_headers,
    )
    assert r_legacy.status_code == 400
    assert fake_smtp.sendmail.call_count == 0


@pytest.mark.parametrize(
    "bad_subject",
    [
        "Hello\r\nBcc: spy@evil.com",
        "Hello\nX-Injected: 1",
        "Hello\rSubject: Hijack",
        "Trailing newline\r\n",
        "Null\x00Byte",
        "UnicodeLineSep\u2028Injected",
    ],
)
def test_manual_and_legacy_compose_reject_injected_subject_without_stripping(
    client, csrf_headers, fake_smtp, bad_subject
):
    r_manual = client.post(
        "/api/email/send",
        data={"to": "recruiter@example.com", "subject": bad_subject, "body": "Body"},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_manual.status_code == 400

    r_legacy = client.post(
        "/api/compose/send",
        json={"to": "recruiter@example.com", "subject": bad_subject, "body": "Body"},
        headers=csrf_headers,
    )
    assert r_legacy.status_code == 400
    assert fake_smtp.sendmail.call_count == 0


@pytest.mark.parametrize(
    "bad_sender_name",
    [
        "Sender\r\nBcc: spy@evil.com",
        "Sender\nX-Evil: true",
        "Sender\x00Evil",
    ],
)
def test_malicious_sender_display_name_rejected_on_all_four_sending_paths(
    client, csrf_headers, fake_smtp, monkeypatch, bad_sender_name
):
    cfg = owner("SENDER_NAME")
    # Create valid draft and scheduled campaigns before poisoning SENDER_NAME
    r_draft = client.post(
        "/api/campaigns",
        json={"name": "Draft", "recipients": ["to@example.com"]},
        headers=csrf_headers,
    )
    draft_id = r_draft.get_json()["id"]

    due = datetime.now(timezone.utc) + timedelta(minutes=5)
    r_sched = client.post(
        "/api/campaigns",
        json={
            "name": "Scheduled",
            "recipients": ["to@example.com"],
            "scheduledAt": due.isoformat(),
            "scheduledTimezone": "UTC",
        },
        headers=csrf_headers,
    )
    sched_id = r_sched.get_json()["id"]

    monkeypatch.setattr(cfg, "SENDER_NAME", bad_sender_name)

    # 1. Manual compose
    assert (
        client.post(
            "/api/email/send",
            data={"to": "to@example.com", "subject": "Hi", "body": "Body"},
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 400
    )

    # 2. Legacy compose
    assert (
        client.post(
            "/api/compose/send",
            json={"to": "to@example.com", "subject": "Hi", "body": "Body"},
            headers=csrf_headers,
        ).status_code
        == 400
    )

    # 3. Manual campaign send
    r_manual_camp = client.post(f"/api/campaigns/{draft_id}/send", headers=csrf_headers)
    assert r_manual_camp.status_code == 400

    # 4. Scheduled campaign send
    summary = sym("run_scheduler_tick_once")(now_utc=due + timedelta(seconds=5))
    assert sched_id in summary["failed"]
    stored_sched = client.get(f"/api/campaigns/{sched_id}").get_json()
    assert stored_sched["status"] == "failed"
    assert "Sender display name" in stored_sched["lastError"]
    assert fake_smtp.sendmail.call_count == 0


def test_campaign_creation_and_recipient_upload_reject_crlf_fields(client, csrf_headers):
    # POST /api/campaigns rejects CR/LF in name, recipient email, or recipient metadata
    assert (
        client.post(
            "/api/campaigns",
            json={"name": "Bad\r\nName", "recipients": ["ok@example.com"]},
            headers=csrf_headers,
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/campaigns",
            json={"name": "Camp", "recipients": ["bad@example.com\r\nBcc:spy@evil.com"]},
            headers=csrf_headers,
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/campaigns",
            json={
                "name": "Camp",
                "recipients": [{"email": "ok@example.com", "name": "Bob\r\nBcc: spy@evil.com"}],
            },
            headers=csrf_headers,
        ).status_code
        == 400
    )

    # POST /api/recipients/upload rejects CSV cell containing line-break header injection
    csv_bytes = b'email,name,company\nok@example.com,"Evil\r\nBcc: spy@evil.com",Acme\n'
    r_up = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(csv_bytes), "contacts.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_up.status_code == 400


def test_template_variable_and_recipient_injection_marks_recipient_failed_and_continues(
    client, csrf_headers, fake_smtp, isolated_paths
):
    """Verify both manual and scheduled campaigns mark an injected/malformed recipient 'failed'
    with a reason while continuing delivery to remaining valid recipients.
    """
    # Template dynamically injects CR/LF into Subject when name == 'INJECT_CRLF', and attempts
    # double-newline Subject->body breakout when name == 'INJECT_BODY_BREAK'.
    (isolated_paths / "email_template.txt").write_text(
        "Subject: Role for {% if name == 'INJECT_CRLF' %}{{ 'Bob\\r\\nBcc: spy@evil.com' }}"
        "{% elif name == 'INJECT_BODY_BREAK' %}{{ 'Bob\\n\\nSmuggled Body' }}"
        "{% else %}{{ name }}{% endif %}\n\n"
        "Hello {{ name }},\nWelcome to {{ company }}!",
        encoding="utf-8",
    )

    # 1. Manual campaign with 4 recipients: valid, CRLF subject injection, \n\n breakout, valid
    r_create = client.post(
        "/api/campaigns",
        json={
            "name": "Manual Partial Rejection",
            "recipients": [
                {"email": "first@example.com", "name": "Alice", "company": "Acme"},
                {"email": "crlf@example.com", "name": "INJECT_CRLF", "company": "Evil"},
                {"email": "break@example.com", "name": "INJECT_BODY_BREAK", "company": "Evil"},
                {"email": "last@example.com", "name": "Carol", "company": "Stripe"},
            ],
        },
        headers=csrf_headers,
    )
    assert r_create.status_code == 201
    manual_id = r_create.get_json()["id"]

    r_send = client.post(f"/api/campaigns/{manual_id}/send", headers=csrf_headers)
    assert r_send.status_code == 200
    body = r_send.get_json()
    assert body["sent"] == 2
    assert body["failed"] == 2
    assert body["partialFailure"] is True
    assert fake_smtp.sendmail.call_count == 2

    by_recipient = {rec["recipient"]: rec for rec in body["campaign"]["emails"]}
    assert by_recipient["first@example.com"]["status"] == "sent"
    assert by_recipient["last@example.com"]["status"] == "sent"
    assert by_recipient["crlf@example.com"]["status"] == "failed"
    assert "Subject" in by_recipient["crlf@example.com"]["error"]
    assert by_recipient["break@example.com"]["status"] == "failed"
    assert "Subject" in by_recipient["break@example.com"]["error"]

    # 2. Scheduled campaign with persisted malformed To and injected metadata field in campaigns.json
    due = datetime.now(timezone.utc) + timedelta(minutes=10)
    campaigns_path = isolated_paths / "campaigns.json"
    campaigns = json.loads(campaigns_path.read_text(encoding="utf-8"))
    sched_id = 987654321
    campaigns.append(
        {
            "id": sched_id,
            "name": "Scheduled Partial Rejection",
            "recipients": [
                {"email": "good1@example.com", "name": "Valid One", "company": "One"},
                {"email": "bad\r\nBcc:spy@evil.com", "name": "Bad Email", "company": "Two"},
                {"email": "meta@example.com", "name": "Bob\r\nBcc: spy@evil.com", "company": "Three"},
                {"email": "good2@example.com", "name": "Valid Two", "company": "Four"},
            ],
            "attachResume": False,
            "status": "scheduled",
            "sendMode": "scheduled",
            "scheduledAt": due.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "scheduledTimezone": "UTC",
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "emails": [],
            "stats": {"total": 4, "sent": 0, "failed": 0, "opened": 0, "replied": 0},
        }
    )
    campaigns_path.write_text(json.dumps(campaigns), encoding="utf-8")

    fake_smtp.sendmail.reset_mock()
    summary = sym("run_scheduler_tick_once")(now_utc=due + timedelta(seconds=5))
    assert sched_id in summary["completed"]
    assert fake_smtp.sendmail.call_count == 2

    stored_sched = client.get(f"/api/campaigns/{sched_id}").get_json()
    assert stored_sched["status"] == "completed"
    assert stored_sched["partialFailure"] is True
    assert stored_sched["stats"]["sent"] == 2
    assert stored_sched["stats"]["failed"] == 2
    sched_records = {rec["recipient"]: rec for rec in stored_sched["emails"]}
    assert sched_records["good1@example.com"]["status"] == "sent"
    assert sched_records["good2@example.com"]["status"] == "sent"
    assert sched_records["meta@example.com"]["status"] == "failed"
    assert "disallowed" in sched_records["meta@example.com"]["error"]


# ==============================================================================
# 2. Valid Unicode Names (Including Commas), Subjects, Bodies & RFC 2231 Files
# ==============================================================================


def test_unicode_names_with_commas_subjects_multiline_bodies_and_rfc2231_filenames(
    client, csrf_headers, fake_smtp, monkeypatch, isolated_paths
):
    cfg = owner("SENDER_NAME")
    unicode_sender = "Narayan, Adithya Müller"
    monkeypatch.setattr(cfg, "SENDER_NAME", unicode_sender)

    unicode_subject = "Candidature — Été 2027 (München) 🚀"
    multiline_body = "Bonjour Élodie,\n\nVoici mon résumé pour l'été 2027.\nCordialement,\nAdithya こんにちは"
    unicode_filename = "Résumé_Adithya_Müller (2027).pdf"
    pdf_bytes = b"%PDF-1.4\nUnicode attachment test payload"

    # 1. Manual compose with Unicode headers, multiline body, and Unicode attachment filename
    r_manual = client.post(
        "/api/email/send",
        data={
            "to": "elodie@example.com",
            "subject": unicode_subject,
            "body": multiline_body,
            "files": (io.BytesIO(pdf_bytes), unicode_filename),
        },
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_manual.status_code == 200, r_manual.get_json()
    parsed_manual, raw_manual = _parse_sent_wire_message(fake_smtp)
    assert len(parsed_manual["From"].addresses) == 1
    assert parsed_manual["From"].addresses[0].display_name == unicode_sender
    assert parsed_manual["From"].addresses[0].addr_spec == "me@example.com"
    assert parsed_manual["Subject"] == unicode_subject
    assert parsed_manual.get_body(preferencelist=("plain",)).get_content().rstrip("\r\n") == multiline_body
    attachments = list(parsed_manual.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == unicode_filename
    assert "filename*=" in raw_manual

    # 2. Legacy compose upload: collision-safe unique storage paths + readable Unicode filename
    r_up1 = client.post(
        "/api/compose/upload",
        data={"file": (io.BytesIO(pdf_bytes), unicode_filename)},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    r_up2 = client.post(
        "/api/compose/upload",
        data={"file": (io.BytesIO(pdf_bytes), unicode_filename)},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_up1.status_code == 200 and r_up2.status_code == 200
    path1 = r_up1.get_json()["filepath"]
    path2 = r_up2.get_json()["filepath"]
    assert path1 != path2
    assert unicode_filename in os.path.basename(path1)
    assert r_up1.get_json()["filename"] == unicode_filename

    r_legacy = client.post(
        "/api/compose/send",
        json={
            "to": "elodie@example.com",
            "subject": unicode_subject,
            "body": multiline_body,
            "attachments": [path1],
        },
        headers=csrf_headers,
    )
    assert r_legacy.status_code == 200, r_legacy.get_json()
    parsed_legacy, _ = _parse_sent_wire_message(fake_smtp)
    assert parsed_legacy["From"].addresses[0].display_name == unicode_sender
    assert list(parsed_legacy.iter_attachments())[0].get_filename() == unicode_filename

    # 3. Campaign send with Unicode recipient name (with comma) & multiline Unicode template
    (isolated_paths / "email_template.txt").write_text(
        "Subject: Candidature chez {{ company }} — {{ name }}\n\n"
        "Bonjour {{ name }},\n\nJe postule chez {{ company }}.\nMerci!",
        encoding="utf-8",
    )
    r_camp = client.post(
        "/api/campaigns",
        json={
            "name": "Campagne Été",
            "recipients": [{"email": "hr@example.com", "name": "Dupont, Élodie", "company": "Société Générale"}],
        },
        headers=csrf_headers,
    )
    assert r_camp.status_code == 201
    r_camp_send = client.post(f"/api/campaigns/{r_camp.get_json()['id']}/send", headers=csrf_headers)
    assert r_camp_send.status_code == 200
    parsed_camp, _ = _parse_sent_wire_message(fake_smtp)
    assert parsed_camp["Subject"] == "Candidature chez Société Générale — Dupont, Élodie"
    camp_body = parsed_camp.get_body(preferencelist=("plain",)).get_content().rstrip("\r\n")
    assert camp_body == "Bonjour Dupont, Élodie,\n\nJe postule chez Société Générale.\nMerci!"


# ==============================================================================
# 3. Attachment Hardening: Filename Injection, Extensions, Sizes, Missing,
#    Out-of-Folder Traversal, Symlink Escape & Sanitized Server Errors
# ==============================================================================


@pytest.mark.parametrize(
    "bad_filename",
    [
        "evil.pdf\r\nContent-Type: text/html",
        "evil.pdf\nX-Injected: 1",
        "null\x00.pdf",
        'quote"inject.pdf',
        "payload.exe",
        "script.js",
        "archive.zip",
        "macro.docm",
        ".env",
        ".pdf",
        "no_extension",
    ],
)
def test_attachment_filename_injection_and_disallowed_extensions_rejected(
    client, csrf_headers, fake_smtp, isolated_paths, bad_filename
):
    # Manual compose multipart upload
    r_manual = client.post(
        "/api/email/send",
        data={
            "to": "to@example.com",
            "subject": "Hi",
            "body": "Body",
            "files": (io.BytesIO(b"test"), bad_filename),
        },
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_manual.status_code == 400

    # Legacy compose attachment upload
    r_up = client.post(
        "/api/compose/upload",
        data={"file": (io.BytesIO(b"test"), bad_filename)},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_up.status_code == 400

    # Legacy compose send pointing to disallowed extension inside uploads/
    bad_on_disk = isolated_paths / "uploads" / "disallowed.exe"
    bad_on_disk.write_bytes(b"MZ")
    r_legacy = client.post(
        "/api/compose/send",
        json={
            "to": "to@example.com",
            "subject": "Hi",
            "body": "Body",
            "attachments": [str(bad_on_disk)],
        },
        headers=csrf_headers,
    )
    assert r_legacy.status_code == 400
    assert fake_smtp.sendmail.call_count == 0


def test_rfc2231_percent_encoded_crlf_attachment_filename_rejected(
    client, csrf_headers, fake_smtp
):
    """Verify %0D%0A decoded by Werkzeug into FileStorage.filename is rejected with HTTP 400."""
    raw_multipart = (
        b"--boundary123\r\n"
        b'Content-Disposition: form-data; name="to"\r\n\r\nto@example.com\r\n'
        b"--boundary123\r\n"
        b'Content-Disposition: form-data; name="subject"\r\n\r\nHello\r\n'
        b"--boundary123\r\n"
        b'Content-Disposition: form-data; name="body"\r\n\r\nBody text\r\n'
        b"--boundary123\r\n"
        b"Content-Disposition: form-data; name=files; "
        b"filename*=utf-8''evil.pdf%0D%0AContent-Type%3A%20text/html\r\n"
        b"Content-Type: application/pdf\r\n\r\n%PDF-1.4\r\n"
        b"--boundary123--\r\n"
    )
    resp = client.post(
        "/api/email/send",
        data=raw_multipart,
        headers=csrf_headers,
        content_type="multipart/form-data; boundary=boundary123",
    )
    assert resp.status_code == 400
    assert "Attachment filename" in resp.get_json()["error"]
    assert fake_smtp.sendmail.call_count == 0


def test_missing_attachment_returns_400_and_never_sends_without_it(
    client, csrf_headers, fake_smtp, isolated_paths
):
    missing_inside_uploads = str(isolated_paths / "uploads" / "does_not_exist.pdf")
    resp = client.post(
        "/api/compose/send",
        json={
            "to": "to@example.com",
            "subject": "With Attachment",
            "body": "Please find attached",
            "attachments": [missing_inside_uploads],
        },
        headers=csrf_headers,
    )
    assert resp.status_code == 400
    assert "not found" in resp.get_json()["error"].lower()
    assert fake_smtp.sendmail.call_count == 0
    # Client validation errors must not pollute drafts
    assert client.get("/api/drafts").get_json() == []


def test_oversized_per_file_and_total_attachments_rejected(
    client, csrf_headers, fake_smtp, monkeypatch, isolated_paths
):
    cfg = owner("MAX_ATTACHMENT_SIZE_BYTES")
    monkeypatch.setattr(cfg, "MAX_ATTACHMENT_SIZE_BYTES", 1024)  # 1 KB per file
    monkeypatch.setattr(cfg, "MAX_TOTAL_ATTACHMENTS_BYTES", 1500)  # 1.5 KB combined

    # 1. Single file > 1 KB rejected on manual compose, compose upload, and legacy compose send
    too_big = b"A" * 1025
    assert (
        client.post(
            "/api/email/send",
            data={
                "to": "to@example.com",
                "subject": "Hi",
                "body": "Body",
                "files": (io.BytesIO(too_big), "big.pdf"),
            },
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/compose/upload",
            data={"file": (io.BytesIO(too_big), "big.pdf")},
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 400
    )

    big_disk = isolated_paths / "uploads" / "big.pdf"
    big_disk.write_bytes(too_big)
    assert (
        client.post(
            "/api/compose/send",
            json={
                "to": "to@example.com",
                "subject": "Hi",
                "body": "Body",
                "attachments": [str(big_disk)],
            },
            headers=csrf_headers,
        ).status_code
        == 400
    )

    # 2. Two 900-byte files (each <= 1024 B, combined 1800 B > 1500 B total cap) rejected
    f1 = isolated_paths / "uploads" / "part1.pdf"
    f2 = isolated_paths / "uploads" / "part2.pdf"
    f1.write_bytes(b"B" * 900)
    f2.write_bytes(b"C" * 900)
    assert (
        client.post(
            "/api/compose/send",
            json={
                "to": "to@example.com",
                "subject": "Hi",
                "body": "Body",
                "attachments": [str(f1), str(f2)],
            },
            headers=csrf_headers,
        ).status_code
        == 400
    )
    assert fake_smtp.sendmail.call_count == 0


def test_out_of_folder_and_symlink_escape_attachments_rejected(
    client, csrf_headers, fake_smtp, monkeypatch, isolated_paths
):
    outside_secret = isolated_paths / "outside_secret.pdf"
    outside_secret.write_bytes(b"%PDF-1.4 secret outside uploads")

    # 1. Direct out-of-folder path and '../' relative traversal
    for bad_path in (
        str(outside_secret),
        str(isolated_paths / "uploads" / ".." / "outside_secret.pdf"),
        str(isolated_paths / "email_template.txt"),
    ):
        resp = client.post(
            "/api/compose/send",
            json={
                "to": "to@example.com",
                "subject": "Hi",
                "body": "Body",
                "attachments": [bad_path],
            },
            headers=csrf_headers,
        )
        assert resp.status_code == 400

    # 2. Symlink inside uploads/ escaping to outside_secret.pdf
    # Uses a real OS symlink when permitted (Linux/macOS/Windows Dev Mode); otherwise creates
    # an in-folder file (which abspath() alone would allow!) whose realpath() resolves outside.
    symlink_in_uploads = isolated_paths / "uploads" / "escaped_link.pdf"
    created_native_symlink = False
    try:
        os.symlink(str(outside_secret), str(symlink_in_uploads))
        created_native_symlink = True
    except (OSError, NotImplementedError):
        symlink_in_uploads.write_bytes(b"%PDF-1.4 placeholder")

    real_realpath = os.path.realpath
    if not created_native_symlink:
        link_abspath_norm = os.path.normcase(os.path.abspath(str(symlink_in_uploads)))
        outside_real = real_realpath(str(outside_secret))

        def _simulated_symlink_realpath(p):
            if os.path.normcase(os.path.abspath(str(p))) == link_abspath_norm:
                return outside_real
            return real_realpath(p)

        monkeypatch.setattr(os.path, "realpath", _simulated_symlink_realpath)

    r_escape = client.post(
        "/api/compose/send",
        json={
            "to": "to@example.com",
            "subject": "Hi",
            "body": "Body",
            "attachments": [str(symlink_in_uploads)],
        },
        headers=csrf_headers,
    )
    assert r_escape.status_code == 400
    assert "allowed upload folder" in r_escape.get_json()["error"]

    # 3. Campaign active resume symlink escape inside resumes/ is also blocked during preflight
    resume_link = isolated_paths / "resumes" / "escaped_resume.pdf"
    if created_native_symlink:
        os.symlink(str(outside_secret), str(resume_link))
    else:
        resume_link.write_bytes(b"%PDF-1.4 placeholder")
        resume_abspath_norm = os.path.normcase(os.path.abspath(str(resume_link)))
        outside_real = real_realpath(str(outside_secret))
        prev_realpath = os.path.realpath

        def _simulated_resume_symlink_realpath(p):
            if os.path.normcase(os.path.abspath(str(p))) == resume_abspath_norm:
                return outside_real
            return prev_realpath(p)

        monkeypatch.setattr(os.path, "realpath", _simulated_resume_symlink_realpath)

    r_camp = client.post(
        "/api/campaigns",
        json={"name": "Symlink Resume", "recipients": ["to@example.com"], "attachResume": True},
        headers=csrf_headers,
    )
    r_camp_send = client.post(f"/api/campaigns/{r_camp.get_json()['id']}/send", headers=csrf_headers)
    assert r_camp_send.status_code == 400
    assert fake_smtp.sendmail.call_count == 0


def test_smtp_errors_do_not_leak_raw_exception_text_to_clients(
    client, csrf_headers, fake_smtp
):
    secret_detail = "SENSITIVE_INTERNAL_PATH_C:\\Users\\secret\\token_12345"
    fake_smtp.sendmail.side_effect = smtplib.SMTPException(secret_detail)

    r_manual = client.post(
        "/api/email/send",
        data={"to": "to@example.com", "subject": "Hi", "body": "Body"},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_manual.status_code == 500
    assert secret_detail not in json.dumps(r_manual.get_json())

    r_legacy = client.post(
        "/api/compose/send",
        json={"to": "to@example.com", "subject": "Hi", "body": "Body"},
        headers=csrf_headers,
    )
    assert r_legacy.status_code == 500
    assert secret_detail not in json.dumps(r_legacy.get_json())
    drafts = client.get("/api/drafts").get_json()
    assert len(drafts) == 1
    assert secret_detail not in json.dumps(drafts)

    r_camp = client.post(
        "/api/campaigns",
        json={"name": "SMTP Error Redaction", "recipients": ["to@example.com"]},
        headers=csrf_headers,
    )
    r_camp_send = client.post(f"/api/campaigns/{r_camp.get_json()['id']}/send", headers=csrf_headers)
    assert r_camp_send.status_code == 500
    assert secret_detail not in json.dumps(r_camp_send.get_json())


# ==============================================================================
# 4. Part A Final Review Regression Tests: Jinja {% set %} Scope, Windows Device
#    & TOCTOU Descriptor Guards, Resume Cap Alignment, and Rejected Stats/Retry
# ==============================================================================


def test_jinja_set_and_comments_above_subject_preserve_body_scope(
    client, csrf_headers, fake_smtp, isolated_paths
):
    """Top-level {% set %} and {# comment #} declarations before Subject: must stay in scope in
    both Subject and body without false-rejecting leading template newlines.
    """
    tpl_source = (
        "{# Outreach template header comment #}\n"
        "{% set role = position | default('Software Engineer Intern', true) %}\n"
        "Subject: Application for {{ role }} at {{ company_name | default('Acme', true) }}\n\n"
        "Dear {{ name | default('Hiring Team', true) }},\n\n"
        "I would love to join as a {{ role }}.\n"
    )
    assert (
        client.post("/api/template", json={"content": tpl_source}, headers=csrf_headers).status_code
        == 200
    )

    r_camp = client.post(
        "/api/campaigns",
        json={
            "name": "Jinja Set Scope",
            "recipients": [{"email": "lead@example.com", "name": "Maya", "company": "Vercel"}],
        },
        headers=csrf_headers,
    )
    r_send = client.post(f"/api/campaigns/{r_camp.get_json()['id']}/send", headers=csrf_headers)
    assert r_send.status_code == 200
    parsed_msg, _ = _parse_sent_wire_message(fake_smtp)
    assert parsed_msg["Subject"] == "Application for Software Engineer Intern at Vercel"
    body_out = parsed_msg.get_body(preferencelist=("plain",)).get_content()
    assert "join as a Software Engineer Intern." in body_out


def test_windows_reserved_device_names_device_namespaces_and_toctou_swap_rejected(
    client, csrf_headers, fake_smtp, monkeypatch, isolated_paths
):
    # 1. Windows DOS reserved device stems rejected cross-platform
    for reserved_name in ("CON.pdf", "nul.txt", "COM1.pdf", "LPT9.docx", "AUX.report.pdf"):
        r_up = client.post(
            "/api/compose/upload",
            data={"file": (io.BytesIO(b"%PDF-1.4"), reserved_name)},
            headers=csrf_headers,
            content_type="multipart/form-data",
        )
        assert r_up.status_code == 400

    # 2. Win32 device namespace prefixes rejected
    for dev_path in (r"\\.\CON", r"\\?\C:\Windows\win.ini", "//./NUL"):
        r_send = client.post(
            "/api/compose/send",
            json={"to": "to@example.com", "subject": "Hi", "body": "Body", "attachments": [dev_path]},
            headers=csrf_headers,
        )
        assert r_send.status_code == 400

    # 3. Simulated TOCTOU path swap between pre-open realpath check and post-open samestat check
    legit_file = isolated_paths / "uploads" / "legit.pdf"
    swapped_file = isolated_paths / "uploads" / "swapped.pdf"
    legit_file.write_bytes(b"%PDF-1.4 first")
    swapped_file.write_bytes(b"%PDF-1.4 second")

    real_stat = os.stat
    swapped_stat = real_stat(str(swapped_file))
    legit_norm = os.path.normcase(os.path.realpath(str(legit_file)))

    def _swapped_post_open_stat(p, *args, **kwargs):
        if isinstance(p, str) and os.path.normcase(p) == legit_norm:
            return swapped_stat
        return real_stat(p, *args, **kwargs)

    monkeypatch.setattr(os, "stat", _swapped_post_open_stat)
    r_toctou = client.post(
        "/api/compose/send",
        json={
            "to": "to@example.com",
            "subject": "Hi",
            "body": "Body",
            "attachments": [str(legit_file)],
        },
        headers=csrf_headers,
    )
    assert r_toctou.status_code == 400
    assert fake_smtp.sendmail.call_count == 0


def test_resume_upload_enforces_max_attachment_size_cap(client, csrf_headers, monkeypatch):
    cfg = owner("MAX_ATTACHMENT_SIZE_BYTES")
    monkeypatch.setattr(cfg, "MAX_ATTACHMENT_SIZE_BYTES", 512)
    oversized_pdf = b"%PDF-" + (b"X" * 600)
    resp = client.post(
        "/api/resume/upload",
        data={"file": (io.BytesIO(oversized_pdf), "portfolio_resume.pdf")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400
    assert "512 B" in resp.get_json()["error"]


def test_rejected_recipient_key_collision_stats_and_retry_idempotency(
    client, csrf_headers, fake_smtp, isolated_paths
):
    """An invalid entry 'alice@example.com\\r\\n' before valid 'alice@example.com' must not block
    Alice, multiple blank-CRLF entries must be counted accurately without raw control chars in
    campaigns.json, and retrying after fixing a template skips already-sent recipients.
    """
    campaigns_path = isolated_paths / "campaigns.json"
    cid = 123456789
    campaigns_path.write_text(
        json.dumps(
            [
                {
                    "id": cid,
                    "name": "Collision & Retry Audit",
                    "recipients": [
                        "alice@example.com\r\n",
                        "alice@example.com",
                        "\r\n",
                        "\n",
                    ],
                    "attachResume": False,
                    "status": "draft",
                    "createdAt": "2026-12-18T00:00:00",
                    "emails": [],
                    "stats": {"total": 4, "sent": 0, "failed": 0, "opened": 0, "replied": 0},
                }
            ]
        ),
        encoding="utf-8",
    )

    r1 = client.post(f"/api/campaigns/{cid}/send", headers=csrf_headers)
    assert r1.status_code == 200
    d1 = r1.get_json()
    assert d1["sent"] == 1
    assert d1["failed"] == 3
    assert d1["campaign"]["stats"]["total"] == 4
    assert d1["campaign"]["stats"]["sent"] == 1
    assert d1["campaign"]["stats"]["failed"] == 3
    assert fake_smtp.sendmail.call_count == 1
    # Verify no raw CR/LF control characters were written inside recipient keys
    for rec in d1["campaign"]["emails"]:
        assert "\r" not in rec["recipient"] and "\n" not in rec["recipient"]

    # Retry: already-sent 'alice@example.com' is skipped (never emailed twice)
    r2 = client.post(f"/api/campaigns/{cid}/send", headers=csrf_headers)
    assert r2.status_code == 200
    d2 = r2.get_json()
    assert d2["sent"] == 0
    assert d2["skipped"] == 1
    assert d2["failed"] == 3
    assert fake_smtp.sendmail.call_count == 1
