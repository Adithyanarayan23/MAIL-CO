"""SQLite WAL database foundation: connection lifecycle, explicit transactions,
pre-write database classification, atomic schema migrations, ID allocation, and
online backup.

Step 2.1 Boundary:
    This module provides the verified SQLite persistence engine for Phase 2 without
    modifying MAIL-CO's active JSON runtime (`backend/storage.py`). Neither importing
    this module nor starting the Flask application creates a production database in
    Step 2.1.
"""

from __future__ import annotations

import contextlib
import logging
import os
import pathlib
import sqlite3
import struct
import tempfile
import threading
import time
from typing import Any, Callable, Iterator

from backend import config
from backend.db_schema import (
    CURRENT_SCHEMA_VERSION,
    MAILCO_APPLICATION_ID,
    MAX_SAFE_CAMPAIGN_ID,
    MIN_SQLITE_VERSION_INFO,
    SCHEMA_MIGRATIONS,
    MigrationSpec,
    inspect_schema_integrity_problems,
    utc_now_canonical,
    verify_migration_registry_integrity,
)

logger = logging.getLogger(__name__)

# Distinct temporary prefix for online SQLite backups (gitignored, cleaned up on failure).
DB_BACKUP_TEMP_PREFIX = ".mailco-db-backup-"
DB_BACKUP_TEMP_SUFFIX = ".tmp"

_SQLITE_MAGIC_HEADER = b"SQLite format 3\x00"
_WAL_SWITCH_MAX_ATTEMPTS = 5
_WAL_SWITCH_BASE_DELAY_SECONDS = 0.05


# =====================================================================
# SECTION 01: Database Exception Hierarchy
# =====================================================================


class DatabaseError(RuntimeError):
    """Base class for all MAIL-CO SQLite persistence errors."""


class UnsupportedSQLiteRuntimeError(DatabaseError):
    """Raised when the Python runtime's linked SQLite engine predates 3.37.0 (STRICT tables)."""


class DatabaseConfigurationError(DatabaseError):
    """Raised on invalid database paths (empty, in-memory, network/UNC, or colliding backup paths)."""


class DatabaseLockOrderingError(DatabaseError):
    """Raised when a SQLite connection or transaction is attempted while CREDENTIALS_LOCK is held."""


class DatabaseTransactionError(DatabaseError):
    """Raised on invalid transaction state (such as implicit nested transactions)."""


class DatabaseBusyError(DatabaseError):
    """Raised when SQLite lock contention exceeds the configured busy_timeout."""


class DatabaseCorruptError(DatabaseError):
    """Raised when a database file has invalid headers, malformed pages, or failed integrity checks."""


class UnsupportedSchemaVersionError(DatabaseError):
    """Raised when a database belongs to another app, uses an unsupported version, or fails structural checks."""


class SchemaMigrationError(DatabaseError):
    """Raised when a forward DDL migration fails (after rolling back all schema and version changes)."""


class BackupCollisionError(DatabaseError):
    """Raised when the requested backup destination file already exists before or during publish."""


class BackupTimeoutError(DatabaseError):
    """Raised when an incremental online backup exceeds its monotonic operation deadline."""


# =====================================================================
# SECTION 02: Lock-Ordering & Test-Isolation Hooks
# =====================================================================

_DB_TLS = threading.local()
_CREDENTIALS_LOCK_OWNED_CHECKER: Callable[[], bool] | None = None
_DB_PATH_ACCESS_GUARD: Callable[[str], None] | None = None


def register_db_credentials_lock_checker(checker: Callable[[], bool] | None) -> None:
    """Register a thread-local predicate reporting whether the current thread holds CREDENTIALS_LOCK."""
    global _CREDENTIALS_LOCK_OWNED_CHECKER
    _CREDENTIALS_LOCK_OWNED_CHECKER = checker


def register_db_path_access_guard(guard: Callable[[str], None] | None) -> None:
    """Register an optional path guard (used by pytest to block touching the default production DB)."""
    global _DB_PATH_ACCESS_GUARD
    _DB_PATH_ACCESS_GUARD = guard


def is_db_transaction_active_on_current_thread() -> bool:
    """Return True iff the current thread is inside `read_transaction()` or `write_transaction()`."""
    return int(getattr(_DB_TLS, "tx_depth", 0)) > 0


def _assert_no_credentials_lock_held() -> None:
    """Fail fast if the current thread holds CREDENTIALS_LOCK (preventing lock-order deadlocks)."""
    checker = _CREDENTIALS_LOCK_OWNED_CHECKER
    if checker is not None and checker():
        raise DatabaseLockOrderingError(
            "Lock ordering violation: SQLite operations cannot run while CREDENTIALS_LOCK is held"
        )


def _enforce_db_path_guard(resolved_path: str) -> None:
    guard = _DB_PATH_ACCESS_GUARD
    if guard is not None:
        guard(resolved_path)


# =====================================================================
# SECTION 03: Runtime Version, Path Resolution & Error Classification
# =====================================================================


def check_sqlite_runtime() -> tuple[int, int, int]:
    """Verify the linked SQLite library supports STRICT tables (>= 3.37.0)."""
    raw_info = getattr(sqlite3, "sqlite_version_info", (0, 0, 0))
    version_tuple = (int(raw_info[0]), int(raw_info[1]), int(raw_info[2]))
    if version_tuple < MIN_SQLITE_VERSION_INFO:
        min_str = ".".join(str(p) for p in MIN_SQLITE_VERSION_INFO)
        cur_str = ".".join(str(p) for p in version_tuple)
        raise UnsupportedSQLiteRuntimeError(
            f"SQLite {min_str} or newer is required for STRICT tables (found {cur_str})"
        )
    return version_tuple


def _is_network_or_unc_path(path_str: str) -> bool:
    """Return True if path_str points to a Windows UNC share or network root (`\\\\server\\share`)."""
    normalized_slashes = path_str.replace("/", "\\")
    if normalized_slashes.startswith("\\\\?\\UNC\\"):
        return True
    if normalized_slashes.startswith("\\\\") and not normalized_slashes.startswith("\\\\?\\"):
        return True
    drive, _ = os.path.splitdrive(path_str)
    if drive.startswith("\\\\") or drive.startswith("//"):
        return True
    return False


def resolve_database_path(
    db_path: str | os.PathLike[str] | None = None,
    *,
    enforce_guard: bool = True,
) -> str:
    """Resolve a database path to an absolute local filesystem path independent of CWD.

    Security & Operational Rules:
        - Relative paths resolve against `config.PROJECT_ROOT`, never `os.getcwd()`.
        - Rejects empty strings, control characters, `:memory:`, `file:` SQLite URIs, and
          Windows UNC / network share paths (where WAL shared-memory locking is unsafe).
    """
    raw_target = config.DATABASE_FILE if db_path is None else os.fspath(db_path)
    if not isinstance(raw_target, str) or not raw_target.strip():
        raise DatabaseConfigurationError("Database file path must be a non-empty string")
    if any(ch in raw_target for ch in ("\x00", "\r", "\n")):
        raise DatabaseConfigurationError("Database file path contains disallowed control characters")

    stripped = raw_target.strip()
    lowered = stripped.lower()
    if lowered == ":memory:" or "mode=memory" in lowered or lowered.startswith("file:"):
        raise DatabaseConfigurationError(
            "In-memory and URI database specifiers are not permitted; provide a local file path"
        )
    if _is_network_or_unc_path(stripped):
        raise DatabaseConfigurationError(
            "Network/UNC database paths are not supported for SQLite WAL storage"
        )

    if os.path.isabs(stripped):
        candidate = os.path.abspath(stripped)
    else:
        project_root = getattr(config, "PROJECT_ROOT", None) or os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))
        )
        candidate = os.path.abspath(os.path.join(project_root, stripped))

    real_candidate = os.path.realpath(candidate)
    if _is_network_or_unc_path(real_candidate):
        raise DatabaseConfigurationError(
            "Resolved database path points to an unsupported network/UNC share"
        )

    if enforce_guard:
        _enforce_db_path_guard(candidate)
    return candidate


def _resolve_busy_timeout_ms(busy_timeout_ms: int | None) -> int:
    raw = config.DB_BUSY_TIMEOUT_MS if busy_timeout_ms is None else busy_timeout_ms
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise DatabaseConfigurationError("busy_timeout_ms must be a non-negative integer")
    return raw


def _translate_sqlite_exception(exc: sqlite3.Error, context_msg: str) -> DatabaseError:
    """Classify low-level sqlite3.Error into DatabaseBusyError, DatabaseCorruptError, or DatabaseError."""
    err_name = str(getattr(exc, "sqlite_errorname", "") or "").upper()
    msg_lower = str(exc).lower()

    if (
        err_name.startswith("SQLITE_BUSY")
        or err_name.startswith("SQLITE_LOCKED")
        or "database is locked" in msg_lower
        or "database table is locked" in msg_lower
        or "database schema is locked" in msg_lower
    ):
        return DatabaseBusyError(f"{context_msg}: database lock contention timed out")

    if (
        err_name.startswith("SQLITE_CORRUPT")
        or err_name.startswith("SQLITE_NOTADB")
        or "file is not a database" in msg_lower
        or "database disk image is malformed" in msg_lower
        or "malformed database schema" in msg_lower
    ):
        return DatabaseCorruptError(f"{context_msg}: database file is corrupt or not a SQLite file")

    return DatabaseError(f"{context_msg} ({type(exc).__name__})")


def _close_connection_safely(conn: sqlite3.Connection | None, *, active_exc: BaseException | None) -> None:
    """Roll back any active transaction and close `conn` without masking `active_exc`."""
    if conn is None:
        return
    cleanup_error: BaseException | None = None
    try:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
    except BaseException as rb_exc:
        if active_exc is None:
            cleanup_error = rb_exc
    finally:
        try:
            conn.close()
        except BaseException as close_exc:
            if active_exc is None and cleanup_error is None:
                cleanup_error = close_exc

    if cleanup_error is not None and active_exc is None:
        if isinstance(cleanup_error, sqlite3.Error):
            raise _translate_sqlite_exception(cleanup_error, "Database connection cleanup failed") from cleanup_error
        raise cleanup_error


def _fsync_directory_posix(dir_path: str) -> None:
    """Fsync parent directory metadata on POSIX filesystems (no-op on Windows)."""
    if os.name == "nt":
        return
    open_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    dir_fd = -1
    try:
        dir_fd = os.open(dir_path, open_flags)
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        if dir_fd != -1:
            try:
                os.close(dir_fd)
            except OSError:
                pass


# =====================================================================
# SECTION 04: Zero-Mutation Pre-Write File Classification
# =====================================================================


def _open_readonly_probe_connection(
    resolved_path: str,
    timeout_ms: int,
    *,
    is_wal_header: bool = False,
) -> sqlite3.Connection:
    """Open an existing SQLite file strictly read-only without creating sidecar files on closed WAL DBs."""
    has_wal_sidecars = os.path.exists(f"{resolved_path}-wal") or os.path.exists(
        f"{resolved_path}-shm"
    )
    base_uri = pathlib.Path(resolved_path).as_uri()
    # Only pass `immutable=1` when the SQLite header already specifies WAL format (`header[18] == 2`)
    # AND no `-wal`/`-shm` sidecars exist on disk (preventing SQLite from creating sidecar files on
    # an unrelated closed WAL database). Otherwise use normal `?mode=ro` with `busy_timeout`.
    use_immutable = is_wal_header and not has_wal_sidecars
    query_suffix = "?mode=ro&immutable=1" if use_immutable else "?mode=ro"
    conn = sqlite3.connect(
        f"{base_uri}{query_suffix}",
        uri=True,
        timeout=max(0.05, timeout_ms / 1000.0),
        isolation_level=None,
    )
    conn.row_factory = sqlite3.Row
    if not use_immutable:
        conn.execute(f"PRAGMA busy_timeout = {timeout_ms}")
    return conn


def classify_existing_database_file(
    resolved_path: str,
    *,
    busy_timeout_ms: int = 5000,
    migrations: tuple[MigrationSpec, ...] = SCHEMA_MIGRATIONS,
) -> str:
    """Classify `resolved_path` BEFORE any write or WAL transition.

    Returns:
        - `'missing'` if the file does not exist yet.
        - `'fresh'` if the file is 0 bytes or an empty SQLite DB (`application_id == 0`,
          `user_version == 0`, and zero schema objects in `sqlite_master`).
        - `'mailco'` if the file carries `MAILCO_APPLICATION_ID` with a supported version and
          valid existing migration history.

    Raises:
        - `DatabaseCorruptError`: Non-SQLite bytes, truncated header, or failed `quick_check`.
        - `UnsupportedSchemaVersionError`: Unrelated SQLite DB (even with `user_version == 0`),
          newer unsupported `user_version`, or tampered schema/migration history.
        - `DatabaseConfigurationError`: Path points to a directory or non-regular file.

    Guarantee:
        Unknown and corrupt files remain 100% byte-for-byte unchanged on disk.
    """
    verify_migration_registry_integrity(migrations)
    max_supported_version = migrations[-1].version

    if not os.path.exists(resolved_path):
        return "missing"
    if os.path.isdir(resolved_path) or not os.path.isfile(resolved_path):
        raise DatabaseConfigurationError("Database path does not point to a regular file")

    with open(resolved_path, "rb") as raw_file:
        header = raw_file.read(100)

    if len(header) == 0:
        return "fresh"
    if len(header) < 100 or header[:16] != _SQLITE_MAGIC_HEADER:
        raise DatabaseCorruptError("Database file does not have a valid SQLite 3 file header")

    header_app_id = struct.unpack(">i", header[68:72])[0]
    if header_app_id not in (0, MAILCO_APPLICATION_ID):
        raise UnsupportedSchemaVersionError(
            f"Refusing to open unrelated SQLite database (application_id={header_app_id})"
        )
    is_wal_header = header[18] == 2 or header[19] == 2

    probe_deadline = time.monotonic() + max(0.05, busy_timeout_ms / 1000.0)
    attempt = 0
    while True:
        attempt += 1
        ro_conn: sqlite3.Connection | None = None
        active_exc: BaseException | None = None
        try:
            try:
                ro_conn = _open_readonly_probe_connection(
                    resolved_path,
                    busy_timeout_ms,
                    is_wal_header=is_wal_header,
                )
                qc_rows = ro_conn.execute("PRAGMA quick_check(1)").fetchall()
                if not qc_rows or str(qc_rows[0][0]).lower() != "ok":
                    raise DatabaseCorruptError("SQLite PRAGMA quick_check failed on database file")

                app_id = int(ro_conn.execute("PRAGMA application_id").fetchone()[0])
                user_version = int(ro_conn.execute("PRAGMA user_version").fetchone()[0])
                total_objects = int(
                    ro_conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
                )

                if app_id == 0:
                    if user_version == 0 and total_objects == 0:
                        return "fresh"
                    raise UnsupportedSchemaVersionError(
                        "Refusing to adopt existing non-MAIL-CO SQLite database (missing MAIL-CO application_id)"
                    )

                if app_id != MAILCO_APPLICATION_ID:
                    raise UnsupportedSchemaVersionError(
                        f"Refusing to open unrelated SQLite database (application_id={app_id})"
                    )

                if user_version < 1 or user_version > max_supported_version:
                    raise UnsupportedSchemaVersionError(
                        f"Unsupported MAIL-CO database schema version {user_version} (supported: 1..{max_supported_version})"
                    )

                problems = inspect_schema_integrity_problems(
                    ro_conn,
                    migrations=migrations,
                    check_v1_objects=(user_version == migrations[0].version),
                )
                if problems:
                    raise UnsupportedSchemaVersionError(
                        f"Database schema integrity verification failed: {problems[0]}"
                    )
                return "mailco"
            except DatabaseBusyError as exc:
                active_exc = exc
                raise
            except (DatabaseError, OSError) as exc:
                active_exc = exc
                raise
            except sqlite3.Error as exc:
                translated = _translate_sqlite_exception(exc, "Failed to inspect existing database")
                active_exc = translated
                raise translated from exc
        except DatabaseBusyError:
            if attempt >= _WAL_SWITCH_MAX_ATTEMPTS or time.monotonic() >= probe_deadline:
                raise
            time.sleep(min(0.02 * attempt, max(0.005, probe_deadline - time.monotonic())))
        finally:
            _close_connection_safely(ro_conn, active_exc=active_exc)


# =====================================================================
# SECTION 05: Connection Setup, WAL Initialization & Migrations
# =====================================================================


def _configure_connection_pragmas(conn: sqlite3.Connection, timeout_ms: int) -> None:
    """Configure mandatory per-connection pragmas outside any transaction."""
    if conn.in_transaction:
        raise DatabaseTransactionError("Connection pragmas must be configured outside a transaction")

    conn.execute(f"PRAGMA busy_timeout = {timeout_ms}")
    conn.execute("PRAGMA foreign_keys = ON")
    fk_enabled = int(conn.execute("PRAGMA foreign_keys").fetchone()[0])
    if fk_enabled != 1:
        raise DatabaseConfigurationError("SQLite runtime failed to enable PRAGMA foreign_keys = ON")

    conn.execute("PRAGMA synchronous = FULL")
    conn.execute("PRAGMA recursive_triggers = ON")


def _open_raw_rw_connection(resolved_path: str, timeout_ms: int) -> sqlite3.Connection:
    """Open a read-write connection with explicit transaction control (`isolation_level=None`)."""
    try:
        conn = sqlite3.connect(
            resolved_path,
            timeout=max(0.05, timeout_ms / 1000.0),
            isolation_level=None,
            check_same_thread=True,
        )
        conn.row_factory = sqlite3.Row
        _configure_connection_pragmas(conn, timeout_ms)
        return conn
    except DatabaseError:
        raise
    except sqlite3.Error as exc:
        raise _translate_sqlite_exception(exc, "Failed to open SQLite connection") from exc


def _ensure_wal_mode_outside_transaction(
    conn: sqlite3.Connection,
    *,
    max_attempts: int = _WAL_SWITCH_MAX_ATTEMPTS,
    base_delay: float = _WAL_SWITCH_BASE_DELAY_SECONDS,
) -> None:
    """Enable WAL mode outside a transaction with bounded retry on transient first-open contention."""
    if conn.in_transaction:
        raise DatabaseTransactionError("PRAGMA journal_mode = WAL cannot run inside a transaction")

    attempts = max(1, int(max_attempts))
    for attempt in range(1, attempts + 1):
        try:
            current_row = conn.execute("PRAGMA journal_mode").fetchone()
            current_mode = str(current_row[0]).lower() if current_row else ""
            if current_mode == "wal":
                return

            switched_row = conn.execute("PRAGMA journal_mode = WAL").fetchone()
            switched_mode = str(switched_row[0]).lower() if switched_row else ""
            if switched_mode == "wal":
                return
            raise DatabaseConfigurationError(
                f"Filesystem or SQLite rejected WAL mode (journal_mode returned '{switched_mode}')"
            )
        except sqlite3.Error as exc:
            translated = _translate_sqlite_exception(exc, "Unable to switch database to WAL mode")
            if isinstance(translated, DatabaseBusyError) and attempt < attempts:
                time.sleep(base_delay * attempt)
                continue
            raise translated from exc


def _precreate_posix_restricted_db_file_if_missing(resolved_path: str) -> None:
    """On POSIX, pre-create a missing `.db` file with mode 0o600 (`rw-------`) before SQLite opens it."""
    if os.name == "nt" or os.path.exists(resolved_path):
        return
    fd = -1
    try:
        fd = os.open(resolved_path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
    except FileExistsError:
        return
    finally:
        if fd != -1:
            try:
                os.close(fd)
            except OSError:
                pass


def _verify_foreign_keys_clean(conn: sqlite3.Connection) -> None:
    """Fail with DatabaseCorruptError if any foreign-key violation exists in persisted rows."""
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise DatabaseCorruptError(
            f"SQLite foreign_key_check detected {len(violations)} integrity violation(s)"
        )


def initialize_database(
    db_path: str | os.PathLike[str] | None = None,
    *,
    busy_timeout_ms: int | None = None,
    migrations: tuple[MigrationSpec, ...] = SCHEMA_MIGRATIONS,
    verify_v1_schema: bool = True,
) -> int:
    """Idempotently initialize or migrate a MAIL-CO SQLite WAL database.

    Concurrency & Crash-Safety Protocol:
        1. Validates SQLite runtime (`>= 3.37.0`), path safety, and `CREDENTIALS_LOCK` disjointness.
        2. Pre-classifies any existing file in read-only mode BEFORE switching to WAL so unknown
           and corrupt files remain byte-for-byte unchanged.
        3. Enables `PRAGMA journal_mode = WAL` outside any transaction with bounded retries.
        4. Acquires `BEGIN IMMEDIATE` to serialize concurrent threads and separate OS processes,
           then rechecks `application_id`, `user_version`, and `sqlite_master` under the write lock.
        5. Executes each unapplied migration individually statement-by-statement inside its own
           `BEGIN IMMEDIATE ... COMMIT` transaction (never `executescript()`), rolling back both
           DDL and `PRAGMA user_version` / `schema_migrations` if any statement fails.

    Returns:
        Active validated integer schema version after initialization.
    """
    check_sqlite_runtime()
    _assert_no_credentials_lock_held()
    if is_db_transaction_active_on_current_thread():
        raise DatabaseTransactionError(
            "initialize_database() cannot be called inside an active database transaction"
        )
    verify_migration_registry_integrity(migrations)
    target_version = migrations[-1].version

    resolved_path = resolve_database_path(db_path)
    timeout_ms = _resolve_busy_timeout_ms(busy_timeout_ms)

    # Step 1: Zero-mutation pre-classification of any existing file.
    classify_existing_database_file(
        resolved_path,
        busy_timeout_ms=timeout_ms,
        migrations=migrations,
    )

    parent_dir = os.path.dirname(resolved_path) or "."
    os.makedirs(parent_dir, exist_ok=True)
    _precreate_posix_restricted_db_file_if_missing(resolved_path)

    conn: sqlite3.Connection | None = None
    active_exc: BaseException | None = None
    try:
        conn = _open_raw_rw_connection(resolved_path, timeout_ms)

        # Step 2: Activate WAL mode outside a transaction (bounded retry on contention).
        _ensure_wal_mode_outside_transaction(conn)

        # Step 3: Serialize concurrent initializers under BEGIN IMMEDIATE and recheck state.
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            raise _translate_sqlite_exception(
                exc, "Timed out acquiring initialization write lock"
            ) from exc

        app_id = int(conn.execute("PRAGMA application_id").fetchone()[0])
        user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        total_objects = int(
            conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
        )

        if app_id == 0:
            if user_version != 0 or total_objects != 0:
                conn.execute("ROLLBACK")
                raise UnsupportedSchemaVersionError(
                    "Refusing to adopt existing non-MAIL-CO SQLite database under write lock"
                )
            # Fresh database: apply v1 atomically inside this active BEGIN IMMEDIATE transaction.
            v1_spec = migrations[0]
            try:
                for stmt in v1_spec.statements:
                    conn.execute(stmt)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                    (v1_spec.version, v1_spec.name, v1_spec.checksum, utc_now_canonical()),
                )
                conn.execute(f"PRAGMA application_id = {MAILCO_APPLICATION_ID}")
                conn.execute(f"PRAGMA user_version = {v1_spec.version}")

                if verify_v1_schema and len(migrations) == 1:
                    problems = inspect_schema_integrity_problems(
                        conn, migrations=migrations, check_v1_objects=True
                    )
                    if problems:
                        raise SchemaMigrationError(
                            f"Initial schema verification failed: {problems[0]}"
                        )
                conn.execute("COMMIT")
                user_version = v1_spec.version
            except BaseException as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                if isinstance(exc, SchemaMigrationError):
                    raise
                raise SchemaMigrationError(
                    f"Migration v{v1_spec.version} ('{v1_spec.name}') failed and was rolled back ({type(exc).__name__})"
                ) from exc
        elif app_id != MAILCO_APPLICATION_ID:
            conn.execute("ROLLBACK")
            raise UnsupportedSchemaVersionError(
                f"Refusing to initialize unrelated SQLite database (application_id={app_id})"
            )
        else:
            if user_version < 1 or user_version > target_version:
                conn.execute("ROLLBACK")
                raise UnsupportedSchemaVersionError(
                    f"Unsupported MAIL-CO database schema version {user_version} (supported: 1..{target_version})"
                )
            problems = inspect_schema_integrity_problems(
                conn,
                migrations=migrations[:user_version],
                check_v1_objects=(verify_v1_schema and user_version == migrations[0].version),
            )
            if problems:
                conn.execute("ROLLBACK")
                raise UnsupportedSchemaVersionError(
                    f"Database schema integrity verification failed: {problems[0]}"
                )
            _verify_foreign_keys_clean(conn)
            conn.execute("COMMIT")

        # Step 4: Apply any remaining forward migrations (v2..target_version), one transaction each.
        for spec in migrations[user_version:]:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                raise _translate_sqlite_exception(
                    exc, f"Timed out acquiring write lock for migration v{spec.version}"
                ) from exc

            try:
                # Re-verify inside BEGIN IMMEDIATE in case a peer process just applied this version.
                live_ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
                if live_ver >= spec.version:
                    if live_ver > target_version:
                        conn.execute("ROLLBACK")
                        raise UnsupportedSchemaVersionError(
                            f"Concurrent upgrade moved database to unsupported version {live_ver}"
                        )
                    recheck_problems = inspect_schema_integrity_problems(
                        conn,
                        migrations=migrations[:live_ver],
                        check_v1_objects=verify_v1_schema,
                    )
                    if recheck_problems:
                        conn.execute("ROLLBACK")
                        raise UnsupportedSchemaVersionError(recheck_problems[0])
                    conn.execute("COMMIT")
                    user_version = live_ver
                    continue

                if live_ver != spec.version - 1:
                    conn.execute("ROLLBACK")
                    raise UnsupportedSchemaVersionError(
                        f"Unexpected schema version {live_ver} before applying v{spec.version}"
                    )

                for stmt in spec.statements:
                    conn.execute(stmt)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                    (spec.version, spec.name, spec.checksum, utc_now_canonical()),
                )
                conn.execute(f"PRAGMA user_version = {spec.version}")
                conn.execute("COMMIT")
                user_version = spec.version
            except BaseException as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if isinstance(exc, (KeyboardInterrupt, SystemExit, UnsupportedSchemaVersionError)):
                    raise
                if isinstance(exc, SchemaMigrationError):
                    raise
                raise SchemaMigrationError(
                    f"Migration v{spec.version} ('{spec.name}') failed and was rolled back ({type(exc).__name__})"
                ) from exc

        # Final post-migration structural verification under a clean read snapshot.
        final_problems = inspect_schema_integrity_problems(
            conn,
            migrations=migrations,
            check_v1_objects=verify_v1_schema,
        )
        if final_problems:
            raise UnsupportedSchemaVersionError(
                f"Post-initialization schema verification failed: {final_problems[0]}"
            )
        _verify_foreign_keys_clean(conn)
        return user_version
    except BaseException as exc:
        active_exc = exc
        raise
    finally:
        _close_connection_safely(conn, active_exc=active_exc)


# =====================================================================
# SECTION 06: Explicit Connection & Transaction Context Managers
# =====================================================================


def _assert_initialized_mailco_connection(conn: sqlite3.Connection) -> None:
    """Confirm `conn` points to an initialized WAL MAIL-CO database at CURRENT_SCHEMA_VERSION."""
    try:
        qc = conn.execute("PRAGMA quick_check(1)").fetchone()
        if not qc or str(qc[0]).lower() != "ok":
            raise DatabaseCorruptError("SQLite quick_check failed on opened connection")

        app_id = int(conn.execute("PRAGMA application_id").fetchone()[0])
        user_ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if app_id != MAILCO_APPLICATION_ID:
            raise UnsupportedSchemaVersionError(
                "Database is not an initialized MAIL-CO database (call initialize_database first)"
            )
        if user_ver != CURRENT_SCHEMA_VERSION:
            raise UnsupportedSchemaVersionError(
                f"Database schema version {user_ver} does not match expected version {CURRENT_SCHEMA_VERSION}"
            )
        mode_row = conn.execute("PRAGMA journal_mode").fetchone()
        mode = str(mode_row[0]).lower() if mode_row else ""
        if mode != "wal":
            raise DatabaseConfigurationError(
                f"Initialized MAIL-CO database must operate in WAL mode (found '{mode}')"
            )
    except DatabaseError:
        raise
    except sqlite3.Error as exc:
        raise _translate_sqlite_exception(exc, "Database connection validation failed") from exc


@contextlib.contextmanager
def open_connection(
    db_path: str | os.PathLike[str] | None = None,
    *,
    busy_timeout_ms: int | None = None,
) -> Iterator[sqlite3.Connection]:
    """Open an existing initialized MAIL-CO SQLite connection and guarantee closure on exit.

    Never creates an uninitialized database file: fails fast if `db_path` does not exist or
    has not been initialized via `initialize_database()`.
    """
    check_sqlite_runtime()
    _assert_no_credentials_lock_held()
    resolved_path = resolve_database_path(db_path)
    timeout_ms = _resolve_busy_timeout_ms(busy_timeout_ms)

    if not os.path.isfile(resolved_path):
        raise UnsupportedSchemaVersionError(
            "Database file does not exist or has not been initialized"
        )

    conn: sqlite3.Connection | None = None
    active_exc: BaseException | None = None
    try:
        conn = _open_raw_rw_connection(resolved_path, timeout_ms)
        _assert_initialized_mailco_connection(conn)
        yield conn
    except BaseException as exc:
        active_exc = exc
        raise
    finally:
        _close_connection_safely(conn, active_exc=active_exc)


@contextlib.contextmanager
def read_transaction(
    db_path: str | os.PathLike[str] | None = None,
    *,
    busy_timeout_ms: int | None = None,
) -> Iterator[sqlite3.Connection]:
    """Execute a consistent multi-query WAL read snapshot (`BEGIN DEFERRED`) without nesting.

    Do not perform network/SMTP/Gmail operations inside this context manager.
    """
    _assert_no_credentials_lock_held()
    if is_db_transaction_active_on_current_thread():
        raise DatabaseTransactionError("Implicitly nested SQLite transactions are not permitted")

    with open_connection(db_path, busy_timeout_ms=busy_timeout_ms) as conn:
        if conn.in_transaction:
            raise DatabaseTransactionError("Connection already has an active transaction")
        try:
            conn.execute("BEGIN DEFERRED")
        except sqlite3.Error as exc:
            raise _translate_sqlite_exception(exc, "Failed to start read transaction") from exc

        _DB_TLS.tx_depth = int(getattr(_DB_TLS, "tx_depth", 0)) + 1
        try:
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except BaseException:
                    pass
            raise
        finally:
            _DB_TLS.tx_depth = max(0, int(getattr(_DB_TLS, "tx_depth", 1)) - 1)


@contextlib.contextmanager
def write_transaction(
    db_path: str | os.PathLike[str] | None = None,
    *,
    busy_timeout_ms: int | None = None,
) -> Iterator[sqlite3.Connection]:
    """Execute an atomic database-level write transaction (`BEGIN IMMEDIATE`) without nesting.

    Acquires SQLite's single writer lock upfront (honoring `busy_timeout`), commits on normal
    return, rolls back reliably on any `BaseException` (including `KeyboardInterrupt`), and
    closes the connection on exit. Never perform SMTP, OAuth, or sleeps inside this block.
    """
    _assert_no_credentials_lock_held()
    if is_db_transaction_active_on_current_thread():
        raise DatabaseTransactionError("Implicitly nested SQLite transactions are not permitted")

    with open_connection(db_path, busy_timeout_ms=busy_timeout_ms) as conn:
        if conn.in_transaction:
            raise DatabaseTransactionError("Connection already has an active transaction")
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            raise _translate_sqlite_exception(
                exc, "Timed out or failed acquiring SQLite write transaction"
            ) from exc

        _DB_TLS.tx_depth = int(getattr(_DB_TLS, "tx_depth", 0)) + 1
        try:
            yield conn
            if conn.in_transaction:
                try:
                    conn.execute("COMMIT")
                except sqlite3.Error as commit_exc:
                    raise _translate_sqlite_exception(
                        commit_exc, "Failed to commit SQLite write transaction"
                    ) from commit_exc
        except BaseException:
            if conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except BaseException:
                    pass
            raise
        finally:
            _DB_TLS.tx_depth = max(0, int(getattr(_DB_TLS, "tx_depth", 1)) - 1)


# =====================================================================
# SECTION 07: Monotonic Campaign ID Allocation & Statistics Aggregation
# =====================================================================


def allocate_next_campaign_id(
    conn: sqlite3.Connection,
    *,
    now_ms: int | None = None,
) -> int:
    """Allocate a monotonically increasing campaign ID strictly above all live and deleted IDs.

    Must be called inside an active `write_transaction()` (`BEGIN IMMEDIATE`) so concurrent
    allocators cannot collide or reuse any active, tombstoned, or historical `original_campaign_id`.
    """
    if not conn.in_transaction:
        raise DatabaseTransactionError(
            "allocate_next_campaign_id() requires an active BEGIN IMMEDIATE write transaction"
        )

    base_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    row = conn.execute(
        """
        SELECT
            COALESCE((SELECT MAX(id) FROM campaigns), 0) AS max_active,
            COALESCE((SELECT MAX(campaign_id) FROM deleted_campaign_ids), 0) AS max_deleted,
            COALESCE((SELECT MAX(original_campaign_id) FROM emails), 0) AS max_historical_email
        """
    ).fetchone()
    high_water = max(int(row[0]), int(row[1]), int(row[2]))
    candidate = max(1, base_ms, high_water + 1)
    if candidate > MAX_SAFE_CAMPAIGN_ID:
        raise DatabaseError("Allocated campaign ID exceeds JavaScript MAX_SAFE_INTEGER (2^53 - 1)")
    return candidate


def compute_campaign_recipient_stats(
    conn: sqlite3.Connection,
    campaign_id: int,
) -> dict[str, int]:
    """Compute canonical campaign statistics from `campaign_recipients` without mutable drift.

    Aggregation Semantics (Section 3):
        - `total`, `pending`, `in_flight`, `sent`, `failed`, and `uncertain` count ONLY listed
          recipients (`is_listed_recipient = 1`), preserving `total == pending + in_flight +
          sent + failed + uncertain`.
        - Unlisted historical delivery records (`is_listed_recipient = 0`) are reported
          separately under `unlisted_sent`, `unlisted_failed`, and `unlisted_uncertain`.
        - `opened` and `replied` take `MAX(legacy_*_count, per-recipient timestamp count)` so
          legacy aggregate counts are preserved until Phase 3 without fabricating measurements.
    """
    campaign_row = conn.execute(
        "SELECT legacy_opened_count, legacy_replied_count FROM campaigns WHERE id = ?",
        (campaign_id,),
    ).fetchone()
    if campaign_row is None:
        raise DatabaseError(f"Campaign {campaign_id} does not exist")

    agg = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN is_listed_recipient = 1 THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 1 AND status = 'pending' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 1 AND status = 'in_flight' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 1 AND status = 'sent' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 1 AND status = 'failed' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 1 AND status = 'uncertain' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 0 AND status = 'sent' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 0 AND status = 'failed' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 0 AND status = 'uncertain' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 1 AND opened_at IS NOT NULL THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN is_listed_recipient = 1 AND replied_at IS NOT NULL THEN 1 ELSE 0 END), 0)
        FROM campaign_recipients
        WHERE campaign_id = ?
        """,
        (campaign_id,),
    ).fetchone()

    legacy_opened = int(campaign_row[0])
    legacy_replied = int(campaign_row[1])
    measured_opened = int(agg[9])
    measured_replied = int(agg[10])

    return {
        "total": int(agg[0]),
        "pending": int(agg[1]),
        "in_flight": int(agg[2]),
        "sent": int(agg[3]),
        "failed": int(agg[4]),
        "uncertain": int(agg[5]),
        "opened": max(legacy_opened, measured_opened),
        "replied": max(legacy_replied, measured_replied),
        "unlisted_sent": int(agg[6]),
        "unlisted_failed": int(agg[7]),
        "unlisted_uncertain": int(agg[8]),
    }


# =====================================================================
# SECTION 08: Online SQLite Backup Utility (`sqlite3.Connection.backup`)
# =====================================================================


def _publish_backup_without_overwrite(temp_path: str, dest_path: str) -> None:
    """Atomically publish `temp_path` to `dest_path` without EVER overwriting an existing file.

    Never uses `os.replace()`:
        - Windows: `os.rename()` calls Win32 `MoveFileExW` without `MOVEFILE_REPLACE_EXISTING`,
          which kernel-atomically fails with `FileExistsError` if `dest_path` exists.
        - POSIX: `os.link()` (`link(2)`) kernel-atomically fails with `FileExistsError` if
          `dest_path` exists, followed by `os.unlink(temp_path)` and parent-dir `fsync`.
    """
    try:
        if os.name == "nt":
            os.rename(temp_path, dest_path)
        else:
            os.link(temp_path, dest_path)
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            _fsync_directory_posix(os.path.dirname(dest_path) or ".")
    except FileExistsError as exc:
        raise BackupCollisionError(
            "Backup destination already exists; refusing to overwrite existing backup"
        ) from exc


def _cleanup_backup_temp_artifacts(temp_path: str) -> None:
    """Remove temporary backup file and any SQLite journal/WAL companion files."""
    for candidate in (temp_path, f"{temp_path}-wal", f"{temp_path}-shm", f"{temp_path}-journal"):
        try:
            if os.path.exists(candidate):
                os.remove(candidate)
        except OSError:
            pass


def backup_database(
    dest_path: str | os.PathLike[str],
    *,
    source_path: str | os.PathLike[str] | None = None,
    timeout_seconds: float = 15.0,
    pages_per_step: int = 128,
    busy_timeout_ms: int | None = None,
    _progress_hook: Callable[[int, int, int], None] | None = None,
) -> str:
    """Create a verified, crash-safe online backup of a live WAL database via `Connection.backup()`.

    Guarantees:
        - Fails if `source_path` does not exist (never creates an empty source database).
        - Rejects identical source/destination paths and existing destination files.
        - Copies committed database + WAL state incrementally with a strict monotonic deadline
          so continuous concurrent writes cannot stall the caller indefinitely.
        - Verifies `PRAGMA integrity_check` and `PRAGMA foreign_key_check` on the completed backup.
        - Publishes atomically without `os.replace()`, failing closed (`BackupCollisionError`) even
          if a colliding destination file appears mid-backup, and cleans up temp files on failure.
    """
    check_sqlite_runtime()
    _assert_no_credentials_lock_held()
    if is_db_transaction_active_on_current_thread():
        raise DatabaseTransactionError(
            "backup_database() cannot be called inside an active database transaction"
        )
    if timeout_seconds <= 0:
        raise DatabaseConfigurationError("backup timeout_seconds must be positive")
    if isinstance(pages_per_step, bool) or not isinstance(pages_per_step, int) or pages_per_step < 1:
        raise DatabaseConfigurationError("pages_per_step must be a positive integer >= 1")

    resolved_src = resolve_database_path(source_path)
    resolved_dst = resolve_database_path(dest_path)
    timeout_ms = _resolve_busy_timeout_ms(busy_timeout_ms)

    if not os.path.exists(resolved_src) or not os.path.isfile(resolved_src):
        raise FileNotFoundError("Backup source database file does not exist")

    norm_real_src = os.path.normcase(os.path.realpath(resolved_src))
    norm_real_dst = os.path.normcase(os.path.realpath(resolved_dst))
    if norm_real_src == norm_real_dst:
        raise DatabaseConfigurationError("Backup source and destination paths must be distinct")

    if os.path.lexists(resolved_dst):
        if os.path.exists(resolved_dst):
            try:
                if os.path.samefile(resolved_src, resolved_dst):
                    raise DatabaseConfigurationError(
                        "Backup source and destination refer to the same file"
                    )
            except OSError:
                pass
        raise BackupCollisionError(
            "Backup destination already exists; refusing to overwrite existing file"
        )

    # Validate source integrity and MAIL-CO identity before writing anything.
    src_kind = classify_existing_database_file(resolved_src, busy_timeout_ms=timeout_ms)
    if src_kind != "mailco":
        raise UnsupportedSchemaVersionError("Backup source is not an initialized MAIL-CO database")

    dest_parent = os.path.dirname(resolved_dst) or "."
    os.makedirs(dest_parent, exist_ok=True)
    temp_prefix = f"{DB_BACKUP_TEMP_PREFIX}{os.path.basename(resolved_dst)}."
    temp_fd, temp_path = tempfile.mkstemp(
        prefix=temp_prefix,
        suffix=DB_BACKUP_TEMP_SUFFIX,
        dir=dest_parent,
    )
    try:
        if os.name != "nt" and hasattr(os, "fchmod"):
            os.fchmod(temp_fd, 0o600)
    finally:
        try:
            os.close(temp_fd)
        except OSError:
            pass

    deadline = time.monotonic() + float(timeout_seconds)
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    published = False
    active_exc: BaseException | None = None

    try:
        # Open source strictly read-only (`?mode=ro`) so backup can never mutate or create source.
        src_uri = f"{pathlib.Path(resolved_src).as_uri()}?mode=ro"
        src_conn = sqlite3.connect(
            src_uri,
            uri=True,
            timeout=max(0.05, min(timeout_ms / 1000.0, float(timeout_seconds))),
            isolation_level=None,
        )
        src_conn.execute(f"PRAGMA busy_timeout = {timeout_ms}")

        dst_conn = sqlite3.connect(
            temp_path,
            timeout=max(0.05, min(timeout_ms / 1000.0, float(timeout_seconds))),
            isolation_level=None,
        )
        dst_conn.execute(f"PRAGMA busy_timeout = {timeout_ms}")
        dst_conn.execute("PRAGMA synchronous = FULL")

        def _on_backup_progress(status: int, remaining: int, total: int) -> None:
            if _progress_hook is not None:
                _progress_hook(status, remaining, total)
            if remaining > 0 and time.monotonic() >= deadline:
                raise BackupTimeoutError("Database online backup exceeded total operation deadline")

        if time.monotonic() >= deadline:
            raise BackupTimeoutError("Database online backup exceeded total operation deadline")

        src_conn.backup(
            dst_conn,
            pages=pages_per_step,
            progress=_on_backup_progress,
            sleep=0.0,
        )

        # Verify full page & B-tree integrity and foreign-key consistency on the backup image.
        integrity_rows = dst_conn.execute("PRAGMA integrity_check").fetchall()
        if len(integrity_rows) != 1 or str(integrity_rows[0][0]).lower() != "ok":
            raise DatabaseCorruptError("Backup verification failed PRAGMA integrity_check")

        fk_violations = dst_conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise DatabaseCorruptError("Backup verification failed PRAGMA foreign_key_check")

        schema_problems = inspect_schema_integrity_problems(dst_conn)
        if schema_problems:
            raise UnsupportedSchemaVersionError(
                f"Backup verification failed schema integrity check: {schema_problems[0]}"
            )

        # Close both connections BEFORE publishing on Windows so OS file handles are released.
        _close_connection_safely(dst_conn, active_exc=None)
        dst_conn = None
        _close_connection_safely(src_conn, active_exc=None)
        src_conn = None

        _publish_backup_without_overwrite(temp_path, resolved_dst)
        published = True
        return resolved_dst
    except BaseException as exc:
        if isinstance(exc, sqlite3.Error):
            translated = _translate_sqlite_exception(exc, "Database online backup failed")
            active_exc = translated
            raise translated from exc
        active_exc = exc
        raise
    finally:
        _close_connection_safely(dst_conn, active_exc=active_exc)
        _close_connection_safely(src_conn, active_exc=active_exc)
        if not published:
            _cleanup_backup_temp_artifacts(temp_path)
