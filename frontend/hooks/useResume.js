/**
 * Manage the single active PDF resume lifecycle (`GET /api/resume`,
 * `POST /api/resume/upload`, and `DELETE /api/resume/:filename`).
 *
 * Responsibilities:
 * - Own `resume` metadata (`{ name, size, uploadedAt }`) and `resumeLoading` state.
 * - Expose referentially stable `loadResume`, `handleResumeUpload`, and `handleResumeRemove`.
 * - Guard async state updates against post-unmount commits while remaining StrictMode-safe.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { apiRequest } from '../services/api.js';
import { useLatest } from './useLatest.js';

const ALLOWED_PDF_MIME_TYPES = [
  'application/pdf',
  'application/x-pdf',
  'application/octet-stream',
  '',
];

/**
 * Custom hook owning active PDF resume state and upload/removal actions.
 *
 * @returns {{
 *   resume: {name: string, size: string, uploadedAt: string|null}|null,
 *   resumeLoading: boolean,
 *   loadResume: () => Promise<void>,
 *   handleResumeUpload: (event: import('react').ChangeEvent<HTMLInputElement>) => Promise<void>,
 *   handleResumeRemove: () => Promise<void>,
 * }}
 */
export function useResume() {
  const [resume, setResume] = useState(null);
  const [resumeLoading, setResumeLoading] = useState(false);

  const isMountedRef = useRef(true);
  const resumeRef = useLatest(resume);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const loadResume = useCallback(async () => {
    try {
      const data = await apiRequest('/resume');
      if (!isMountedRef.current) return;
      if (data) {
        setResume({
          name: data.filename || data.name,
          size: data.size || '',
          uploadedAt: data.uploadedAt || null,
        });
      }
    } catch (error) {
      if (!isMountedRef.current) return;
      if (error.status === 404) {
        setResume(null);
        console.log('No resume found');
      } else if (!error.message.includes('Failed to fetch')) {
        console.error('Error loading resume:', error);
      }
    }
  }, []);

  const handleResumeUpload = useCallback(async (event) => {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }

    const hasPdfExtension = Boolean(file.name && file.name.toLowerCase().endsWith('.pdf'));
    const normalizedMime = (file.type || '').toLowerCase();

    if (!hasPdfExtension || !ALLOWED_PDF_MIME_TYPES.includes(normalizedMime)) {
      alert('Invalid file type. Please upload a PDF file (.pdf).');
      event.target.value = '';
      return;
    }

    setResumeLoading(true);
    const formData = new FormData();
    formData.append('file', file);

    try {
      const data = await apiRequest('/resume/upload', {
        method: 'POST',
        body: formData,
      });

      if (isMountedRef.current) {
        setResume({
          name: data.filename || data.name,
          size: data.size || '',
          uploadedAt: data.uploadedAt || null,
        });
      }
    } catch (error) {
      console.error('Error uploading resume:', error);
      if (isMountedRef.current) {
        alert(error.status ? `Error: ${error.message}` : 'Failed to upload resume');
      }
    } finally {
      if (isMountedRef.current) {
        setResumeLoading(false);
      }
      event.target.value = '';
    }
  }, []);

  const handleResumeRemove = useCallback(async () => {
    const currentResume = resumeRef.current;
    if (!currentResume) return;

    try {
      await apiRequest(`/resume/${encodeURIComponent(currentResume.name)}`, {
        method: 'DELETE',
      });

      if (isMountedRef.current) {
        setResume(null);
      }
    } catch (error) {
      console.error('Error removing resume:', error);
      if (isMountedRef.current) {
        alert(
          error.status ? `Failed to remove resume: ${error.message}` : 'Failed to remove resume'
        );
      }
    }
  }, [resumeRef]);

  return {
    resume,
    resumeLoading,
    loadResume,
    handleResumeUpload,
    handleResumeRemove,
  };
}

export default useResume;
