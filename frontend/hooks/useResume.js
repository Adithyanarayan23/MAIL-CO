// ============================================================
// MODULE: Resume State, Refresh, and Mutation Hook
// ============================================================
// PURPOSE:
// Manages the single active PDF resume lifecycle (`GET /api/resume`,
// `POST /api/resume/upload`, and `DELETE /api/resume/:filename`).
//
// RESPONSIBILITIES:
// - Own `resume` metadata (`{ name, size, uploadedAt }`) and
//   `resumeLoading` state across both upload and delete operations
// - Serialize upload and delete mutations with a token-owned ref lock
// - Guard `loadResume` with epoch invalidation, AbortController cleanup
//   on lifecycle reset, and bounded single-slot trailing reconciliation
//   so stale GETs or StrictMode replays never clobber newer mutations
// ============================================================

// SECTION 01: Imports & Constants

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

const ALLOWED_PDF_MIME_TYPES = [
  'application/pdf',
  'application/x-pdf',
  'application/octet-stream',
  '',
];

// SECTION 02: Hook Definition, Lifecycle Generation & Concurrency Primitives

/**
 * Custom hook owning active PDF resume state and upload/removal actions.
 *
 * @returns {{
 *   resume: {name: string, size: string, uploadedAt: string|null}|null,
 *   resumeLoading: boolean,
 *   loadResume: (opts?: {force?: boolean}) => Promise<void>,
 *   handleResumeUpload: (event: import('react').ChangeEvent<HTMLInputElement>) => Promise<void>,
 *   handleResumeRemove: () => Promise<void>,
 * }}
 */
export function useResume() {
  const [resume, setResume] = useState(null);
  const [resumeLoading, setResumeLoading] = useState(false);

  const isMountedRef = useRef(true);
  const lifecycleGenRef = useRef(0);
  // Synchronous token-owned lock serializing upload and remove mutations.
  const mutationLockRef = useRef(null);
  // Monotonic read epoch + single-flight GET state so stale GETs resolving after
  // an upload/delete or earlier StrictMode mount are discarded cleanly.
  const readEpochRef = useRef(0);
  const activeReadRef = useRef(null); // { promise, runnerId, controller }
  const readRunnerIdRef = useRef(0);
  const trailingReadRequestedRef = useRef(false);

  const resumeRef = useLatest(resume);

  const isActiveGeneration = useCallback(
    (gen) => isMountedRef.current && lifecycleGenRef.current === gen,
    []
  );

  const syncMutationLock = useCallback((token, nextType) => {
    if (!nextType) {
      if (mutationLockRef.current && mutationLockRef.current.token === token) {
        mutationLockRef.current = null;
        if (isMountedRef.current) {
          setResumeLoading(false);
        }
      }
      return;
    }
    if (mutationLockRef.current && mutationLockRef.current.token !== token) {
      return;
    }
    mutationLockRef.current = { token, type: nextType };
    if (isMountedRef.current) {
      setResumeLoading(true);
    }
  }, []);

  useEffect(() => {
    lifecycleGenRef.current += 1;
    isMountedRef.current = true;
    if (!mutationLockRef.current) {
      setResumeLoading(false);
    }
    return () => {
      isMountedRef.current = false;
      lifecycleGenRef.current += 1;
      readEpochRef.current += 1;
      readRunnerIdRef.current += 1;
      trailingReadRequestedRef.current = false;
      if (activeReadRef.current?.controller) {
        activeReadRef.current.controller.abort();
      }
      activeReadRef.current = null;
    };
  }, []);

  // SECTION 03: Epoch-Guarded Single-Flight Resume Reader

  const loadResume = useCallback(async ({ force = false } = {}) => {
    if (!isMountedRef.current) {
      return;
    }

    if (activeReadRef.current) {
      if (force) {
        trailingReadRequestedRef.current = true;
      }
      return activeReadRef.current.promise;
    }

    readRunnerIdRef.current += 1;
    const myRunnerId = readRunnerIdRef.current;
    const myGen = lifecycleGenRef.current;

    const runReadLoop = async () => {
      // Cap consecutive trailing iterations at 2 passes so a trailing read can never loop infinitely.
      let passes = 0;
      try {
        while (
          passes < 2 &&
          isMountedRef.current &&
          lifecycleGenRef.current === myGen &&
          readRunnerIdRef.current === myRunnerId
        ) {
          passes += 1;
          trailingReadRequestedRef.current = false;
          const requestEpoch = readEpochRef.current;
          const controller =
            typeof AbortController === 'function' ? new AbortController() : null;
          if (activeReadRef.current && activeReadRef.current.runnerId === myRunnerId) {
            activeReadRef.current.controller = controller;
          }

          try {
            const reqOpts = controller ? { signal: controller.signal } : undefined;
            const data = reqOpts
              ? await apiRequest('/resume', reqOpts)
              : await apiRequest('/resume');

            if (
              !isMountedRef.current ||
              lifecycleGenRef.current !== myGen ||
              readRunnerIdRef.current !== myRunnerId
            ) {
              break;
            }
            // Discard stale GET response if an upload or delete mutated state while GET was in flight.
            if (requestEpoch === readEpochRef.current && data) {
              setResume({
                name: data.filename || data.name,
                size: data.size || '',
                uploadedAt: data.uploadedAt || null,
              });
            }
          } catch (error) {
            if (isAbortErr(error)) {
              break;
            }
            if (
              !isMountedRef.current ||
              lifecycleGenRef.current !== myGen ||
              readRunnerIdRef.current !== myRunnerId
            ) {
              break;
            }
            if (requestEpoch === readEpochRef.current) {
              if (error.status === 404) {
                setResume(null);
                console.log('No resume found');
              } else if (!String(error?.message || '').includes('Failed to fetch')) {
                console.error('Error loading resume:', error);
              }
            }
          }

          if (!trailingReadRequestedRef.current) {
            break;
          }
        }
      } finally {
        if (activeReadRef.current && activeReadRef.current.runnerId === myRunnerId) {
          activeReadRef.current = null;
          trailingReadRequestedRef.current = false;
        }
      }
    };

    const entry = { promise: null, runnerId: myRunnerId, controller: null };
    activeReadRef.current = entry;
    entry.promise = runReadLoop();
    return entry.promise;
  }, []);

  // SECTION 04: Serialized Upload & Remove Mutations

  const handleResumeUpload = useCallback(
    async (event) => {
      const target = event?.target;
      const file = target?.files?.[0];
      if (!file) {
        return;
      }

      if (mutationLockRef.current) {
        if (target && 'value' in target) {
          target.value = '';
        }
        return;
      }

      const hasPdfExtension = Boolean(file.name && file.name.toLowerCase().endsWith('.pdf'));
      const normalizedMime = (file.type || '').toLowerCase();

      if (!hasPdfExtension || !ALLOWED_PDF_MIME_TYPES.includes(normalizedMime)) {
        if (isMountedRef.current) {
          alert('Invalid file type. Please upload a PDF file (.pdf).');
        }
        if (target && 'value' in target) {
          target.value = '';
        }
        return;
      }

      const opGen = lifecycleGenRef.current;
      const lockToken = Symbol('resume-upload');
      // Invalidate any older in-flight GET /resume immediately upon starting a mutation.
      readEpochRef.current += 1;
      syncMutationLock(lockToken, 'uploading');

      const formData = new FormData();
      formData.append('file', file);

      try {
        const data = await apiRequest('/resume/upload', {
          method: 'POST',
          body: formData,
        });

        if (isActiveGeneration(opGen)) {
          readEpochRef.current += 1;
          if (data) {
            setResume({
              name: data.filename || data.name,
              size: data.size || '',
              uploadedAt: data.uploadedAt || null,
            });
          }
        } else if (isMountedRef.current) {
          // Obsolete generation completed on server while mounted in a newer generation: reconcile once.
          await loadResume({ force: true });
        }
      } catch (error) {
        console.error('Error uploading resume:', error);
        if (isActiveGeneration(opGen)) {
          alert(error.status ? `Error: ${error.message}` : 'Failed to upload resume');
        } else if (isMountedRef.current) {
          await loadResume({ force: true });
        }
      } finally {
        syncMutationLock(lockToken, null);
        if (target && 'value' in target) {
          target.value = '';
        }
      }
    },
    [isActiveGeneration, loadResume, syncMutationLock]
  );

  const handleResumeRemove = useCallback(async () => {
    if (mutationLockRef.current) {
      return;
    }

    const currentResume = resumeRef.current;
    if (!currentResume || !currentResume.name) {
      return;
    }

    const opGen = lifecycleGenRef.current;
    const lockToken = Symbol('resume-remove');
    readEpochRef.current += 1;
    syncMutationLock(lockToken, 'removing');

    try {
      await apiRequest(`/resume/${encodeURIComponent(currentResume.name)}`, {
        method: 'DELETE',
      });

      if (isActiveGeneration(opGen)) {
        readEpochRef.current += 1;
        setResume(null);
      } else if (isMountedRef.current) {
        await loadResume({ force: true });
      }
    } catch (error) {
      console.error('Error removing resume:', error);
      if (isActiveGeneration(opGen)) {
        alert(
          error.status ? `Failed to remove resume: ${error.message}` : 'Failed to remove resume'
        );
      } else if (isMountedRef.current) {
        await loadResume({ force: true });
      }
    } finally {
      syncMutationLock(lockToken, null);
    }
  }, [isActiveGeneration, loadResume, resumeRef, syncMutationLock]);

  return {
    resume,
    resumeLoading,
    loadResume,
    handleResumeUpload,
    handleResumeRemove,
  };
}

export default useResume;
