// ============================================================
// MODULE: Email Template Editor Page
// ============================================================
// PURPOSE:
// Provides the Jinja2 outreach email template editor backed by
// GET /api/template and POST /api/template.
//
// RESPONSIBILITIES:
// - Fetch the active email_template.txt content on mount with
//   AbortController & lifecycle generation protection
// - Track draft revision and last persisted template content so
//   older GET responses never overwrite unsaved edits and older
//   save completions never clear or mark newer edits as saved
// - Serialize template saves with a token-owned synchronous lock
// - Display backend-verified Jinja2 personalization placeholders
// ============================================================

// SECTION 01: Imports

import React, { useCallback, useEffect, useRef, useState } from 'react';

import { apiRequest } from '../services/api.js';

function isAbortErr(error) {
  return Boolean(
    error &&
      typeof error === 'object' &&
      (error.name === 'AbortError' || error.code === 'ABORT_ERR')
  );
}

// SECTION 02: Component Definition, Lifecycle Generation & Draft State

/**
 * Jinja2 email template editor page.
 *
 * @returns {JSX.Element}
 */
export function TemplatePage() {
  const [content, setContentState] = useState('');
  const [lastPersistedContent, setLastPersistedContent] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const isMountedRef = useRef(true);
  const lifecycleGenRef = useRef(0);
  // Synchronous token-owned save lock (`{ token: symbol } | null`).
  const saveLockRef = useRef(null);
  // Draft revision & synchronous content snapshot:
  // - `draftRevisionRef` increments on every user edit (`handleContentChange`).
  // - `persistedRevisionRef` records the highest revision confirmed saved/loaded.
  const draftRevisionRef = useRef(0);
  const persistedRevisionRef = useRef(0);
  const contentSnapshotRef = useRef('');

  const isActiveGeneration = useCallback(
    (gen) => isMountedRef.current && lifecycleGenRef.current === gen,
    []
  );

  const syncSaveLock = useCallback((token, isLocked) => {
    if (!isLocked) {
      if (saveLockRef.current && saveLockRef.current.token === token) {
        saveLockRef.current = null;
        if (isMountedRef.current) {
          setSaving(false);
        }
      }
      return;
    }
    if (saveLockRef.current && saveLockRef.current.token !== token) {
      return;
    }
    saveLockRef.current = { token };
    if (isMountedRef.current) {
      setSaving(true);
    }
  }, []);

  // SECTION 03: Lifecycle-Guarded Load & Save Handlers

  useEffect(() => {
    lifecycleGenRef.current += 1;
    const opGen = lifecycleGenRef.current;
    const loadStartRevision = draftRevisionRef.current;
    isMountedRef.current = true;
    if (!saveLockRef.current) {
      setSaving(false);
    }

    const controller = typeof AbortController === 'function' ? new AbortController() : null;

    const loadTemplate = async () => {
      try {
        const reqOpts = controller ? { signal: controller.signal } : undefined;
        const data = reqOpts
          ? await apiRequest('/template', reqOpts)
          : await apiRequest('/template');
        if (!isActiveGeneration(opGen)) {
          return;
        }
        if (data && typeof data.content === 'string') {
          // Record server baseline, and apply into editor ONLY if user has not already
          // made newer edits (`draftRevisionRef.current === loadStartRevision`).
          setLastPersistedContent((prevPersisted) =>
            prevPersisted === null ? data.content : prevPersisted
          );
          if (draftRevisionRef.current === loadStartRevision) {
            contentSnapshotRef.current = data.content;
            persistedRevisionRef.current = loadStartRevision;
            setContentState(data.content);
            setLastPersistedContent(data.content);
          }
        }
      } catch (error) {
        if (!isAbortErr(error) && isActiveGeneration(opGen)) {
          console.error('Error loading template:', error);
        }
      } finally {
        if (isActiveGeneration(opGen)) {
          setLoading(false);
        }
      }
    };

    loadTemplate();

    return () => {
      isMountedRef.current = false;
      lifecycleGenRef.current += 1;
      if (controller) {
        controller.abort();
      }
    };
  }, [isActiveGeneration]);

  const handleContentChange = (nextValue) => {
    contentSnapshotRef.current = nextValue;
    draftRevisionRef.current += 1;
    setContentState(nextValue);
  };

  /**
   * Save updated template content via POST /api/template, displaying
   * backend line-number syntax or trial-render errors if rejected.
   */
  const handleSave = async () => {
    if (loading || saveLockRef.current) {
      return;
    }

    const opGen = lifecycleGenRef.current;
    const submittedRevision = draftRevisionRef.current;
    const submittedContent = contentSnapshotRef.current;
    const lockToken = Symbol('template-save');
    syncSaveLock(lockToken, true);

    try {
      await apiRequest('/template', {
        method: 'POST',
        body: { content: submittedContent },
      });

      if (!isActiveGeneration(opGen)) {
        return;
      }

      // Track the actual last successfully persisted template text regardless of newer edits;
      // advance `persistedRevisionRef` only to `submittedRevision` so any newer edits typed
      // while the save was in flight (`draftRevisionRef.current > submittedRevision`) remain
      // accurately flagged as unsaved changes!
      if (submittedRevision >= persistedRevisionRef.current) {
        persistedRevisionRef.current = submittedRevision;
        setLastPersistedContent(submittedContent);
      }
      alert('Template saved successfully!');
    } catch (error) {
      console.error('Error saving template:', error);
      if (isActiveGeneration(opGen)) {
        alert(error.status ? `Failed to save template: ${error.message}` : 'Error saving template');
      }
    } finally {
      syncSaveLock(lockToken, false);
    }
  };

  const hasUnsavedChanges =
    !loading &&
    (draftRevisionRef.current !== persistedRevisionRef.current ||
      (lastPersistedContent !== null && content !== lastPersistedContent));

  // SECTION 04: UI Rendering

  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-4xl mx-auto">
        <div className="flex items-center justify-between mb-8">
          <div className="flex items-center gap-3">
            <h1 className="text-3xl font-normal text-gray-900">Email Template</h1>
            {hasUnsavedChanges && (
              <span className="text-xs font-medium text-amber-700 bg-amber-50 border border-amber-200 px-2.5 py-1 rounded">
                Unsaved changes
              </span>
            )}
          </div>
          <button
            onClick={handleSave}
            disabled={saving || loading}
            className="bg-blue-600 hover:bg-blue-700 text-white px-6 py-2 rounded font-medium disabled:opacity-50 flex items-center gap-2"
          >
            {saving ? 'Saving...' : 'Save Template'}
          </button>
        </div>

        <div className="bg-white border border-gray-200 rounded-lg p-6">
          <div className="mb-4 bg-blue-50 border border-blue-200 rounded p-4 text-sm text-blue-800">
            <p className="font-semibold mb-2">Template Variables</p>
            <p>You can use Jinja2 syntax for variables:</p>
            <ul className="list-disc list-inside mt-2 space-y-1">
              <li>
                <code>{`{{ name }}`}</code> - Recipient&apos;s name
              </li>
              <li>
                <code>{`{{ company_name }}`}</code> - Recipient&apos;s company (or{' '}
                <code>{`{{ company }}`}</code>)
              </li>
              <li>
                <code>{`{{ position }}`}</code> - Recipient&apos;s position
              </li>
              <li>
                <code>{`{{ industry }}`}</code> - Company industry
              </li>
              <li>
                <code>{`{{ location }}`}</code> - Company location
              </li>
              <li>
                <code>{`{{ resume_attached }}`}</code> - Boolean flag when a PDF resume is attached
              </li>
            </ul>
            <p className="mt-3">
              The first line of the template starting with &quot;Subject:&quot; will be used as the
              email subject.
            </p>
          </div>

          {loading ? (
            <div className="text-center py-12 text-gray-500">Loading template...</div>
          ) : (
            <textarea
              value={content}
              onChange={(e) => handleContentChange(e.target.value)}
              className="w-full h-[600px] border border-gray-300 rounded-lg p-4 font-mono text-sm leading-relaxed outline-none focus:ring-2 focus:ring-blue-500"
              placeholder="Subject: Your Subject Here&#10;&#10;Hi There,&#10;&#10;Body of the email..."
            />
          )}
        </div>
      </div>
    </div>
  );
}

export default TemplatePage;
