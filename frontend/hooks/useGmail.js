// ============================================================
// MODULE: Gmail OAuth and Mailbox Sync Hook
// ============================================================
// PURPOSE:
// Manages Gmail OAuth connection status (`GET /api/gmail/status`),
// OAuth consent flow initiation (`GET /api/gmail/auth`), popup/callback
// `postMessage` listening, and manual Gmail synchronization
// (`POST /api/emails/sync`).
//
// RESPONSIBILITIES:
// - Own `gmailConnected`, `gmailEmail`, and `syncing` loading state
// - Validate OAuth callback `postMessage` events strictly against exact
//   expected origins and the tracked popup window (`event.source`)
// - Serialize `connectGmail` OAuth initiation and `syncEmails` mutations
//   using token-owned synchronous ref locks (releasing OAuth initiation
//   locks across success, denial, failure, popup closure, and blocked
//   popup fallback)
// - Guard all async continuations with monotonic lifecycle generation
//   tracking and reconcile obsolete sync completions via read-only
//   status + email refreshes (never re-issuing `POST /api/emails/sync`
//   or auto-retrying HTTP 429)
// ============================================================

// SECTION 01: Imports & Origin Resolution

import { useCallback, useEffect, useRef, useState } from 'react';

import { apiRequest } from '../services/api.js';
import { useLatest } from './useLatest.js';

function isAbortErr(error) {
  return Boolean(
    error &&
      typeof error === 'object' &&
      (error.name === 'AbortError' || error.code === 'ABORT_ERR')
  );
}

const defaultNavigateToUrl = (url) => {
  window.location.href = url;
};

/**
 * Derive the set of trusted `event.origin` values allowed to deliver Gmail OAuth
 * callback `postMessage` payloads to this SPA window.
 *
 * @returns {Set<string>} Exact allowed origins (never wildcard).
 */
export function resolveExpectedOAuthCallbackOrigins() {
  const allowed = new Set();
  const winOrigin =
    typeof window !== 'undefined' && window.location && window.location.origin
      ? window.location.origin
      : '';

  if (winOrigin && winOrigin !== 'null') {
    allowed.add(winOrigin);
    try {
      const parsedWin = new URL(winOrigin);
      if (parsedWin.hostname === 'localhost' || parsedWin.hostname === '127.0.0.1') {
        allowed.add(`${parsedWin.protocol}//localhost:5001`);
        allowed.add(`${parsedWin.protocol}//127.0.0.1:5001`);
      }
    } catch {
      // Ignore malformed window.location.origin in synthetic test harnesses.
    }
  }

  const configuredApiBase =
    typeof import.meta !== 'undefined' && import.meta.env
      ? import.meta.env.VITE_API_BASE_URL
      : '';
  if (typeof configuredApiBase === 'string' && /^https?:\/\//i.test(configuredApiBase)) {
    try {
      allowed.add(new URL(configuredApiBase).origin);
    } catch {
      // Ignore malformed VITE_API_BASE_URL overrides.
    }
  }

  return allowed;
}

// SECTION 02: Hook State, Lifecycle Generation & Lock Ownership

/**
 * Custom hook managing Gmail connection status, OAuth redirect/popup lifecycle, and email sync.
 *
 * @param {object} [options={}]
 * @param {(() => Promise<void>)|undefined} [options.refreshEmails] - Reloads local mailbox after sync.
 * @param {((url: string) => void)|undefined} [options.navigateToUrl] - Redirect fallback helper.
 * @param {((url: string) => Window|null)|undefined} [options.openPopup] - Optional popup opener.
 * @param {number} [options.popupPollMs=500] - Poll interval (ms) checking `popup.closed`.
 * @returns {{
 *   gmailConnected: boolean,
 *   gmailEmail: string,
 *   syncing: boolean,
 *   checkGmailStatus: (opts?: {force?: boolean}) => Promise<void>,
 *   connectGmail: () => Promise<void>,
 *   syncEmails: () => Promise<void>,
 * }}
 */
export function useGmail({
  refreshEmails,
  navigateToUrl = defaultNavigateToUrl,
  openPopup,
  popupPollMs = 500,
} = {}) {
  const [gmailConnected, setGmailConnected] = useState(false);
  const [gmailEmail, setGmailEmail] = useState('');
  const [syncing, setSyncing] = useState(false);

  const isMountedRef = useRef(true);
  const lifecycleGenRef = useRef(0);

  // Synchronous token-owned locks:
  // - `connectLockRef`: prevents duplicate `GET /api/gmail/auth` initiation while `/gmail/auth`
  //   or an active OAuth popup flow is open; always released on popup close/callback/fallback/error.
  // - `syncLockRef`: prevents duplicate `POST /api/emails/sync` calls and drives `syncing` UI state.
  const connectLockRef = useRef(null);
  const syncLockRef = useRef(null);

  // Single-flight status reader with monotonic epoch + trailing refresh slot.
  const statusEpochRef = useRef(0);
  const statusRunnerIdRef = useRef(0);
  const activeStatusReadRef = useRef(null);
  const trailingStatusRequestedRef = useRef(false);

  const popupWindowRef = useRef(null);
  const popupPollTimerRef = useRef(null);
  const refreshEmailsRef = useLatest(refreshEmails);
  const navigateRef = useLatest(navigateToUrl);
  const openPopupRef = useLatest(openPopup);

  const isActiveGeneration = useCallback(
    (gen) => isMountedRef.current && lifecycleGenRef.current === gen,
    []
  );

  const releaseConnectLock = useCallback((token = null) => {
    if (!connectLockRef.current) {
      return;
    }
    if (token === null || connectLockRef.current.token === token) {
      connectLockRef.current = null;
    }
  }, []);

  const syncSyncLock = useCallback((token, isLocked) => {
    if (!isLocked) {
      if (syncLockRef.current && syncLockRef.current.token === token) {
        syncLockRef.current = null;
        if (isMountedRef.current) {
          setSyncing(false);
        }
      }
      return;
    }
    if (syncLockRef.current && syncLockRef.current.token !== token) {
      return;
    }
    syncLockRef.current = { token };
    if (isMountedRef.current) {
      setSyncing(true);
    }
  }, []);

  const clearPopupMonitor = useCallback(() => {
    if (popupPollTimerRef.current !== null) {
      clearInterval(popupPollTimerRef.current);
      popupPollTimerRef.current = null;
    }
  }, []);

  // SECTION 03: Single-Flight Status Reader & Popup Message Lifecycle

  const checkGmailStatus = useCallback(async ({ force = false } = {}) => {
    if (!isMountedRef.current) {
      return;
    }

    if (activeStatusReadRef.current) {
      if (force) {
        trailingStatusRequestedRef.current = true;
      }
      return activeStatusReadRef.current.promise;
    }

    statusRunnerIdRef.current += 1;
    const myRunnerId = statusRunnerIdRef.current;
    const myGen = lifecycleGenRef.current;

    const runStatusLoop = async () => {
      let passes = 0;
      try {
        while (
          passes < 2 &&
          isMountedRef.current &&
          lifecycleGenRef.current === myGen &&
          statusRunnerIdRef.current === myRunnerId
        ) {
          passes += 1;
          trailingStatusRequestedRef.current = false;
          const requestEpoch = statusEpochRef.current;

          try {
            const data = await apiRequest('/gmail/status');

            if (
              !isMountedRef.current ||
              lifecycleGenRef.current !== myGen ||
              statusRunnerIdRef.current !== myRunnerId
            ) {
              break;
            }
            if (requestEpoch === statusEpochRef.current && data) {
              setGmailConnected(Boolean(data.connected));
              setGmailEmail(data.email || '');
            }
          } catch (error) {
            if (isAbortErr(error)) {
              break;
            }
            if (!String(error?.message || '').includes('Failed to fetch')) {
              console.error('Error checking Gmail status:', error);
            }
          }

          if (!trailingStatusRequestedRef.current) {
            break;
          }
        }
      } finally {
        if (activeStatusReadRef.current && activeStatusReadRef.current.runnerId === myRunnerId) {
          activeStatusReadRef.current = null;
          trailingStatusRequestedRef.current = false;
        }
      }
    };

    const entry = { promise: null, runnerId: myRunnerId, controller: null };
    activeStatusReadRef.current = entry;
    entry.promise = runStatusLoop();
    return entry.promise;
  }, []);

  useEffect(() => {
    lifecycleGenRef.current += 1;
    const effectGen = lifecycleGenRef.current;
    isMountedRef.current = true;
    if (!syncLockRef.current) {
      setSyncing(false);
    }

    const handleOAuthMessage = (event) => {
      if (!isMountedRef.current || lifecycleGenRef.current !== effectGen) return;
      const payload = event && event.data;
      if (!payload || typeof payload !== 'object') return;
      if (payload.type !== 'gmail_connected' && payload.type !== 'gmail_oauth_error') {
        return;
      }

      // 1. Validate exact expected origin (never accept untrusted or wildcard origins).
      const allowedOrigins = resolveExpectedOAuthCallbackOrigins();
      if (!event.origin || !allowedOrigins.has(event.origin)) {
        return;
      }

      // 2. Require an active tracked popup window from this hook instance and exact event.source match.
      if (!popupWindowRef.current || event.source !== popupWindowRef.current) {
        return;
      }

      clearPopupMonitor();
      popupWindowRef.current = null;
      releaseConnectLock(null);
      statusEpochRef.current += 1;

      if (payload.type === 'gmail_connected' && payload.success) {
        checkGmailStatus({ force: true });
        if (refreshEmailsRef.current) {
          refreshEmailsRef.current();
        }
        return;
      }

      // OAuth denial (`access_denied`) or callback failure (`gmail_oauth_error`).
      const failureMsg =
        typeof payload.error === 'string' && payload.error.trim()
          ? payload.error.trim()
          : 'Gmail authorization was cancelled or failed.';
      alert(failureMsg);
      checkGmailStatus({ force: true });
    };

    window.addEventListener('message', handleOAuthMessage);
    return () => {
      isMountedRef.current = false;
      lifecycleGenRef.current += 1;
      statusEpochRef.current += 1;
      statusRunnerIdRef.current += 1;
      trailingStatusRequestedRef.current = false;
      if (activeStatusReadRef.current?.controller) {
        activeStatusReadRef.current.controller.abort();
      }
      activeStatusReadRef.current = null;
      clearPopupMonitor();
      popupWindowRef.current = null;
      releaseConnectLock(null);
      window.removeEventListener('message', handleOAuthMessage);
    };
  }, [checkGmailStatus, clearPopupMonitor, refreshEmailsRef, releaseConnectLock]);

  const startPopupCloseMonitor = useCallback(
    (popupWin, lockToken, expectedGen) => {
      clearPopupMonitor();
      popupWindowRef.current = popupWin;
      popupPollTimerRef.current = setInterval(() => {
        if (!isMountedRef.current || lifecycleGenRef.current !== expectedGen) {
          clearPopupMonitor();
          popupWindowRef.current = null;
          releaseConnectLock(lockToken);
          return;
        }
        if (!popupWindowRef.current || popupWindowRef.current.closed) {
          clearPopupMonitor();
          popupWindowRef.current = null;
          releaseConnectLock(lockToken);
          statusEpochRef.current += 1;
          checkGmailStatus({ force: true });
        }
      }, popupPollMs);
    },
    [checkGmailStatus, clearPopupMonitor, popupPollMs, releaseConnectLock]
  );

  // SECTION 04: Locked OAuth Initiation & Gmail Sync

  const connectGmail = useCallback(async () => {
    // Allow starting a fresh flow if a previous popup was manually closed before its poll tick fired.
    if (
      connectLockRef.current &&
      connectLockRef.current.phase === 'popup' &&
      (!popupWindowRef.current || popupWindowRef.current.closed)
    ) {
      clearPopupMonitor();
      popupWindowRef.current = null;
      connectLockRef.current = null;
    }

    if (connectLockRef.current) {
      return;
    }

    const opGen = lifecycleGenRef.current;
    const lockToken = Symbol('gmail-connect');
    connectLockRef.current = { token: lockToken, phase: 'requesting' };
    let handedOffToPopup = false;

    try {
      const data = await apiRequest('/gmail/auth');
      if (!isActiveGeneration(opGen)) {
        return;
      }

      if (data && data.auth_url) {
        if (typeof openPopupRef.current === 'function') {
          const popupWin = openPopupRef.current(data.auth_url);
          if (popupWin && !popupWin.closed) {
            if (connectLockRef.current && connectLockRef.current.token === lockToken) {
              connectLockRef.current = { token: lockToken, phase: 'popup' };
            }
            handedOffToPopup = true;
            startPopupCloseMonitor(popupWin, lockToken, opGen);
            return;
          }
        }
        // Full-window redirect or blocked-popup fallback: navigate in active generation and release lock.
        navigateRef.current(data.auth_url);
      } else {
        alert('Error: No authorization URL received');
      }
    } catch (error) {
      if (!isActiveGeneration(opGen)) {
        return;
      }
      if (error.status) {
        console.error('Gmail auth error:', error.data || error);
        alert(
          `Error: ${
            error.message ||
            'Failed to connect Gmail. Please check if client_secret.json file exists in the project root.'
          }`
        );
      } else {
        console.error('Error connecting Gmail:', error);
        alert(
          `Failed to connect Gmail: ${error.message}\n\nMake sure:\n1. client_secret.json file exists in project root\n2. Backend server is running\n3. Check browser console for details`
        );
      }
    } finally {
      if (!handedOffToPopup) {
        releaseConnectLock(lockToken);
      }
    }
  }, [
    clearPopupMonitor,
    isActiveGeneration,
    navigateRef,
    openPopupRef,
    releaseConnectLock,
    startPopupCloseMonitor,
  ]);

  const syncEmails = useCallback(async () => {
    if (syncLockRef.current) {
      return;
    }

    const opGen = lifecycleGenRef.current;
    const lockToken = Symbol('gmail-sync');
    syncSyncLock(lockToken, true);

    try {
      const data = await apiRequest('/emails/sync', {
        method: 'POST',
      });
      if (isActiveGeneration(opGen)) {
        alert(`Synced ${data.synced} emails (${data.inbox} inbox, ${data.sent} sent)`);
        if (refreshEmailsRef.current) {
          await refreshEmailsRef.current();
        }
      } else if (isMountedRef.current) {
        // Obsolete sync finished while a newer generation is mounted: reconcile read-only
        // email list and Gmail status once without re-issuing POST /api/emails/sync.
        checkGmailStatus({ force: true });
        if (refreshEmailsRef.current) {
          await refreshEmailsRef.current();
        }
      }
    } catch (error) {
      console.error('Error syncing emails:', error);
      if (isActiveGeneration(opGen)) {
        alert(error.status ? `Error: ${error.message}` : 'Failed to sync emails');
      } else if (isMountedRef.current && error?.status !== 429) {
        checkGmailStatus({ force: true });
      }
    } finally {
      syncSyncLock(lockToken, false);
    }
  }, [checkGmailStatus, isActiveGeneration, refreshEmailsRef, syncSyncLock]);

  return {
    gmailConnected,
    gmailEmail,
    syncing,
    checkGmailStatus,
    connectGmail,
    syncEmails,
  };
}

export default useGmail;
