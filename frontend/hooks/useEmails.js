// ============================================================
// MODULE: Local Mailbox State, Refresh, and Mutation Hook
// ============================================================
// PURPOSE:
// Owns local mailbox state (`emails`, `activeFolder`, `selectedEmail`,
// `searchQuery`), derived folder counts and search results, single-flight
// mailbox loading, and field-isolated read/star mutations.
//
// RESPONSIBILITIES:
// - Coordinate `loadEmails` via a single-flight runner with one coalesced
//   trailing refresh slot, AbortController cleanup on lifecycle reset, and
//   canonical `selectedEmail` synchronization
// - Serialize conflicting same-field (`read` or `star`) toggles on the same
//   email while allowing concurrent `read` + `star` on the same email and
//   independent mutations on different emails
// - Preserve pending optimistic/confirmed field edits across older GET
//   snapshots, roll back ONLY the failed operation's own field value when no
//   newer revision superseded it, and delete completed lock/revision entries
//   to guarantee bounded memory
// ============================================================

// SECTION 01: Imports & Key Helpers

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { MAIL_FOLDER_DEFINITIONS } from '../constants/navigation.js';
import { apiRequest } from '../services/api.js';
import {
  filterEmailsByFolderAndQuery,
  matchesEmailIdentifier,
} from '../utils/emailHelpers.js';
import { useLatest } from './useLatest.js';

function isAbortErr(error) {
  return Boolean(
    error &&
      typeof error === 'object' &&
      (error.name === 'AbortError' || error.code === 'ABORT_ERR')
  );
}

function canonicalEmailKey(emailOrId) {
  if (emailOrId && typeof emailOrId === 'object') {
    const raw = emailOrId.id ?? emailOrId.gmail_id;
    return raw !== undefined && raw !== null ? String(raw) : '';
  }
  return emailOrId !== undefined && emailOrId !== null ? String(emailOrId) : '';
}

function findMatchingEmailKey(mapObj, emailRecord) {
  if (!emailRecord || mapObj.size === 0) {
    return null;
  }
  const directId = emailRecord.id !== undefined && emailRecord.id !== null ? String(emailRecord.id) : null;
  if (directId && mapObj.has(directId)) {
    return directId;
  }
  const gmailId =
    emailRecord.gmail_id !== undefined && emailRecord.gmail_id !== null
      ? String(emailRecord.gmail_id)
      : null;
  if (gmailId && mapObj.has(gmailId)) {
    return gmailId;
  }
  for (const key of mapObj.keys()) {
    if (matchesEmailIdentifier(emailRecord, key)) {
      return key;
    }
  }
  return null;
}

// SECTION 02: Hook State, Lifecycle Generation & Per-Field Ownership Maps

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
  const lifecycleGenRef = useRef(0);

  // Single-flight `GET /api/emails?folder=all` coordination with one trailing slot.
  const readRunnerIdRef = useRef(0);
  const activeLoadRef = useRef(null); // { promise, runnerId, controller }
  const trailingLoadRequestedRef = useRef(false);
  const loadSeqRef = useRef(0);

  // Per-email, per-field synchronous operation ownership maps (`Map<emailKey, { token, rev, value, startedBeforeLoadSeq }>`).
  // Entries are removed immediately when their operation completes and no newer entry replaced them,
  // preventing unbounded Map growth over long mailbox sessions.
  const pendingReadOpsRef = useRef(new Map());
  const pendingStarOpsRef = useRef(new Map());
  // Monotonic field revision counters (`Map<emailKey, number>`) pruned whenever no operation is active.
  const readFieldRevRef = useRef(new Map());
  const starFieldRevRef = useRef(new Map());

  const latestMailRef = useLatest({ emails, selectedEmail });

  const isActiveGeneration = useCallback(
    (gen) => isMountedRef.current && lifecycleGenRef.current === gen,
    []
  );

  useEffect(() => {
    lifecycleGenRef.current += 1;
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      lifecycleGenRef.current += 1;
      readRunnerIdRef.current += 1;
      trailingLoadRequestedRef.current = false;
      if (activeLoadRef.current?.controller) {
        activeLoadRef.current.controller.abort();
      }
      activeLoadRef.current = null;
      pendingReadOpsRef.current.clear();
      pendingStarOpsRef.current.clear();
      readFieldRevRef.current.clear();
      starFieldRevRef.current.clear();
    };
  }, []);

  // SECTION 03: Derived Folder Counts & Filtered Views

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

  // SECTION 04: Single-Flight Mailbox Loader With Pending-Field Preservation

  const applyFetchedEmails = useCallback((incomingList, requestStartLoadSeq) => {
    const mergedList = incomingList.map((item) => {
      if (!item || typeof item !== 'object') {
        return item;
      }
      let nextItem = item;

      // Preserve any in-flight optimistic `read` or `starred` field value, OR any mutation that
      // settled after this GET started (`settledAfterLoadSeq >= requestStartLoadSeq`), so a slow
      // GET snapshot taken earlier on the server never overwrites newer local field state.
      const readKey = findMatchingEmailKey(pendingReadOpsRef.current, item);
      if (readKey !== null) {
        const readEntry = pendingReadOpsRef.current.get(readKey);
        if (
          readEntry &&
          (readEntry.inFlight || readEntry.settledAtLoadSeq >= requestStartLoadSeq)
        ) {
          nextItem = { ...nextItem, read: readEntry.value };
        }
      }

      const starKey = findMatchingEmailKey(pendingStarOpsRef.current, item);
      if (starKey !== null) {
        const starEntry = pendingStarOpsRef.current.get(starKey);
        if (
          starEntry &&
          (starEntry.inFlight || starEntry.settledAtLoadSeq >= requestStartLoadSeq)
        ) {
          nextItem = { ...nextItem, starred: starEntry.value };
        }
      }

      return nextItem;
    });

    // Prune settled guard entries that are now fully reflected in the freshly applied snapshot.
    for (const [key, entry] of pendingReadOpsRef.current.entries()) {
      if (!entry.inFlight && entry.settledAtLoadSeq < requestStartLoadSeq) {
        pendingReadOpsRef.current.delete(key);
        readFieldRevRef.current.delete(key);
      }
    }
    for (const [key, entry] of pendingStarOpsRef.current.entries()) {
      if (!entry.inFlight && entry.settledAtLoadSeq < requestStartLoadSeq) {
        pendingStarOpsRef.current.delete(key);
        starFieldRevRef.current.delete(key);
      }
    }

    setEmails(mergedList);
    setSelectedEmail((prevSelected) => {
      if (!prevSelected) {
        return null;
      }
      const targetKey = canonicalEmailKey(prevSelected);
      if (!targetKey) {
        return prevSelected;
      }
      const canonicalRecord = mergedList.find((candidate) =>
        matchesEmailIdentifier(candidate, targetKey)
      );
      return canonicalRecord || null;
    });
  }, []);

  const loadEmails = useCallback(async () => {
    if (!isMountedRef.current) {
      return;
    }

    // Single-flight coalescing: if a GET is already running, queue ONE trailing refresh
    // and return the active runner promise so callers await the post-refresh state cleanly.
    if (activeLoadRef.current) {
      trailingLoadRequestedRef.current = true;
      return activeLoadRef.current.promise;
    }

    readRunnerIdRef.current += 1;
    const myRunnerId = readRunnerIdRef.current;
    const myGen = lifecycleGenRef.current;

    const runLoadLoop = async () => {
      // At most 2 iterations per runner (initial GET + 1 coalesced trailing GET).
      let passes = 0;
      try {
        while (
          passes < 2 &&
          isMountedRef.current &&
          lifecycleGenRef.current === myGen &&
          readRunnerIdRef.current === myRunnerId
        ) {
          passes += 1;
          trailingLoadRequestedRef.current = false;
          loadSeqRef.current += 1;
          const requestStartSeq = loadSeqRef.current;

          const controller =
            typeof AbortController === 'function' ? new AbortController() : null;
          if (activeLoadRef.current && activeLoadRef.current.runnerId === myRunnerId) {
            activeLoadRef.current.controller = controller;
          }

          try {
            const reqOpts = controller ? { signal: controller.signal } : undefined;
            const data = reqOpts
              ? await apiRequest('/emails?folder=all', reqOpts)
              : await apiRequest('/emails?folder=all');

            if (
              !isMountedRef.current ||
              lifecycleGenRef.current !== myGen ||
              readRunnerIdRef.current !== myRunnerId
            ) {
              break;
            }
            if (Array.isArray(data)) {
              applyFetchedEmails(data, requestStartSeq);
            }
          } catch (error) {
            if (isAbortErr(error)) {
              break;
            }
            if (!String(error?.message || '').includes('Failed to fetch')) {
              console.error('Error loading emails:', error);
            }
          }

          if (!trailingLoadRequestedRef.current) {
            break;
          }
        }
      } finally {
        if (activeLoadRef.current && activeLoadRef.current.runnerId === myRunnerId) {
          activeLoadRef.current = null;
          trailingLoadRequestedRef.current = false;
        }
      }
    };

    const entry = { promise: null, runnerId: myRunnerId, controller: null };
    activeLoadRef.current = entry;
    entry.promise = runLoadLoop();
    return entry.promise;
  }, [applyFetchedEmails]);

  // SECTION 05: Field-Isolated Star & Optimistic Read Mutations

  const applyEmailFieldPatch = useCallback((emailId, fieldName, fieldValue) => {
    setEmails((prevEmails) =>
      prevEmails.map((email) =>
        matchesEmailIdentifier(email, emailId) ? { ...email, [fieldName]: fieldValue } : email
      )
    );
    setSelectedEmail((prevSelected) =>
      matchesEmailIdentifier(prevSelected, emailId)
        ? { ...prevSelected, [fieldName]: fieldValue }
        : prevSelected
    );
  }, []);

  const toggleStar = useCallback(
    async (emailId, event) => {
      if (event) event.stopPropagation();
      const key = canonicalEmailKey(emailId);
      if (!key) return;

      const existingOp = pendingStarOpsRef.current.get(key);
      if (existingOp && existingOp.inFlight) {
        return;
      }

      const { emails: currentEmails, selectedEmail: currentSelected } = latestMailRef.current;
      const currentItem =
        currentEmails.find((email) => matchesEmailIdentifier(email, emailId)) ||
        (matchesEmailIdentifier(currentSelected, emailId) ? currentSelected : null);
      const previousStarred = currentItem ? Boolean(currentItem.starred) : false;

      const opGen = lifecycleGenRef.current;
      const opToken = Symbol(`star-${key}`);
      const nextRev = (starFieldRevRef.current.get(key) || 0) + 1;
      starFieldRevRef.current.set(key, nextRev);
      pendingStarOpsRef.current.set(key, {
        token: opToken,
        rev: nextRev,
        value: !previousStarred,
        inFlight: true,
        settledAtLoadSeq: 0,
      });

      try {
        const data = await apiRequest(`/emails/${encodeURIComponent(emailId)}/star`, {
          method: 'POST',
        });
        if (isActiveGeneration(opGen)) {
          const currentEntry = pendingStarOpsRef.current.get(key);
          if (
            currentEntry &&
            currentEntry.token === opToken &&
            starFieldRevRef.current.get(key) === nextRev &&
            data &&
            typeof data.starred === 'boolean'
          ) {
            loadSeqRef.current += 1;
            currentEntry.value = data.starred;
            currentEntry.inFlight = false;
            currentEntry.settledAtLoadSeq = loadSeqRef.current;
            applyEmailFieldPatch(emailId, 'starred', data.starred);
            if (!activeLoadRef.current) {
              pendingStarOpsRef.current.delete(key);
              starFieldRevRef.current.delete(key);
            }
          }
        } else if (isMountedRef.current) {
          await loadEmails();
        }
      } catch (error) {
        console.error('Error toggling star:', error);
      } finally {
        const currentEntry = pendingStarOpsRef.current.get(key);
        if (currentEntry && currentEntry.token === opToken && currentEntry.inFlight) {
          pendingStarOpsRef.current.delete(key);
          if (starFieldRevRef.current.get(key) === nextRev) {
            starFieldRevRef.current.delete(key);
          }
        }
      }
    },
    [applyEmailFieldPatch, isActiveGeneration, latestMailRef, loadEmails]
  );

  const toggleRead = useCallback(
    async (emailId, explicitRead) => {
      const key = canonicalEmailKey(emailId);
      if (!key) return;

      const existingOp = pendingReadOpsRef.current.get(key);
      if (existingOp && existingOp.inFlight) {
        return;
      }

      const { emails: currentEmails, selectedEmail: currentSelected } = latestMailRef.current;
      const currentItem =
        currentEmails.find((email) => matchesEmailIdentifier(email, emailId)) ||
        (matchesEmailIdentifier(currentSelected, emailId) ? currentSelected : null);
      const previousRead = currentItem ? Boolean(currentItem.read) : false;
      const nextRead = typeof explicitRead === 'boolean' ? explicitRead : !previousRead;

      const opGen = lifecycleGenRef.current;
      const opToken = Symbol(`read-${key}`);
      const nextRev = (readFieldRevRef.current.get(key) || 0) + 1;
      readFieldRevRef.current.set(key, nextRev);
      pendingReadOpsRef.current.set(key, {
        token: opToken,
        rev: nextRev,
        value: nextRead,
        inFlight: true,
        settledAtLoadSeq: 0,
      });

      // Apply field-scoped optimistic update (`read` only; never touches `starred` or other fields).
      if (isActiveGeneration(opGen)) {
        applyEmailFieldPatch(emailId, 'read', nextRead);
      }

      try {
        const data = await apiRequest(`/emails/${encodeURIComponent(emailId)}/read`, {
          method: 'POST',
          body: typeof explicitRead === 'boolean' ? { read: explicitRead } : {},
        });
        if (isActiveGeneration(opGen)) {
          const currentEntry = pendingReadOpsRef.current.get(key);
          if (
            currentEntry &&
            currentEntry.token === opToken &&
            readFieldRevRef.current.get(key) === nextRev
          ) {
            const confirmedRead =
              data && typeof data.read === 'boolean' ? data.read : nextRead;
            loadSeqRef.current += 1;
            currentEntry.value = confirmedRead;
            currentEntry.inFlight = false;
            currentEntry.settledAtLoadSeq = loadSeqRef.current;
            applyEmailFieldPatch(emailId, 'read', confirmedRead);
            if (!activeLoadRef.current) {
              pendingReadOpsRef.current.delete(key);
              readFieldRevRef.current.delete(key);
            }
          }
        } else if (isMountedRef.current) {
          await loadEmails();
        }
      } catch (error) {
        console.error('Error updating read status:', error);
        if (isActiveGeneration(opGen)) {
          const currentEntry = pendingReadOpsRef.current.get(key);
          // Roll back ONLY this operation's own `read` field change if no newer revision superseded it.
          if (
            currentEntry &&
            currentEntry.token === opToken &&
            readFieldRevRef.current.get(key) === nextRev
          ) {
            pendingReadOpsRef.current.delete(key);
            readFieldRevRef.current.delete(key);
            applyEmailFieldPatch(emailId, 'read', previousRead);
          }
        } else if (isMountedRef.current) {
          await loadEmails();
        }
      } finally {
        const currentEntry = pendingReadOpsRef.current.get(key);
        if (currentEntry && currentEntry.token === opToken && currentEntry.inFlight) {
          pendingReadOpsRef.current.delete(key);
          if (readFieldRevRef.current.get(key) === nextRev) {
            readFieldRevRef.current.delete(key);
          }
        }
      }
    },
    [applyEmailFieldPatch, isActiveGeneration, latestMailRef, loadEmails]
  );

  // SECTION 06: Narrow Mailbox Selection & Folder Navigation Helpers

  const handleEmailClick = useCallback(
    (email) => {
      if (!email) return;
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
