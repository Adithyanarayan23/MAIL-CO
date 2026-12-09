/**
 * Own the floating one-off email compose window state, attachment list, and
 * multipart submission (`POST /api/email/send`).
 *
 * Responsibilities:
 * - Manage `isComposeOpen`, `composeMinimized`, `composeTo`, `composeSubject`,
 *   `composeBody`, `composeAttachments`, `sending`, and `fileInputRef`.
 * - Expose narrow UI actions (`openCompose`, `closeCompose`, `toggleComposeMinimized`).
 * - Refresh local Sent emails via the coordinator-supplied `refreshEmails` callback
 *   (read through `useLatest`) after a successful send without importing `useEmails`.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { apiRequest } from '../services/api.js';
import { useLatest } from './useLatest.js';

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
  const [composeTo, setComposeTo] = useState('');
  const [composeSubject, setComposeSubject] = useState('');
  const [composeBody, setComposeBody] = useState('');
  const [composeAttachments, setComposeAttachments] = useState([]);
  const [sending, setSending] = useState(false);
  const fileInputRef = useRef(null);

  const isMountedRef = useRef(true);
  const refreshEmailsRef = useLatest(refreshEmails);
  const formSnapshotRef = useLatest({
    composeTo,
    composeSubject,
    composeBody,
    composeAttachments,
  });

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const openCompose = useCallback(() => {
    setIsComposeOpen(true);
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
    if (event.target.files && event.target.files.length > 0) {
      const added = Array.from(event.target.files);
      setComposeAttachments((prev) => [...prev, ...added]);
    }
  }, []);

  const removeAttachment = useCallback((index) => {
    setComposeAttachments((prev) => prev.filter((_, i) => i !== index));
  }, []);

  const handleSendEmail = useCallback(async () => {
    const {
      composeTo: to,
      composeSubject: subject,
      composeBody: body,
      composeAttachments: attachments,
    } = formSnapshotRef.current;

    if (!to || !subject || !body) {
      alert('Please fill in all fields');
      return;
    }

    // Note: UI double-submit protection currently relies on `disabled={sending}` on the
    // Send button (preserved as-is without adding an in-handler synchronous guard).
    setSending(true);
    const formData = new FormData();
    formData.append('to', to);
    formData.append('subject', subject);
    formData.append('body', body);

    attachments.forEach((file) => {
      formData.append('files', file);
    });

    try {
      await apiRequest('/email/send', {
        method: 'POST',
        body: formData,
      });

      if (isMountedRef.current) {
        alert('Email sent successfully!');
        setIsComposeOpen(false);
        setComposeTo('');
        setComposeSubject('');
        setComposeBody('');
        setComposeAttachments([]);
      }
      if (refreshEmailsRef.current) {
        refreshEmailsRef.current();
      }
    } catch (error) {
      console.error('Error sending email:', error);
      if (isMountedRef.current) {
        alert(
          error.status
            ? `Failed to send: ${error.message}`
            : 'Error sending email. Check console.'
        );
      }
    } finally {
      if (isMountedRef.current) {
        setSending(false);
      }
    }
  }, [formSnapshotRef, refreshEmailsRef]);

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
