"""Phase 2, Step 2.1 regression suite: SQLite WAL database foundation (`backend/db.py` &
`backend/db_schema.py`).

All tests run strictly against isolated `tmp_path` database files with a fail-fast guard
blocking any access to the default production `mailco.db` path.
"""

from __future__ import annotations

import hashlib
import multiprocessing
import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from backend import config, create_app
from backend.db import (
    DB_BACKUP_TEMP_PREFIX,
    BackupCollisionError,
    BackupTimeoutError,
    DatabaseBusyError,
    DatabaseConfigurationError,
    DatabaseCorruptError,
    DatabaseError,
    DatabaseLockOrderingError,
    DatabaseTransactionError,
    SchemaMigrationError,
    UnsupportedSchemaVersionError,
    UnsupportedSQLiteRuntimeError,
    _close_connection_safely,
    allocate_next_campaign_id,
    backup_database,
    compute_campaign_recipient_stats,
    initialize_database,
    open_connection,
    read_transaction,
    register_db_credentials_lock_checker,
    resolve_database_path,
    write_transaction,
)
from backend.db_schema import (
    CURRENT_SCHEMA_VERSION,
    EXPECTED_INDEXES,
    EXPECTED_TABLE_COLUMNS,
    EXPECTED_TRIGGERS,
    MAILCO_APPLICATION_ID,
    MIGRATION_0001_INITIAL_FOUNDATION,
    SCHEMA_MIGRATIONS,
    MigrationSpec,
    build_recipient_identity,
    format_canonical_utc_timestamp,
    try_normalize_aware_timestamp_to_canonical_utc,
    utc_now_canonical,
    validate_canonical_utc_timestamp,
)
from backend.gmail_service import LockOrderingError, acquire_credentials_lock
from backend.storage import STORAGE_LOCK


def _sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# =====================================================================
# Spawn-safe top-level multiprocessing workers (Windows compatible)
# =====================================================================


def _mp_init_worker(
    db_file: str,
    ready_dir: str,
    go_file: str,
    worker_id: int,
    include_v2: bool,
    result_queue: Any,
) -> None:
    """Separate-process worker racing `initialize_database()` behind a file readiness barrier."""
    try:
        ready_marker = Path(ready_dir) / f"ready_{worker_id}"
        ready_marker.write_text("1", encoding="utf-8")
        deadline = time.monotonic() + 10.0
        go_path = Path(go_file)
        while not go_path.exists():
            if time.monotonic() > deadline:
                raise TimeoutError("Timed out waiting for multiprocess barrier release")
            time.sleep(0.005)

        migrations = SCHEMA_MIGRATIONS
        if include_v2:
            v2 = MigrationSpec(
                version=2,
                name="0002_mp_test_extension",
                statements=(
                    "CREATE TABLE mp_v2_notes (id INTEGER PRIMARY KEY, note TEXT NOT NULL) STRICT",
                ),
            )
            migrations = (*SCHEMA_MIGRATIONS, v2)

        ver = initialize_database(
            db_file,
            busy_timeout_ms=5000,
            migrations=migrations,
            verify_v1_schema=True,
        )
        result_queue.put(("ok", worker_id, ver))
    except BaseException as exc:  # pragma: no cover
        result_queue.put(("err", worker_id, f"{type(exc).__name__}: {exc}"))


# =====================================================================
# 1. Runtime Version, Path Validation & Production-DB Isolation
# =====================================================================


def test_unsupported_sqlite_runtime_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 36, 9))
    db_file = tmp_path / "old_runtime.db"
    with pytest.raises(UnsupportedSQLiteRuntimeError, match="3.37.0"):
        initialize_database(db_file)
    assert not db_file.exists()


def test_database_path_resolution_cwd_independent_and_rejects_memory_and_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_cwd = tmp_path / "subdir_cwd"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)

    rel_resolved = resolve_database_path("custom_rel_test.db", enforce_guard=False)
    assert rel_resolved == os.path.abspath(os.path.join(config.PROJECT_ROOT, "custom_rel_test.db"))

    for invalid_spec in (
        "",
        "   ",
        ":memory:",
        ":MEMORY:",
        "file::memory:?cache=shared",
        "file:test.db?mode=memory",
        "\\\\fileserver\\share\\mailco.db",
        "//fileserver/share/mailco.db",
        "\\\\?\\UNC\\fileserver\\share\\mailco.db",
        "bad\x00path.db",
        "bad\npath.db",
    ):
        with pytest.raises(DatabaseConfigurationError):
            resolve_database_path(invalid_spec, enforce_guard=False)


def test_production_database_guard_blocks_default_path_in_tests(tmp_path: Path) -> None:
    prod_path = config.DEFAULT_PRODUCTION_DATABASE_FILE
    with pytest.raises(AssertionError, match="protected default production database"):
        initialize_database(prod_path)
    with pytest.raises(AssertionError, match="protected default production database"):
        with open_connection(prod_path):
            pass
    valid_src = tmp_path / "src.db"
    initialize_database(valid_src)
    with pytest.raises(AssertionError, match="protected default production database"):
        backup_database(prod_path, source_path=valid_src)
    assert not os.path.exists(prod_path)


def test_app_startup_and_json_routes_create_no_production_database(
    client: Any,
    csrf_headers: dict[str, str],
    isolated_paths: Path,
) -> None:
    fresh_app = create_app()
    assert fresh_app is not None

    resp = client.post(
        "/api/campaigns",
        headers=csrf_headers,
        json={"name": "JSON Still Active", "recipients": ["user@example.com"]},
    )
    assert resp.status_code == 201
    assert (isolated_paths / "campaigns.json").exists()
    assert not (isolated_paths / "mailco.db").exists()
    assert not os.path.exists(config.DEFAULT_PRODUCTION_DATABASE_FILE)


# =====================================================================
# 2. Initialization, Idempotency & Pre-Write File Classification
# =====================================================================


def test_fresh_database_initialization_pragmas_and_schema(tmp_path: Path) -> None:
    db_file = tmp_path / "mailco_init.db"
    version = initialize_database(db_file)
    assert version == CURRENT_SCHEMA_VERSION

    with open_connection(db_file) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA synchronous").fetchone()[0]) == 2
        assert int(conn.execute("PRAGMA recursive_triggers").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) == 5000
        assert int(conn.execute("PRAGMA application_id").fetchone()[0]) == MAILCO_APPLICATION_ID
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == 1

        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert tables == set(EXPECTED_TABLE_COLUMNS.keys())

        indexes = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert indexes == set(EXPECTED_INDEXES.keys())

        triggers = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
        }
        assert triggers == set(EXPECTED_TRIGGERS.keys())


def test_repeated_initialization_is_idempotent_and_preserves_data(tmp_path: Path) -> None:
    db_file = tmp_path / "idempotent.db"
    assert initialize_database(db_file) == 1
    now_ts = utc_now_canonical()

    with write_transaction(db_file) as conn:
        conn.execute(
            "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (5001, "Keep Me", now_ts, now_ts),
        )

    assert initialize_database(db_file) == 1
    assert initialize_database(db_file) == 1

    with read_transaction(db_file) as conn:
        rows = conn.execute("SELECT id, name FROM campaigns").fetchall()
        assert [(r["id"], r["name"]) for r in rows] == [(5001, "Keep Me")]
        mig_count = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
        assert mig_count == 1


@pytest.mark.parametrize("journal_mode", ["DELETE", "WAL"])
def test_unrelated_sqlite_db_with_user_version_zero_rejected_and_byte_unchanged(
    tmp_path: Path,
    journal_mode: str,
) -> None:
    foreign_db = tmp_path / f"unrelated_{journal_mode.lower()}.db"
    raw = sqlite3.connect(str(foreign_db), isolation_level=None)
    raw.execute(f"PRAGMA journal_mode = {journal_mode}")
    raw.execute("CREATE TABLE other_tool_items (id INTEGER PRIMARY KEY, label TEXT)")
    raw.execute("INSERT INTO other_tool_items (label) VALUES ('do not touch')")
    assert int(raw.execute("PRAGMA user_version").fetchone()[0]) == 0
    assert int(raw.execute("PRAGMA application_id").fetchone()[0]) == 0
    raw.close()

    before_hash = _sha256_bytes(foreign_db)
    before_dir_entries = sorted(os.listdir(tmp_path))

    with pytest.raises(UnsupportedSchemaVersionError, match="non-MAIL-CO|application_id"):
        initialize_database(foreign_db)

    assert _sha256_bytes(foreign_db) == before_hash
    assert sorted(os.listdir(tmp_path)) == before_dir_entries


def test_corrupt_and_non_sqlite_files_rejected_and_byte_unchanged(tmp_path: Path) -> None:
    not_db = tmp_path / "not_a_db.db"
    not_db.write_bytes(b'{"not": "sqlite", "padding": "' + b"x" * 200 + b'"}')
    h1 = _sha256_bytes(not_db)

    short_db = tmp_path / "truncated.db"
    short_db.write_bytes(b"SQLite format 3\x00short")
    h2 = _sha256_bytes(short_db)

    damaged_db = tmp_path / "damaged.db"
    conn = sqlite3.connect(str(damaged_db), isolation_level=None)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, payload TEXT)")
    for i in range(50):
        conn.execute("INSERT INTO t (payload) VALUES (?)", ("P" * 400 + str(i),))
    conn.close()
    raw_bytes = bytearray(damaged_db.read_bytes())
    for offset in range(4096, min(len(raw_bytes), 8192)):
        raw_bytes[offset] = 0xFF
    damaged_db.write_bytes(bytes(raw_bytes))
    h3 = _sha256_bytes(damaged_db)

    entries_before = sorted(os.listdir(tmp_path))
    for bad_path, expected_hash in ((not_db, h1), (short_db, h2), (damaged_db, h3)):
        with pytest.raises(DatabaseCorruptError):
            initialize_database(bad_path)
        assert _sha256_bytes(bad_path) == expected_hash

    assert sorted(os.listdir(tmp_path)) == entries_before


def test_unsupported_future_schema_version_rejected_unchanged(tmp_path: Path) -> None:
    db_file = tmp_path / "future_ver.db"
    initialize_database(db_file)

    raw = sqlite3.connect(str(db_file), isolation_level=None)
    raw.execute("PRAGMA user_version = 99")
    raw.close()
    before_hash = _sha256_bytes(db_file)

    with pytest.raises(UnsupportedSchemaVersionError, match="99"):
        initialize_database(db_file)
    assert _sha256_bytes(db_file) == before_hash

    with pytest.raises(UnsupportedSchemaVersionError, match="99"):
        with open_connection(db_file):
            pass


# =====================================================================
# 3. Deep Schema Integrity & Atomic DDL Migration Rollback
# =====================================================================


def test_lf_checksum_normalization_and_checksum_mismatch_rejected(tmp_path: Path) -> None:
    lf_spec = MigrationSpec(
        version=1, name="m1", statements=("CREATE TABLE a (\n id INTEGER\n) STRICT",)
    )
    crlf_spec = MigrationSpec(
        version=1, name="m1", statements=("CREATE TABLE a (\r\n id INTEGER\r\n) STRICT  ",)
    )
    assert lf_spec.checksum == crlf_spec.checksum

    db_file = tmp_path / "tampered_checksum.db"
    initialize_database(db_file)
    raw = sqlite3.connect(str(db_file), isolation_level=None)
    raw.execute("UPDATE schema_migrations SET checksum = ? WHERE version = 1", ("0" * 64,))
    raw.close()

    with pytest.raises(UnsupportedSchemaVersionError, match="checksum mismatch"):
        initialize_database(db_file)


@pytest.mark.parametrize(
    "tamper_sql,expected_match",
    [
        ("DROP INDEX idx_emails_email_id", "Missing required index 'idx_emails_email_id'"),
        (
            "DROP TRIGGER trg_campaigns_immutable_id",
            "Missing required trigger 'trg_campaigns_immutable_id'",
        ),
        ("DROP TABLE migration_metadata", "Missing required table 'migration_metadata'"),
        (
            "DROP TABLE migration_metadata; CREATE TABLE migration_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)",
            "missing required constraint or STRICT clause",
        ),
        (
            "DROP TABLE emails; CREATE TABLE emails (row_id INTEGER PRIMARY KEY, email_id TEXT) STRICT",
            "missing required constraint|column layout mismatch",
        ),
    ],
)
def test_missing_or_altered_schema_objects_rejected_without_silent_repair(
    tmp_path: Path,
    tamper_sql: str,
    expected_match: str,
) -> None:
    db_file = tmp_path / "tampered_obj.db"
    initialize_database(db_file)

    raw = sqlite3.connect(str(db_file), isolation_level=None)
    for stmt in tamper_sql.split(";"):
        if stmt.strip():
            raw.execute(stmt)
    raw.close()

    with pytest.raises(UnsupportedSchemaVersionError, match=expected_match):
        initialize_database(db_file)


def test_failed_forward_migration_rolls_back_ddl_and_version_atomically(tmp_path: Path) -> None:
    db_file = tmp_path / "failed_v2.db"
    assert initialize_database(db_file) == 1

    broken_v2 = MigrationSpec(
        version=2,
        name="0002_broken_migration",
        statements=(
            "CREATE TABLE v2_temp_audit (id INTEGER PRIMARY KEY, detail TEXT NOT NULL) STRICT",
            "CREATE INDEX idx_v2_temp_audit_detail ON v2_temp_audit(detail)",
            "CREATE TABLE INVALID SYNTAX HERE",
        ),
    )

    with pytest.raises(SchemaMigrationError, match="v2"):
        initialize_database(
            db_file,
            migrations=(MIGRATION_0001_INITIAL_FOUNDATION, broken_v2),
        )

    assert initialize_database(db_file) == 1
    with read_transaction(db_file) as conn:
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == 1
        rows = conn.execute("SELECT version, name FROM schema_migrations").fetchall()
        assert [(r[0], r[1]) for r in rows] == [(1, "0001_initial_foundation")]
        leftover = conn.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE '%v2_temp_audit%'"
        ).fetchall()
        assert leftover == []


# =====================================================================
# 4. Transactions, KeyboardInterrupt Rollback & Windows Cleanup
# =====================================================================


def test_write_transaction_commit_rollback_keyboard_interrupt_and_no_nesting(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "tx_test.db"
    initialize_database(db_file)
    ts = utc_now_canonical()

    with write_transaction(db_file) as conn:
        conn.execute(
            "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (1, "Committed", ts, ts),
        )
        with pytest.raises(DatabaseTransactionError, match="nested"):
            with write_transaction(db_file):
                pass
        with pytest.raises(DatabaseTransactionError, match="nested"):
            with read_transaction(db_file):
                pass

    with pytest.raises(ValueError, match="abort-tx"):
        with write_transaction(db_file) as conn:
            conn.execute(
                "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (2, "RolledBackError", ts, ts),
            )
            raise ValueError("abort-tx")

    with pytest.raises(KeyboardInterrupt):
        with write_transaction(db_file) as conn:
            conn.execute(
                "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (3, "RolledBackInterrupt", ts, ts),
            )
            raise KeyboardInterrupt()

    with read_transaction(db_file) as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM campaigns ORDER BY id").fetchall()]
        assert ids == [1]


def test_original_exception_preserved_when_rollback_or_close_fails() -> None:
    class _FailingCleanupConn:
        in_transaction = True

        def execute(self, _sql: str) -> None:
            raise sqlite3.OperationalError("simulated rollback failure")

        def close(self) -> None:
            raise sqlite3.OperationalError("simulated close failure")

    primary = RuntimeError("primary caller failure")
    _close_connection_safely(_FailingCleanupConn(), active_exc=primary)  # type: ignore[arg-type]

    with pytest.raises(DatabaseError):
        _close_connection_safely(_FailingCleanupConn(), active_exc=None)  # type: ignore[arg-type]


def test_windows_connection_cleanup_allows_immediate_file_deletion(tmp_path: Path) -> None:
    db_file = tmp_path / "win_cleanup.db"
    initialize_database(db_file)
    ts = utc_now_canonical()

    with write_transaction(db_file) as conn:
        conn.execute(
            "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (10, "Temp", ts, ts),
        )
    with pytest.raises(RuntimeError):
        with write_transaction(db_file) as conn:
            conn.execute("UPDATE campaigns SET name = 'Fail' WHERE id = 10")
            raise RuntimeError("boom")
    with read_transaction(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0] == 1

    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{db_file}{suffix}")
        if candidate.exists():
            candidate.unlink()
    assert not db_file.exists()


# =====================================================================
# 5. Mandatory Schema Corrections (§1.A–1.E)
# =====================================================================


def test_sqlite_null_constraint_and_historical_campaign_identity(tmp_path: Path) -> None:
    db_file = tmp_path / "hist_campaign.db"
    initialize_database(db_file)
    ts = utc_now_canonical()

    with write_transaction(db_file) as conn:
        conn.execute(
            "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (101, "Autumn AI Outreach", ts, ts),
        )
        conn.execute(
            """
            INSERT INTO campaign_recipients
                (campaign_id, is_listed_recipient, position_index, email, email_normalized, email_domain)
            VALUES (?, 1, 0, 'rec@acme.com', 'rec@acme.com', 'acme.com')
            """,
            (101,),
        )

        # Live campaign_id with original_campaign_id=NULL MUST fail (SQLite NULL loophole closed)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO emails (email_id, email_id_is_int, folder, campaign_id, original_campaign_id, created_at)
                VALUES ('1001', 1, 'sent', 101, NULL, ?)
                """,
                (ts,),
            )

        # Conflicting campaign_id vs original_campaign_id MUST fail
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO emails (email_id, email_id_is_int, folder, campaign_id, original_campaign_id, created_at)
                VALUES ('1002', 1, 'sent', 101, 999, ?)
                """,
                (ts,),
            )

        conn.execute(
            """
            INSERT INTO emails (
                email_id, email_id_is_int, folder, address, subject,
                campaign_id, original_campaign_id, campaign_name_snapshot, created_at
            ) VALUES ('1003', 1, 'sent', 'rec@acme.com', 'Hello', 101, 101, 'Autumn AI Outreach', ?)
            """,
            (ts,),
        )
        conn.execute(
            """
            INSERT INTO emails (
                email_id, email_id_is_int, folder, address, subject,
                campaign_id, original_campaign_id, campaign_name_snapshot, created_at
            ) VALUES ('1004', 1, 'sent', 'old@acme.com', 'Legacy', NULL, 55, NULL, ?)
            """,
            (ts,),
        )
        conn.execute(
            """
            INSERT INTO emails (
                email_id, email_id_is_int, folder, address, subject,
                campaign_id, original_campaign_id, campaign_name_snapshot, created_at
            ) VALUES ('sent_2000', 0, 'sent', 'direct@acme.com', 'Direct', NULL, NULL, NULL, ?)
            """,
            (ts,),
        )

    with write_transaction(db_file) as conn:
        conn.execute("DELETE FROM campaigns WHERE id = ?", (101,))

    with read_transaction(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) FROM campaign_recipients").fetchone()[0] == 0
        e_row = conn.execute(
            "SELECT campaign_id, original_campaign_id, campaign_name_snapshot FROM emails WHERE email_id = '1003'"
        ).fetchone()
        assert (e_row[0], e_row[1], e_row[2]) == (None, 101, "Autumn AI Outreach")

        legacy_row = conn.execute(
            "SELECT campaign_id, original_campaign_id, campaign_name_snapshot FROM emails WHERE email_id = '1004'"
        ).fetchone()
        assert (legacy_row[0], legacy_row[1], legacy_row[2]) == (None, 55, None)


def test_deleted_campaign_identity_and_insert_or_replace_protection(tmp_path: Path) -> None:
    db_file = tmp_path / "tombstones.db"
    initialize_database(db_file)
    ts = utc_now_canonical()

    with write_transaction(db_file) as conn:
        conn.execute(
            "INSERT INTO deleted_campaign_ids (campaign_id, campaign_name_snapshot, deleted_at) VALUES (1, NULL, ?)",
            (ts,),
        )
        with pytest.raises(sqlite3.IntegrityError, match="Deleted campaign ID cannot be reused"):
            conn.execute(
                "INSERT INTO campaigns (name, created_at, updated_at) VALUES ('AutoCollide', ?, ?)",
                (ts, ts),
            )

        conn.execute(
            "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (200, 'Live A', ?, ?)",
            (ts, ts),
        )
        conn.execute(
            "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (300, 'Live B', ?, ?)",
            (ts, ts),
        )

        with pytest.raises(sqlite3.IntegrityError, match="Active campaign ID"):
            conn.execute(
                "INSERT INTO deleted_campaign_ids (campaign_id, campaign_name_snapshot, deleted_at) VALUES (200, 'Live A', ?)",
                (ts,),
            )

        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("UPDATE campaigns SET id = 201 WHERE id = 200")

        with pytest.raises(sqlite3.IntegrityError, match="INSERT OR REPLACE is not permitted"):
            conn.execute(
                "INSERT OR REPLACE INTO campaigns (id, name, created_at, updated_at) VALUES (200, 'Hijack', ?, ?)",
                (ts, ts),
            )

        conn.execute("DELETE FROM campaigns WHERE id = 300")

        with pytest.raises(sqlite3.IntegrityError, match="Deleted campaign ID cannot be reused"):
            conn.execute(
                "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (300, 'Reuse', ?, ?)",
                (ts, ts),
            )
        with pytest.raises(sqlite3.IntegrityError, match="Deleted campaign ID cannot be reused"):
            conn.execute(
                "INSERT OR REPLACE INTO campaigns (id, name, created_at, updated_at) VALUES (300, 'ReplaceReuse', ?, ?)",
                (ts, ts),
            )

        with pytest.raises(sqlite3.IntegrityError, match="cannot be overwritten"):
            conn.execute(
                "INSERT OR REPLACE INTO deleted_campaign_ids (campaign_id, campaign_name_snapshot, deleted_at) VALUES (300, 'Fake', ?)",
                (ts,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE deleted_campaign_ids SET campaign_name_snapshot = 'Mutated' WHERE campaign_id = 300"
            )
        with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
            conn.execute("DELETE FROM deleted_campaign_ids WHERE campaign_id = 300")

        conn.execute(
            """
            INSERT INTO emails (email_id, email_id_is_int, folder, original_campaign_id, created_at)
            VALUES ('99', 1, 'sent', 9000, ?)
            """,
            (ts,),
        )
        next_id = allocate_next_campaign_id(conn, now_ms=500)
        assert next_id == 9001


def test_invalid_recipient_safety_namespace_isolation_and_stats(tmp_path: Path) -> None:
    db_file = tmp_path / "invalid_rec.db"
    initialize_database(db_file)
    ts = utc_now_canonical()

    v_disp, v_norm, v_dom = build_recipient_identity("Alice@Example.com", is_valid_email=True)
    assert (v_disp, v_norm, v_dom) == ("Alice@Example.com", "alice@example.com", "example.com")

    inv1_disp, inv1_norm, inv1_dom = build_recipient_identity(
        "Alice@Example.com\r\n", is_valid_email=False, fallback_ordinal=0
    )
    inv2_disp, inv2_norm, _ = build_recipient_identity(
        "", is_valid_email=False, fallback_ordinal=1
    )
    inv3_disp, inv3_norm, _ = build_recipient_identity(
        "", is_valid_email=False, fallback_ordinal=2
    )
    assert inv1_disp == "Alice@Example.com\\r\\n"
    assert inv1_norm.startswith("invalid:0:") and inv1_dom == ""
    assert inv1_norm != v_norm
    assert inv2_disp == "<invalid-recipient-2>" and inv3_disp == "<invalid-recipient-3>"
    assert inv2_norm != inv3_norm

    with write_transaction(db_file) as conn:
        conn.execute(
            """
            INSERT INTO campaigns
                (id, name, legacy_opened_count, legacy_replied_count, created_at, updated_at)
            VALUES (10, 'Validation Campaign', 2, 1, ?, ?)
            """,
            (ts, ts),
        )
        conn.execute(
            """
            INSERT INTO campaign_recipients
                (campaign_id, is_listed_recipient, position_index, email, email_normalized, email_domain, is_valid_email, status)
            VALUES (10, 1, 0, ?, ?, ?, 1, 'sent')
            """,
            (v_disp, v_norm, v_dom),
        )
        conn.execute(
            """
            INSERT INTO campaign_recipients
                (campaign_id, is_listed_recipient, position_index, email, email_normalized, email_domain, is_valid_email, status)
            VALUES (10, 1, 1, ?, ?, '', 0, 'pending')
            """,
            (inv1_disp, inv1_norm),
        )
        conn.execute(
            """
            INSERT INTO campaign_recipients
                (campaign_id, is_listed_recipient, position_index, email, email_normalized, email_domain, is_valid_email, status)
            VALUES (10, 0, NULL, 'unlisted@old.com', 'unlisted@old.com', 'old.com', 1, 'sent')
            """
        )

        for forbidden_status in ("in_flight", "sent", "uncertain"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "UPDATE campaign_recipients SET status = ? WHERE campaign_id = 10 AND position_index = 1",
                    (forbidden_status,),
                )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE campaign_recipients SET claimed_at = ? WHERE campaign_id = 10 AND position_index = 1",
                (ts,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE campaign_recipients SET resolution = 'manual_allow_resend', resolved_at = ? WHERE campaign_id = 10 AND position_index = 1",
                (ts,),
            )

        conn.execute(
            "UPDATE campaign_recipients SET status = 'failed', error_message = 'Invalid email' WHERE campaign_id = 10 AND position_index = 1"
        )

        stats = compute_campaign_recipient_stats(conn, 10)
        assert stats == {
            "total": 2,
            "pending": 0,
            "in_flight": 0,
            "sent": 1,
            "failed": 1,
            "uncertain": 0,
            "opened": 2,
            "replied": 1,
            "unlisted_sent": 1,
            "unlisted_failed": 0,
            "unlisted_uncertain": 0,
        }


def test_canonical_timestamp_validation_and_chronological_ordering(tmp_path: Path) -> None:
    for invalid_ts in (
        "2026-12-24T12:00:00Z",
        "2026-02-29T12:00:00.000000Z",
        "2026-02-31T12:00:00.000000Z",
        "2026-13-01T00:00:00.000000Z",
        "2026-12-24T24:00:00.000000Z",
        "2026-12-24T12:60:00.000000Z",
        "2026-12-24T12:00:00.000000+00:00",
    ):
        with pytest.raises(ValueError):
            validate_canonical_utc_timestamp(invalid_ts)

    with pytest.raises(ValueError, match="naive"):
        format_canonical_utc_timestamp(datetime(2026, 12, 24, 12, 0, 0))

    assert try_normalize_aware_timestamp_to_canonical_utc("2026-12-24T17:30:00.123456") is None
    assert try_normalize_aware_timestamp_to_canonical_utc("not-a-timestamp") is None
    assert (
        try_normalize_aware_timestamp_to_canonical_utc("2026-12-24T17:30:00+05:30")
        == "2026-12-24T12:00:00.000000Z"
    )
    assert (
        try_normalize_aware_timestamp_to_canonical_utc("Thu, 24 Dec 2026 07:00:00 -0500")
        == "2026-12-24T12:00:00.000000Z"
    )

    db_file = tmp_path / "ts_order.db"
    initialize_database(db_file)
    now_ts = utc_now_canonical()

    entries = [
        (1, "2026-12-24T12:00:00.500000Z", "2026-12-24T12:00:00.500000Z"),
        (2, "2026-12-24T12:00:00Z", "2026-12-24T12:00:00.000000Z"),
        (3, "2026-12-24T17:30:00.000001+05:30", "2026-12-24T12:00:00.000001Z"),
        (4, "2026-12-25T00:00:00Z", "2026-12-25T00:00:00.000000Z"),
        (5, "legacy-malformed-schedule", None),
    ]
    with write_transaction(db_file) as conn:
        for cid, raw_sched, canon_utc in entries:
            conn.execute(
                """
                INSERT INTO campaigns
                    (id, name, status, send_mode, scheduled_at, scheduled_at_utc, created_at, updated_at)
                VALUES (?, ?, 'scheduled', 'scheduled', ?, ?, '2026-12-20T09:00:00', ?)
                """,
                (cid, f"C{cid}", raw_sched, canon_utc, now_ts),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO campaigns (id, name, status, queued_at, created_at, updated_at) VALUES (99, 'BadQ', 'queued', NULL, ?, ?)",
                (now_ts, now_ts),
            )

    with read_transaction(db_file) as conn:
        due_ids = [
            r[0]
            for r in conn.execute(
                """
                SELECT id FROM campaigns
                WHERE status = 'scheduled'
                  AND scheduled_at_utc IS NOT NULL
                  AND scheduled_at_utc <= ?
                ORDER BY scheduled_at_utc ASC, id ASC
                """,
                ("2026-12-24T12:00:01.000000Z",),
            ).fetchall()
        ]
        assert due_ids == [2, 3, 1]


def test_nullable_resume_attached_unicode_and_email_identity_compatibility(tmp_path: Path) -> None:
    db_file = tmp_path / "compat.db"
    initialize_database(db_file)
    ts = utc_now_canonical()

    unicode_name = "Narayan, Adithya Müller — 東京 🚀"
    legacy_created = "2026-11-05T14:22:10.987654"

    with write_transaction(db_file) as conn:
        conn.execute(
            "INSERT INTO campaigns (id, name, attach_resume, resume_attached, created_at, updated_at) VALUES (1, ?, 1, NULL, ?, ?)",
            (unicode_name, legacy_created, ts),
        )
        conn.execute(
            "INSERT INTO campaigns (id, name, attach_resume, resume_attached, created_at, updated_at) VALUES (2, 'NoRes', 0, 0, ?, ?)",
            (legacy_created, ts),
        )
        conn.execute(
            "INSERT INTO campaigns (id, name, attach_resume, resume_attached, created_at, updated_at) VALUES (3, 'WithRes', 1, 1, ?, ?)",
            (legacy_created, ts),
        )

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO emails (email_id, email_id_is_int, folder, created_at) VALUES ('sent_123', 1, 'sent', ?)",
                (ts,),
            )

        for folder in ("inbox", "sent"):
            conn.execute(
                """
                INSERT INTO emails (email_id, email_id_is_int, gmail_id, folder, subject, body, raw_date, created_at)
                VALUES ('18f3a9c2d1e0b456', 0, '18f3a9c2d1e0b456', ?, ?, 'こんにちは世界', 'Wed, 24 Dec 2026 11:50:00 +0000', ?)
                """,
                (folder, unicode_name, ts),
            )

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO emails (email_id, email_id_is_int, gmail_id, folder, created_at) VALUES ('other_id', 0, '18f3a9c2d1e0b456', 'inbox', ?)",
                (ts,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO emails (email_id, email_id_is_int, folder, created_at) VALUES ('18f3a9c2d1e0b456', 0, 'inbox', ?)",
                (ts,),
            )

    with read_transaction(db_file) as conn:
        c_rows = conn.execute(
            "SELECT id, name, resume_attached, created_at FROM campaigns ORDER BY id"
        ).fetchall()
        assert c_rows[0]["name"] == unicode_name
        assert c_rows[0]["resume_attached"] is None
        assert c_rows[0]["created_at"] == legacy_created
        assert c_rows[1]["resume_attached"] == 0
        assert c_rows[2]["resume_attached"] == 1

        e_rows = conn.execute(
            "SELECT folder, gmail_id, subject, body FROM emails ORDER BY folder ASC"
        ).fetchall()
        assert [(r["folder"], r["gmail_id"], r["subject"], r["body"]) for r in e_rows] == [
            ("inbox", "18f3a9c2d1e0b456", unicode_name, "こんにちは世界"),
            ("sent", "18f3a9c2d1e0b456", unicode_name, "こんにちは世界"),
        ]


# =====================================================================
# 6. Concurrency (Threads & Separate Processes), Busy Timeout & Lock Order
# =====================================================================


def test_concurrent_thread_initialization_and_transactional_writes(tmp_path: Path) -> None:
    db_file = tmp_path / "thread_conc.db"
    init_barrier = threading.Barrier(10)
    errors: list[BaseException] = []

    def _init_runner() -> None:
        try:
            init_barrier.wait(timeout=5.0)
            ver = initialize_database(db_file)
            assert ver == 1
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=_init_runner) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)
    assert errors == []

    write_barrier = threading.Barrier(12)

    def _writer(idx: int) -> None:
        try:
            write_barrier.wait(timeout=5.0)
            ts = utc_now_canonical()
            with write_transaction(db_file) as conn:
                cid = allocate_next_campaign_id(conn, now_ms=1000 + idx)
                conn.execute(
                    "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (cid, f"Thread-{idx}", ts, ts),
                )
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    def _reader() -> None:
        try:
            write_barrier.wait(timeout=5.0)
            for _ in range(5):
                with read_transaction(db_file) as conn:
                    conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    rw_threads = [threading.Thread(target=_writer, args=(i,)) for i in range(8)] + [
        threading.Thread(target=_reader) for _ in range(4)
    ]
    for t in rw_threads:
        t.start()
    for t in rw_threads:
        t.join(timeout=10.0)
    assert errors == []

    with read_transaction(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0] == 8


def test_concurrent_multiprocess_initialization_and_version_recheck(tmp_path: Path) -> None:
    db_file = tmp_path / "mp_init.db"
    ready_dir = tmp_path / "ready_v1"
    ready_dir.mkdir()
    go_file = tmp_path / "go_v1.flag"

    ctx = multiprocessing.get_context("spawn")
    result_queue = ctx.Queue()
    workers = [
        ctx.Process(
            target=_mp_init_worker,
            args=(str(db_file), str(ready_dir), str(go_file), idx, False, result_queue),
        )
        for idx in range(4)
    ]
    for proc in workers:
        proc.start()

    deadline = time.monotonic() + 15.0
    while len(list(ready_dir.iterdir())) < 4:
        assert time.monotonic() < deadline, "Workers did not reach readiness barrier in time"
        time.sleep(0.01)
    go_file.write_text("go", encoding="utf-8")

    results = [result_queue.get(timeout=15.0) for _ in range(4)]
    for proc in workers:
        proc.join(timeout=10.0)
        assert proc.exitcode == 0

    assert all(r[0] == "ok" and r[2] == 1 for r in results), results

    ready_dir_v2 = tmp_path / "ready_v2"
    ready_dir_v2.mkdir()
    go_file_v2 = tmp_path / "go_v2.flag"
    result_queue_v2 = ctx.Queue()
    workers_v2 = [
        ctx.Process(
            target=_mp_init_worker,
            args=(str(db_file), str(ready_dir_v2), str(go_file_v2), idx, True, result_queue_v2),
        )
        for idx in range(4)
    ]
    for proc in workers_v2:
        proc.start()
    deadline = time.monotonic() + 15.0
    while len(list(ready_dir_v2.iterdir())) < 4:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    go_file_v2.write_text("go", encoding="utf-8")

    results_v2 = [result_queue_v2.get(timeout=15.0) for _ in range(4)]
    for proc in workers_v2:
        proc.join(timeout=10.0)
        assert proc.exitcode == 0

    assert all(r[0] == "ok" and r[2] == 2 for r in results_v2), results_v2


def test_database_busy_vs_corruption_error_classification(tmp_path: Path) -> None:
    db_file = tmp_path / "busy_lock.db"
    initialize_database(db_file)
    locked_event = threading.Event()
    release_event = threading.Event()

    def _hold_write_lock() -> None:
        with write_transaction(db_file) as conn:
            ts = utc_now_canonical()
            conn.execute(
                "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (1, 'Holding', ?, ?)",
                (ts, ts),
            )
            locked_event.set()
            release_event.wait(timeout=5.0)

    holder = threading.Thread(target=_hold_write_lock)
    holder.start()
    assert locked_event.wait(timeout=5.0)

    try:
        with pytest.raises(DatabaseBusyError) as exc_info:
            with write_transaction(db_file, busy_timeout_ms=120) as conn2:
                conn2.execute("DELETE FROM campaigns WHERE id = 1")
        assert not isinstance(exc_info.value, DatabaseCorruptError)
    finally:
        release_event.set()
        holder.join(timeout=5.0)

    with read_transaction(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0] == 1


def test_credential_lock_and_storage_lock_ordering_protection(tmp_path: Path) -> None:
    db_file = tmp_path / "lock_order.db"
    initialize_database(db_file)

    fake_held = False
    try:
        register_db_credentials_lock_checker(lambda: fake_held)
        fake_held = True
        with pytest.raises(DatabaseLockOrderingError):
            with read_transaction(db_file):
                pass
        with pytest.raises(DatabaseLockOrderingError):
            with write_transaction(db_file):
                pass
    finally:
        from backend.gmail_service import _is_credentials_lock_owned_by_current_thread

        register_db_credentials_lock_checker(_is_credentials_lock_owned_by_current_thread)

    with acquire_credentials_lock():
        with pytest.raises(DatabaseLockOrderingError):
            with open_connection(db_file):
                pass
        with pytest.raises(DatabaseLockOrderingError):
            initialize_database(db_file)

    with write_transaction(db_file):
        with pytest.raises(LockOrderingError, match="SQLite transaction"):
            with acquire_credentials_lock():
                pass
        with pytest.raises(RuntimeError, match="STORAGE_LOCK cannot be newly acquired"):
            with STORAGE_LOCK:
                pass

    with STORAGE_LOCK:
        with read_transaction(db_file) as conn:
            assert conn.execute("SELECT 1").fetchone()[0] == 1


# =====================================================================
# 7. Online Backup Utility (`backup_database`)
# =====================================================================


def test_backup_database_consistent_with_committed_wal_data(tmp_path: Path) -> None:
    src_db = tmp_path / "live_src.db"
    backup_db = tmp_path / "backups" / "snap_01.db"
    initialize_database(src_db)
    ts = utc_now_canonical()

    with write_transaction(src_db) as conn:
        conn.execute(
            "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (42, 'WAL Committed', ?, ?)",
            (ts, ts),
        )

    with open_connection(src_db) as live_reader:
        assert live_reader.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0] == 1
        out_path = backup_database(backup_db, source_path=src_db, pages_per_step=2)
        assert out_path == str(backup_db)

    assert backup_db.exists()
    with read_transaction(backup_db) as b_conn:
        row = b_conn.execute("SELECT id, name FROM campaigns").fetchone()
        assert (row["id"], row["name"]) == (42, "WAL Committed")


def test_backup_missing_source_and_same_file_rejected(tmp_path: Path) -> None:
    missing_src = tmp_path / "does_not_exist.db"
    dst = tmp_path / "out.db"
    with pytest.raises(FileNotFoundError):
        backup_database(dst, source_path=missing_src)
    assert not missing_src.exists()
    assert not dst.exists()

    initialize_database(dst)
    with pytest.raises(DatabaseConfigurationError, match="distinct|same file"):
        backup_database(dst, source_path=dst)


def test_backup_destination_collision_before_and_mid_backup(tmp_path: Path) -> None:
    src_db = tmp_path / "src_col.db"
    initialize_database(src_db)
    ts = utc_now_canonical()
    with write_transaction(src_db) as conn:
        for i in range(1, 25):
            conn.execute(
                "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (i, f"Payload-{i}-" + ("X" * 200), ts, ts),
            )

    existing_dst = tmp_path / "already_there.db"
    existing_dst.write_bytes(b"ORIGINAL_EXISTING_BACKUP")
    with pytest.raises(BackupCollisionError):
        backup_database(existing_dst, source_path=src_db)
    assert existing_dst.read_bytes() == b"ORIGINAL_EXISTING_BACKUP"

    race_dst = tmp_path / "mid_race.db"
    injected = False

    def _inject_collision(_status: int, _remaining: int, _total: int) -> None:
        nonlocal injected
        if not injected:
            injected = True
            race_dst.write_bytes(b"APPEARED_MID_BACKUP")

    with pytest.raises(BackupCollisionError):
        backup_database(
            race_dst,
            source_path=src_db,
            pages_per_step=1,
            _progress_hook=_inject_collision,
        )
    assert race_dst.read_bytes() == b"APPEARED_MID_BACKUP"
    leftover_temps = [name for name in os.listdir(tmp_path) if name.startswith(DB_BACKUP_TEMP_PREFIX)]
    assert leftover_temps == []


def test_backup_deadline_timeout_and_failure_cleanup(tmp_path: Path) -> None:
    src_db = tmp_path / "src_timeout.db"
    initialize_database(src_db)
    ts = utc_now_canonical()
    with write_transaction(src_db) as conn:
        for i in range(1, 40):
            conn.execute(
                "INSERT INTO campaigns (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (i, f"Row-{i}-" + ("Y" * 300), ts, ts),
            )

    slow_dst = tmp_path / "timed_out_backup.db"

    def _slow_step(_status: int, remaining: int, _total: int) -> None:
        if remaining > 0:
            time.sleep(0.03)

    with pytest.raises(BackupTimeoutError):
        backup_database(
            slow_dst,
            source_path=src_db,
            timeout_seconds=0.015,
            pages_per_step=1,
            _progress_hook=_slow_step,
        )

    assert not slow_dst.exists()
    leftover_temps = [name for name in os.listdir(tmp_path) if name.startswith(DB_BACKUP_TEMP_PREFIX)]
    assert leftover_temps == []
