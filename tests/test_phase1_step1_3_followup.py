"""Step 1.3 follow-up tests: rate limiting, global security headers, XLSX/JSON/template resource
defenses, legacy-data compatibility and error redaction.

Every test runs offline in isolated tmp dirs with mocked SMTP. Imports of new modules are lazy so
each missing feature fails as its own test (fail-first evidence).
"""

from __future__ import annotations

import http.client
import io
import json
import re
import socket
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend import config
from backend.storage import save_campaigns, save_emails

TRUSTED = "http://localhost:3000"


class FakeClock:
    """Deterministic monotonic clock for rate-limiter tests."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _limiter(clock=None, **kw):
    from backend.rate_limit import SlidingWindowRateLimiter

    return SlidingWindowRateLimiter(clock=clock or FakeClock(), **kw)


# ---------------------------------------------------------------------------
# 1. Rate limiter unit tests
# ---------------------------------------------------------------------------


def test_limiter_allows_up_to_limit_then_denies_with_exact_ceil_retry_after():
    clock = FakeClock()
    lim = _limiter(clock)
    for _ in range(3):
        allowed, retry = lim.check("k", 3, 60.0)
        assert allowed and retry == 0
        clock.advance(0.5)
    allowed, retry = lim.check("k", 3, 60.0)
    assert allowed is False
    # oldest hit at t=1000.0; now=1001.5 -> 58.5s remain -> ceil 59
    assert retry == 59
    clock.advance(58.4)
    assert lim.check("k", 3, 60.0) == (False, 1)
    clock.advance(0.1)
    allowed, _ = lim.check("k", 3, 60.0)
    assert allowed is True


def test_limiter_window_expiration_restores_budget_and_isolates_keys():
    clock = FakeClock()
    lim = _limiter(clock)
    assert lim.check("a", 1, 10.0)[0] is True
    assert lim.check("a", 1, 10.0)[0] is False
    assert lim.check("b", 1, 10.0)[0] is True  # independent key
    clock.advance(10.01)
    assert lim.check("a", 1, 10.0)[0] is True


def test_limiter_memory_bounded_lru_and_expired_cleanup():
    clock = FakeClock()
    lim = _limiter(clock, max_keys=50)
    for i in range(5000):
        lim.check(f"ip-{i}", 5, 60.0)
    assert lim.tracked_keys() <= 50
    clock.advance(120.0)
    for i in range(20):
        lim.check(f"fresh-{i}", 5, 60.0)
        lim.sweep_expired()
    assert lim.tracked_keys() <= 20


def test_limiter_concurrent_threads_behind_barrier_admit_exactly_limit():
    lim = _limiter(FakeClock())
    n_threads, limit = 32, 10
    barrier = threading.Barrier(n_threads)
    results: list[bool] = []
    guard = threading.Lock()

    def worker():
        barrier.wait(timeout=5)
        allowed, _ = lim.check("shared", limit, 60.0)
        with guard:
            results.append(allowed)

    threads = [threading.Thread(target=worker) for _ in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(results) == n_threads
    assert sum(results) == limit


# ---------------------------------------------------------------------------
# 2. Rate limiter integration
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_clock(monkeypatch):
    from backend import rate_limit

    clock = FakeClock()
    rate_limit.reset_rate_limiter()
    monkeypatch.setattr(rate_limit.RATE_LIMITER, "_clock", clock)
    yield clock
    rate_limit.reset_rate_limiter()


def _template_post(client, headers, body=None):
    return client.post("/api/template", headers=headers, json=body or {"content": "Subject: Hi\n\nBody"})


def test_route_returns_429_with_json_error_and_integer_retry_after(
    client, csrf_headers, fake_clock
):
    from backend.rate_limit import limit_for

    _, limit, window = limit_for("POST", "/api/template")
    for _ in range(limit):
        assert _template_post(client, csrf_headers).status_code == 200
    fake_clock.advance(3.2)
    resp = _template_post(client, csrf_headers)
    assert resp.status_code == 429
    expected = int(window - 3.2) + 1  # ceil of 56.8
    assert resp.headers["Retry-After"] == str(expected)
    body = resp.get_json()
    assert "error" in body and body["retryAfterSeconds"] == expected
    fake_clock.advance(window)
    assert _template_post(client, csrf_headers).status_code == 200


def test_limiter_keys_on_remote_addr_only_and_ignores_forwarded_headers(
    client, csrf_headers, fake_clock
):
    from backend.rate_limit import limit_for

    _, limit, _ = limit_for("POST", "/api/template")
    for i in range(limit):
        h = dict(csrf_headers, **{"X-Forwarded-For": f"10.0.0.{i}", "X-Real-IP": f"10.1.0.{i}"})
        assert _template_post(client, h).status_code == 200
    spoof = dict(csrf_headers, **{"X-Forwarded-For": "203.0.113.77", "Forwarded": "for=198.51.100.9"})
    assert _template_post(client, spoof).status_code == 429


def test_untrusted_origin_requests_do_not_consume_rate_limit_budget(
    client, csrf_headers, fake_clock
):
    from backend.rate_limit import limit_for

    _, limit, _ = limit_for("POST", "/api/template")
    hostile = dict(csrf_headers, Origin="https://evil.example")
    for _ in range(limit * 3):
        assert _template_post(client, hostile).status_code == 403
    bad_token = dict(csrf_headers, **{"X-MailCo-Token": "wrong"})
    for _ in range(limit * 3):
        assert _template_post(client, bad_token).status_code == 403
    for _ in range(limit):
        assert _template_post(client, csrf_headers).status_code == 200


def test_gmail_auth_untrusted_origin_does_not_burn_budget(client, tmp_path, fake_clock, monkeypatch):
    from backend.rate_limit import limit_for
    from backend.routes import gmail as gmail_routes

    _, limit, _ = limit_for("GET", "/api/gmail/auth")
    for _ in range(limit * 3):
        assert client.get("/api/gmail/auth", headers={"Origin": "https://evil.example"}).status_code == 403
    (tmp_path / "client_secret.json").write_text("{}", encoding="utf-8")
    flow = MagicMock()
    flow.code_verifier = "v"
    n = {"i": 0}

    def _auth_url(**kw):
        n["i"] += 1
        return (f"https://accounts.example/auth?s={n['i']}", f"state-{n['i']}")

    flow.authorization_url.side_effect = _auth_url
    monkeypatch.setattr(gmail_routes.Flow, "from_client_secrets_file", lambda *a, **k: flow)
    assert client.get("/api/gmail/auth", headers={"Origin": TRUSTED}).status_code == 200


def test_polling_inbox_listing_and_toggles_are_never_throttled(client, csrf_headers, fake_clock):
    save_campaigns([])
    save_emails(
        {"inbox": [{"id": "in_1", "subject": "S", "read": False, "starred": False}], "sent": [], "drafts": []}
    )
    for _ in range(400):  # far above 5-second polling for hours
        assert client.get("/api/campaigns").status_code == 200
        assert client.get("/api/emails?folder=all").status_code == 200
    for _ in range(100):
        assert client.post("/api/emails/in_1/star", headers=csrf_headers).status_code == 200
        assert client.post("/api/emails/in_1/read", headers=csrf_headers, json={"read": True}).status_code == 200


def test_rate_limit_rejects_before_size_parse_and_storage_mutation(
    client, csrf_headers, fake_clock
):
    from backend.rate_limit import limit_for

    _, limit, _ = limit_for("POST", "/api/campaigns")
    save_campaigns([])
    for i in range(limit):
        r = client.post(
            "/api/campaigns", headers=csrf_headers, json={"name": f"C{i}", "recipients": ["a@b.com"]}
        )
        assert r.status_code == 201
    before = Path(config.CAMPAIGNS_FILE).read_bytes()
    oversized = b"{" + b" " * (config.MAX_CAMPAIGN_CREATE_JSON_BYTES + 10) + b"}"
    resp = client.post(
        "/api/campaigns",
        data=oversized,
        headers=dict(csrf_headers, **{"Content-Type": "application/json"}),
    )
    assert resp.status_code == 429  # not 413: limiter runs before size checks
    assert Path(config.CAMPAIGNS_FILE).read_bytes() == before


def test_scheduler_direct_send_unaffected_by_exhausted_limiter(client, csrf_headers, fake_clock):
    from backend.campaigns.scheduler import run_scheduler_tick_once
    from backend.rate_limit import limit_for

    _, limit, _ = limit_for("POST", "/api/campaigns/<int:campaign_id>/send")
    for _ in range(limit + 1):
        client.post("/api/campaigns/999/send", headers=csrf_headers)
    assert client.post("/api/campaigns/999/send", headers=csrf_headers).status_code == 429
    summary = run_scheduler_tick_once()
    assert summary["claimed"] == []
    import backend.campaigns.scheduler as sched_mod
    import backend.campaigns.sender as sender_mod

    assert "rate_limit" not in Path(sched_mod.__file__).read_text(encoding="utf-8")
    assert "rate_limit" not in Path(sender_mod.__file__).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 3. Global security headers
# ---------------------------------------------------------------------------


def _assert_baseline_headers(resp):
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert "Cross-Origin-Opener-Policy" not in resp.headers
    assert "Content-Security-Policy" not in resp.headers


def test_baseline_headers_on_success_and_all_error_statuses(
    client, csrf_headers, monkeypatch
):
    _assert_baseline_headers(client.get("/api/health"))  # 200
    _assert_baseline_headers(client.get("/api/health", headers={"Host": "evil.example"}))  # 403
    _assert_baseline_headers(client.post("/api/template", json={}))  # 403 CSRF
    r400 = client.post("/api/template", headers=csrf_headers, json={"content": "{% if %}"})
    assert r400.status_code == 400
    _assert_baseline_headers(r400)
    r404 = client.get("/api/does-not-exist")
    assert r404.status_code == 404
    _assert_baseline_headers(r404)
    r405 = client.put("/api/health", headers=csrf_headers)
    assert r405.status_code == 405
    _assert_baseline_headers(r405)
    r413 = client.delete(
        "/api/campaigns/1", data=b"x" * (config.MAX_SMALL_JSON_BYTES + 5), headers=csrf_headers
    )
    assert r413.status_code == 413
    _assert_baseline_headers(r413)

    app = client.application
    monkeypatch.setitem(app.config, "PROPAGATE_EXCEPTIONS", False)
    monkeypatch.setitem(
        app.view_functions, "health.health", lambda: (_ for _ in ()).throw(RuntimeError("SECRET_BOOM"))
    )
    r500 = client.get("/api/health")
    assert r500.status_code == 500
    _assert_baseline_headers(r500)
    assert "SECRET_BOOM" not in r500.get_data(as_text=True)
    assert r500.is_json


def test_baseline_headers_on_429_rate_limited_response(client, csrf_headers, fake_clock):
    from backend import rate_limit

    _, limit, _ = rate_limit.limit_for("POST", "/api/template")
    for _ in range(limit + 1):
        r429 = _template_post(client, csrf_headers)
    assert r429.status_code == 429
    _assert_baseline_headers(r429)


def test_sensitive_responses_no_store_and_referrer_policy(client, csrf_headers, tmp_path):
    save_emails({"inbox": [], "sent": [], "drafts": []})
    sess = client.get("/api/session", headers={"Origin": TRUSTED})
    assert sess.headers["Cache-Control"] == "no-store"
    assert sess.headers["Referrer-Policy"] == "no-referrer"
    for path in ("/api/gmail/status", "/api/emails?folder=all", "/api/drafts", "/api/emails"):
        resp = client.get(path)
        assert resp.headers.get("Cache-Control") == "no-store", path
    cb = client.get("/api/gmail/callback?error=access_denied&state=x")
    assert cb.headers["Cache-Control"] == "no-store"
    assert cb.headers["Referrer-Policy"] == "no-referrer"
    _assert_baseline_headers(cb)


def test_headers_present_on_real_werkzeug_server_including_error_paths(client):
    from werkzeug.serving import make_server

    app = client.application
    app.config["PROPAGATE_EXCEPTIONS"] = False
    try:
        server = make_server("127.0.0.1", 0, app, threaded=True)
    except PermissionError as exc:
        pytest.skip(f"Loopback socket bind blocked by OS sandbox: {exc}")
    port = server.server_port
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        for path, expected in (("/api/health", 200), ("/api/nope", 404)):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", path, headers={"Host": "localhost"})
            except PermissionError as exc:
                conn.close()
                pytest.skip(f"Loopback TCP connect blocked by OS sandbox: {exc}")
            resp = conn.getresponse()
            resp.read()
            assert resp.status == expected
            assert resp.getheader("X-Content-Type-Options") == "nosniff"
            assert resp.getheader("X-Frame-Options") == "DENY"
            conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/session", headers={"Host": "localhost", "Origin": TRUSTED})
        resp = conn.getresponse()
        resp.read()
        assert resp.getheader("Cache-Control") == "no-store"
        assert resp.getheader("Referrer-Policy") == "no-referrer"
        conn.close()
    finally:
        server.shutdown()
        t.join(timeout=5)
        app.config["PROPAGATE_EXCEPTIONS"] = None


# ---------------------------------------------------------------------------
# 4. Real-server chunked / headerless body bounds (raw socket + non-terminated WSGI stream)
# ---------------------------------------------------------------------------


def test_non_terminated_chunked_style_wsgi_stream_overflow_returns_413(client, csrf_headers, monkeypatch):
    monkeypatch.setattr(config, "MAX_RECIPIENT_UPLOAD_REQUEST_BYTES", 32 * 1024)
    monkeypatch.setattr(config, "MAX_RECIPIENT_UPLOAD_BYTES", 32 * 1024)

    class _StreamingBody:
        def __init__(self, total_bytes: int) -> None:
            self.remaining = total_bytes
            self.bytes_read = 0

        def read(self, size: int = -1) -> bytes:
            if self.remaining <= 0:
                return b""
            n = self.remaining if size < 0 else min(size, self.remaining)
            self.remaining -= n
            self.bytes_read += n
            return b"A" * n

    stream = _StreamingBody(5 * 1024 * 1024)
    environ = {
        "SCRIPT_NAME": "",
        "QUERY_STRING": "",
        "REQUEST_METHOD": "POST",
        "PATH_INFO": "/api/recipients/upload",
        "SERVER_NAME": "localhost",
        "SERVER_PORT": "5001",
        "SERVER_PROTOCOL": "HTTP/1.1",
        "HTTP_HOST": "localhost:5001",
        "HTTP_ORIGIN": TRUSTED,
        "HTTP_X_MAILCO_TOKEN": csrf_headers["X-MailCo-Token"],
        "CONTENT_TYPE": "multipart/form-data; boundary=BOUND",
        "HTTP_TRANSFER_ENCODING": "chunked",
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": "http",
        "wsgi.input": stream,
        "wsgi.input_terminated": True,
        "wsgi.errors": io.StringIO(),
        "wsgi.multithread": True,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
    }
    statuses: list[str] = []
    resp_headers: list[list[tuple[str, str]]] = []
    body_chunks = list(
        client.application.wsgi_app(
            environ,
            lambda status, headers, exc_info=None: (statuses.append(status), resp_headers.append(headers)),
        )
    )
    assert statuses and statuses[0].startswith("413")
    assert b"exceeds maximum allowed size" in b"".join(body_chunks)
    # Stream stops immediately past the 32 KB budget instead of reading all 5 MB.
    assert stream.bytes_read <= 96 * 1024


def test_real_server_raw_socket_chunked_body_is_bounded(client, monkeypatch):
    from werkzeug.serving import make_server

    monkeypatch.setattr(config, "MAX_RECIPIENT_UPLOAD_REQUEST_BYTES", 32 * 1024)
    monkeypatch.setattr(config, "MAX_RECIPIENT_UPLOAD_BYTES", 32 * 1024)
    app = client.application
    try:
        server = make_server("127.0.0.1", 0, app, threaded=True)
    except PermissionError as exc:
        pytest.skip(f"Loopback socket bind blocked by OS sandbox: {exc}")
    port = server.server_port
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            c.request("GET", "/api/session", headers={"Host": "localhost", "Origin": TRUSTED})
        except PermissionError as exc:
            c.close()
            pytest.skip(f"Loopback TCP connect blocked by OS sandbox: {exc}")
        token = json.loads(c.getresponse().read())["token"]
        c.close()

        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        head = (
            "POST /api/recipients/upload HTTP/1.1\r\nHost: localhost\r\n"
            f"Origin: {TRUSTED}\r\nX-MailCo-Token: {token}\r\n"
            "Content-Type: multipart/form-data; boundary=BOUND\r\n"
            "Transfer-Encoding: chunked\r\n\r\n"
        )
        s.sendall(head.encode())
        try:
            sent = 0
            chunk = b"A" * 4096
            while sent < 300 * 1024:
                s.sendall(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                sent += len(chunk)
            s.sendall(b"0\r\n\r\n")
        except OSError:
            pass
        s.settimeout(5)
        data = b""
        try:
            while b"\r\n\r\n" not in data:
                part = s.recv(4096)
                if not part:
                    break
                data += part
        except OSError:
            pass
        s.close()
        assert data.startswith(b"HTTP/1.1 413") or data == b""
        # server is still healthy and bounded
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", "/api/health", headers={"Host": "localhost"})
        assert c.getresponse().status == 200
        c.close()
    finally:
        server.shutdown()
        t.join(timeout=5)


# ---------------------------------------------------------------------------
# 5. JSON hardening
# ---------------------------------------------------------------------------


def test_deep_json_nesting_returns_400_without_recursion_error(client, csrf_headers):
    hdr = dict(csrf_headers, **{"Content-Type": "application/json"})
    for payload in ("[" * 50_000, '{"a":' * 50_000, '{"content":' + "[" * 50_000 + "]" * 50_000 + "}"):
        resp = client.post("/api/template", data=payload, headers=hdr)
        assert resp.status_code == 400, payload[:12]
        assert resp.is_json


def test_json_depth_check_is_not_recursive(monkeypatch):
    from backend import payload_validation as pv

    src = Path(pv.__file__).read_text(encoding="utf-8")
    body = src.split("def _validate_json_tree", 1)[1].split("\ndef ", 1)[0]
    assert "_validate_json_tree(" not in body, "depth validation must be iterative"


def test_duplicate_json_keys_rejected(client, csrf_headers):
    hdr = dict(csrf_headers, **{"Content-Type": "application/json"})
    resp = client.post(
        "/api/campaigns",
        data='{"name": "A", "name": "B", "recipients": ["a@b.com"]}',
        headers=hdr,
    )
    assert resp.status_code == 400
    assert "duplicate" in resp.get_json()["error"].lower()


# ---------------------------------------------------------------------------
# 6. XLSX resource defenses
# ---------------------------------------------------------------------------


def _xlsx_zip(sheet_xml: bytes, workbook_xml: bytes | None = None, extra: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        )
        zf.writestr(
            "xl/workbook.xml",
            workbook_xml
            or b'<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>',
        )
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def _upload(client, headers, data: bytes, name: str):
    return client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(data), name)},
        headers=headers,
        content_type="multipart/form-data",
    )


def test_xlsx_doctype_and_entity_expansion_rejected(client, csrf_headers):
    laughs = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
        b'<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">]>'
        b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">&lol3;</workbook>'
    )
    for blob in (_xlsx_zip(b"<worksheet/>", workbook_xml=laughs), _xlsx_zip(laughs)):
        resp = _upload(client, csrf_headers, blob, "laughs.xlsx")
        assert resp.status_code == 400
        assert "doctype" in resp.get_json()["error"].lower() or "entity" in resp.get_json()["error"].lower()
    sst = _xlsx_zip(b"<worksheet/>", extra={"xl/sharedStrings.xml": laughs})
    assert _upload(client, csrf_headers, sst, "sst.xlsx").status_code == 400


def test_xlsx_forged_zip_sizes_cannot_bypass_actual_decompression_limits(client, csrf_headers):
    # Valid OOXML worksheet containing > 26 MB of actual XML (~2,000 rows x 13 KB whitespace/XML
    # so it stays well under the 5,000-row cap), with BOTH local-file headers (PK\x03\x04 offset 22)
    # and central-directory headers (PK\x01\x02 offset 24) forged to 100 bytes AND CRC checks masked
    # or tested directly via _inspect_xlsx_zip_archive + full upload route!
    row_xml = (
        b'<row r="1">' + (b" " * 13_500) + b'<c r="A1" t="inlineStr"><is><t>a@b.com</t></is></c></row>'
    )
    big_sheet = (
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        + b'<row r="1"><c r="A1" t="inlineStr"><is><t>email</t></is></c></row>'
        + (row_xml * 2_050)
        + b"</sheetData></worksheet>"
    )
    assert len(big_sheet) > config.MAX_XLSX_UNCOMPRESSED_BYTES
    blob = bytearray(_xlsx_zip(big_sheet))
    for sig, offset in ((b"PK\x01\x02", 24), (b"PK\x03\x04", 22)):
        pos = 0
        while True:
            pos = blob.find(sig, pos)
            if pos == -1:
                break
            blob[pos + offset : pos + offset + 4] = (100).to_bytes(4, "little")
            pos += 4
    start = time.monotonic()
    resp = _upload(client, csrf_headers, bytes(blob), "forged.xlsx")
    assert resp.status_code == 400
    err = resp.get_json()["error"].lower()
    assert ("uncompressed" in err or "compression ratio" in err or "forged" in err or "size mismatch" in err)
    assert time.monotonic() - start < 20


def test_xlsx_cell_count_bomb_rejected_before_parsing(client, csrf_headers):
    rows = b"".join(
        b'<row r="1">' + b"".join(b'<c r="A1" t="n"><v>%d</v></c>' % i for i in range(a, a + 1000)) + b"</row>"
        for a in range(0, 450_000, 1000)
    )
    sheet = b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + rows + b"</sheetData></worksheet>"
    resp = _upload(client, csrf_headers, _xlsx_zip(sheet), "cells.xlsx")
    assert resp.status_code == 400
    assert "cell" in resp.get_json()["error"].lower() or "ratio" in resp.get_json()["error"].lower()


def test_multipart_upload_never_spools_to_temp_files(client, csrf_headers, monkeypatch):
    import tempfile

    def _boom(*a, **k):
        raise AssertionError("temp file created during upload")

    monkeypatch.setattr(tempfile, "SpooledTemporaryFile", _boom)
    monkeypatch.setattr(tempfile, "TemporaryFile", _boom)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _boom)
    import werkzeug.formparser as fp

    monkeypatch.setattr(fp, "SpooledTemporaryFile", _boom, raising=False)
    monkeypatch.setattr(fp, "TemporaryFile", _boom, raising=False)
    rows = "\n".join(f"u{i}@example.com,Name {i},{'N' * 1800}" for i in range(900))
    csv_bytes = f"email,name,notes\n{rows}\n".encode()
    assert len(csv_bytes) > 1_500_000
    resp = _upload(client, csrf_headers, csv_bytes, "big.csv")
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["count"] == 900


def test_csv_quoted_commas_and_unicode_still_compatible(client, csrf_headers):
    data = 'email,name,company\nkenji@tokyo.jp,"佐藤, 健二","Tokyo, Tech ""KK"""\n'.encode()
    resp = _upload(client, csrf_headers, data, "q.csv")
    assert resp.status_code == 200
    rec = resp.get_json()["recipients"][0]
    assert rec["name"] == "佐藤, 健二" and rec["company"] == 'Tokyo, Tech "KK"'
    multiline = 'email,name,notes\na@b.com,Al,"line1\r\nline2"\n'.encode()
    assert _upload(client, csrf_headers, multiline, "m.csv").status_code == 400  # header-safety rule unchanged


def test_xlsx_renamed_to_xls_gives_clear_rename_guidance_while_ole2_xls_rejected(client, csrf_headers):
    xlsx_blob = _xlsx_zip(
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>'
    )
    renamed_resp = _upload(client, csrf_headers, xlsx_blob, "contacts.xls")
    assert renamed_resp.status_code == 400
    msg = renamed_resp.get_json()["error"].lower()
    assert ".xlsx" in msg and "rename" in msg

    ole2_blob = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
    ole2_resp = _upload(client, csrf_headers, ole2_blob, "legacy.xls")
    assert ole2_resp.status_code == 400
    assert "not supported" in ole2_resp.get_json()["error"].lower()


# ---------------------------------------------------------------------------
# 7. Template resource defenses
# ---------------------------------------------------------------------------


HOSTILE_TEMPLATES = [
    ("filter_center", "Subject: x\n\n{{ 'x'|center(1000000000) }}"),
    ("filter_indent", "Subject: x\n\n{{ 'x'|indent(1000000000) }}"),
    ("filter_wordwrap", "Subject: x\n\n{% set _ = 'x y'|wordwrap(1, wrapstring='Z' * 90000) %}ok"),
    ("str_ljust", "Subject: x\n\n{% set _ = 'x'.ljust(10000000) %}ok"),
    ("str_center", "Subject: x\n\n{% set _ = 'x'.center(10000000) %}ok"),
    ("str_zfill", "Subject: x\n\n{% set _ = '1'.zfill(10000000) %}ok"),
    ("printf_mod", "Subject: x\n\n{% set _ = '%10000000s' % 'x' %}ok"),
    ("str_format", "Subject: x\n\n{% set _ = '{:>10000000}'.format('x') %}ok"),
    ("replace_chain", "Subject: x\n\n{% set s = 'aaaaaaaaaa'|replace('a', 'z' * 50000) %}{% set _ = s|replace('z', 'y' * 20) %}ok"),
    (
        "deep_for_loops",
        "Subject: x\n\n{% for a in range(5) %}{% for b in range(5) %}{% for c in range(5) %}{% for d in range(5) %}x{% endfor %}{% endfor %}{% endfor %}{% endfor %}",
    ),
    ("tag_include", "Subject: x\n\n{% include 'other.txt' %}"),
    ("tag_import", "Subject: x\n\n{% import 'm.txt' as m %}"),
    ("tag_extends", "Subject: x\n\n{% extends 'base.txt' %}"),
    ("excessive_ast_nodes", "Subject: x\n\n" + "{{ name }}" * 2000),
]


@pytest.mark.parametrize(
    "case_id,hostile",
    HOSTILE_TEMPLATES,
    ids=[item[0] for item in HOSTILE_TEMPLATES],
)
def test_hostile_templates_rejected_on_save_preserving_previous(client, csrf_headers, case_id, hostile):
    good = "Subject: Hello {{ name }}\n\nBody"
    assert client.post("/api/template", headers=csrf_headers, json={"content": good}).status_code == 200
    before = Path(config.EMAIL_TEMPLATE_FILE).read_bytes()
    start = time.monotonic()
    resp = client.post("/api/template", headers=csrf_headers, json={"content": hostile})
    assert resp.status_code == 400, hostile[:60]
    assert time.monotonic() - start < 10
    assert Path(config.EMAIL_TEMPLATE_FILE).read_bytes() == before


def test_shipped_template_and_macros_loops_remain_compatible(client, csrf_headers):
    shipped = (Path(__file__).resolve().parent.parent / "email_template.txt").read_text(encoding="utf-8")
    assert client.post("/api/template", headers=csrf_headers, json={"content": shipped}).status_code == 200
    legit = (
        "{% set greet = 'Hi' %}{% macro sig(n) %}-- {{ n }}{% endmacro %}"
        "Subject: {{ greet }} {{ name }}\n\n"
        "{% for i in range(3) %}{% for j in range(3) %}{{ i }}{{ j }} {% endfor %}{% endfor %}"
        "{{ 'abc'|center(20) }}{{ 'x' * 10 }}{{ sig(name) }}{{ '%s!' % name }}"
    )
    assert client.post("/api/template", headers=csrf_headers, json={"content": legit}).status_code == 200


# ---------------------------------------------------------------------------
# 8. Legacy-data compatibility and error redaction
# ---------------------------------------------------------------------------


def _mock_smtp(monkeypatch):
    smtp = MagicMock()
    monkeypatch.setattr("backend.mailer.smtplib.SMTP_SSL", smtp)
    monkeypatch.setattr(config, "SENDER_EMAIL", "sender@example.com")
    monkeypatch.setattr(config, "APP_PASSWORD", "app-pass-1234")
    monkeypatch.setattr("time.sleep", lambda *_: None)
    return smtp


def test_legacy_campaign_data_remains_readable_and_sendable(client, csrf_headers, monkeypatch):
    smtp = _mock_smtp(monkeypatch)
    Path(config.EMAIL_TEMPLATE_FILE).write_text(
        "Subject: {{ company }} " + ("S" * 300) + "\n\nHello {{ name }}", encoding="utf-8"
    )
    far = (datetime.now(timezone.utc) + timedelta(days=800)).strftime("%Y-%m-%dT%H:%M:%SZ")
    legacy = {
        "id": 424242,
        "name": "N" * 180,
        "status": "scheduled",
        "scheduledAt": far,
        "scheduledTimezone": "UTC",
        "recipients": [
            {
                "email": "legacy@example.com",
                "name": "L" * 450,
                "company": "C" * 300,
                "position": "P",
                "industry": "I" * 300,
                "location": "",
            }
        ],
        "emails": [],
        "stats": {"total": 1, "sent": 0, "failed": 0, "opened": 0, "replied": 0},
    }
    save_campaigns([legacy])
    listed = client.get("/api/campaigns").get_json()
    assert listed[0]["name"] == "N" * 180 and listed[0]["scheduledAt"] == far
    from backend.campaigns.sender import execute_campaign_send

    result, status = execute_campaign_send(424242)
    assert status == 200, result
    assert result["sent"] == 1 and result["failed"] == 0
    assert smtp.called


def test_error_responses_do_not_echo_payload_values(client, csrf_headers):
    sentinel = "SENTINEL_VALUE_9137"
    near = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r1 = client.post(
        "/api/campaigns",
        headers=csrf_headers,
        json={"name": "X", "recipients": ["a@b.com"], "scheduledAt": sentinel},
    )
    r2 = client.post(
        "/api/campaigns",
        headers=csrf_headers,
        json={"name": "X", "recipients": ["a@b.com"], "scheduledAt": near, "scheduledTimezone": sentinel},
    )
    for r in (r1, r2):
        assert r.status_code == 400
        assert sentinel not in r.get_data(as_text=True)


def test_scheduler_failure_does_not_persist_raw_exception_text(monkeypatch):
    from backend.campaigns import scheduler

    past = (datetime.now(timezone.utc) - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    save_campaigns(
        [
            {
                "id": 77,
                "name": "S",
                "status": "scheduled",
                "scheduledAt": past,
                "scheduledTimezone": "UTC",
                "recipients": [{"email": "a@b.com"}],
                "emails": [],
                "stats": {"total": 1, "sent": 0, "failed": 0, "opened": 0, "replied": 0},
            }
        ]
    )
    monkeypatch.setattr(
        scheduler, "execute_campaign_send", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("C:\\secret\\path TOKEN_ABC"))
    )
    scheduler.run_scheduler_tick_once()
    saved = json.loads(Path(config.CAMPAIGNS_FILE).read_text(encoding="utf-8"))
    assert saved[0]["status"] == "failed"
    assert "TOKEN_ABC" not in json.dumps(saved) and "secret" not in saved[0]["lastError"]
