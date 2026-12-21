"""Lightweight, thread-safe, in-process sliding-window endpoint rate limiter.

Design & Rationale:
    - Algorithm: Sliding-window log (`collections.deque` of monotonic timestamps per key).
      Chosen over fixed-window counters because fixed windows allow a 2x burst across window
      boundaries, and chosen over leaky/token buckets because sliding windows compute an exact,
      deterministic `Retry-After` (`math.ceil(oldest_in_window + window_seconds - now)`) directly
      from the earliest active timestamp in the window.
    - Monotonic clock: Uses `time.monotonic` by default with an injectable `clock` callable for
      deterministic unit/integration tests unaffected by wall-clock NTP jumps.
    - Bounded memory: Tracks at most `max_keys` (default `config.RATE_LIMIT_MAX_KEYS` = 4,096)
      distinct `(bucket, client_ip)` keys in an `OrderedDict` with LRU eviction plus lazy and
      periodic pruning of expired timestamps and empty buckets.
    - Keying: Keys strictly on `request.remote_addr` (normalized fallback `"127.0.0.1"`). Never
      inspects `X-Forwarded-For`, `X-Real-IP`, or `Forwarded` headers because MAIL-CO runs as a
      local server without a trusted reverse proxy stripping spoofed client headers.
    - Scope: Applies ONLY to sensitive and expensive endpoints (uploads, campaign mutations,
      template saves, resume mutations, Gmail OAuth/sync, and SMTP compose sends). Normal
      5-second `GET /api/campaigns` polling, `GET /api/emails` inbox listing, and frequent
      `POST /api/emails/<id>/star` / `POST /api/emails/<id>/read` toggles are never throttled.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import OrderedDict, deque
from typing import Callable

from flask import Request, jsonify, make_response

from backend import config


class SlidingWindowRateLimiter:
    """Thread-safe, memory-bounded sliding-window rate limiter with injectable monotonic clock."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] | None = None,
        max_keys: int | None = None,
        sweep_every: int = 128,
    ) -> None:
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic
        self._max_keys: int = max(
            1, int(config.RATE_LIMIT_MAX_KEYS if max_keys is None else max_keys)
        )
        self._sweep_every: int = max(1, int(sweep_every))
        self._lock = threading.Lock()
        # Maps key -> (deque_of_timestamps, window_seconds_of_last_check)
        self._buckets: OrderedDict[str, tuple[deque[float], float]] = OrderedDict()
        self._ops_since_sweep: int = 0

    def _prune_bucket_unlocked(
        self, timestamps: deque[float], cutoff: float
    ) -> None:
        while timestamps and timestamps[0] <= cutoff:
            timestamps.popleft()

    def _sweep_expired_unlocked(self, now: float) -> int:
        removed = 0
        for key in list(self._buckets.keys()):
            timestamps, window = self._buckets[key]
            self._prune_bucket_unlocked(timestamps, now - window)
            if not timestamps:
                del self._buckets[key]
                removed += 1
        return removed

    def sweep_expired(self) -> int:
        """Purge all keys whose recorded timestamps have completely aged out of their window."""
        with self._lock:
            now = float(self._clock())
            return self._sweep_expired_unlocked(now)

    def tracked_keys(self) -> int:
        """Return the current count of tracked keys in memory."""
        with self._lock:
            return len(self._buckets)

    def reset(self) -> None:
        """Clear all tracked rate-limit buckets (used by isolated test fixtures)."""
        with self._lock:
            self._buckets.clear()
            self._ops_since_sweep = 0

    def check(self, key: str, limit: int, window_seconds: float) -> tuple[bool, int]:
        """Atomically evaluate and record a hit against `key` within `window_seconds`.

        Returns:
            Tuple of `(allowed, retry_after_seconds)` where `retry_after_seconds` is `0` when
            allowed, or an integer `>= 1` rounded up (`math.ceil`) when denied.
        """
        max_hits = max(1, int(limit))
        window = max(0.001, float(window_seconds))

        with self._lock:
            now = float(self._clock())
            self._ops_since_sweep += 1
            if self._ops_since_sweep >= self._sweep_every:
                self._ops_since_sweep = 0
                self._sweep_expired_unlocked(now)

            entry = self._buckets.get(key)
            if entry is not None:
                timestamps, _ = entry
                self._prune_bucket_unlocked(timestamps, now - window)
                if not timestamps:
                    del self._buckets[key]
                    entry = None

            if entry is None:
                if len(self._buckets) >= self._max_keys:
                    self._sweep_expired_unlocked(now)
                    while len(self._buckets) >= self._max_keys:
                        self._buckets.popitem(last=False)
                timestamps = deque()
                self._buckets[key] = (timestamps, window)
            else:
                timestamps, _ = entry
                self._buckets[key] = (timestamps, window)
                self._buckets.move_to_end(key, last=True)

            if len(timestamps) >= max_hits:
                remaining = (timestamps[0] + window) - now
                retry_after = max(1, int(math.ceil(remaining))) if remaining > 0 else 1
                return False, retry_after

            timestamps.append(now)
            return True, 0


# Endpoint-specific rate limits: (bucket_id, pattern_regex, max_requests, window_seconds).
# Sized comfortably above legitimate human UI workflows while blocking automated loops,
# brute-force floods, and accidental tight-loop scripts.
_DYNAMIC_ROUTE_RULES: tuple[tuple[str, set[str], re.Pattern[str], int, float], ...] = (
    (
        "recipients.upload",
        {"POST"},
        re.compile(r"^/api/recipients/upload$"),
        20,
        60.0,
    ),
    (
        "campaigns.create",
        {"POST"},
        re.compile(r"^/api/campaigns$"),
        20,
        60.0,
    ),
    (
        "campaigns.send",
        {"POST"},
        re.compile(r"^/api/campaigns/\d+/send$"),
        10,
        60.0,
    ),
    (
        "campaigns.cancel",
        {"POST"},
        re.compile(r"^/api/campaigns/\d+/cancel$"),
        30,
        60.0,
    ),
    (
        "campaigns.delete",
        {"DELETE"},
        re.compile(r"^/api/campaigns/\d+$"),
        30,
        60.0,
    ),
    (
        "template.save",
        {"POST"},
        re.compile(r"^/api/template$"),
        30,
        60.0,
    ),
    (
        "resume.upload",
        {"POST"},
        re.compile(r"^/api/resume/upload$"),
        15,
        60.0,
    ),
    (
        "resume.delete",
        {"DELETE"},
        re.compile(r"^/api/resume/[^/]+$"),
        20,
        60.0,
    ),
    (
        "gmail.auth",
        {"GET"},
        re.compile(r"^/api/gmail/auth$"),
        40,
        60.0,
    ),
    (
        "gmail.callback",
        {"GET"},
        re.compile(r"^/api/gmail/callback$"),
        40,
        60.0,
    ),
    (
        "emails.sync",
        {"POST"},
        re.compile(r"^/api/emails/sync$"),
        12,
        60.0,
    ),
    (
        "email.send",
        {"POST"},
        re.compile(r"^/api/email/send$"),
        20,
        60.0,
    ),
    (
        "compose.send",
        {"POST"},
        re.compile(r"^/api/compose/send$"),
        20,
        60.0,
    ),
    (
        "compose.upload",
        {"POST"},
        re.compile(r"^/api/compose/upload$"),
        30,
        60.0,
    ),
)

# Canonical Werkzeug rule aliases so tests/callers can query `limit_for("POST", "/api/campaigns/<int:campaign_id>/send")`.
_CANONICAL_RULE_ALIASES: dict[tuple[str, str], tuple[str, int, float]] = {
    ("POST", "/api/recipients/upload"): ("recipients.upload", 20, 60.0),
    ("POST", "/api/campaigns"): ("campaigns.create", 20, 60.0),
    ("POST", "/api/campaigns/<int:campaign_id>/send"): ("campaigns.send", 10, 60.0),
    ("POST", "/api/campaigns/<int:campaign_id>/cancel"): ("campaigns.cancel", 30, 60.0),
    ("DELETE", "/api/campaigns/<int:campaign_id>"): ("campaigns.delete", 30, 60.0),
    ("POST", "/api/template"): ("template.save", 30, 60.0),
    ("POST", "/api/resume/upload"): ("resume.upload", 15, 60.0),
    ("DELETE", "/api/resume/<filename>"): ("resume.delete", 20, 60.0),
    ("GET", "/api/gmail/auth"): ("gmail.auth", 40, 60.0),
    ("GET", "/api/gmail/callback"): ("gmail.callback", 40, 60.0),
    ("POST", "/api/emails/sync"): ("emails.sync", 12, 60.0),
    ("POST", "/api/email/send"): ("email.send", 20, 60.0),
    ("POST", "/api/compose/send"): ("compose.send", 20, 60.0),
    ("POST", "/api/compose/upload"): ("compose.upload", 30, 60.0),
}

RATE_LIMITER = SlidingWindowRateLimiter()


def reset_rate_limiter() -> None:
    """Reset the process-wide endpoint rate limiter."""
    RATE_LIMITER.reset()


def limit_for(method: str, path: str) -> tuple[str, int, float] | None:
    """Return `(bucket_id, limit, window_seconds)` for `(method, path)`, or `None` if unthrottled."""
    norm_method = (method or "GET").upper()
    norm_path = (path or "").rstrip("/") or "/"
    direct = _CANONICAL_RULE_ALIASES.get((norm_method, norm_path))
    if direct is not None:
        return direct
    for bucket_id, methods, pattern, limit, window in _DYNAMIC_ROUTE_RULES:
        if norm_method in methods and pattern.match(norm_path):
            return bucket_id, limit, window
    return None


def client_key_for_request(req: Request) -> str:
    """Extract the client key strictly from `req.remote_addr` (ignoring forwarded headers)."""
    addr = (req.remote_addr or "").strip()
    return addr if addr else "127.0.0.1"


def check_request_rate_limit(req: Request):
    """Evaluate endpoint rate limit for `req`, returning a Flask `429` response if exceeded or `None`."""
    rule = limit_for(req.method, req.path)
    if rule is None:
        return None
    bucket_id, limit, window = rule
    client_ip = client_key_for_request(req)
    composite_key = f"{bucket_id}:{client_ip}"
    allowed, retry_after = RATE_LIMITER.check(composite_key, limit, window)
    if allowed:
        return None
    unit = "second" if retry_after == 1 else "seconds"
    response = make_response(
        jsonify(
            {
                "error": f"Rate limit exceeded. Please wait {retry_after} {unit} before trying again.",
                "retryAfterSeconds": retry_after,
            }
        ),
        429,
    )
    response.headers["Retry-After"] = str(retry_after)
    return response
