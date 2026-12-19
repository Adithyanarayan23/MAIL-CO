/**
 * Manage Gmail OAuth connection status (`GET /api/gmail/status`), OAuth consent
 * flow initiation (`GET /api/gmail/auth`), popup/callback `postMessage` listening,
 * and manual Gmail inbox synchronization (`POST /api/emails/sync`).
 *
 * Responsibilities:
 * - Own `gmailConnected`, `gmailEmail`, and `syncing` loading state.
 * - Validate OAuth callback `postMessage` events strictly against the expected
 *   trusted callback origin and tracked popup window (`event.source === popupRef.current`
 *   whenever a popup was opened), refreshing status on completion, denial, failure,
 *   or manual popup closure.
 * - Invoke the coordinator-supplied `refreshEmails` callback (via `useLatest`)
 *   after a successful sync without importing `useEmails`.
 * - Guard async state updates after unmount while remaining StrictMode-safe.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { apiRequest } from '../services/api.js';
import { useLatest } from './useLatest.js';

const defaultNavigateToUrl = (url) => {
  window.location.href = url;
};

/**
 * Derive the set of trusted `event.origin` values allowed to deliver Gmail OAuth
 * callback `postMessage` payloads to this SPA window.
 *
 * Why both `window.location.origin` and the loopback backend callback origin on
 * port `5001` are computed explicitly:
 *   Google redirects the OAuth popup directly to `config.GMAIL_REDIRECT_URI`
 *   (`/api/gmail/callback` on local port `5001`), so the callback HTML executes on
 *   that local backend callback origin, whereas a reverse-proxied setup executes on
 *   `window.location.origin` or `VITE_API_BASE_URL`'s origin.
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

/**
 * Custom hook managing Gmail connection status, OAuth redirect/popup lifecycle, and email sync.
 *
 * @param {object} [options={}]
 * @param {(() => Promise<void>)|undefined} [options.refreshEmails] - Reloads local mailbox after sync.
 * @param {((url: string) => void)|undefined} [options.navigateToUrl] - Redirect fallback helper (overridable in tests).
 * @param {((url: string) => Window|null)|undefined} [options.openPopup] - Optional popup opener (`window.open` wrapper).
 * @param {number} [options.popupPollMs=500] - Poll interval (ms) checking `popup.closed`.
 * @returns {{
 *   gmailConnected: boolean,
 *   gmailEmail: string,
 *   syncing: boolean,
 *   checkGmailStatus: () => Promise<void>,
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
  const popupWindowRef = useRef(null);
  const popupPollTimerRef = useRef(null);
  const refreshEmailsRef = useLatest(refreshEmails);
  const navigateRef = useLatest(navigateToUrl);
  const openPopupRef = useLatest(openPopup);

  const clearPopupMonitor = useCallback(() => {
    if (popupPollTimerRef.current !== null) {
      clearInterval(popupPollTimerRef.current);
      popupPollTimerRef.current = null;
    }
  }, []);

  const checkGmailStatus = useCallback(async () => {
    try {
      const data = await apiRequest('/gmail/status');
      if (isMountedRef.current && data) {
        setGmailConnected(data.connected);
        setGmailEmail(data.email || '');
      }
    } catch (error) {
      // Suppress network errors when backend is not yet running during startup.
      if (!error.message.includes('Failed to fetch')) {
        console.error('Error checking Gmail status:', error);
      }
    }
  }, []);

  useEffect(() => {
    isMountedRef.current = true;

    const handleOAuthMessage = (event) => {
      if (!isMountedRef.current) return;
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
      //    Full-window navigation redirects directly instead of using postMessage, so unsolicited
      //    messages when this hook did not open a popup are always rejected.
      if (!popupWindowRef.current || event.source !== popupWindowRef.current) {
        return;
      }

      clearPopupMonitor();
      popupWindowRef.current = null;

      if (payload.type === 'gmail_connected' && payload.success) {
        checkGmailStatus();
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
      checkGmailStatus();
    };

    window.addEventListener('message', handleOAuthMessage);
    return () => {
      isMountedRef.current = false;
      clearPopupMonitor();
      popupWindowRef.current = null;
      window.removeEventListener('message', handleOAuthMessage);
    };
  }, [checkGmailStatus, clearPopupMonitor, refreshEmailsRef]);

  const startPopupCloseMonitor = useCallback(
    (popupWin) => {
      clearPopupMonitor();
      popupWindowRef.current = popupWin;
      popupPollTimerRef.current = setInterval(() => {
        if (!isMountedRef.current) {
          clearPopupMonitor();
          popupWindowRef.current = null;
          return;
        }
        if (!popupWindowRef.current || popupWindowRef.current.closed) {
          clearPopupMonitor();
          popupWindowRef.current = null;
          checkGmailStatus();
        }
      }, popupPollMs);
    },
    [checkGmailStatus, clearPopupMonitor, popupPollMs]
  );

  const connectGmail = useCallback(async () => {
    try {
      const data = await apiRequest('/gmail/auth');
      if (data && data.auth_url) {
        if (typeof openPopupRef.current === 'function') {
          const popupWin = openPopupRef.current(data.auth_url);
          if (popupWin && !popupWin.closed) {
            startPopupCloseMonitor(popupWin);
            return;
          }
        }
        navigateRef.current(data.auth_url);
      } else {
        alert('Error: No authorization URL received');
      }
    } catch (error) {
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
    }
  }, [navigateRef, openPopupRef, startPopupCloseMonitor]);

  const syncEmails = useCallback(async () => {
    setSyncing(true);
    try {
      const data = await apiRequest('/emails/sync', {
        method: 'POST',
      });
      if (isMountedRef.current) {
        alert(`Synced ${data.synced} emails (${data.inbox} inbox, ${data.sent} sent)`);
      }
      if (refreshEmailsRef.current) {
        await refreshEmailsRef.current();
      }
    } catch (error) {
      console.error('Error syncing emails:', error);
      if (isMountedRef.current) {
        alert(error.status ? `Error: ${error.message}` : 'Failed to sync emails');
      }
    } finally {
      if (isMountedRef.current) {
        setSyncing(false);
      }
    }
  }, [refreshEmailsRef]);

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
