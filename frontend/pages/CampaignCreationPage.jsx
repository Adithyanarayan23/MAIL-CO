// ============================================================
// MODULE: Campaign Creation Page
// ============================================================
// PURPOSE:
// Provides the form workflow for creating draft campaigns,
// sending campaigns immediately, or scheduling campaigns for a
// future date, time, and IANA timezone.
//
// RESPONSIBILITIES:
// - Manage local form state for name, recipients, and resume flag
// - Upload CSV/Excel recipient lists with synchronous upload locking,
//   merging structured metadata non-destructively into the latest
//   manually edited recipient state
// - Prevent duplicate or mid-upload campaign submissions and suppress
//   obsolete alerts, validation messages, and state updates after
//   navigation/unmount via monotonic lifecycle generation tracking
// - Validate scheduled dates/times across DST boundaries and render a
//   live "Review Before Scheduling" confirmation summary
// ============================================================

// SECTION 01: Imports & Constants

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, Clock, FileText, Send, Upload } from 'lucide-react';

import { apiRequest } from '../services/api.js';
import {
  detectUserTimezone,
  getAvailableTimezones,
  getDefaultScheduleInputs,
  getTodayDateInputInTimezone,
  isValidTimezoneId,
  normalizeTimezoneId,
  resolveScheduledDateTime,
} from '../utils/dateTime.js';
import {
  buildStructuredRecipients,
  getUniqueRecipientEmails,
  mergeUploadedRecipients,
} from '../utils/recipientHelpers.js';

const MAX_RECIPIENT_UPLOAD_BYTES = 5 * 1024 * 1024; // 5 MB (server remains authoritative)
const MAX_CAMPAIGN_RECIPIENTS = 2000;
const ALLOWED_RECIPIENT_EXTENSIONS = ['.csv', '.xlsx'];

// SECTION 02: Component Definition, Lifecycle Generation & Local State

/**
 * Campaign creation and scheduling page.
 *
 * @param {object} props
 * @param {(payload: object) => Promise<void>} props.onCreateCampaign
 * @param {() => void} props.onCancel
 * @param {{name: string, size?: string}|null} props.resume
 * @param {boolean} [props.isSubmitting=false]
 * @param {'draft'|'now'|'schedule'} [props.initialDeliveryMode='draft']
 * @param {string} [props.initialScheduleDate]
 * @param {string} [props.initialScheduleTime]
 * @param {string} [props.initialScheduledTimezone]
 * @returns {JSX.Element}
 */
export function CampaignCreationPage({
  onCreateCampaign,
  onCancel,
  resume,
  isSubmitting = false,
  initialDeliveryMode = 'draft',
  initialScheduleDate,
  initialScheduleTime,
  initialScheduledTimezone,
}) {
  const [campaignName, setCampaignName] = useState('');
  const [recipients, setRecipients] = useState('');
  const [recipientRecords, setRecipientRecords] = useState({});
  const [attachResume, setAttachResume] = useState(false);
  const [uploadedFile, setUploadedFile] = useState(null);
  const [uploading, setUploading] = useState(false);

  // Delivery & scheduling state ('draft' | 'now' | 'schedule')
  const [deliveryMode, setDeliveryMode] = useState(initialDeliveryMode);
  const initialTimezone = useMemo(
    () =>
      initialScheduledTimezone && isValidTimezoneId(initialScheduledTimezone)
        ? normalizeTimezoneId(initialScheduledTimezone)
        : detectUserTimezone(),
    [initialScheduledTimezone]
  );
  const initialScheduleDefaults = useMemo(
    () => getDefaultScheduleInputs(initialTimezone),
    [initialTimezone]
  );
  const [scheduledTimezone, setScheduledTimezone] = useState(initialTimezone);
  const [scheduleDate, setScheduleDate] = useState(
    initialScheduleDate ?? initialScheduleDefaults.date
  );
  const [scheduleTime, setScheduleTime] = useState(
    initialScheduleTime ?? initialScheduleDefaults.time
  );
  const [formError, setFormError] = useState('');

  // Lifecycle generation & synchronous operation ownership refs:
  // - `recipientsSnapshotRef` keeps `recipients` text and `recipientRecords` metadata
  //   synchronized synchronously on every edit/merge so an asynchronous upload merges
  //   into the latest manual edits rather than a stale pre-upload render closure.
  // - `uploadLockRef` & `submitLockRef` prevent overlapping uploads, duplicate submits,
  //   and submitting while an upload is still in flight.
  const isMountedRef = useRef(true);
  const lifecycleGenRef = useRef(0);
  const uploadLockRef = useRef(null);
  const submitLockRef = useRef(null);
  const formRevisionRef = useRef(0);
  const recipientsSnapshotRef = useRef({
    text: '',
    records: {},
  });

  const isActiveGeneration = useCallback(
    (gen) => isMountedRef.current && lifecycleGenRef.current === gen,
    []
  );

  const syncUploadLock = useCallback((token, isLocked) => {
    if (!isLocked) {
      if (uploadLockRef.current && uploadLockRef.current.token === token) {
        uploadLockRef.current = null;
        if (isMountedRef.current) {
          setUploading(false);
        }
      }
      return;
    }
    if (uploadLockRef.current && uploadLockRef.current.token !== token) {
      return;
    }
    uploadLockRef.current = { token };
    if (isMountedRef.current) {
      setUploading(true);
    }
  }, []);

  useEffect(() => {
    lifecycleGenRef.current += 1;
    isMountedRef.current = true;
    if (!uploadLockRef.current) {
      setUploading(false);
    }
    return () => {
      isMountedRef.current = false;
      lifecycleGenRef.current += 1;
    };
  }, []);

  const handleRecipientsTextChange = (nextText) => {
    // Prune metadata entries for email addresses completely removed from the manual list
    // only when no upload is in flight, while keeping surviving structured records intact
    // so text and structured metadata stay consistent.
    const survivingKeys = new Set(
      getUniqueRecipientEmails(nextText).map((addr) => addr.toLowerCase())
    );
    const prevRecords = recipientsSnapshotRef.current.records;
    const syncedRecords = {};
    for (const [emailKey, rec] of Object.entries(prevRecords)) {
      if (survivingKeys.has(emailKey)) {
        syncedRecords[emailKey] = rec;
      }
    }
    recipientsSnapshotRef.current = {
      text: nextText,
      records: syncedRecords,
    };
    formRevisionRef.current += 1;
    setRecipients(nextText);
    setRecipientRecords(syncedRecords);
    if (formError) setFormError('');
  };

  // SECTION 03: Derived Values and Schedule Validation

  const timezoneOptions = useMemo(
    () => getAvailableTimezones(scheduledTimezone),
    [scheduledTimezone]
  );

  const uniqueEmails = getUniqueRecipientEmails(recipients);

  const schedulePreview =
    deliveryMode === 'schedule'
      ? resolveScheduledDateTime(scheduleDate, scheduleTime, scheduledTimezone)
      : null;

  const todayMinDate = useMemo(
    () => getTodayDateInputInTimezone(scheduledTimezone),
    [scheduledTimezone]
  );

  // SECTION 04: Event Handlers

  /**
   * Upload a .csv or .xlsx recipient spreadsheet, merge structured metadata
   * non-destructively with the latest manual textarea entries, and reset the file input.
   */
  const handleFileUpload = async (e) => {
    const target = e?.target;
    const file = target?.files?.[0];
    if (!file) {
      return;
    }

    if (uploadLockRef.current || submitLockRef.current || isSubmitting) {
      if (target && 'value' in target) {
        target.value = '';
      }
      return;
    }

    formRevisionRef.current += 1;
    setFormError('');
    const lowerName = (file.name || '').trim().toLowerCase();
    if (lowerName.endsWith('.xls')) {
      setUploadedFile(null);
      setFormError(
        'Legacy .xls files are not supported. Please save your spreadsheet as .xlsx or .csv.'
      );
      if (target && 'value' in target) target.value = '';
      return;
    }
    if (!ALLOWED_RECIPIENT_EXTENSIONS.some((ext) => lowerName.endsWith(ext))) {
      setUploadedFile(null);
      setFormError('Unsupported file type. Please upload a .csv or .xlsx spreadsheet.');
      if (target && 'value' in target) target.value = '';
      return;
    }
    if (typeof file.size === 'number' && file.size > MAX_RECIPIENT_UPLOAD_BYTES) {
      setUploadedFile(null);
      setFormError('Recipient file exceeds the 5 MB upload limit.');
      if (target && 'value' in target) target.value = '';
      return;
    }

    const opGen = lifecycleGenRef.current;
    const startFormRevision = formRevisionRef.current;
    const lockToken = Symbol('recipient-upload');
    syncUploadLock(lockToken, true);
    setUploadedFile(file);

    const formData = new FormData();
    formData.append('file', file);

    try {
      const data = await apiRequest('/recipients/upload', {
        method: 'POST',
        body: formData,
      });

      if (!isActiveGeneration(opGen)) {
        return;
      }

      // Merge into the LATEST recipient text & records snapshot so manual edits typed
      // while the upload request was in flight are preserved without loss or duplication.
      const latestSnap = recipientsSnapshotRef.current;
      const { nextRecords, mergedText } = mergeUploadedRecipients(
        latestSnap.text,
        latestSnap.records,
        data?.recipients
      );

      recipientsSnapshotRef.current = {
        text: mergedText,
        records: nextRecords,
      };
      setRecipientRecords(nextRecords);
      setRecipients(mergedText);

      if (data?.warning) {
        setFormError(data.warning);
        alert(`Successfully loaded ${data.count} recipients from file.\n\n${data.warning}`);
      } else {
        alert(`Successfully loaded ${data?.count ?? 0} recipients from file`);
      }
    } catch (error) {
      console.error('Error uploading file:', error);
      if (!isActiveGeneration(opGen)) {
        return;
      }
      setUploadedFile(null);
      const msg = error.status ? error.message : 'Failed to parse file';
      // Do not clobber a newer validation message if the user modified the form after upload start,
      // unless no newer validation error was set.
      if (formRevisionRef.current === startFormRevision) {
        setFormError(msg);
      } else {
        setFormError((prev) => prev || msg);
      }
      alert(error.status ? `Error: ${error.message}` : 'Failed to parse file');
    } finally {
      syncUploadLock(lockToken, false);
      if (target && 'value' in target) {
        target.value = '';
      }
    }
  };

  /**
   * Switch between 'draft', 'now', and 'schedule' delivery modes, populating
   * default schedule inputs if none were present yet.
   */
  const handleSelectDeliveryMode = (nextMode) => {
    formRevisionRef.current += 1;
    setFormError('');
    if (nextMode === 'schedule' && (!scheduleDate || !scheduleTime)) {
      const defaults = getDefaultScheduleInputs(scheduledTimezone);
      setScheduleDate(defaults.date);
      setScheduleTime(defaults.time);
    }
    setDeliveryMode(nextMode);
  };

  /**
   * Re-validate form fields against current wall-clock time (`Date.now()`) right
   * before submission so a schedule selected minutes earlier cannot slip into the past.
   */
  const handleCreate = async () => {
    // Block duplicate clicks or submissions while a recipient spreadsheet upload is still running.
    if (isSubmitting || uploading || uploadLockRef.current || submitLockRef.current) {
      return;
    }

    formRevisionRef.current += 1;
    setFormError('');
    const trimmedName = campaignName.trim();
    if (!trimmedName) {
      setFormError('Campaign name is required.');
      return;
    }

    // Read authoritative snapshot so synchronous edits before re-render are never missed.
    const latestSnap = recipientsSnapshotRef.current;
    const currentUniqueEmails = getUniqueRecipientEmails(latestSnap.text);
    if (currentUniqueEmails.length === 0) {
      setFormError('At least one valid recipient email is required.');
      return;
    }
    if (currentUniqueEmails.length > MAX_CAMPAIGN_RECIPIENTS) {
      setFormError(
        `A campaign can contain at most ${MAX_CAMPAIGN_RECIPIENTS} unique recipients (${currentUniqueEmails.length} currently entered).`
      );
      return;
    }

    const structuredRecipients = buildStructuredRecipients(
      currentUniqueEmails,
      latestSnap.records
    );

    const payload = {
      name: trimmedName,
      recipients: structuredRecipients,
      attachResume,
    };

    if (deliveryMode === 'schedule') {
      const freshValidation = resolveScheduledDateTime(
        scheduleDate,
        scheduleTime,
        scheduledTimezone,
        Date.now()
      );
      if (!freshValidation.valid) {
        setFormError(freshValidation.error);
        return;
      }
      payload.scheduledAt = freshValidation.scheduledAt;
      payload.scheduledTimezone = freshValidation.scheduledTimezone;
    } else if (deliveryMode === 'now') {
      if (attachResume && !resume) {
        setFormError(
          'Attach Resume is enabled, but no PDF resume is currently uploaded. Please upload a PDF in Profile & Resume or uncheck Attach Resume.'
        );
        return;
      }
      payload.sendImmediately = true;
    }

    const opGen = lifecycleGenRef.current;
    const startFormRevision = formRevisionRef.current;
    const submitToken = Symbol('campaign-submit');
    submitLockRef.current = { token: submitToken };

    try {
      await onCreateCampaign(payload);
    } catch (err) {
      if (isActiveGeneration(opGen) && formRevisionRef.current === startFormRevision) {
        setFormError(err?.message || 'Failed to create campaign.');
      }
    } finally {
      if (submitLockRef.current && submitLockRef.current.token === submitToken) {
        submitLockRef.current = null;
      }
    }
  };

  const isSubmitDisabled =
    isSubmitting ||
    uploading ||
    !campaignName.trim() ||
    uniqueEmails.length === 0 ||
    (deliveryMode === 'schedule' && (!schedulePreview || !schedulePreview.valid));

  const primaryButtonLabel = isSubmitting
    ? deliveryMode === 'schedule'
      ? 'Scheduling...'
      : deliveryMode === 'now'
        ? 'Sending...'
        : 'Creating...'
    : deliveryMode === 'schedule'
      ? 'Schedule Campaign'
      : deliveryMode === 'now'
        ? 'Send Now'
        : 'Create Draft';

  // SECTION 05: UI Rendering

  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-4xl mx-auto">
        <h1 className="text-3xl font-normal text-gray-900 mb-8">Create New Campaign</h1>

        <div className="bg-white border border-gray-200 rounded-lg p-6 space-y-6">
          {formError && (
            <div className="bg-red-50 border border-red-200 rounded-lg p-4 text-sm text-red-700 flex items-start gap-3">
              <AlertCircle className="w-5 h-5 text-red-600 flex-shrink-0 mt-0.5" />
              <span>{formError}</span>
            </div>
          )}

          {/* Campaign Name */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-2">
              Campaign Name
            </label>
            <input
              type="text"
              value={campaignName}
              onChange={(e) => {
                formRevisionRef.current += 1;
                setCampaignName(e.target.value);
                if (formError) setFormError('');
              }}
              placeholder="e.g., Summer 2025 Internship Outreach"
              className="w-full border border-gray-300 rounded px-3 py-2 outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>

          {/* Upload Recipients */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-2">
              Upload Recipients (Excel/CSV)
            </label>
            <div className="border-2 border-dashed border-gray-300 rounded-lg p-6 text-center">
              <Upload className="w-10 h-10 text-gray-400 mx-auto mb-3" />
              <p className="text-gray-600 mb-3">Upload Excel or CSV with email addresses</p>
              <label className="inline-block">
                <input
                  type="file"
                  accept=".xlsx,.csv"
                  onChange={handleFileUpload}
                  disabled={uploading || isSubmitting}
                  className="hidden"
                />
                <span className="bg-blue-600 hover:bg-blue-700 text-white px-4 py-2 rounded cursor-pointer inline-block text-sm">
                  Choose File
                </span>
              </label>
              {uploading && (
                <p className="text-sm text-blue-600 mt-2">Uploading and parsing...</p>
              )}
              {uploadedFile && !uploading && (
                <p className="text-sm text-green-600 mt-2">✓ {uploadedFile.name} uploaded</p>
              )}
            </div>
          </div>

          {/* Recipients List */}
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-2">
              Recipients (one per line)
            </label>
            <textarea
              value={recipients}
              onChange={(e) => handleRecipientsTextChange(e.target.value)}
              placeholder="john@google.com&#10;sarah@microsoft.com"
              className="w-full h-32 border border-gray-300 rounded px-3 py-2 outline-none focus:ring-2 focus:ring-blue-500 font-mono text-sm"
            />
            <p className="text-sm text-gray-500 mt-1">{uniqueEmails.length} recipients</p>
          </div>

          {/* Resume Attachment Option */}
          <div className="border border-gray-200 rounded-lg p-4">
            <div className="flex items-start gap-3">
              <input
                type="checkbox"
                checked={attachResume}
                onChange={(e) => {
                  formRevisionRef.current += 1;
                  setAttachResume(e.target.checked);
                  if (formError) setFormError('');
                }}
                className="mt-1"
              />
              <div>
                <p className="font-medium text-gray-900">Attach Resume as PDF</p>
                <p className="text-sm text-gray-500 mt-1">
                  When enabled, your active PDF resume will be attached to each email. When
                  disabled, emails will be sent without a resume attachment.
                </p>
                {attachResume && !resume && (
                  <p className="text-sm text-amber-600 mt-2">
                    No resume is currently uploaded. Upload a PDF in Profile &amp; Resume before
                    sending this campaign.
                  </p>
                )}
              </div>
            </div>
          </div>

          {/* Delivery Option: Save as Draft / Send Now / Schedule for Later */}
          <div className="border border-gray-200 rounded-lg p-4 space-y-4">
            <div>
              <label className="block text-sm font-medium text-gray-900 mb-2">
                Delivery Option
              </label>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <button
                  type="button"
                  onClick={() => handleSelectDeliveryMode('draft')}
                  className={`p-3 rounded-lg border text-left transition-colors ${
                    deliveryMode === 'draft'
                      ? 'border-blue-600 bg-blue-50 text-blue-900'
                      : 'border-gray-200 hover:bg-gray-50 text-gray-700'
                  }`}
                >
                  <div className="flex items-center gap-2 font-medium text-sm">
                    <FileText className="w-4 h-4 text-blue-600" />
                    Save as Draft
                  </div>
                  <p className="text-xs text-gray-500 mt-1">
                    Save now and trigger sending manually later.
                  </p>
                </button>

                <button
                  type="button"
                  onClick={() => handleSelectDeliveryMode('now')}
                  className={`p-3 rounded-lg border text-left transition-colors ${
                    deliveryMode === 'now'
                      ? 'border-green-600 bg-green-50 text-green-900'
                      : 'border-gray-200 hover:bg-gray-50 text-gray-700'
                  }`}
                >
                  <div className="flex items-center gap-2 font-medium text-sm">
                    <Send className="w-4 h-4 text-green-600" />
                    Send Now
                  </div>
                  <p className="text-xs text-gray-500 mt-1">
                    Create and start sending emails immediately.
                  </p>
                </button>

                <button
                  type="button"
                  onClick={() => handleSelectDeliveryMode('schedule')}
                  className={`p-3 rounded-lg border text-left transition-colors ${
                    deliveryMode === 'schedule'
                      ? 'border-indigo-600 bg-indigo-50 text-indigo-900'
                      : 'border-gray-200 hover:bg-gray-50 text-gray-700'
                  }`}
                >
                  <div className="flex items-center gap-2 font-medium text-sm">
                    <Clock className="w-4 h-4 text-indigo-600" />
                    Schedule for Later
                  </div>
                  <p className="text-xs text-gray-500 mt-1">
                    Backend sends automatically at your chosen time.
                  </p>
                </button>
              </div>
            </div>

            {deliveryMode === 'schedule' && (
              <div className="pt-2 border-t border-gray-200 space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                  <div>
                    <label className="block text-sm font-medium text-gray-700 mb-1">
                      Scheduled Date
                    </label>
                    <input
                      type="date"
                      value={scheduleDate}
                      min={todayMinDate}
                      onChange={(e) => {
                        formRevisionRef.current += 1;
                        setScheduleDate(e.target.value);
                        if (formError) setFormError('');
                      }}
                      className="w-full border border-gray-300 rounded px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>

                  <div>
                    <label className="block text-sm font-medium text-gray-700 mb-1">
                      Scheduled Time
                    </label>
                    <input
                      type="time"
                      value={scheduleTime}
                      onChange={(e) => {
                        formRevisionRef.current += 1;
                        setScheduleTime(e.target.value);
                        if (formError) setFormError('');
                      }}
                      className="w-full border border-gray-300 rounded px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>

                  <div>
                    <label className="block text-sm font-medium text-gray-700 mb-1">
                      Timezone
                    </label>
                    <select
                      value={scheduledTimezone}
                      onChange={(e) => {
                        formRevisionRef.current += 1;
                        setScheduledTimezone(e.target.value);
                        if (formError) setFormError('');
                      }}
                      className="w-full border border-gray-300 rounded px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-indigo-500 bg-white"
                    >
                      {timezoneOptions.map((tz) => (
                        <option key={tz} value={tz}>
                          {tz}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {schedulePreview && !schedulePreview.valid ? (
                  <div className="bg-amber-50 border border-amber-200 rounded p-3 text-sm text-amber-800 flex items-center gap-2">
                    <AlertCircle className="w-4 h-4 flex-shrink-0 text-amber-600" />
                    <span>{schedulePreview.error}</span>
                  </div>
                ) : schedulePreview && schedulePreview.valid ? (
                  <div className="bg-indigo-50 border border-indigo-200 rounded-lg p-4 text-sm text-indigo-950 space-y-2">
                    <p className="font-semibold text-indigo-900 flex items-center gap-2">
                      <Clock className="w-4 h-4 text-indigo-600" />
                      Review Before Scheduling
                    </p>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-y-1 gap-x-6 text-sm">
                      <p>
                        <span className="text-indigo-700">Campaign:</span>{' '}
                        <span className="font-medium">
                          {campaignName.trim() || 'Untitled campaign'}
                        </span>
                      </p>
                      <p>
                        <span className="text-indigo-700">Recipients:</span>{' '}
                        <span className="font-medium">{uniqueEmails.length}</span>
                      </p>
                      <p>
                        <span className="text-indigo-700">Scheduled Send:</span>{' '}
                        <span className="font-medium">
                          {schedulePreview.dateLabel} at {schedulePreview.timeLabel}
                        </span>
                      </p>
                      <p>
                        <span className="text-indigo-700">Timezone:</span>{' '}
                        <span className="font-medium">{schedulePreview.scheduledTimezone}</span>{' '}
                        <span className="text-xs text-indigo-600">({schedulePreview.utcIso})</span>
                      </p>
                      <p className="sm:col-span-2">
                        <span className="text-indigo-700">Resume Attachment:</span>{' '}
                        <span className="font-medium">
                          {attachResume
                            ? resume
                              ? `Enabled (${resume.name})`
                              : 'Enabled (upload PDF before scheduled time)'
                            : 'Not attached'}
                        </span>
                      </p>
                    </div>
                  </div>
                ) : null}
              </div>
            )}
          </div>

          {/* Action Buttons */}
          <div className="flex gap-3 pt-4">
            <button
              onClick={handleCreate}
              disabled={isSubmitDisabled}
              className={`${
                deliveryMode === 'now'
                  ? 'bg-green-600 hover:bg-green-700'
                  : deliveryMode === 'schedule'
                    ? 'bg-indigo-600 hover:bg-indigo-700'
                    : 'bg-blue-600 hover:bg-blue-700'
              } disabled:bg-gray-300 text-white px-6 py-2 rounded font-medium`}
            >
              {primaryButtonLabel}
            </button>
            <button
              onClick={onCancel}
              disabled={isSubmitting}
              className="border border-gray-300 hover:bg-gray-50 disabled:opacity-50 px-6 py-2 rounded"
            >
              Cancel
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export default CampaignCreationPage;
