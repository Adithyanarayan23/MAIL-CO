/**
 * Manage Gmail OAuth connection status (`GET /api/gmail/status`), OAuth consent
 * flow initiation (`GET /api/gmail/auth`), and manual Gmail inbox synchronization
 * (`POST /api/emails/sync`).
 *
 * Responsibilities:
 * - Own `gmailConnected`, `gmailEmail`, and `syncing` loading state.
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
 * Custom hook managing Gmail connection status, OAuth redirect, and email sync.
 *
 * @param {object} [options={}]
 * @param {(() => Promise<void>)|undefined} [options.refreshEmails] - Reloads local mailbox after sync.
 * @param {((url: string) => void)|undefined} [options.navigateToUrl] - Redirect helper (overridable in tests).
 * @returns {{
 *   gmailConnected: boolean,
 *   gmailEmail: string,
 *   syncing: boolean,
 *   checkGmailStatus: () => Promise<void>,
 *   connectGmail: () => Promise<void>,
 *   syncEmails: () => Promise<void>,
 * }}
 */
export function useGmail({ refreshEmails, navigateToUrl = defaultNavigateToUrl } = {}) {
  const [gmailConnected, setGmailConnected] = useState(false);
  const [gmailEmail, setGmailEmail] = useState('');
  const [syncing, setSyncing] = useState(false);

  const isMountedRef = useRef(true);
  const refreshEmailsRef = useLatest(refreshEmails);
  const navigateRef = useLatest(navigateToUrl);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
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

  const connectGmail = useCallback(async () => {
    try {
      const data = await apiRequest('/gmail/auth');
      if (data && data.auth_url) {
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
  }, [navigateRef]);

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
