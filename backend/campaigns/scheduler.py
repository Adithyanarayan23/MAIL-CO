"""Persistent campaign scheduler.

Cross-process file lock, startup recovery of interrupted sends, the periodic tick that
claims due campaigns, and reloader-safe thread lifecycle management.
"""

import atexit
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

if os.name == "nt":
    import msvcrt
else:
    import fcntl
from backend import config
from backend.campaigns.sender import execute_campaign_send
from backend.campaigns.service import _recompute_campaign_delivery_stats
from backend.helpers import (
    _format_utc_iso,
    _parse_aware_utc_timestamp,
    _utc_now,
    _validate_timezone_identifier,
)
from backend.storage import STORAGE_LOCK, load_campaigns, save_campaigns

logger = logging.getLogger(__name__)


# Singleton background scheduler lifecycle state protected by _SCHEDULER_STATE_LOCK
_SCHEDULER_STATE_LOCK = threading.Lock()
_SCHEDULER_THREAD = None
_SCHEDULER_STOP_EVENT = None
_SCHEDULER_FILE_LOCK = None


class SchedulerFileLock:
    """Cross-process non-blocking OS lockfile supporting Windows (msvcrt) and POSIX (fcntl).

    Why OS-level descriptor locking instead of PID files:
        Kernel locks bound to an open file descriptor are automatically released by the OS
        if the owning process crashes or is killed, eliminating stale lockfile deadlocks.
        On Windows, msvcrt.locking locks mandatory byte range [0, 1) without O_TRUNC so a
        rival process probing the file never raises truncation errors or corrupts the lock.
    """

    def __init__(self, filepath: str) -> None:
        """Initialize lockfile wrapper with resolved absolute filepath and closed
        descriptor state.
        """
        self.filepath = os.path.abspath(filepath)
        self._fd = None

    @property
    def is_acquired(self) -> bool:
        """Return True if this instance currently holds an open, locked file descriptor."""
        return self._fd is not None

    def acquire(self) -> bool:
        """Attempt non-blocking exclusive ownership of the lockfile; return False on contention."""
        if self._fd is not None:
            return True

        parent_dir = os.path.dirname(self.filepath) or "."
        os.makedirs(parent_dir, exist_ok=True)

        fd = None
        try:
            fd = os.open(self.filepath, os.O_RDWR | os.O_CREAT, 0o666)
            if os.name == "nt":
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fd = fd
            return True
        except OSError:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            return False

    def release(self) -> None:
        """Unlock and close the underlying OS file descriptor idempotently."""
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            if os.name == "nt":
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass


def recover_interrupted_campaigns() -> list[Any]:
    """Transition campaigns stranded in 'sending' state from an interrupted process to 'failed'.

    Why interrupted sends are marked 'failed' rather than auto-resumed:
        If the backend crashed or was terminated mid-campaign, silently resuming hours later
        could surprise-send outreach outside intended windows. Marking 'failed' while preserving
        already-sent recipient records gives the user accurate visibility and safe manual retry.
    """
    recovered_ids = []
    now_iso = _format_utc_iso(_utc_now())

    with STORAGE_LOCK:
        campaigns = load_campaigns()
        modified = False
        for campaign in campaigns:
            if not isinstance(campaign, dict):
                continue
            if campaign.get("status") == "sending":
                _recompute_campaign_delivery_stats(campaign)
                campaign["status"] = "failed"
                campaign["failedAt"] = now_iso
                campaign["claimToken"] = None
                campaign["cancelRequested"] = False
                campaign["lastError"] = (
                    "Campaign execution was interrupted before completion "
                    "(backend stopped or restarted while sending). "
                    "Previously sent recipients were preserved and not automatically resent."
                )
                recovered_ids.append(campaign.get("id"))
                modified = True

        if modified:
            save_campaigns(campaigns)

    return recovered_ids


def _coerce_utc_now(now_utc: datetime | str | None = None) -> datetime:
    """Coerce an optional test timestamp (ISO string or aware datetime) or default to _utc_now()."""
    if now_utc is None:
        return _utc_now()
    if isinstance(now_utc, str):
        parsed_utc, _ = _parse_aware_utc_timestamp(now_utc, field_name="now_utc")
        return parsed_utc
    if isinstance(now_utc, datetime):
        if now_utc.tzinfo is None or now_utc.utcoffset() is None:
            raise ValueError("now_utc datetime must be timezone-aware")
        return now_utc.astimezone(timezone.utc)
    raise TypeError("now_utc must be None, a timezone-aware datetime, or an ISO-8601 string")


def run_scheduler_tick_once(now_utc: datetime | str | None = None) -> dict[str, list[Any]]:
    """Evaluate all 'scheduled' campaigns, expire misfires, and claim/execute due campaigns
    one by one.

    Concurrency & Fault-Isolation Guarantees:
        - Scans and claims one due campaign per STORAGE_LOCK acquisition, writing status='sending'
          and a unique claimToken to disk before releasing STORAGE_LOCK.
        - Invokes execute_campaign_send() outside STORAGE_LOCK inside a per-campaign try/except
          so a failure in one campaign never aborts subsequent due campaigns in the same tick.

    Returns:
        Summary dict listing campaign IDs under 'claimed', 'completed', 'cancelled',
        'failed', and 'misfired'.
    """
    effective_now = _coerce_utc_now(now_utc)
    effective_now_iso = _format_utc_iso(effective_now)
    grace_seconds = config._get_misfire_grace_seconds()

    summary = {
        "claimed": [],
        "completed": [],
        "cancelled": [],
        "failed": [],
        "misfired": [],
    }

    while True:
        claimed_id = None
        claim_token = None

        with STORAGE_LOCK:
            campaigns = load_campaigns()
            dirty = False

            scheduled_candidates = [
                c for c in campaigns if isinstance(c, dict) and c.get("status") == "scheduled"
            ]
            scheduled_candidates.sort(
                key=lambda c: (str(c.get("scheduledAt") or ""), c.get("id") or 0)
            )

            for campaign in scheduled_candidates:
                cid = campaign.get("id")

                if campaign.get("cancelRequested"):
                    campaign["status"] = "cancelled"
                    campaign["cancelledAt"] = campaign.get("cancelledAt") or effective_now_iso
                    campaign["cancelRequested"] = False
                    campaign["claimToken"] = None
                    _recompute_campaign_delivery_stats(campaign)
                    summary["cancelled"].append(cid)
                    dirty = True
                    continue

                try:
                    due_utc, _ = _parse_aware_utc_timestamp(
                        campaign.get("scheduledAt"),
                        field_name="scheduledAt",
                    )
                    if campaign.get("scheduledTimezone") is not None:
                        _validate_timezone_identifier(campaign.get("scheduledTimezone"))
                except ValueError as exc:
                    campaign["status"] = "failed"
                    campaign["failedAt"] = effective_now_iso
                    campaign["claimToken"] = None
                    campaign["lastError"] = f"Invalid scheduling metadata: {exc}"
                    summary["failed"].append(cid)
                    dirty = True
                    continue

                if due_utc > effective_now:
                    continue

                overdue_seconds = (effective_now - due_utc).total_seconds()
                if overdue_seconds > grace_seconds:
                    campaign["status"] = "failed"
                    campaign["failedAt"] = effective_now_iso
                    campaign["misfiredAt"] = effective_now_iso
                    campaign["claimToken"] = None
                    campaign["lastError"] = (
                        f"Scheduled campaign misfired: overdue by {int(overdue_seconds)}s, "
                        f"which exceeds SCHEDULE_MISFIRE_GRACE_SECONDS ({grace_seconds}s)."
                    )
                    summary["misfired"].append(cid)
                    summary["failed"].append(cid)
                    dirty = True
                    continue

                # Atomically claim this due campaign before releasing STORAGE_LOCK
                claim_token = uuid.uuid4().hex
                claimed_id = cid
                campaign["status"] = "sending"
                campaign["claimToken"] = claim_token
                campaign["claimedAt"] = effective_now_iso
                campaign["startedAt"] = datetime.now().isoformat()
                campaign["attemptCount"] = int(campaign.get("attemptCount", 0) or 0) + 1
                campaign["lastError"] = None
                dirty = True
                break

            if dirty:
                save_campaigns(campaigns)

        if claimed_id is None:
            break

        summary["claimed"].append(claimed_id)

        # Execute claimed campaign outside STORAGE_LOCK; isolate unexpected exceptions per campaign
        try:
            result, _status_code = execute_campaign_send(
                claimed_id,
                _claim_token=claim_token,
                _execution_source="scheduler",
            )
            final_campaign = result.get("campaign") if isinstance(result, dict) else None
            final_status = (
                final_campaign.get("status")
                if isinstance(final_campaign, dict)
                else (result.get("status") if isinstance(result, dict) else None)
            )
            if final_status == "completed":
                summary["completed"].append(claimed_id)
            elif final_status == "cancelled":
                summary["cancelled"].append(claimed_id)
            else:
                summary["failed"].append(claimed_id)
        except Exception as exc:
            logger.error(
                "[Scheduler] Unexpected execution failure for campaign %s (%s)",
                claimed_id,
                type(exc).__name__,
            )
            with STORAGE_LOCK:
                campaigns = load_campaigns()
                target = next((c for c in campaigns if c.get("id") == claimed_id), None)
                if target is not None:
                    target["status"] = "failed"
                    target["failedAt"] = _format_utc_iso(_utc_now())
                    target["claimToken"] = None
                    target["lastError"] = "Unexpected scheduler execution error"
                    save_campaigns(campaigns)
            summary["failed"].append(claimed_id)

    return summary


def should_start_scheduler(debug_mode: bool = False, use_reloader: bool | None = None) -> bool:
    """Return True if the current Python process should start the background campaign scheduler.

    Why WERKZEUG_RUN_MAIN is checked in debug mode:
        When Flask's reloader is active, the initial parent process only watches files and spawns
        a child worker with WERKZEUG_RUN_MAIN='true'. Skipping the parent prevents it from holding
        scheduler.lock and starving the actual request-serving child worker.
    """
    if config.TESTING:
        return False
    if os.getenv("DISABLE_SCHEDULER", "").strip().lower() in ("1", "true", "yes"):
        return False
    if use_reloader is None:
        use_reloader = bool(debug_mode)
    if debug_mode and use_reloader:
        return os.environ.get("WERKZEUG_RUN_MAIN") == "true"
    return True


def is_scheduler_running() -> bool:
    """Return True if this process owns an acquired SchedulerFileLock and a live scheduler
    thread.
    """
    with _SCHEDULER_STATE_LOCK:
        return bool(
            _SCHEDULER_THREAD is not None
            and _SCHEDULER_THREAD.is_alive()
            and _SCHEDULER_FILE_LOCK is not None
            and _SCHEDULER_FILE_LOCK.is_acquired
        )


def start_campaign_scheduler(
    debug_mode: bool = False,
    use_reloader: bool | None = None,
    poll_interval: float | None = None,
    lock_filepath: str | None = None,
) -> bool:
    """Acquire cross-process lock ownership, recover interrupted sends, and start the daemon
    scheduler thread.

    Returns:
        True if this call started the scheduler thread; False if disabled, already running
        in-process,
        or another process currently holds scheduler.lock.
    """
    global _SCHEDULER_THREAD, _SCHEDULER_STOP_EVENT, _SCHEDULER_FILE_LOCK

    if not should_start_scheduler(debug_mode=debug_mode, use_reloader=use_reloader):
        return False

    effective_interval = (
        config.SCHEDULER_POLL_INTERVAL_SECONDS
        if poll_interval is None
        else max(0.05, float(poll_interval))
    )
    effective_lock_path = lock_filepath or config.SCHEDULER_LOCK_FILE

    with _SCHEDULER_STATE_LOCK:
        if _SCHEDULER_THREAD is not None and _SCHEDULER_THREAD.is_alive():
            return False

        file_lock = SchedulerFileLock(effective_lock_path)
        if not file_lock.acquire():
            return False

        try:
            recover_interrupted_campaigns()
        except Exception:
            file_lock.release()
            raise

        stop_event = threading.Event()
        _SCHEDULER_FILE_LOCK = file_lock
        _SCHEDULER_STOP_EVENT = stop_event

        def _scheduler_loop() -> None:
            """Poll due scheduled campaigns at effective_interval until stop_event is signaled."""
            global _SCHEDULER_FILE_LOCK
            try:
                while not stop_event.is_set():
                    try:
                        run_scheduler_tick_once()
                    except Exception as exc:
                        logger.error(
                            "[Scheduler] Unexpected tick error (%s)",
                            type(exc).__name__,
                        )
                    stop_event.wait(effective_interval)
            finally:
                with _SCHEDULER_STATE_LOCK:
                    file_lock.release()
                    if _SCHEDULER_FILE_LOCK is file_lock:
                        _SCHEDULER_FILE_LOCK = None

        scheduler_thread = threading.Thread(
            target=_scheduler_loop,
            name="mailco-campaign-scheduler",
            daemon=True,
        )
        _SCHEDULER_THREAD = scheduler_thread
        scheduler_thread.start()
        return True


def stop_campaign_scheduler(timeout: float = 5.0) -> None:
    """Signal the scheduler loop to exit, join the daemon thread, and release scheduler.lock
    safely.
    """
    global _SCHEDULER_THREAD, _SCHEDULER_STOP_EVENT, _SCHEDULER_FILE_LOCK

    with _SCHEDULER_STATE_LOCK:
        thread = _SCHEDULER_THREAD
        stop_event = _SCHEDULER_STOP_EVENT
        file_lock = _SCHEDULER_FILE_LOCK
        if stop_event is not None:
            stop_event.set()

    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=timeout)

    with _SCHEDULER_STATE_LOCK:
        if file_lock is not None:
            file_lock.release()
        if _SCHEDULER_FILE_LOCK is file_lock:
            _SCHEDULER_FILE_LOCK = None
        if _SCHEDULER_THREAD is thread and (thread is None or not thread.is_alive()):
            _SCHEDULER_THREAD = None
            _SCHEDULER_STOP_EVENT = None


atexit.register(stop_campaign_scheduler)
