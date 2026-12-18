"""Phase A security tests: CSRF/Host/Origin, sandboxed templates, header sanitization, OAuth."""

import ast
import io
import time
from pathlib import Path
from unittest import mock

import pytest
from conftest import TRUSTED_ORIGIN, owner, sym

ROOT = Path(__file__).resolve().parent.parent


def _backend_trees():
    """Parse app.py plus every module in the backend/ package."""
    files = [ROOT / "app.py", *sorted((ROOT / "backend").rglob("*.py"))]
    return [ast.parse(f.read_text(encoding="utf-8")) for f in files if f.exists()]


# --- Host / Origin / CSRF -------------------------------------------------------------


def test_untrusted_host_rejected(client):
    resp = client.get("/api/health", headers={"Host": "evil.example:5001"})
    assert resp.status_code == 403


def test_session_requires_trusted_origin_or_referer(client):
    assert client.get("/api/session").status_code == 403
    bad = client.get("/api/session", headers={"Origin": "http://evil.example"})
    assert bad.status_code == 403
    by_referer = client.get("/api/session", headers={"Referer": "http://localhost:3000/campaigns"})
    assert by_referer.status_code == 200
    assert by_referer.headers["Cache-Control"] == "no-store"
    assert by_referer.get_json()["token"] == sym("SESSION_CSRF_TOKEN")


def test_post_without_token_rejected(client):
    resp = client.post("/api/template", json={"content": "x"}, headers={"Origin": TRUSTED_ORIGIN})
    assert resp.status_code == 403


def test_post_with_bad_origin_rejected(client, csrf_headers):
    headers = dict(csrf_headers, Origin="http://evil.example")
    assert client.post("/api/template", json={"content": "x"}, headers=headers).status_code == 403


def test_post_with_token_accepted(client, csrf_headers):
    resp = client.post(
        "/api/template", json={"content": "Subject: Hi\n\nBody"}, headers=csrf_headers
    )
    assert resp.status_code == 200


def test_options_preflight_skips_csrf(client):
    resp = client.options(
        "/api/template",
        headers={
            "Origin": TRUSTED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-MailCo-Token, Content-Type",
        },
    )
    assert resp.status_code == 200
    allowed = resp.headers.get("Access-Control-Allow-Headers", "").lower()
    assert "x-mailco-token" in allowed


def test_scheduler_calls_execute_campaign_send_directly():
    tick = next(
        n
        for tree in _backend_trees()
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "run_scheduler_tick_once"
    )
    called = {
        c.func.id
        for c in ast.walk(tick)
        if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
    }
    assert "execute_campaign_send" in called


# --- Templates --------------------------------------------------------------------------


def test_template_syntax_error_reports_line(client, csrf_headers):
    resp = client.post(
        "/api/template", json={"content": "Subject: Hi\n\n{% if %}"}, headers=csrf_headers
    )
    assert resp.status_code == 400
    assert "line 3" in resp.get_json()["error"]


def test_template_sandbox_violation_rejected(client, csrf_headers):
    content = "Subject: x\n\n{{ ''.__class__.__mro__[1].__subclasses__() }}"
    resp = client.post("/api/template", json={"content": content}, headers=csrf_headers)
    assert resp.status_code == 400


def test_sandbox_keeps_default_undefined():
    tpl = sym("_SANDBOXED_JINJA_ENV").from_string("Hi {{ name }}!{{ name|default('X', true) }}")
    assert tpl.render() == "Hi !X"


# --- Header validation (tightened in Phase 1 Step 1.1: reject CR/LF, never rewrite) ----


def test_sanitize_header_text_rejects_crlf():
    with pytest.raises(ValueError, match="disallowed"):
        sym("_sanitize_header_text")("a\r\nBcc: x\ny  z")
    assert sym("_sanitize_header_text")("  Narayan, Adithya Müller  ") == "Narayan, Adithya Müller"


def test_recipient_fields_reject_crlf():
    with pytest.raises(ValueError, match="disallowed"):
        sym("_normalize_recipient_entry")(
            {"email": "a@b.co", "name": "Al\r\nBcc: e@x.co", "company": "Co\nInc"}
        )


def test_send_email_smtp_rejects_injected_subject(monkeypatch):
    monkeypatch.setattr(
        owner("_get_smtp_credentials"),
        "_get_smtp_credentials",
        lambda *a, **k: ("me@x.co", "pw", "Me"),
    )
    with mock.patch("smtplib.SMTP_SSL") as smtp:
        with pytest.raises(ValueError, match="Subject"):
            sym("send_email_smtp")("to@x.co", "Hi\r\nBcc: e@x.co", "body")
        smtp.assert_not_called()


# --- Uploads ----------------------------------------------------------------------------


def test_xls_upload_rejected(client, csrf_headers):
    data = {"file": (io.BytesIO(b"x"), "list.xls")}
    resp = client.post(
        "/api/recipients/upload",
        data=data,
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400


# --- Gmail OAuth ------------------------------------------------------------------------


def test_scopes_minimal():
    assert sym("SCOPES") == ["https://www.googleapis.com/auth/gmail.modify"]


def test_callback_rejects_unknown_state(client):
    resp = client.get("/api/gmail/callback?code=abc&state=nope")
    assert resp.status_code == 400


def test_callback_restores_code_verifier(client, isolated_paths):
    (isolated_paths / "client_secret.json").write_text("{}", encoding="utf-8")
    sym("_store_oauth_state")("s1", "verifier-123", "http://localhost:5001/api/gmail/callback")
    flow = mock.MagicMock()
    flow.credentials.to_json.return_value = "{}"
    with mock.patch("google_auth_oauthlib.flow.Flow.from_client_secrets_file", return_value=flow):
        resp = client.get("/api/gmail/callback?code=abc&state=s1")
    assert resp.status_code == 200
    assert flow.code_verifier == "verifier-123"
    flow.fetch_token.assert_called_once_with(code="abc")
    # One-time use
    assert client.get("/api/gmail/callback?code=abc&state=s1").status_code == 400


def test_expired_state_rejected(monkeypatch):
    sym("_store_oauth_state")("old", "v", "r")
    real = time.time()
    monkeypatch.setattr("time.time", lambda: real + 10_000)
    assert sym("_consume_oauth_state")("old") is None


# --- Static code-quality checks ---------------------------------------------------------


def test_no_print_or_bare_except():
    nodes = [n for tree in _backend_trees() for n in ast.walk(tree)]
    prints = [
        n
        for n in nodes
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "print"
    ]
    bare = [n for n in nodes if isinstance(n, ast.ExceptHandler) and n.type is None]
    assert not prints
    assert not bare
