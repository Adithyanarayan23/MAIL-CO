"""Crash-safe JSON persistence for campaigns.json and emails.json.

All read-modify-write sequences are guarded by STORAGE_LOCK (an RLock) and writes go
through a sibling temp file + fsync + os.replace so a crash never leaves a torn file.
"""

import json
import os
import tempfile
import threading
from typing import Any

from backend import config

# Shared reentrant lock protecting local JSON read-modify-write operations.
# RLock (rather than Lock) is required because transactional endpoints acquire STORAGE_LOCK
# across compound read-modify-write blocks that call load_*() and save_*() internally.
STORAGE_LOCK = threading.RLock()


def _atomic_write_json(filepath: str, data: Any) -> None:
    """Atomically write JSON data to filepath using a sibling temporary file and os.replace().

    Why sibling mkstemp + fsync + os.replace:
        - Creating the temp file in parent_dir guarantees it resides on the same mounted
          filesystem/volume as target_path, which is required for os.replace() to be atomic
          on both Windows NTFS and POSIX filesystems.
        - Flushing Python buffers and calling os.fsync() before os.replace() prevents
          zero-byte or half-written JSON files if the process crashes mid-write.
    """
    target_path = os.path.abspath(filepath)
    parent_dir = os.path.dirname(target_path) or "."
    os.makedirs(parent_dir, exist_ok=True)

    fd, temp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(target_path)}.",
        suffix=".tmp",
        dir=parent_dir,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
            json.dump(data, tmp_file, indent=2)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(temp_path, target_path)
    except Exception:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        raise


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
