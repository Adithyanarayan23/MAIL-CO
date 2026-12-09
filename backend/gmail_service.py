"""Gmail integration services: pending OAuth state (PKCE) bookkeeping and
construction of authenticated Gmail API clients with token refresh.
"""

import logging
import os
import threading
import time
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from backend import config

logger = logging.getLogger(__name__)


# Pending Gmail OAuth flows keyed by state: {code_verifier, redirect_uri, created_at}.
OAUTH_STATE_TTL_SECONDS = 600
_OAUTH_PENDING_STATES: dict[str, dict[str, Any]] = {}
_OAUTH_STATE_LOCK = threading.Lock()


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
    """Remember a pending OAuth flow so the callback can validate state and restore PKCE."""
    now = time.time()
    with _OAUTH_STATE_LOCK:
        _prune_expired_oauth_states(now)
        _OAUTH_PENDING_STATES[state] = {
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "created_at": now,
        }


def _consume_oauth_state(state: str | None) -> dict[str, Any] | None:
    """Pop and return a pending OAuth entry (one-time use), or None if unknown/expired."""
    if not state:
        return None
    now = time.time()
    with _OAUTH_STATE_LOCK:
        entry = _OAUTH_PENDING_STATES.pop(state, None)
        _prune_expired_oauth_states(now)
    if entry is None or now - entry.get("created_at", 0) > OAUTH_STATE_TTL_SECONDS:
        return None
    return entry


def get_gmail_service() -> Any:
    """Build and return an authenticated Gmail v1 API Resource, or None if
    unavailable/unauthenticated.

    Automatically refreshes expired credentials using google.auth.transport.requests.Request
    and persists the refreshed token back to CREDENTIALS_FILE.
    """
    creds = None
    if os.path.exists(config.CREDENTIALS_FILE):
        try:
            creds = Credentials.from_authorized_user_file(config.CREDENTIALS_FILE, config.SCOPES)
        except Exception as e:
            logger.warning("Error loading Gmail credentials file: %s", type(e).__name__)
            return None

    if not creds:
        return None

    if not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                with open(config.CREDENTIALS_FILE, "w") as token_file:
                    token_file.write(creds.to_json())
            except Exception as e:
                logger.warning("Error refreshing Gmail credentials: %s", type(e).__name__)
                return None
        else:
            return None

    try:
        service = build("gmail", "v1", credentials=creds)
        return service
    except Exception as e:
        logger.error("Error building Gmail service: %s", type(e).__name__)
        return None
