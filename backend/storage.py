"""Crash-safe atomic persistence for MAIL-CO local files (JSON data, credentials, templates).

Provides ONE shared atomic write implementation (`atomic_write_bytes` / `atomic_write_text`)
used across `campaigns.json`, `emails.json`, `gmail_credentials.json`, and `email_template.txt`,
plus a restricted startup sweep (`cleanup_stale_temp_files`) that removes only sufficiently old,
inactive MAIL-CO temporary files.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import tempfile
import threading
import time
from typing import Any

from backend import config

logger = logging.getLogger(__name__)

class _StorageReentrantLock:
    """Wrapper around threading.RLock rejecting STORAGE_LOCK acquisition while CREDENTIALS_LOCK is held."""

    def __init__(self) -> None:
        self._rlock = threading.RLock()

    def _assert_disjoint_from_credentials_lock(self) -> None:
        owner_check = _CREDENTIALS_LOCK_OWNED_BY_CURRENT_THREAD
        if owner_check is not None and owner_check():
            raise RuntimeError(
                "Lock ordering violation: STORAGE_LOCK cannot be acquired while CREDENTIALS_LOCK is held"
            )
        db_tx_check = _DB_TRANSACTION_ACTIVE_ON_CURRENT_THREAD
        if db_tx_check is not None and not self._is_owned() and db_tx_check():
            raise RuntimeError(
                "Lock ordering violation: STORAGE_LOCK cannot be newly acquired inside an active SQLite transaction"
            )

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        self._assert_disjoint_from_credentials_lock()
        return self._rlock.acquire(blocking=blocking, timeout=timeout)

    def release(self) -> None:
        self._rlock.release()

    def __enter__(self) -> "_StorageReentrantLock":
        self._assert_disjoint_from_credentials_lock()
        self._rlock.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._rlock.__exit__(exc_type, exc_val, exc_tb)

    def _is_owned(self) -> bool:
        checker = getattr(self._rlock, "_is_owned", None)
        return bool(checker()) if callable(checker) else False


# Hooks registered by backend.gmail_service and backend.db so bidirectional lock-ordering
# checks avoid circular imports.
_CREDENTIALS_LOCK_OWNED_BY_CURRENT_THREAD: Any = None
_DB_TRANSACTION_ACTIVE_ON_CURRENT_THREAD: Any = None

# Shared reentrant lock protecting local JSON read-modify-write operations (campaigns & emails).
# RLock (rather than Lock) is required because transactional endpoints acquire STORAGE_LOCK
# across compound read-modify-write blocks that call load_*() and save_*() internally.
STORAGE_LOCK = _StorageReentrantLock()


def register_credentials_lock_owner_checker(checker: Any) -> None:
    """Register a thread-local predicate reporting whether the current thread holds CREDENTIALS_LOCK."""
    global _CREDENTIALS_LOCK_OWNED_BY_CURRENT_THREAD
    _CREDENTIALS_LOCK_OWNED_BY_CURRENT_THREAD = checker


def register_db_transaction_active_checker(checker: Any) -> None:
    """Register a thread-local predicate reporting whether the current thread is in a SQLite transaction."""
    global _DB_TRANSACTION_ACTIVE_ON_CURRENT_THREAD
    _DB_TRANSACTION_ACTIVE_ON_CURRENT_THREAD = checker

# Distinctive prefix/suffix for all temporary files created by the shared atomic writer.
MAILCO_TEMP_PREFIX = ".mailco-tmp-"
MAILCO_TEMP_SUFFIX = ".tmp"

# Bounded retry settings for transient Windows PermissionError on os.replace()
# (e.g., Windows Defender or cloud-sync indexers briefly holding a read handle).
_WINDOWS_REPLACE_MAX_ATTEMPTS = 5
_WINDOWS_REPLACE_BASE_DELAY_SECONDS = 0.02

# Registry of normalized absolute paths for currently active in-process atomic writes
# so cleanup_stale_temp_files() can never delete an in-flight temporary file.
_ACTIVE_TEMP_LOCK = threading.Lock()
_ACTIVE_TEMP_PATHS: set[str] = set()


def _fsync_directory_posix(dir_path: str) -> None:
    """Fsync parent directory metadata on POSIX filesystems after os.replace() (no-op on Windows)."""
    if os.name == "nt":
        return
    open_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    dir_fd = -1
    try:
        dir_fd = os.open(dir_path, open_flags)
        os.fsync(dir_fd)
    except OSError:
        # Some virtual/network POSIX filesystems return EINVAL/EBADF on directory fsync.
        pass
    finally:
        if dir_fd != -1:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _replace_with_bounded_windows_retry(
    temp_path: str,
    target_path: str,
    *,
    max_attempts: int = _WINDOWS_REPLACE_MAX_ATTEMPTS,
    base_delay: float = _WINDOWS_REPLACE_BASE_DELAY_SECONDS,
) -> None:
    """Atomically swap temp_path onto target_path with short bounded retry on Windows PermissionError."""
    attempts = max(1, int(max_attempts)) if os.name == "nt" else 1
    for attempt in range(1, attempts + 1):
        try:
            os.replace(temp_path, target_path)
            return
        except PermissionError:
            if attempt >= attempts:
                raise
            time.sleep(base_delay * attempt)


def atomic_write_bytes(
    filepath: str,
    data: bytes,
    *,
    restrictive_permissions: bool = False,
) -> None:
    """Atomically write raw bytes to filepath via a sibling temp file, fsync, and os.replace().

    Security & Crash-Safety Guarantees:
        - Creates `.mailco-tmp-<basename>.<rand>.tmp` in the same directory as `filepath` so
          `os.replace()` executes on the same mounted volume/filesystem.
        - On POSIX, enforces mode `0o600` (`rw-------`) when `restrictive_permissions=True`
          before replacing the destination inode, and fsyncs the parent directory after swap.
          Note: On Windows, Python `chmod`/`0o600` only toggles the DOS read-only bit and does
          NOT modify NTFS DACLs; Windows protection relies on the enclosing user-profile folder ACLs.
        - Flushes Python buffers and calls `os.fsync()` before closing and swapping so a power
          loss or crash never leaves a zero-byte or half-written destination file.
        - Always removes an unswapped temporary file inside `finally` (including on failures
          and `KeyboardInterrupt`), preserving any existing destination file intact.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("atomic_write_bytes requires a bytes-like payload")

    target_path = os.path.abspath(filepath)
    parent_dir = os.path.dirname(target_path) or "."
    os.makedirs(parent_dir, exist_ok=True)

    temp_prefix = f"{MAILCO_TEMP_PREFIX}{os.path.basename(target_path)}."
    fd, temp_path = tempfile.mkstemp(
        prefix=temp_prefix,
        suffix=MAILCO_TEMP_SUFFIX,
        dir=parent_dir,
    )
    norm_temp = os.path.normcase(os.path.abspath(temp_path))
    with _ACTIVE_TEMP_LOCK:
        _ACTIVE_TEMP_PATHS.add(norm_temp)

    fd_owned = True
    replaced = False
    try:
        if restrictive_permissions and os.name != "nt":
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            else:
                os.chmod(temp_path, 0o600)

        with os.fdopen(fd, "wb") as tmp_file:
            fd_owned = False
            tmp_file.write(data)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        _replace_with_bounded_windows_retry(temp_path, target_path)
        replaced = True
        _fsync_directory_posix(parent_dir)
    finally:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        if not replaced:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass
        with _ACTIVE_TEMP_LOCK:
            _ACTIVE_TEMP_PATHS.discard(norm_temp)


def atomic_write_text(
    filepath: str,
    content: str,
    *,
    encoding: str = "utf-8",
    restrictive_permissions: bool = False,
) -> None:
    """Atomically write UTF-8 (or specified encoding) text without OS newline translation."""
    if not isinstance(content, str):
        raise TypeError("atomic_write_text requires a string payload")
    payload = content.encode(encoding)
    atomic_write_bytes(filepath, payload, restrictive_permissions=restrictive_permissions)


def _atomic_write_json(filepath: str, data: Any) -> None:
    """Serialize data as UTF-8 JSON in memory and persist via the shared atomic_write_bytes helper."""
    serialized = json.dumps(data, indent=2)
    atomic_write_text(filepath, serialized, encoding="utf-8")


def _is_mailco_owned_temp_filename(filename: str, legacy_target_basenames: set[str]) -> bool:
    """Return True iff filename matches MAIL-CO's atomic temp naming or legacy storage.py temp naming."""
    if not filename.endswith(MAILCO_TEMP_SUFFIX):
        return False
    if filename.startswith(MAILCO_TEMP_PREFIX) and len(filename) > len(MAILCO_TEMP_PREFIX) + len(
        MAILCO_TEMP_SUFFIX
    ):
        return True
    # Legacy storage.py pattern: `.<target_basename>.<mkstemp_random>.tmp`
    for target_base in legacy_target_basenames:
        legacy_prefix = f".{target_base}."
        if filename.startswith(legacy_prefix) and len(filename) > len(legacy_prefix) + len(
            MAILCO_TEMP_SUFFIX
        ):
            return True
    return False


def cleanup_stale_temp_files(
    target_files: tuple[str, ...] | list[str] | None = None,
    *,
    min_age_seconds: float | None = None,
    now_ts: float | None = None,
) -> list[str]:
    """Remove abandoned MAIL-CO atomic-write temp files older than min_age_seconds.

    Safety Restrictions:
        - Scans ONLY the immediate parent directories of `target_files` (non-recursive:
          never descends into `uploads/`, `resumes/`, `drafts/`, or `backups/`).
        - Matches ONLY `.mailco-tmp-*.tmp` or legacy `.<campaigns.json|emails.json>.*.tmp`.
        - Never touches `.env`, `*.json` data files, directories/symlinks, unrelated `.tmp`
          files, files younger than `min_age_seconds`, or paths in `_ACTIVE_TEMP_PATHS`.
    """
    managed_targets = (
        tuple(target_files)
        if target_files is not None
        else (
            config.CAMPAIGNS_FILE,
            config.EMAILS_FILE,
            config.CREDENTIALS_FILE,
            config.EMAIL_TEMPLATE_FILE,
        )
    )
    age_threshold = (
        float(config.STALE_TEMP_MIN_AGE_SECONDS)
        if min_age_seconds is None
        else max(0.0, float(min_age_seconds))
    )
    effective_now = time.time() if now_ts is None else float(now_ts)

    # Group legacy target basenames by normalized parent directory.
    dirs_to_legacy_bases: dict[str, tuple[str, set[str]]] = {}
    for target in managed_targets:
        if not target:
            continue
        abs_target = os.path.abspath(target)
        parent_dir = os.path.dirname(abs_target) or "."
        norm_dir = os.path.normcase(parent_dir)
        base_name = os.path.basename(abs_target)
        if norm_dir not in dirs_to_legacy_bases:
            dirs_to_legacy_bases[norm_dir] = (parent_dir, set())
        if base_name.endswith(".json"):
            dirs_to_legacy_bases[norm_dir][1].add(base_name)

    removed: list[str] = []
    with _ACTIVE_TEMP_LOCK:
        active_snapshot = set(_ACTIVE_TEMP_PATHS)

    for parent_dir, legacy_bases in dirs_to_legacy_bases.values():
        if not os.path.isdir(parent_dir):
            continue
        try:
            entries = list(os.scandir(parent_dir))
        except OSError:
            continue

        for entry in entries:
            if not _is_mailco_owned_temp_filename(entry.name, legacy_bases):
                continue
            full_path = os.path.abspath(entry.path)
            norm_full = os.path.normcase(full_path)
            if norm_full in active_snapshot:
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if (effective_now - st.st_mtime) < age_threshold:
                continue
            # Re-check active registry right before unlink to avoid racing a brand-new write.
            with _ACTIVE_TEMP_LOCK:
                if norm_full in _ACTIVE_TEMP_PATHS:
                    continue
            try:
                os.remove(full_path)
                removed.append(full_path)
            except OSError:
                pass

    return removed


def load_campaigns() -> list[dict[str, Any]]:
    """Load and return the persisted campaign list from CAMPAIGNS_FILE under STORAGE_LOCK."""
    with STORAGE_LOCK:
        if os.path.exists(config.CAMPAIGNS_FILE):
            with open(config.CAMPAIGNS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        return []


def save_campaigns(campaigns: list[dict[str, Any]]) -> None:
    """Atomically persist the full campaign list to CAMPAIGNS_FILE under STORAGE_LOCK."""
    with STORAGE_LOCK:
        _atomic_write_json(config.CAMPAIGNS_FILE, campaigns)


def load_emails() -> dict[str, list[dict[str, Any]]]:
    """Load emails dictionary ('inbox', 'sent', 'drafts') from EMAILS_FILE under STORAGE_LOCK."""
    with STORAGE_LOCK:
        if os.path.exists(config.EMAILS_FILE):
            with open(config.EMAILS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        return {"inbox": [], "sent": [], "drafts": []}


def save_emails(emails_data: dict[str, list[dict[str, Any]]]) -> None:
    """Atomically persist the emails dictionary to EMAILS_FILE under STORAGE_LOCK."""
    with STORAGE_LOCK:
        _atomic_write_json(config.EMAILS_FILE, emails_data)
