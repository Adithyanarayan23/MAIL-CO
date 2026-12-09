/**
 * Own local mailbox state (`emails`, `activeFolder`, `selectedEmail`, `searchQuery`),
 * derived folder counts and search results, and read/star mutations.
 *
 * Responsibilities:
 * - Provide referentially stable `loadEmails` as the canonical email refresh callback.
 * - Compute `folderCounts`, `folders`, and `filteredEmails` via `emailHelpers.js`.
 * - Handle `toggleStar`, optimistic `toggleRead` (with error rollback), and `handleEmailClick`.
 * - Expose narrow navigation actions (`selectFolder`, `resetToInbox`, `clearSelectedEmail`)
 *   so the application coordinator does not manipulate raw setters directly.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { MAIL_FOLDER_DEFINITIONS } from '../constants/navigation.js';
import { apiRequest } from '../services/api.js';
import {
  filterEmailsByFolderAndQuery,
  matchesEmailIdentifier,
} from '../utils/emailHelpers.js';
import { useLatest } from './useLatest.js';

/**
 * Custom hook managing local mailbox folders, search, selection, and read/star updates.
 *
 * @returns {{
 *   activeFolder: string,
 *   selectedEmail: object|null,
 *   emails: Array<object>,
 *   searchQuery: string,
 *   setSearchQuery: (query: string) => void,
 *   filteredEmails: Array<object>,
 *   folderCounts: {inbox: number, starred: number, sent: number, drafts: number},
 *   folders: Array<{id: string, name: string, icon: any, count: number}>,
 *   loadEmails: () => Promise<void>,
 *   toggleStar: (emailId: string|number, event?: any) => Promise<void>,
 *   toggleRead: (emailId: string|number, explicitRead?: boolean) => Promise<void>,
 *   handleEmailClick: (email: object) => void,
 *   clearSelectedEmail: () => void,
 *   selectFolder: (folderId: string) => void,
 *   resetToInbox: () => void,
 * }}
 */
export function useEmails() {
  const [activeFolder, setActiveFolder] = useState('inbox');
  const [selectedEmail, setSelectedEmail] = useState(null);
  const [emails, setEmails] = useState([]);
  const [searchQuery, setSearchQuery] = useState('');

  const isMountedRef = useRef(true);
  // Keep latest emails & selectedEmail accessible inside stable toggleRead without
  // recreating toggleRead on every email list update.
  const latestMailRef = useLatest({ emails, selectedEmail });

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const folderCounts = useMemo(
    () => ({
      inbox: emails.filter((e) => e.folder === 'inbox').length,
      starred: emails.filter((e) => e.starred).length,
      sent: emails.filter((e) => e.folder === 'sent').length,
      drafts: emails.filter((e) => e.folder === 'drafts').length,
    }),
    [emails]
  );

  const folders = useMemo(
    () =>
      MAIL_FOLDER_DEFINITIONS.map((folderDef) => ({
        ...folderDef,
        count: folderCounts[folderDef.id] ?? 0,
      })),
    [folderCounts]
  );

  const filteredEmails = useMemo(
    () => filterEmailsByFolderAndQuery(emails, activeFolder, searchQuery),
    [emails, activeFolder, searchQuery]
  );

  const loadEmails = useCallback(async () => {
    try {
      const data = await apiRequest('/emails?folder=all');
      if (isMountedRef.current && Array.isArray(data)) {
        setEmails(data);
      }
    } catch (error) {
      // Suppress network errors during local startup when Flask may not be running yet.
      if (!error.message.includes('Failed to fetch')) {
        console.error('Error loading emails:', error);
      }
    }
  }, []);

  const toggleStar = useCallback(async (emailId, event) => {
    if (event) event.stopPropagation();
    if (emailId === undefined || emailId === null) return;

    try {
      const data = await apiRequest(`/emails/${encodeURIComponent(emailId)}/star`, {
        method: 'POST',
      });
      if (isMountedRef.current && data && typeof data.starred === 'boolean') {
        setEmails((prevEmails) =>
          prevEmails.map((email) =>
            matchesEmailIdentifier(email, emailId) ? { ...email, starred: data.starred } : email
          )
        );
        setSelectedEmail((prevSelected) =>
          matchesEmailIdentifier(prevSelected, emailId)
            ? { ...prevSelected, starred: data.starred }
            : prevSelected
        );
      }
    } catch (error) {
      console.error('Error toggling star:', error);
    }
  }, []);

  const toggleRead = useCallback(
    async (emailId, explicitRead) => {
      if (emailId === undefined || emailId === null) return;

      const { emails: currentEmails, selectedEmail: currentSelected } = latestMailRef.current;
      const currentItem =
        currentEmails.find((email) => matchesEmailIdentifier(email, emailId)) ||
        (matchesEmailIdentifier(currentSelected, emailId) ? currentSelected : null);
      const previousRead = currentItem ? Boolean(currentItem.read) : false;
      const nextRead = typeof explicitRead === 'boolean' ? explicitRead : !previousRead;

      setEmails((prevEmails) =>
        prevEmails.map((email) =>
          matchesEmailIdentifier(email, emailId) ? { ...email, read: nextRead } : email
        )
      );
      setSelectedEmail((prevSelected) =>
        matchesEmailIdentifier(prevSelected, emailId)
          ? { ...prevSelected, read: nextRead }
          : prevSelected
      );

      try {
        const data = await apiRequest(`/emails/${encodeURIComponent(emailId)}/read`, {
          method: 'POST',
          body: typeof explicitRead === 'boolean' ? { read: explicitRead } : {},
        });
        if (isMountedRef.current && data && typeof data.read === 'boolean') {
          setEmails((prevEmails) =>
            prevEmails.map((email) =>
              matchesEmailIdentifier(email, emailId) ? { ...email, read: data.read } : email
            )
          );
          setSelectedEmail((prevSelected) =>
            matchesEmailIdentifier(prevSelected, emailId)
              ? { ...prevSelected, read: data.read }
              : prevSelected
          );
        }
      } catch (error) {
        console.error('Error updating read status:', error);
        if (isMountedRef.current) {
          setEmails((prevEmails) =>
            prevEmails.map((email) =>
              matchesEmailIdentifier(email, emailId)
                ? { ...email, read: previousRead }
                : email
            )
          );
          setSelectedEmail((prevSelected) =>
            matchesEmailIdentifier(prevSelected, emailId)
              ? { ...prevSelected, read: previousRead }
              : prevSelected
          );
        }
      }
    },
    [latestMailRef]
  );

  const handleEmailClick = useCallback(
    (email) => {
      const emailKey = email.id ?? email.gmail_id;
      setSelectedEmail({ ...email, read: true });
      if (!email.read) {
        toggleRead(emailKey, true);
      }
    },
    [toggleRead]
  );

  const clearSelectedEmail = useCallback(() => {
    setSelectedEmail(null);
  }, []);

  const selectFolder = useCallback((folderId) => {
    setActiveFolder(folderId);
    setSelectedEmail(null);
  }, []);

  const resetToInbox = useCallback(() => {
    setActiveFolder('inbox');
    setSelectedEmail(null);
  }, []);

  return {
    activeFolder,
    selectedEmail,
    emails,
    searchQuery,
    setSearchQuery,
    filteredEmails,
    folderCounts,
    folders,
    loadEmails,
    toggleStar,
    toggleRead,
    handleEmailClick,
    clearSelectedEmail,
    selectFolder,
    resetToInbox,
  };
}

export default useEmails;
