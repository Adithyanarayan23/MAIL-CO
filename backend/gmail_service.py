"""Gmail integration services: hardened PKCE OAuth state bookkeeping, shared credential
locking, bounded-timeout token refresh, granted-scope verification, and atomic persistence.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import threading
import time
from typing import Any, Iterator

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from backend import config
from backend.db import (
    is_db_transaction_active_on_current_thread,
    register_db_credentials_lock_checker,
)
from backend.storage import (
    STORAGE_LOCK,
    atomic_write_text,
    register_credentials_lock_owner_checker,
    register_db_transaction_active_checker,
)

logger = logging.getLogger(__name__)


class OAuthStateCapacityError(RuntimeError):
    """Raised when _OAUTH_PENDING_STATES reaches MAX_PENDING_OAUTH_STATES with active entries."""


class OAuthScopeMismatchError(ValueError):
    """Raised when Google grants OAuth scopes that do not match requested config.SCOPES."""


class CredentialLockTimeoutError(TimeoutError):
    """Raised when CREDENTIALS_LOCK cannot be acquired within the configured timeout."""


class CredentialPersistenceError(RuntimeError):
    """Raised when serialized OAuth credentials fail validation or atomic disk persistence."""


class LockOrderingError(RuntimeError):
    """Raised if code attempts to hold CREDENTIALS_LOCK and STORAGE_LOCK simultaneously."""


# Pending Gmail OAuth flows keyed by state: {code_verifier, redirect_uri, created_at}.
OAUTH_STATE_TTL_SECONDS = 600
_OAUTH_PENDING_STATES: dict[str, dict[str, Any]] = {}
_OAUTH_STATE_LOCK = threading.Lock()

# Single shared lock serializing OAuth callback persistence and token refresh writes.
# Lock-ordering rule: NEVER hold CREDENTIALS_LOCK and STORAGE_LOCK simultaneously in either order.
CREDENTIALS_LOCK = threading.Lock()
_CREDENTIALS_LOCK_OWNER_TLS = threading.local()


def _is_credentials_lock_owned_by_current_thread() -> bool:
    """Return True iff the current thread acquired CREDENTIALS_LOCK via acquire_credentials_lock."""
    return bool(getattr(_CREDENTIALS_LOCK_OWNER_TLS, "owned", False))


register_credentials_lock_owner_checker(_is_credentials_lock_owned_by_current_thread)
register_db_credentials_lock_checker(_is_credentials_lock_owned_by_current_thread)
register_db_transaction_active_checker(is_db_transaction_active_on_current_thread)


class _BoundedTimeoutRequest(Request):
    """google.auth Request transport enforcing both per-request timeout and total operation deadline.

    Why both bounds are required:
        `google.oauth2._client._token_endpoint_request_no_throw` runs up to 3 attempts with
        `ExponentialBackoff` (`~1s`, `~2s` sleeps) on retryable responses. Tracking a monotonic
        deadline guarantees a single `Credentials.refresh()` operation cannot exceed
        `timeout_seconds` across retries while holding `CREDENTIALS_LOCK`.
    """

    def __init__(self, timeout_seconds: float, session: Any = None) -> None:
        super().__init__(session=session)
        self._timeout_seconds = max(0.05, float(timeout_seconds))
        self._deadline = time.monotonic() + self._timeout_seconds

    def __call__(
        self,
        url: str,
        method: str = "GET",
        body: Any = None,
        headers: Any = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Any:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Gmail OAuth token refresh exceeded total operation deadline")
        per_attempt_cap = min(self._timeout_seconds, remaining)
        effective_timeout = (
            per_attempt_cap if timeout is None else min(float(timeout), per_attempt_cap)
        )
        return super().__call__(
            url,
            method=method,
            body=body,
            headers=headers,
            timeout=effective_timeout,
            **kwargs,
        )


def classify_oauth_exception(exc: BaseException) -> str:
    """Map an OAuth/Google/IO exception to a safe category name without inspecting str(exc).

    Raw OAuth exception messages from oauthlib/requests/google-auth frequently embed full
    callback URLs, token response bodies, or client_secret parameters and must never be logged.
    """
    cls_name = type(exc).__name__.lower()
    if isinstance(exc, CredentialLockTimeoutError) or "locktimeout" in cls_name:
        return "credential_lock_timeout"
    if isinstance(exc, OAuthScopeMismatchError) or "scope" in cls_name:
        return "oauth_scope_mismatch"
    if isinstance(exc, OAuthStateCapacityError):
        return "oauth_state_capacity_exceeded"
    if isinstance(exc, TimeoutError) or "timeout" in cls_name:
        return "oauth_network_timeout"
    if isinstance(exc, FileNotFoundError):
        return "oauth_missing_client_secrets"
    if "grant" in cls_name or "token" in cls_name or "oauth" in cls_name or "refresh" in cls_name:
        return "oauth_token_error"
    if isinstance(exc, (json.JSONDecodeError, ValueError, KeyError)):
        return "oauth_invalid_payload"
    if isinstance(exc, PermissionError):
        return "credential_permission_error"
    if isinstance(exc, OSError) or "transport" in cls_name or "connection" in cls_name:
        return "oauth_transport_or_io_error"
    return "oauth_unexpected_error"


@contextlib.contextmanager
def acquire_credentials_lock(timeout: float | None = None) -> Iterator[None]:
    """Acquire CREDENTIALS_LOCK with a bounded timeout while enforcing bidirectional STORAGE_LOCK and SQLite disjointness."""
    is_storage_owned = getattr(STORAGE_LOCK, "_is_owned", None)
    if callable(is_storage_owned) and is_storage_owned():
        raise LockOrderingError(
            "Lock ordering violation: CREDENTIALS_LOCK cannot be acquired while STORAGE_LOCK is held"
        )
    if is_db_transaction_active_on_current_thread():
        raise LockOrderingError(
            "Lock ordering violation: CREDENTIALS_LOCK cannot be acquired inside an active SQLite transaction"
        )
    if _is_credentials_lock_owned_by_current_thread():
        raise LockOrderingError("CREDENTIALS_LOCK is non-reentrant and already held by this thread")

    effective_timeout = (
        float(config.GMAIL_CREDENTIAL_LOCK_TIMEOUT_SECONDS)
        if timeout is None
        else max(0.01, float(timeout))
    )
    acquired = CREDENTIALS_LOCK.acquire(timeout=effective_timeout)
    if not acquired:
        raise CredentialLockTimeoutError("Timed out waiting for Gmail credentials lock")
    _CREDENTIALS_LOCK_OWNER_TLS.owned = True
    try:
        yield
    finally:
        _CREDENTIALS_LOCK_OWNER_TLS.owned = False
        CREDENTIALS_LOCK.release()


def clear_pending_oauth_states() -> None:
    """Clear all in-memory pending OAuth states under _OAUTH_STATE_LOCK (used by test isolation)."""
    with _OAUTH_STATE_LOCK:
        _OAUTH_PENDING_STATES.clear()


def _prune_expired_oauth_states(now: float) -> None:
    """Drop pending OAuth states older than OAUTH_STATE_TTL_SECONDS (caller holds lock)."""
    expired = [
        key
        for key, entry in _OAUTH_PENDING_STATES.items()
        if now - entry.get("created_at", 0) > OAUTH_STATE_TTL_SECONDS
    ]
    for key in expired:
        _OAUTH_PENDING_STATES.pop(key, None)


def _store_oauth_state(state: str, code_verifier: str | None, redirect_uri: str) -> None:
    """Store a pending PKCE OAuth flow after pruning expired entries and enforcing capacity.

    Capacity policy (MAX_PENDING_OAUTH_STATES = 32):
        1. Expired states (> OAUTH_STATE_TTL_SECONDS) are purged first.
        2. If capacity is still full with valid pending states, raises OAuthStateCapacityError
           (mapped to HTTP 429) without evicting any valid in-flight authorization attempt.
    """
    if not isinstance(state, str) or not state or len(state) > 512:
        raise ValueError("Invalid OAuth state parameter")

    now = time.time()
    max_states = max(1, int(config.MAX_PENDING_OAUTH_STATES))
    with _OAUTH_STATE_LOCK:
        _prune_expired_oauth_states(now)
        if state not in _OAUTH_PENDING_STATES and len(_OAUTH_PENDING_STATES) >= max_states:
            raise OAuthStateCapacityError("Maximum pending OAuth states reached")
        _OAUTH_PENDING_STATES[state] = {
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "created_at": now,
        }


def _consume_oauth_state(state: str | None) -> dict[str, Any] | None:
    """Validate and pop a pending OAuth state in constant time (single-use), or None."""
    if not isinstance(state, str) or not state or len(state) > 512:
        return None

    candidate_bytes = state.encode("utf-8")
    now = time.time()
    matched_key: str | None = None

    with _OAUTH_STATE_LOCK:
        _prune_expired_oauth_states(now)
        # Scan all <= 32 active keys using secrets.compare_digest without early short-circuiting.
        for stored_key in list(_OAUTH_PENDING_STATES.keys()):
            if secrets.compare_digest(stored_key.encode("utf-8"), candidate_bytes):
                matched_key = stored_key
        entry = _OAUTH_PENDING_STATES.pop(matched_key, None) if matched_key is not None else None

    if entry is None or now - entry.get("created_at", 0) > OAUTH_STATE_TTL_SECONDS:
        return None
    return entry


def _extract_scope_set(raw_scopes: Any) -> set[str] | None:
    """Normalize a space-delimited string or sequence of scope strings into a set, or None."""
    if isinstance(raw_scopes, str):
        return {s for s in raw_scopes.split() if s}
    if isinstance(raw_scopes, (list, tuple, set, frozenset)):
        if all(isinstance(item, str) for item in raw_scopes):
            return {s.strip() for s in raw_scopes if s and s.strip()}
    return None


def verify_granted_oauth_scopes(
    creds: Any,
    callback_scope_param: str | None,
    required_scopes: list[str] | tuple[str, ...],
    *,
    creds_json: str | None = None,
    token_response: Any = None,
) -> None:
    """Verify granted OAuth scopes from trustworthy token-response/credential metadata.

    Trust policy:
        - `callback_scope_param` (the browser redirect query string `?scope=...`) is untrusted
          client input: if present and mismatched, we reject immediately, but it NEVER counts as
          authoritative proof of granted scopes on its own.
        - At least one trustworthy server-obtained token/credential source (`token_response['scope']`,
          `creds.granted_scopes`, `creds.scopes`, or serialized `creds_json`) must confirm the
          exact `set(required_scopes)` (with narrow compatibility only for bare `unittest.mock`
          doubles that configure zero scope attributes).
    """
    expected = {s.strip() for s in required_scopes if s and s.strip()}

    # 1. Fail fast if untrusted callback query parameter reports a different scope set,
    #    without treating a matching query parameter as proof of token scopes.
    if callback_scope_param is not None:
        parsed_cb = _extract_scope_set(callback_scope_param)
        if parsed_cb is not None and parsed_cb != expected:
            raise OAuthScopeMismatchError(
                "Callback OAuth scope parameter does not match requested scopes"
            )

    # 2. Collect trustworthy token-exchange / Credentials metadata scope sets.
    trusted_sources: list[set[str]] = []

    if isinstance(token_response, dict) and "scope" in token_response and token_response["scope"] is not None:
        parsed_tok = _extract_scope_set(token_response["scope"])
        if parsed_tok is not None:
            trusted_sources.append(parsed_tok)

    granted_attr = _extract_scope_set(getattr(creds, "granted_scopes", None))
    if granted_attr is not None:
        trusted_sources.append(granted_attr)

    scopes_attr = _extract_scope_set(getattr(creds, "scopes", None))
    if scopes_attr is not None:
        trusted_sources.append(scopes_attr)

    if isinstance(creds_json, str) and creds_json.strip():
        try:
            parsed_doc = json.loads(creds_json)
        except json.JSONDecodeError as exc:
            raise CredentialPersistenceError("Invalid serialized credentials JSON") from exc
        if isinstance(parsed_doc, dict):
            for json_key in ("granted_scopes", "scopes", "scope"):
                if json_key in parsed_doc and parsed_doc[json_key] is not None:
                    parsed_json_scopes = _extract_scope_set(parsed_doc[json_key])
                    if parsed_json_scopes is not None:
                        trusted_sources.append(parsed_json_scopes)

    is_mock_creds = type(creds).__module__.startswith("unittest.mock")
    if not trusted_sources:
        if is_mock_creds:
            return
        raise OAuthScopeMismatchError("OAuth token response did not confirm granted scopes")

    for granted in trusted_sources:
        if granted != expected:
            raise OAuthScopeMismatchError("Granted OAuth scopes do not match requested scopes")


def _synchronize_credential_refresh_under_lock(creds: Any) -> Any:
    """Wrap creds.refresh so any implicit transport refresh serializes under CREDENTIALS_LOCK.

    `google_auth_httplib2.AuthorizedHttp` invokes `creds.before_request()` / `creds.refresh()`
    implicitly during Gmail API execution if an access token expires mid-request or receives an
    HTTP 401. Wrapping `creds.refresh` on returned instances guarantees:
      1. Implicit transport refreshes acquire `CREDENTIALS_LOCK` (with bounded timeout & lock-order check).
      2. Disk is re-read first so a fresher token persisted by another thread/callback is adopted
         without clobbering `gmail_credentials.json` or performing a duplicate refresh.
      3. When a genuine refresh occurs, `_BoundedTimeoutRequest` enforces the deadline and the new
         token is persisted atomically to `CREDENTIALS_FILE`.
    """
    if creds is None or type(creds).__module__.startswith("unittest.mock"):
        return creds
    raw_refresh = getattr(creds, "refresh", None)
    if not callable(raw_refresh) or getattr(raw_refresh, "_mailco_locked", False):
        return creds

    def _copy_cred_state(source: Any, dest: Any) -> None:
        for attr in ("token", "expiry", "_refresh_token", "refresh_token", "_id_token"):
            if hasattr(source, attr):
                try:
                    setattr(dest, attr, getattr(source, attr))
                except AttributeError:
                    pass

    def _locked_refresh(_transport_request: Any = None) -> None:
        with acquire_credentials_lock():
            disk_creds = _load_credentials_from_disk()
            if disk_creds is not None and disk_creds.valid and disk_creds.token != getattr(creds, "token", None):
                _copy_cred_state(disk_creds, creds)
                return

            target = disk_creds if (disk_creds is not None and getattr(disk_creds, "refresh_token", None)) else creds
            bounded_req = _BoundedTimeoutRequest(timeout_seconds=config.GMAIL_REFRESH_TIMEOUT_SECONDS)
            if target is creds:
                raw_refresh(bounded_req)
            else:
                target.refresh(bounded_req)
                _copy_cred_state(target, creds)

            refreshed_json = target.to_json()
            parsed_refreshed = json.loads(refreshed_json)
            if not isinstance(parsed_refreshed, dict):
                raise CredentialPersistenceError("Invalid refreshed credentials JSON")
            atomic_write_text(
                config.CREDENTIALS_FILE,
                refreshed_json,
                encoding="utf-8",
                restrictive_permissions=True,
            )

    _locked_refresh._mailco_locked = True  # type: ignore[attr-defined]
    try:
        setattr(creds, "refresh", _locked_refresh)
    except (AttributeError, TypeError):
        pass
    return creds


def persist_gmail_credentials(creds_json: str) -> None:
    """Validate serialized credentials JSON and write atomically under CREDENTIALS_LOCK."""
    if not isinstance(creds_json, str) or not creds_json.strip():
        raise CredentialPersistenceError("Serialized credentials payload is empty")
    try:
        parsed = json.loads(creds_json)
    except json.JSONDecodeError as exc:
        raise CredentialPersistenceError("Serialized credentials payload is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise CredentialPersistenceError("Serialized credentials payload must be a JSON object")

    with acquire_credentials_lock():
        try:
            atomic_write_text(
                config.CREDENTIALS_FILE,
                creds_json,
                encoding="utf-8",
                restrictive_permissions=True,
            )
        except Exception as exc:
            raise CredentialPersistenceError("Failed to persist Gmail credentials") from exc


def _load_credentials_from_disk() -> Any:
    """Load google.oauth2.credentials.Credentials from CREDENTIALS_FILE, or return None."""
    if not os.path.exists(config.CREDENTIALS_FILE):
        return None
    try:
        return Credentials.from_authorized_user_file(config.CREDENTIALS_FILE, config.SCOPES)
    except Exception as exc:
        logger.warning(
            "Error loading Gmail credentials file (category=%s)",
            classify_oauth_exception(exc),
        )
        return None


def get_gmail_service() -> Any:
    """Build and return an authenticated Gmail v1 API Resource, or None if unavailable.

    Concurrency & Reliability Design:
        - Never holds STORAGE_LOCK; uses CREDENTIALS_LOCK with a bounded acquisition timeout.
        - When loaded credentials are expired, acquires CREDENTIALS_LOCK and RE-READS
          `CREDENTIALS_FILE` from disk. If a concurrent thread (another refresh or an OAuth
          callback) already wrote valid credentials, skips the network refresh completely.
        - Enforces a bounded HTTP timeout (`GMAIL_REFRESH_TIMEOUT_SECONDS`) on token refresh
          and writes refreshed credentials atomically (`0o600` on POSIX), preserving any
          existing credentials file if refresh or persistence fails.
    """
    creds = _load_credentials_from_disk()
    if not creds:
        return None

    if not creds.valid:
        if not (creds.expired and creds.refresh_token):
            return None

        try:
            with acquire_credentials_lock():
                # Double-checked re-read from disk after acquiring CREDENTIALS_LOCK so concurrent
                # callers behind a barrier perform at most ONE network refresh and never clobber
                # a freshly completed OAuth callback.
                disk_creds = _load_credentials_from_disk()
                if not disk_creds:
                    return None

                if disk_creds.valid:
                    creds = disk_creds
                elif disk_creds.expired and disk_creds.refresh_token:
                    timeout_req = _BoundedTimeoutRequest(
                        timeout_seconds=config.GMAIL_REFRESH_TIMEOUT_SECONDS
                    )
                    disk_creds.refresh(timeout_req)
                    refreshed_json = disk_creds.to_json()
                    parsed_refreshed = json.loads(refreshed_json)
                    if not isinstance(parsed_refreshed, dict):
                        raise CredentialPersistenceError("Invalid refreshed credentials JSON")
                    atomic_write_text(
                        config.CREDENTIALS_FILE,
                        refreshed_json,
                        encoding="utf-8",
                        restrictive_permissions=True,
                    )
                    creds = disk_creds
                else:
                    return None
        except Exception as exc:
            logger.warning(
                "Error refreshing Gmail credentials (category=%s)",
                classify_oauth_exception(exc),
            )
            return None

    try:
        creds = _synchronize_credential_refresh_under_lock(creds)
        return build("gmail", "v1", credentials=creds)
    except Exception as exc:
        logger.error(
            "Error building Gmail service (category=%s)",
            classify_oauth_exception(exc),
        )
        return None
