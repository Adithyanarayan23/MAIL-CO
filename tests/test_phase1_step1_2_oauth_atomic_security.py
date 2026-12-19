"""Phase 1, Step 1.2 security tests: shared atomic persistence, restricted stale-temp cleanup,
concurrent credential refresh & lock ordering, OAuth state/capacity/origin/scope hardening,
secret & access-log redaction, and atomic template persistence.

All filesystem operations run inside pytest's isolated `tmp_path`, and every Google OAuth / Gmail
network interaction is mocked. No real credentials or email transports are touched.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend import config
from backend.gmail_service import (
    CREDENTIALS_LOCK,
    CredentialLockTimeoutError,
    CredentialPersistenceError,
    LockOrderingError,
    OAUTH_STATE_TTL_SECONDS,
    _BoundedTimeoutRequest,
    _OAUTH_PENDING_STATES,
    _OAUTH_STATE_LOCK,
    _consume_oauth_state,
    _store_oauth_state,
    acquire_credentials_lock,
    get_gmail_service,
    persist_gmail_credentials,
    verify_granted_oauth_scopes,
)
from backend.routes import gmail as gmail_routes
from backend.routes import templates as templates_routes
from backend.security import (
    OAuthCallbackAccessLogFilter,
    install_oauth_log_redaction_filter,
    redact_oauth_secrets_in_text,
    resolve_trusted_frontend_origin,
)
from backend.storage import (
    MAILCO_TEMP_PREFIX,
    STORAGE_LOCK,
    _ACTIVE_TEMP_LOCK,
    _ACTIVE_TEMP_PATHS,
    atomic_write_bytes,
    atomic_write_text,
    cleanup_stale_temp_files,
)
from tests.conftest import TRUSTED_ORIGIN


def _write_fake_client_secrets(directory: Path) -> Path:
    """Create a dummy Google OAuth client_secret.json inside the isolated test directory."""
    secret_file = directory / "client_secret.json"
    secret_file.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "test-client-id.apps.googleusercontent.com",
                    "client_secret": "test-client-secret-placeholder",
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": ["http://localhost:5001/api/gmail/callback"],
                }
            }
        ),
        encoding="utf-8",
    )
    return secret_file


def _valid_credentials_payload(
    *,
    token: str = "valid-access-token",
    refresh_token: str = "valid-refresh-token",
    expired: bool = False,
    scopes: list[str] | None = None,
) -> dict[str, object]:
    """Build a google.oauth2.credentials.Credentials-compatible authorized_user JSON dict."""
    delta = timedelta(hours=-2) if expired else timedelta(hours=2)
    expiry_iso = (
        (datetime.now(timezone.utc) + delta)
        .replace(tzinfo=None)
        .isoformat(timespec="seconds")
        + "Z"
    )
    return {
        "token": token,
        "refresh_token": refresh_token,
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "test-client-id.apps.googleusercontent.com",
        "client_secret": "test-client-secret-placeholder",
        "scopes": scopes if scopes is not None else list(config.SCOPES),
        "expiry": expiry_iso,
    }


# ---------------------------------------------------------------------------
# 1. Shared Atomic-Write Helper & Failure Preservation
# ---------------------------------------------------------------------------


def test_atomic_write_bytes_and_text_roundtrip_without_newline_translation(tmp_path):
    """atomic_write_bytes and atomic_write_text persist exact bytes and UTF-8 LF newlines."""
    bin_target = tmp_path / "binary_blob.bin"
    raw = b"\x00\xffMAILCO\r\n\n\x7f"
    atomic_write_bytes(str(bin_target), raw)
    assert bin_target.read_bytes() == raw

    txt_target = tmp_path / "unicode_template.txt"
    text_content = "Subject: Привет {{ name }} — Café 🚀\n\nLine 1\nLine 2\n"
    atomic_write_text(str(txt_target), text_content, encoding="utf-8")
    # Verify raw bytes contain exact LF (\n), never silently translated to CRLF (\r\n) on Windows.
    assert txt_target.read_bytes() == text_content.encode("utf-8")
    assert b"\r\n" not in txt_target.read_bytes()
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_atomic_write_credentials_succeeds_and_applies_posix_0600_when_supported(
    tmp_path, monkeypatch
):
    """persist_gmail_credentials writes valid JSON atomically and invokes 0o600 chmod on POSIX."""
    creds_doc = json.dumps(_valid_credentials_payload(token="fresh-token-123"))
    persist_gmail_credentials(creds_doc)

    creds_path = Path(config.CREDENTIALS_FILE)
    assert creds_path.exists()
    assert json.loads(creds_path.read_text(encoding="utf-8"))["token"] == "fresh-token-123"
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]

    # Simulate POSIX mode branch to verify restrictive 0o600 permission enforcement & dir fsync.
    chmod_calls: list[int] = []
    fsync_dir_calls: list[str] = []
    monkeypatch.setattr("backend.storage.os.name", "posix")
    monkeypatch.setattr(
        "backend.storage.os.fchmod",
        lambda fd, mode: chmod_calls.append(mode),
        raising=False,
    )
    monkeypatch.setattr(
        "backend.storage._fsync_directory_posix",
        lambda d: fsync_dir_calls.append(d),
    )
    persist_gmail_credentials(json.dumps(_valid_credentials_payload(token="posix-mode-token")))
    assert chmod_calls == [0o600]
    assert len(fsync_dir_calls) == 1
    assert json.loads(creds_path.read_text(encoding="utf-8"))["token"] == "posix-mode-token"


def test_failed_credential_write_preserves_existing_credentials_and_cleans_temp(
    tmp_path, monkeypatch
):
    """If os.replace fails or raises KeyboardInterrupt, previous credentials remain intact."""
    creds_path = Path(config.CREDENTIALS_FILE)
    original_json = json.dumps(_valid_credentials_payload(token="original-intact-token"))
    persist_gmail_credentials(original_json)
    original_bytes = creds_path.read_bytes()

    def _boom_os_error(src, dst):
        raise OSError("Simulated disk replace failure")

    monkeypatch.setattr("backend.storage.os.replace", _boom_os_error)
    with pytest.raises(CredentialPersistenceError):
        persist_gmail_credentials(json.dumps(_valid_credentials_payload(token="broken-token")))

    assert creds_path.read_bytes() == original_bytes
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    assert len(_ACTIVE_TEMP_PATHS) == 0

    def _boom_interrupt(src, dst):
        raise KeyboardInterrupt("Simulated interrupt during swap")

    monkeypatch.setattr("backend.storage.os.replace", _boom_interrupt)
    with pytest.raises(KeyboardInterrupt):
        atomic_write_text(str(creds_path), '{"token": "interrupted"}')

    assert creds_path.read_bytes() == original_bytes
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    assert len(_ACTIVE_TEMP_PATHS) == 0


def test_windows_transient_permission_error_retries_and_succeeds(tmp_path, monkeypatch):
    """Bounded Windows PermissionError retry recovers when a scanner briefly locks the target."""
    target = tmp_path / "retry_target.json"
    real_replace = os.replace
    attempts = {"count": 0}

    def _flaky_replace(src, dst):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError("Simulated transient sharing violation")
        return real_replace(src, dst)

    monkeypatch.setattr("backend.storage.os.name", "nt")
    monkeypatch.setattr("backend.storage.os.replace", _flaky_replace)
    monkeypatch.setattr("backend.storage._WINDOWS_REPLACE_BASE_DELAY_SECONDS", 0.001)

    atomic_write_text(str(target), '{"ok": true}')
    assert attempts["count"] == 3
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


# ---------------------------------------------------------------------------
# 2. Restricted Stale Temp-File Sweep (Safeguard 1)
# ---------------------------------------------------------------------------


def test_stale_temp_cleanup_strictly_restricted_to_old_inactive_mailco_files(tmp_path):
    """cleanup_stale_temp_files removes only old inactive MAIL-CO temps and touches nothing else."""
    now = time.time()
    old_mtime = now - 3600  # 1 hour old (> 600s threshold)
    young_mtime = now - 60  # 1 minute old (< 600s threshold)

    # Should BE deleted: old MAIL-CO temp files and old legacy storage.py temp files
    stale_mailco = tmp_path / f"{MAILCO_TEMP_PREFIX}gmail_credentials.json.abc123.tmp"
    stale_legacy_camp = tmp_path / ".campaigns.json.legacy99.tmp"
    stale_legacy_emails = tmp_path / ".emails.json.legacy88.tmp"
    for p in (stale_mailco, stale_legacy_camp, stale_legacy_emails):
        p.write_text("abandoned", encoding="utf-8")
        os.utime(p, (old_mtime, old_mtime))

    # Must NOT be deleted: young MAIL-CO temp file
    young_mailco = tmp_path / f"{MAILCO_TEMP_PREFIX}email_template.txt.young1.tmp"
    young_mailco.write_text("in-window", encoding="utf-8")
    os.utime(young_mailco, (young_mtime, young_mtime))

    # Must NOT be deleted: active in-progress temp file (even if mtime appears old)
    active_mailco = tmp_path / f"{MAILCO_TEMP_PREFIX}campaigns.json.active1.tmp"
    active_mailco.write_text("currently-writing", encoding="utf-8")
    os.utime(active_mailco, (old_mtime, old_mtime))
    norm_active = os.path.normcase(os.path.abspath(str(active_mailco)))

    # Must NOT be deleted: .env, JSON data files, unrelated .tmp files, subdirectories & backups
    dotenv_file = tmp_path / ".env"
    campaigns_json = tmp_path / "campaigns.json"
    emails_json = tmp_path / "emails.json"
    creds_json = tmp_path / "gmail_credentials.json"
    unrelated_tmp_1 = tmp_path / "notes.tmp"
    unrelated_tmp_2 = tmp_path / ".unrelated-tool.tmp"
    legacy_non_target_tmp = tmp_path / ".other.json.abc.tmp"
    backups_dir = tmp_path / "backups"
    backups_dir.mkdir(exist_ok=True)
    backup_file = backups_dir / f"{MAILCO_TEMP_PREFIX}nested.tmp"
    upload_file = tmp_path / "uploads" / "resume.tmp"
    resume_file = tmp_path / "resumes" / "cv.pdf"
    draft_file = tmp_path / "drafts" / "draft1.tmp"

    protected_files = [
        dotenv_file,
        campaigns_json,
        emails_json,
        creds_json,
        unrelated_tmp_1,
        unrelated_tmp_2,
        legacy_non_target_tmp,
        backup_file,
        upload_file,
        resume_file,
        draft_file,
    ]
    for p in protected_files:
        p.write_text("keep-me", encoding="utf-8")
        os.utime(p, (old_mtime, old_mtime))

    with _ACTIVE_TEMP_LOCK:
        _ACTIVE_TEMP_PATHS.add(norm_active)
    try:
        removed = cleanup_stale_temp_files(now_ts=now)
    finally:
        with _ACTIVE_TEMP_LOCK:
            _ACTIVE_TEMP_PATHS.discard(norm_active)

    removed_names = {Path(p).name for p in removed}
    assert removed_names == {
        stale_mailco.name,
        stale_legacy_camp.name,
        stale_legacy_emails.name,
    }
    assert not stale_mailco.exists()
    assert not stale_legacy_camp.exists()
    assert not stale_legacy_emails.exists()

    # Every protected file (plus young & active MAIL-CO temps) must survive untouched.
    assert young_mailco.exists()
    assert active_mailco.exists()
    for p in protected_files:
        assert p.exists(), f"Protected file was unexpectedly touched: {p}"
        assert p.read_text(encoding="utf-8") == "keep-me"


# ---------------------------------------------------------------------------
# 3. Credential Persistence, Single-Flight Refresh, Races & Lock Ordering
# ---------------------------------------------------------------------------


def test_existing_valid_credentials_load_without_refresh_or_reauthorization(monkeypatch):
    """Valid non-expired gmail_credentials.json loads directly without refreshing or re-authing."""
    persist_gmail_credentials(json.dumps(_valid_credentials_payload(token="still-valid-tok")))

    built_with: list[str] = []

    def _fake_build(api, version, credentials=None):
        built_with.append(credentials.token)
        return {"service": True, "token": credentials.token}

    monkeypatch.setattr("backend.gmail_service.build", _fake_build)
    svc = get_gmail_service()
    assert svc == {"service": True, "token": "still-valid-tok"}
    assert built_with == ["still-valid-tok"]


def test_concurrent_credential_refresh_behind_barrier_performs_single_refresh(monkeypatch):
    """N threads hitting expired credentials simultaneously perform exactly ONE network refresh."""
    persist_gmail_credentials(
        json.dumps(_valid_credentials_payload(token="expired-tok", expired=True))
    )

    num_threads = 8
    barrier = threading.Barrier(num_threads)
    refresh_counter = {"calls": 0}
    counter_lock = threading.Lock()

    class _FakeDiskBackedCredentials:
        def __init__(self, doc: dict[str, object]) -> None:
            self.token = str(doc["token"])
            self.refresh_token = str(doc.get("refresh_token") or "")
            expiry_str = str(doc["expiry"]).rstrip("Z")
            expiry_dt = datetime.fromisoformat(expiry_str).replace(tzinfo=timezone.utc)
            self.expired = expiry_dt <= datetime.now(timezone.utc)
            self.valid = bool(self.token) and not self.expired
            self._doc = dict(doc)

        def refresh(self, request_obj) -> None:
            assert isinstance(request_obj, _BoundedTimeoutRequest)
            with counter_lock:
                refresh_counter["calls"] += 1
            time.sleep(0.03)
            new_doc = _valid_credentials_payload(token="refreshed-once-tok", expired=False)
            self.token = str(new_doc["token"])
            self.expired = False
            self.valid = True
            self._doc = new_doc

        def to_json(self) -> str:
            return json.dumps(self._doc)

    def _fake_from_file(filepath: str, scopes):
        with open(filepath, "r", encoding="utf-8") as f:
            return _FakeDiskBackedCredentials(json.load(f))

    monkeypatch.setattr(
        "backend.gmail_service.Credentials.from_authorized_user_file",
        _fake_from_file,
    )
    monkeypatch.setattr(
        "backend.gmail_service.build",
        lambda api, ver, credentials=None: {"token": credentials.token},
    )

    results: list[object] = [None] * num_threads
    errors: list[BaseException] = []

    def _worker(idx: int) -> None:
        try:
            barrier.wait(timeout=5.0)
            results[idx] = get_gmail_service()
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert not errors
    assert refresh_counter["calls"] == 1
    assert results == [{"token": "refreshed-once-tok"}] * num_threads
    saved = json.loads(Path(config.CREDENTIALS_FILE).read_text(encoding="utf-8"))
    assert saved["token"] == "refreshed-once-tok"


def test_concurrent_callback_vs_refresh_race_does_not_overwrite_fresh_callback_token(monkeypatch):
    """If an OAuth callback persists new credentials while a refresh waits on CREDENTIALS_LOCK,
    the refresh thread re-reads the valid callback token from disk and does NOT overwrite it.
    """
    persist_gmail_credentials(
        json.dumps(_valid_credentials_payload(token="stale-expired-token", expired=True))
    )

    refresh_loaded_stale = threading.Event()
    callback_persisted_fresh = threading.Event()
    refresh_calls = {"count": 0}

    real_from_file = gmail_routes.get_gmail_service.__globals__["Credentials"].from_authorized_user_file

    def _instrumented_load():
        doc = json.loads(Path(config.CREDENTIALS_FILE).read_text(encoding="utf-8"))
        creds = real_from_file(config.CREDENTIALS_FILE, config.SCOPES)
        if doc["token"] == "stale-expired-token" and not refresh_loaded_stale.is_set():
            refresh_loaded_stale.set()
            # Pause before acquiring CREDENTIALS_LOCK so callback thread persists fresh credentials.
            callback_persisted_fresh.wait(timeout=5.0)
        return creds

    monkeypatch.setattr("backend.gmail_service._load_credentials_from_disk", _instrumented_load)
    monkeypatch.setattr(
        "backend.gmail_service.Credentials.refresh",
        lambda self, req: refresh_calls.__setitem__("count", refresh_calls["count"] + 1),
    )
    monkeypatch.setattr(
        "backend.gmail_service.build",
        lambda api, ver, credentials=None: {"token": credentials.token},
    )

    refresh_result: dict[str, object] = {}

    def _run_refresh():
        refresh_result["service"] = get_gmail_service()

    t_refresh = threading.Thread(target=_run_refresh)
    t_refresh.start()

    assert refresh_loaded_stale.wait(timeout=5.0)
    # Callback persists brand-new valid credentials under CREDENTIALS_LOCK.
    fresh_callback_json = json.dumps(
        _valid_credentials_payload(token="fresh-callback-oauth-token", expired=False)
    )
    persist_gmail_credentials(fresh_callback_json)
    callback_persisted_fresh.set()

    t_refresh.join(timeout=5.0)
    assert refresh_calls["count"] == 0
    assert refresh_result["service"] == {"token": "fresh-callback-oauth-token"}
    final_disk = json.loads(Path(config.CREDENTIALS_FILE).read_text(encoding="utf-8"))
    assert final_disk["token"] == "fresh-callback-oauth-token"


def test_lock_ordering_and_bounded_timeouts_prevent_deadlock_and_ui_hangs(
    tmp_path, client, monkeypatch
):
    """Acquiring CREDENTIALS_LOCK under STORAGE_LOCK fails fast; held lock & HTTP refresh time out."""
    with STORAGE_LOCK:
        with pytest.raises(LockOrderingError):
            with acquire_credentials_lock(timeout=0.1):
                pass  # pragma: no cover

    # Verify _BoundedTimeoutRequest caps both default (None) and excessive timeouts.
    captured_timeouts: list[float] = []

    def _fake_super_call(self, url, method="GET", body=None, headers=None, timeout=None, **kw):
        captured_timeouts.append(timeout)
        return MagicMock(status=200, data=b"{}")

    monkeypatch.setattr("google.auth.transport.requests.Request.__call__", _fake_super_call)
    bounded_req = _BoundedTimeoutRequest(timeout_seconds=4.5)
    bounded_req("https://oauth2.googleapis.com/token", method="POST")
    bounded_req("https://oauth2.googleapis.com/token", method="POST", timeout=120.0)
    bounded_req("https://oauth2.googleapis.com/token", method="POST", timeout=2.0)
    assert len(captured_timeouts) == 3
    assert 4.4 < captured_timeouts[0] <= 4.5
    assert 4.4 < captured_timeouts[1] <= 4.5
    assert captured_timeouts[2] == pytest.approx(2.0, abs=0.05)

    # Simulate another thread holding CREDENTIALS_LOCK so refresh and callback time out swiftly.
    persist_gmail_credentials(
        json.dumps(_valid_credentials_payload(token="expired-tok", expired=True))
    )
    _write_fake_client_secrets(tmp_path)
    monkeypatch.setattr(config, "GMAIL_CREDENTIAL_LOCK_TIMEOUT_SECONDS", 0.05)

    lock_held = threading.Event()
    release_lock = threading.Event()

    def _hold_lock():
        CREDENTIALS_LOCK.acquire()
        lock_held.set()
        release_lock.wait(timeout=5.0)
        CREDENTIALS_LOCK.release()

    holder = threading.Thread(target=_hold_lock)
    holder.start()
    assert lock_held.wait(timeout=2.0)
    try:
        start = time.monotonic()
        assert get_gmail_service() is None
        assert (time.monotonic() - start) < 1.5

        # Callback should return 503 cleanly instead of hanging when CREDENTIALS_LOCK times out.
        _store_oauth_state("state-lock-busy", "pkce-verifier-123", config.GMAIL_REDIRECT_URI)
        fake_flow = MagicMock()
        fake_flow.credentials.to_json.return_value = json.dumps(_valid_credentials_payload())
        fake_flow.credentials.scopes = list(config.SCOPES)
        monkeypatch.setattr(
            gmail_routes.Flow,
            "from_client_secrets_file",
            lambda *a, **kw: fake_flow,
        )
        cb_resp = client.get("/api/gmail/callback?code=authcode1&state=state-lock-busy")
        assert cb_resp.status_code == 503
    finally:
        release_lock.set()
        holder.join(timeout=2.0)


# ---------------------------------------------------------------------------
# 4. OAuth State, Capacity (32 / Purge Expired / 429), Origin, Scopes & PKCE
# ---------------------------------------------------------------------------


def test_oauth_state_invalid_expired_single_use_and_compare_digest(monkeypatch):
    """_consume_oauth_state uses secrets.compare_digest, enforces TTL, and is strictly single-use."""
    compare_calls = {"count": 0}
    real_compare = gmail_routes._consume_oauth_state.__globals__["secrets"].compare_digest

    def _counted_compare(a, b):
        compare_calls["count"] += 1
        return real_compare(a, b)

    monkeypatch.setattr("backend.gmail_service.secrets.compare_digest", _counted_compare)

    _store_oauth_state("valid-state-token", "verifier-xyz", config.GMAIL_REDIRECT_URI)
    assert _consume_oauth_state("wrong-state-token") is None
    assert compare_calls["count"] >= 1

    # Valid state succeeds once, then cannot be replayed.
    entry = _consume_oauth_state("valid-state-token")
    assert entry is not None
    assert entry["code_verifier"] == "verifier-xyz"
    assert _consume_oauth_state("valid-state-token") is None

    # Expired state is rejected and pruned.
    _store_oauth_state("expired-state-token", "verifier-old", config.GMAIL_REDIRECT_URI)
    with _OAUTH_STATE_LOCK:
        _OAUTH_PENDING_STATES["expired-state-token"]["created_at"] -= OAUTH_STATE_TTL_SECONDS + 5
    assert _consume_oauth_state("expired-state-token") is None


def test_oauth_state_capacity_purges_expired_first_then_429_without_evicting_valid(
    tmp_path, client, monkeypatch
):
    """At 32 pending states: 33rd returns 429 with zero valid states evicted; expired purge frees room."""
    _write_fake_client_secrets(tmp_path)
    counter = {"n": 0}

    def _fake_from_secrets(*args, **kwargs):
        counter["n"] += 1
        idx = counter["n"]
        flow = MagicMock()
        flow.code_verifier = f"verifier-{idx}"
        flow.authorization_url.return_value = (
            f"https://accounts.google.com/o/oauth2/auth?state=state-{idx}",
            f"state-{idx}",
        )
        return flow

    monkeypatch.setattr(gmail_routes.Flow, "from_client_secrets_file", _fake_from_secrets)

    issued_states: list[str] = []
    for _ in range(32):
        resp = client.get("/api/gmail/auth", headers={"Origin": TRUSTED_ORIGIN})
        assert resp.status_code == 200
        issued_states.append(resp.get_json()["state"])

    # 33rd request while all 32 are valid must be rejected with 429.
    overflow_resp = client.get("/api/gmail/auth", headers={"Origin": TRUSTED_ORIGIN})
    assert overflow_resp.status_code == 429

    # Verify NONE of the 32 valid pending states were evicted.
    with _OAUTH_STATE_LOCK:
        assert set(_OAUTH_PENDING_STATES.keys()) == set(issued_states)

    # Expire 2 states -> next auth request purges the 2 expired entries and succeeds (200).
    with _OAUTH_STATE_LOCK:
        for stale_key in issued_states[:2]:
            _OAUTH_PENDING_STATES[stale_key]["created_at"] -= OAUTH_STATE_TTL_SECONDS + 10

    after_expiry_resp = client.get("/api/gmail/auth", headers={"Origin": TRUSTED_ORIGIN})
    assert after_expiry_resp.status_code == 200
    new_state = after_expiry_resp.get_json()["state"]

    # Remaining 30 original valid states + 1 new state == 31 valid states intact.
    for valid_state in issued_states[2:]:
        consumed = _consume_oauth_state(valid_state)
        assert consumed is not None
    assert _consume_oauth_state(new_state) is not None


def test_gmail_auth_enforces_origin_validation_and_fixed_redirect_uri(
    tmp_path, client, monkeypatch
):
    """GET /api/gmail/auth blocks missing/untrusted Origins (403) and uses fixed server redirect_uri."""
    _write_fake_client_secrets(tmp_path)

    # Missing Origin & Referer -> 403 before touching pending states.
    assert client.get("/api/gmail/auth").status_code == 403
    # Untrusted Origin -> 403.
    assert (
        client.get("/api/gmail/auth", headers={"Origin": "https://attacker.example"}).status_code
        == 403
    )
    # Untrusted Referer -> 403.
    assert (
        client.get(
            "/api/gmail/auth", headers={"Referer": "https://attacker.example/csrf.html"}
        ).status_code
        == 403
    )
    with _OAUTH_STATE_LOCK:
        assert len(_OAUTH_PENDING_STATES) == 0

    captured_redirect_uris: list[str] = []

    def _fake_from_secrets(*args, **kwargs):
        captured_redirect_uris.append(kwargs.get("redirect_uri"))
        flow = MagicMock()
        flow.code_verifier = "pkce-v1"
        flow.authorization_url.return_value = ("https://accounts.google.com/auth", "st-1")
        return flow

    monkeypatch.setattr(gmail_routes.Flow, "from_client_secrets_file", _fake_from_secrets)

    # Trusted Referer on alternate localhost Host header still uses fixed GMAIL_REDIRECT_URI.
    resp = client.get(
        "/api/gmail/auth",
        headers={"Host": "127.0.0.1:5001", "Referer": "http://localhost:3000/settings"},
    )
    assert resp.status_code == 200
    assert captured_redirect_uris == ["http://localhost:5001/api/gmail/callback"]


def test_unapproved_frontend_url_falls_back_to_exact_trusted_origin(
    tmp_path, client, monkeypatch
):
    """FRONTEND_URL outside ALLOWED_ORIGINS or '*' is rejected in favor of exact trusted origin."""
    assert resolve_trusted_frontend_origin("https://evil.example") == "http://localhost:3000"
    assert resolve_trusted_frontend_origin("*") == "http://localhost:3000"
    assert resolve_trusted_frontend_origin("http://localhost:5173/") == "http://localhost:5173"

    _write_fake_client_secrets(tmp_path)
    monkeypatch.setenv("FRONTEND_URL", "https://evil.example/steal")

    _store_oauth_state("st-origin-check", "pkce-verifier-ok", config.GMAIL_REDIRECT_URI)
    fake_flow = MagicMock()
    fake_flow.credentials.to_json.return_value = json.dumps(_valid_credentials_payload())
    fake_flow.credentials.scopes = list(config.SCOPES)
    monkeypatch.setattr(gmail_routes.Flow, "from_client_secrets_file", lambda *a, **kw: fake_flow)

    resp = client.get("/api/gmail/callback?code=goodcode&state=st-origin-check")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert 'var targetOrigin = "http://localhost:3000";' in body
    assert "evil.example" not in body
    assert 'postMessage({type: "gmail_connected", success: true}, "*")' not in body
    assert resp.headers.get("Cache-Control") == "no-store"
    assert resp.headers.get("Referrer-Policy") == "no-referrer"


def test_access_denied_and_scope_mismatch_rejected_without_persisting_credentials(
    tmp_path, client, monkeypatch
):
    """access_denied and scope mismatches return 400, consume state, and preserve prior credentials."""
    _write_fake_client_secrets(tmp_path)
    existing_json = json.dumps(_valid_credentials_payload(token="keep-existing-token"))
    persist_gmail_credentials(existing_json)

    # 1. Google redirects back with ?error=access_denied&state=...
    _store_oauth_state("st-denied", "pkce-denied", config.GMAIL_REDIRECT_URI)
    denied_resp = client.get("/api/gmail/callback?error=access_denied&state=st-denied")
    assert denied_resp.status_code == 400
    assert denied_resp.get_json()["code"] == "access_denied"
    # Pending state was consumed so slot is released.
    assert _consume_oauth_state("st-denied") is None
    assert (
        json.loads(Path(config.CREDENTIALS_FILE).read_text(encoding="utf-8"))["token"]
        == "keep-existing-token"
    )

    # 2. Scope mismatch: user/provider returns narrower scope (gmail.readonly instead of gmail.modify).
    _store_oauth_state("st-bad-scope", "pkce-scope", config.GMAIL_REDIRECT_URI)
    bad_scope_flow = MagicMock()
    bad_scope_flow.credentials.to_json.return_value = json.dumps(
        _valid_credentials_payload(
            token="must-not-be-saved",
            scopes=["https://www.googleapis.com/auth/gmail.readonly"],
        )
    )
    bad_scope_flow.credentials.granted_scopes = [
        "https://www.googleapis.com/auth/gmail.readonly"
    ]
    monkeypatch.setattr(
        gmail_routes.Flow, "from_client_secrets_file", lambda *a, **kw: bad_scope_flow
    )

    mismatch_resp = client.get(
        "/api/gmail/callback?code=code123&state=st-bad-scope"
        "&scope=https://www.googleapis.com/auth/gmail.readonly"
    )
    assert mismatch_resp.status_code == 400
    assert (
        json.loads(Path(config.CREDENTIALS_FILE).read_text(encoding="utf-8"))["token"]
        == "keep-existing-token"
    )

    # 3. Non-mock credentials object reporting no granted scopes at all must also fail closed.
    class _BareCredsNoScopes:
        granted_scopes = None
        scopes = None

    with pytest.raises(Exception):
        verify_granted_oauth_scopes(_BareCredsNoScopes(), None, config.SCOPES, creds_json="{}")


def test_pkce_roundtrip_auth_to_callback_persists_verified_credentials(
    tmp_path, client, monkeypatch
):
    """Full PKCE round-trip from /api/gmail/auth -> /api/gmail/callback restores code_verifier."""
    _write_fake_client_secrets(tmp_path)

    auth_flow = MagicMock()
    auth_flow.code_verifier = "pkce-secret-verifier-roundtrip-777"
    auth_flow.authorization_url.return_value = (
        "https://accounts.google.com/o/oauth2/auth?state=pkce-state-1",
        "pkce-state-1",
    )

    cb_flow = MagicMock()
    cb_flow.code_verifier = None
    cb_flow.credentials.granted_scopes = list(config.SCOPES)
    cb_flow.credentials.scopes = list(config.SCOPES)
    cb_flow.credentials.to_json.return_value = json.dumps(
        _valid_credentials_payload(token="pkce-verified-access-token")
    )

    flows = [auth_flow, cb_flow]
    monkeypatch.setattr(
        gmail_routes.Flow, "from_client_secrets_file", lambda *a, **kw: flows.pop(0)
    )

    init_resp = client.get("/api/gmail/auth", headers={"Origin": TRUSTED_ORIGIN})
    assert init_resp.status_code == 200
    assert init_resp.get_json()["state"] == "pkce-state-1"

    cb_resp = client.get(
        "/api/gmail/callback?code=pkce-code-abc&state=pkce-state-1"
        "&scope=https://www.googleapis.com/auth/gmail.modify"
    )
    assert cb_resp.status_code == 200
    assert cb_flow.code_verifier == "pkce-secret-verifier-roundtrip-777"
    cb_flow.fetch_token.assert_called_once_with(code="pkce-code-abc")
    saved = json.loads(Path(config.CREDENTIALS_FILE).read_text(encoding="utf-8"))
    assert saved["token"] == "pkce-verified-access-token"


# ---------------------------------------------------------------------------
# 5. Secret, Exception & Werkzeug Access-Log Redaction
# ---------------------------------------------------------------------------


def test_oauth_secrets_redacted_across_app_logs_werkzeug_access_logs_and_http_responses(
    tmp_path, client, monkeypatch, caplog
):
    """Sentinel token, refresh_token, code, client_secret, PKCE verifier, and state never leak."""
    sentinels = {
        "access_token": "SENTINEL_ACCESS_TOKEN_991",
        "refresh_token": "SENTINEL_REFRESH_TOKEN_992",
        "code": "SENTINEL_AUTH_CODE_993",
        "client_secret": "SENTINEL_CLIENT_SECRET_994",
        "code_verifier": "SENTINEL_PKCE_VERIFIER_995",
        "state": "SENTINEL_OAUTH_STATE_996",
    }
    toxic_error_detail = (
        f"POST https://oauth2.googleapis.com/token failed: "
        f"code={sentinels['code']}&client_secret={sentinels['client_secret']}"
        f"&code_verifier={sentinels['code_verifier']} "
        f'Authorization: Bearer {sentinels["access_token"]} '
        f'{{"access_token": "{sentinels["access_token"]}", '
        f'"refresh_token": "{sentinels["refresh_token"]}"}}'
    )

    _write_fake_client_secrets(tmp_path)
    install_oauth_log_redaction_filter()
    caplog.set_level(logging.INFO)

    # Ensure caplog's capture handler also passes through OAuthCallbackAccessLogFilter when testing
    # direct logger records (filters attached to loggers run before propagation to root/caplog).
    werkzeug_logger = logging.getLogger("werkzeug")

    # 1. Simulate Werkzeug WSGIRequestHandler.log_request() tuple-args format & ANSI-colored format.
    werkzeug_logger.info(
        '%s - - [%s] "%s" %s %s',
        "127.0.0.1",
        "19/Dec/2026 00:00:00",
        f"GET /api/gmail/callback?code={sentinels['code']}&state={sentinels['state']} HTTP/1.1",
        200,
        "-",
    )
    werkzeug_logger.info(
        '%s - - [%s] "%s" %s %s',
        "127.0.0.1",
        "19/Dec/2026 00:00:01",
        f"\x1b[33mGET /api/gmail/callback?code={sentinels['code']}&state={sentinels['state']} HTTP/1.1\x1b[0m",
        400,
        "-",
    )

    # 2. Trigger OAuth initiation exception containing all sentinels.
    def _exploding_init(*a, **kw):
        raise RuntimeError(toxic_error_detail)

    monkeypatch.setattr(gmail_routes.Flow, "from_client_secrets_file", _exploding_init)
    resp_init = client.get("/api/gmail/auth", headers={"Origin": TRUSTED_ORIGIN})
    assert resp_init.status_code == 500

    # 3. Trigger OAuth callback fetch_token exception containing all sentinels.
    _store_oauth_state(sentinels["state"], sentinels["code_verifier"], config.GMAIL_REDIRECT_URI)
    exploding_cb_flow = MagicMock()
    exploding_cb_flow.fetch_token.side_effect = RuntimeError(toxic_error_detail)
    monkeypatch.setattr(
        gmail_routes.Flow, "from_client_secrets_file", lambda *a, **kw: exploding_cb_flow
    )
    resp_cb = client.get(
        f"/api/gmail/callback?code={sentinels['code']}&state={sentinels['state']}"
    )
    assert resp_cb.status_code == 500

    # 4. Trigger token refresh exception containing all sentinels.
    persist_gmail_credentials(
        json.dumps(
            _valid_credentials_payload(
                token=sentinels["access_token"],
                refresh_token=sentinels["refresh_token"],
                expired=True,
            )
        )
    )
    monkeypatch.setattr(
        "backend.gmail_service.Credentials.refresh",
        lambda self, req: (_ for _ in ()).throw(RuntimeError(toxic_error_detail)),
    )
    assert get_gmail_service() is None

    # Also test dict-style LogRecord.args filtering directly.
    dict_record = logging.LogRecord(
        name="werkzeug",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Request: %(req)s",
        args=({"req": f"/api/gmail/callback?code={sentinels['code']}&state={sentinels['state']}"},),
        exc_info=None,
    )
    assert OAuthCallbackAccessLogFilter().filter(dict_record) is True

    combined_output = "\n".join(
        [
            resp_init.get_data(as_text=True),
            resp_cb.get_data(as_text=True),
            caplog.text,
            dict_record.getMessage(),
            redact_oauth_secrets_in_text(toxic_error_detail),
        ]
    )
    for label, secret_value in sentinels.items():
        assert secret_value not in combined_output, f"Sentinel {label} leaked into logs or HTTP!"
    assert "/api/gmail/callback?[REDACTED]" in caplog.text


# ---------------------------------------------------------------------------
# 6. Atomic Template Persistence
# ---------------------------------------------------------------------------


def test_atomic_template_save_preserves_unicode_and_previous_content_on_failure(
    tmp_path, client, csrf_headers, monkeypatch
):
    """POST /api/template writes UTF-8 atomically and keeps previous valid template on failure."""
    template_file = Path(config.EMAIL_TEMPLATE_FILE)
    initial_template = (
        "Subject: Candidature chez {{ company }} — Adithya\n\n"
        "Bonjour {{ name }},\nJe postule au poste de {{ position }}.\n"
    )
    save_ok = client.post(
        "/api/template",
        headers=csrf_headers,
        json={"content": initial_template},
    )
    assert save_ok.status_code == 200
    assert save_ok.get_json() == {"success": True}
    assert template_file.read_bytes() == initial_template.encode("utf-8")
    assert b"\r\n" not in template_file.read_bytes()

    # 1. Invalid Jinja syntax returns 400 and preserves previous valid template byte-for-byte.
    bad_jinja = client.post(
        "/api/template",
        headers=csrf_headers,
        json={"content": "Subject: Broken {% if unclosed\n\nBody"},
    )
    assert bad_jinja.status_code == 400
    assert template_file.read_bytes() == initial_template.encode("utf-8")

    # 2. Disk replacement error returns 500, cleans up temp file, and preserves previous template.
    def _fail_replace(src, dst):
        raise OSError("Simulated disk full during template swap")

    monkeypatch.setattr("backend.storage.os.replace", _fail_replace)
    disk_fail = client.post(
        "/api/template",
        headers=csrf_headers,
        json={"content": "Subject: Replacement {{ company }}\n\nShould not overwrite"},
    )
    assert disk_fail.status_code == 500
    assert "Simulated disk full" not in disk_fail.get_data(as_text=True)
    assert template_file.read_bytes() == initial_template.encode("utf-8")
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]

    # 3. Read endpoint confirms intact previous template.
    read_resp = client.get("/api/template")
    assert read_resp.status_code == 200
    assert read_resp.get_json() == {"success": True, "content": initial_template}
    assert not templates_routes.TEMPLATE_LOCK.locked()


# ---------------------------------------------------------------------------
# 7. Step 1.2 Targeted Final Review Regression Tests
# ---------------------------------------------------------------------------


def test_bidirectional_lock_ordering_and_total_refresh_operation_deadline(monkeypatch):
    """Acquiring STORAGE_LOCK while holding CREDENTIALS_LOCK fails fast, and multi-retry
    token refresh operations enforce the total monotonic deadline (not just per-attempt).
    """
    # Direction A (existing): STORAGE_LOCK -> CREDENTIALS_LOCK
    with STORAGE_LOCK:
        with pytest.raises(LockOrderingError):
            with acquire_credentials_lock(timeout=0.05):
                pass  # pragma: no cover

    # Direction B (reverse): CREDENTIALS_LOCK -> STORAGE_LOCK
    with acquire_credentials_lock(timeout=0.5):
        with pytest.raises(RuntimeError, match="Lock ordering violation"):
            with STORAGE_LOCK:
                pass  # pragma: no cover

    # Verify both locks remain clean and usable afterward.
    with STORAGE_LOCK:
        pass
    with acquire_credentials_lock(timeout=0.5):
        pass

    # Verify _BoundedTimeoutRequest enforces a total operation deadline across retries.
    seen_timeouts: list[float] = []

    def _slow_first_attempt(self, url, method="GET", body=None, headers=None, timeout=None, **kw):
        seen_timeouts.append(timeout)
        time.sleep(0.08)
        return MagicMock(status=503, data=b'{"error": "temporarily_unavailable"}')

    monkeypatch.setattr("google.auth.transport.requests.Request.__call__", _slow_first_attempt)
    req = _BoundedTimeoutRequest(timeout_seconds=0.06)
    req("https://oauth2.googleapis.com/token", method="POST")
    assert len(seen_timeouts) == 1 and seen_timeouts[0] <= 0.06

    # Second retry attempt after deadline has elapsed must raise TimeoutError immediately.
    with pytest.raises(TimeoutError, match="total operation deadline"):
        req("https://oauth2.googleapis.com/token", method="POST")


def test_implicit_transport_credential_refresh_serializes_under_credentials_lock(monkeypatch):
    """If Credentials returned to googleapiclient refresh mid-request (e.g. AuthorizedHttp 401),
    the wrapped refresh acquires CREDENTIALS_LOCK, adopts fresher disk tokens without clobbering,
    and atomically persists genuine refreshes.
    """
    from google.oauth2.credentials import Credentials

    persist_gmail_credentials(
        json.dumps(_valid_credentials_payload(token="initial-valid-token", expired=False))
    )

    captured_creds: list[Credentials] = []

    def _capture_build(api, ver, credentials=None):
        captured_creds.append(credentials)
        return {"service": True}

    monkeypatch.setattr("backend.gmail_service.build", _capture_build)
    assert get_gmail_service() == {"service": True}
    service_creds = captured_creds[0]

    # Case A: Another thread/callback already wrote a newer valid token to disk before
    # AuthorizedHttp calls service_creds.refresh(). Wrapped refresh adopts disk token & makes 0 HTTP calls.
    persist_gmail_credentials(
        json.dumps(_valid_credentials_payload(token="newer-callback-disk-token", expired=False))
    )
    raw_http_calls = {"count": 0}
    monkeypatch.setattr(
        "google.oauth2.credentials.Credentials._perform_refresh_token",
        lambda self, req: raw_http_calls.__setitem__("count", raw_http_calls["count"] + 1),
    )

    service_creds.refresh(MagicMock())
    assert raw_http_calls["count"] == 0
    assert service_creds.token == "newer-callback-disk-token"
    assert (
        json.loads(Path(config.CREDENTIALS_FILE).read_text(encoding="utf-8"))["token"]
        == "newer-callback-disk-token"
    )

    # Case B: Disk token is genuinely expired -> implicit transport refresh performs 1 locked refresh
    # with _BoundedTimeoutRequest and persists the new token atomically to disk.
    persist_gmail_credentials(
        json.dumps(_valid_credentials_payload(token="now-expired-token", expired=True))
    )

    def _fake_perform_refresh(self, req):
        assert isinstance(req, _BoundedTimeoutRequest)
        assert CREDENTIALS_LOCK.locked()
        raw_http_calls["count"] += 1
        self.token = "implicitly-refreshed-and-saved"
        self.expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(tzinfo=None)

    monkeypatch.setattr(
        "google.oauth2.credentials.Credentials._perform_refresh_token",
        _fake_perform_refresh,
    )
    service_creds.refresh(MagicMock())
    assert raw_http_calls["count"] == 1
    assert service_creds.token == "implicitly-refreshed-and-saved"
    assert (
        json.loads(Path(config.CREDENTIALS_FILE).read_text(encoding="utf-8"))["token"]
        == "implicitly-refreshed-and-saved"
    )


def test_atomic_write_post_replace_vs_pre_replace_and_cleanup_error_safety(
    tmp_path, monkeypatch
):
    """Verify pre-replace failures keep original, post-replace directory fsync errors do not roll
    back or mask exceptions, and cleanup OSErrors in finally never mask the primary exception.
    """
    target = tmp_path / "semantics.json"
    atomic_write_text(str(target), '{"version": 1}')

    # 1. Pre-replace failure + secondary os.remove OSError in finally must NOT mask primary error,
    #    must keep original file, and must clear _ACTIVE_TEMP_PATHS.
    def _fail_replace(src, dst):
        raise ValueError("Primary pre-replace failure")

    real_remove = os.remove

    def _failing_cleanup_remove(path):
        # Delete underlying file first so tmp_path isn't cluttered, then raise OSError to test finally guard.
        real_remove(path)
        raise OSError("Secondary cleanup unlink failure")

    monkeypatch.setattr("backend.storage.os.replace", _fail_replace)
    monkeypatch.setattr("backend.storage.os.remove", _failing_cleanup_remove)

    with pytest.raises(ValueError, match="Primary pre-replace failure"):
        atomic_write_text(str(target), '{"version": 2}')

    assert target.read_text(encoding="utf-8") == '{"version": 1}'
    assert len(_ACTIVE_TEMP_PATHS) == 0

    # 2. Post-replace POSIX directory fsync OSError: replacement already succeeded (`replaced=True`),
    #    directory fsync absorbs non-fatal filesystem OSError cleanly, new content stands, and active set is empty.
    monkeypatch.undo()
    real_os_open = os.open

    def _fail_only_dir_open(path, flags, *args, **kwargs):
        if os.path.abspath(str(path)) == os.path.abspath(str(tmp_path)):
            raise OSError("EINVAL on virtual fs dir fsync")
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr("backend.storage.os.name", "posix")
    monkeypatch.setattr("backend.storage.os.open", _fail_only_dir_open)
    atomic_write_text(str(target), '{"version": 3}')
    assert target.read_text(encoding="utf-8") == '{"version": 3}'
    assert len(_ACTIVE_TEMP_PATHS) == 0


def test_query_param_scope_alone_cannot_spoof_trusted_token_scope_verification():
    """A matching ?scope=... query param MUST NOT satisfy verify_granted_oauth_scopes when
    real credential/token metadata lacks scope confirmation or reports different scopes.
    """

    class _CredsWithoutScopes:
        granted_scopes = None
        scopes = None

    # Query param claims gmail.modify, but token/credentials did not confirm any scopes -> REJECT.
    with pytest.raises(Exception, match="did not confirm granted scopes"):
        verify_granted_oauth_scopes(
            _CredsWithoutScopes(),
            "https://www.googleapis.com/auth/gmail.modify",
            config.SCOPES,
            creds_json="{}",
            token_response={},
        )

    # Query param claims gmail.modify, but token_response granted only gmail.readonly -> REJECT.
    class _CredsWithRequestedAttr:
        granted_scopes = None
        scopes = ["https://www.googleapis.com/auth/gmail.modify"]

    with pytest.raises(Exception, match="do not match requested scopes"):
        verify_granted_oauth_scopes(
            _CredsWithRequestedAttr(),
            "https://www.googleapis.com/auth/gmail.modify",
            config.SCOPES,
            creds_json='{"scopes": ["https://www.googleapis.com/auth/gmail.modify"]}',
            token_response={"scope": "https://www.googleapis.com/auth/gmail.readonly"},
        )


def test_concurrent_oauth_state_capacity_is_atomic_under_thread_race(
    tmp_path, monkeypatch
):
    """48 threads racing _store_oauth_state simultaneously never exceed 32 stored states or evict winners."""
    _write_fake_client_secrets(tmp_path)
    num_threads = 48
    barrier = threading.Barrier(num_threads)
    accepted: list[str] = []
    rejected_capacity = {"count": 0}
    res_lock = threading.Lock()

    def _race_store(idx: int) -> None:
        state_key = f"concurrent-state-{idx:02d}"
        barrier.wait(timeout=5.0)
        try:
            _store_oauth_state(state_key, f"verifier-{idx}", config.GMAIL_REDIRECT_URI)
            with res_lock:
                accepted.append(state_key)
        except Exception as exc:
            assert type(exc).__name__ == "OAuthStateCapacityError"
            with res_lock:
                rejected_capacity["count"] += 1

    threads = [threading.Thread(target=_race_store, args=(i,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert len(accepted) == 32
    assert rejected_capacity["count"] == 16
    with _OAUTH_STATE_LOCK:
        assert set(_OAUTH_PENDING_STATES.keys()) == set(accepted)


def test_emitted_handler_stream_redacts_descendant_loggers_and_percent_encoded_params():
    """Verify actual formatted handler output (io.StringIO StreamHandler) across descendant
    Google/OAuth loggers and percent-encoded callback query strings contains zero secrets.
    """
    import io

    sentinels = {
        "access_token": "EMITTED_ACCESS_TOK_701",
        "refresh_token": "EMITTED_REFRESH_TOK_702",
        "code": "EMITTED_AUTH_CODE_703",
        "client_secret": "EMITTED_CLIENT_SEC_704",
        "code_verifier": "EMITTED_PKCE_VER_705",
        "state": "EMITTED_STATE_706",
    }

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(
        logging.Formatter("%(name)s %(levelname)s %(message)s | extra=%(httpRequest)s")
    )

    root_logger = logging.getLogger()
    old_level = root_logger.level
    root_logger.addHandler(handler)
    try:
        install_oauth_log_redaction_filter()
        root_logger.setLevel(logging.DEBUG)

        # 1. Descendant logger NOT explicitly configured by user code (propagates to root handler):
        descendant = logging.getLogger("google.auth.transport.requests.custom_child")
        descendant.debug(
            "Refresh POST body: client_secret=%s&refresh_token=%s&code_verifier=%s",
            sentinels["client_secret"],
            sentinels["refresh_token"],
            sentinels["code_verifier"],
            extra={
                "httpRequest": {
                    "headers": {"Authorization": f"Bearer {sentinels['access_token']}"},
                    "token": sentinels["access_token"],
                }
            },
        )

        # 2. requests_oauthlib.oauth2_session python dict repr log (`Obtained token {'access_token': ...}`):
        oauth_sess_logger = logging.getLogger("requests_oauthlib.oauth2_session")
        oauth_sess_logger.debug(
            "Obtained token %s.",
            str(
                {
                    "access_token": sentinels["access_token"],
                    "refresh_token": sentinels["refresh_token"],
                }
            ),
            extra={"httpRequest": "-"},
        )

        # 3. Percent-encoded callback URL logged by urllib3.connectionpool:
        urllib_child = logging.getLogger("urllib3.connectionpool")
        urllib_child.debug(
            "Redirected to /api/gmail/callback%%3Fcode%%3D%s%%26state%%3D%s",
            sentinels["code"],
            sentinels["state"],
            extra={"httpRequest": "-"},
        )

        handler.flush()
        emitted_text = stream.getvalue()
    finally:
        root_logger.removeHandler(handler)
        root_logger.setLevel(old_level)

    assert len(emitted_text) > 0
    for name, secret in sentinels.items():
        assert secret not in emitted_text, f"Descendant/emitted log leaked {name}!"


def test_browser_html_callback_emits_structured_postmessage_on_denial_and_failure(
    tmp_path, client
):
    """When navigated by a browser (`Accept: text/html`), OAuth denial/errors return a no-store
    HTML page notifying `window.opener.postMessage` with exact `targetOrigin` instead of raw JSON.
    """
    _write_fake_client_secrets(tmp_path)
    _store_oauth_state("st-html-denied", "pkce-v", config.GMAIL_REDIRECT_URI)

    html_resp = client.get(
        "/api/gmail/callback?error=access_denied&state=st-html-denied",
        headers={"Accept": "text/html,application/xhtml+xml"},
    )
    assert html_resp.status_code == 400
    assert html_resp.headers["Cache-Control"] == "no-store"
    assert html_resp.headers["Referrer-Policy"] == "no-referrer"
    doc = html_resp.get_data(as_text=True)
    assert 'var targetOrigin = "http://localhost:3000";' in doc
    assert '"type": "gmail_oauth_error"' in doc
    assert '"code": "access_denied"' in doc
    assert "window.opener.postMessage(oauthResult, targetOrigin);" in doc

