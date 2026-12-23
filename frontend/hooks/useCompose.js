// ============================================================
// MODULE: Compose Modal State and Submission Hook
// ============================================================
// PURPOSE:
// Owns the floating one-off email compose window state, attachment
// list, and concurrency-safe multipart submission (`POST /api/email/send`).
//
// RESPONSIBILITIES:
// - Manage `isComposeOpen`, `composeMinimized`, `composeTo`,
//   `composeSubject`, `composeBody`, `composeAttachments`, `sending`,
//   and `fileInputRef`
// - Keep an authoritative synchronous draft snapshot & revision
//   counter so same-tick edits are submitted accurately and newer
//   draft edits survive older send completions
// - Enforce synchronous token-owned single-flight submit locking
//   (no automatic retries on network/ambiguous delivery failures;
//   note: frontend locking does not guarantee backend exactly-once
//   delivery)
// - Guard all post-await alerts, modal resets, and `refreshEmails`
//   calls with monotonic lifecycle generation tracking
// ============================================================

// SECTION 01: Imports

import { useCallback, useEffect, useRef, useState } from 'react';

import { apiRequest } from '../services/api.js';
import { useLatest } from './useLatest.js';

// SECTION 02: Hook Definition, Lifecycle Generation & Draft Revision State

/**
 * Custom hook managing the floating ComposeModal state and submission flow.
 *
 * @param {object} [options={}]
 * @param {(() => Promise<void>)|undefined} [options.refreshEmails] - Reloads Sent folder after sending.
 * @returns {{
 *   isComposeOpen: boolean,
 *   composeMinimized: boolean,
 *   composeTo: string,
 *   setComposeTo: (val: string) => void,
 *   composeSubject: string,
 *   setComposeSubject: (val: string) => void,
 *   composeBody: string,
 *   setComposeBody: (val: string) => void,
 *   composeAttachments: Array<File>,
 *   sending: boolean,
 *   fileInputRef: import('react').RefObject<HTMLInputElement>,
 *   openCompose: () => void,
 *   closeCompose: () => void,
 *   toggleComposeMinimized: () => void,
 *   handleAttachmentClick: () => void,
 *   handleFileChange: (event: import('react').ChangeEvent<HTMLInputElement>) => void,
 *   removeAttachment: (index: number) => void,
 *   handleSendEmail: () => Promise<void>,
 * }}
 */
export function useCompose({ refreshEmails } = {}) {
  const [isComposeOpen, setIsComposeOpen] = useState(false);
  const [composeMinimized, setComposeMinimized] = useState(false);
  const [composeTo, setComposeToState] = useState('');
  const [composeSubject, setComposeSubjectState] = useState('');
  const [composeBody, setComposeBodyState] = useState('');
  const [composeAttachments, setComposeAttachmentsState] = useState([]);
  const [sending, setSending] = useState(false);
  const fileInputRef = useRef(null);

  const isMountedRef = useRef(true);
  const lifecycleGenRef = useRef(0);
  // Synchronous token-owned submit lock (`{ token: symbol } | null`).
  const sendLockRef = useRef(null);
  // Monotonic draft revision & synchronous draft snapshot so same-tick mutations
  // before React re-renders are reflected immediately in `handleSendEmail`, and
  // edits made while a send is in flight are never cleared when that send settles.
  const draftRevisionRef = useRef(0);
  const draftSnapshotRef = useRef({
    to: '',
    subject: '',
    body: '',
    attachments: [],
  });

  const refreshEmailsRef = useLatest(refreshEmails);

  const isActiveGeneration = useCallback(
    (gen) => isMountedRef.current && lifecycleGenRef.current === gen,
    []
  );

  const syncSendLock = useCallback((token, isLocked) => {
    if (!isLocked) {
      if (sendLockRef.current && sendLockRef.current.token === token) {
        sendLockRef.current = null;
        if (isMountedRef.current) {
          setSending(false);
        }
      }
      return;
    }
    if (sendLockRef.current && sendLockRef.current.token !== token) {
      return;
    }
    sendLockRef.current = { token };
    if (isMountedRef.current) {
      setSending(true);
    }
  }, []);

  useEffect(() => {
    lifecycleGenRef.current += 1;
    isMountedRef.current = true;
    if (!sendLockRef.current) {
      setSending(false);
    }
    return () => {
      isMountedRef.current = false;
      lifecycleGenRef.current += 1;
    };
  }, []);

  // SECTION 03: Draft Setters & Modal Controls

  const setComposeTo = useCallback((nextVal) => {
    const resolved =
      typeof nextVal === 'function' ? nextVal(draftSnapshotRef.current.to) : String(nextVal ?? '');
    draftSnapshotRef.current = { ...draftSnapshotRef.current, to: resolved };
    draftRevisionRef.current += 1;
    setComposeToState(resolved);
  }, []);

  const setComposeSubject = useCallback((nextVal) => {
    const resolved =
      typeof nextVal === 'function'
        ? nextVal(draftSnapshotRef.current.subject)
        : String(nextVal ?? '');
    draftSnapshotRef.current = { ...draftSnapshotRef.current, subject: resolved };
    draftRevisionRef.current += 1;
    setComposeSubjectState(resolved);
  }, []);

  const setComposeBody = useCallback((nextVal) => {
    const resolved =
      typeof nextVal === 'function'
        ? nextVal(draftSnapshotRef.current.body)
        : String(nextVal ?? '');
    draftSnapshotRef.current = { ...draftSnapshotRef.current, body: resolved };
    draftRevisionRef.current += 1;
    setComposeBodyState(resolved);
  }, []);

  const openCompose = useCallback(() => {
    setIsComposeOpen((wasOpen) => {
      if (!wasOpen) {
        draftRevisionRef.current += 1;
      }
      return true;
    });
  }, []);

  const closeCompose = useCallback(() => {
    setIsComposeOpen(false);
  }, []);

  const toggleComposeMinimized = useCallback(() => {
    setComposeMinimized((prev) => !prev);
  }, []);

  const handleAttachmentClick = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const handleFileChange = useCallback((event) => {
    const rawFiles = event?.target?.files;
    if (rawFiles && rawFiles.length > 0) {
      const added = Array.from(rawFiles);
      const nextAttachments = [...draftSnapshotRef.current.attachments, ...added];
      draftSnapshotRef.current = { ...draftSnapshotRef.current, attachments: nextAttachments };
      draftRevisionRef.current += 1;
      setComposeAttachmentsState(nextAttachments);
    }
    if (event?.target && 'value' in event.target) {
      event.target.value = '';
    }
  }, []);

  const removeAttachment = useCallback((index) => {
    const nextAttachments = draftSnapshotRef.current.attachments.filter((_, i) => i !== index);
    draftSnapshotRef.current = { ...draftSnapshotRef.current, attachments: nextAttachments };
    draftRevisionRef.current += 1;
    setComposeAttachmentsState(nextAttachments);
  }, []);

  // SECTION 04: Concurrency-Safe Email Submission

  const handleSendEmail = useCallback(async () => {
    if (sendLockRef.current) {
      return;
    }

    const { to, subject, body, attachments } = draftSnapshotRef.current;
    const snapshotAttachments = [...attachments];

    if (!to || !subject || !body) {
      if (isMountedRef.current) {
        alert('Please fill in all fields');
      }
      return;
    }

    const opGen = lifecycleGenRef.current;
    const submittedRevision = draftRevisionRef.current;
    const lockToken = Symbol('compose-send');
    syncSendLock(lockToken, true);

    const formData = new FormData();
    formData.append('to', to);
    formData.append('subject', subject);
    formData.append('body', body);

    snapshotAttachments.forEach((file) => {
      formData.append('files', file);
    });

    try {
      await apiRequest('/email/send', {
        method: 'POST',
        body: formData,
      });

      if (isActiveGeneration(opGen)) {
        alert('Email sent successfully!');
        // Clear & close modal ONLY if the user did not edit/reopen a newer draft while sending.
        if (draftRevisionRef.current === submittedRevision) {
          draftSnapshotRef.current = {
            to: '',
            subject: '',
            body: '',
            attachments: [],
          };
          setIsComposeOpen(false);
          setComposeToState('');
          setComposeSubjectState('');
          setComposeBodyState('');
          setComposeAttachmentsState([]);
        }
        if (refreshEmailsRef.current) {
          await refreshEmailsRef.current();
        }
      } else if (isMountedRef.current && refreshEmailsRef.current) {
        // Obsolete lifecycle generation completed while a newer lifecycle is mounted:
        // skip obsolete alerts/modal mutations and reconcile Sent folder once silently.
        await refreshEmailsRef.current();
      }
    } catch (error) {
      console.error('Error sending email:', error);
      if (isActiveGeneration(opGen)) {
        alert(
          error.status
            ? `Failed to send: ${error.message}`
            : 'Error sending email. Check console.'
        );
      }
    } finally {
      syncSendLock(lockToken, false);
    }
  }, [isActiveGeneration, refreshEmailsRef, syncSendLock]);

  return {
    isComposeOpen,
    composeMinimized,
    composeTo,
    setComposeTo,
    composeSubject,
    setComposeSubject,
    composeBody,
    setComposeBody,
    composeAttachments,
    sending,
    fileInputRef,
    openCompose,
    closeCompose,
    toggleComposeMinimized,
    handleAttachmentClick,
    handleFileChange,
    removeAttachment,
    handleSendEmail,
  };
}

export default useCompose;
