import React, { useState, useEffect } from 'react';
import {
  Users, Mail, Plus, X, Upload, ChevronRight, LayoutDashboard,
  Settings, User, Send, FileText, Search, BarChart3, Download,
  Play, Pause, Trash2, Check, Edit, AlertCircle, Eye, Star, Minimize2,
  RefreshCw, MoreVertical, ChevronLeft, ArrowLeft, Clock,
  MousePointer, MessageSquare, Reply, Forward, Archive, Menu, Paperclip
} from 'lucide-react';

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '');

const CSRF_HEADER = 'X-MailCo-Token';
const STATE_CHANGING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);
let sessionTokenPromise = null;

// Fetch (once) and cache the backend's per-process CSRF token. Failures reset the cache so
// a later request can retry; the target request then proceeds and surfaces the server error.
function ensureSessionToken(forceRefresh = false) {
  if (forceRefresh) sessionTokenPromise = null;
  if (!sessionTokenPromise) {
    sessionTokenPromise = apiRequest('/session', { method: 'GET', _skipCsrf: true })
      .then((data) => (data && typeof data === 'object' ? data.token || null : null))
      .catch(() => null)
      .then((token) => {
        if (!token) sessionTokenPromise = null;
        return token;
      });
  }
  return sessionTokenPromise;
}

async function apiRequest(endpoint, options = {}) {
  const normalizedPath = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
  const url = `${API_BASE_URL}${normalizedPath}`;
  const { _skipCsrf, _csrfRetried, ...fetchOptions } = options;
  options = fetchOptions;
  const method = (options.method || 'GET').toUpperCase();
  const needsCsrf = !_skipCsrf && STATE_CHANGING_METHODS.has(method);

  const headers = { ...(options.headers || {}) };
  if (needsCsrf) {
    const token = await ensureSessionToken(Boolean(_csrfRetried));
    if (token) headers[CSRF_HEADER] = token;
  }
  let body = options.body;

  if (
    body &&
    typeof body === 'object' &&
    !(body instanceof FormData) &&
    !(body instanceof Blob) &&
    !(body instanceof URLSearchParams)
  ) {
    if (!headers['Content-Type'] && !headers['content-type']) {
      headers['Content-Type'] = 'application/json';
    }
    body = JSON.stringify(body);
  }

  const response = await fetch(url, {
    ...options,
    headers,
    body,
  });

  const contentType = response.headers.get('content-type') || '';
  const rawText = await response.text();
  let data = null;

  if (rawText) {
    if (contentType.includes('application/json')) {
      try {
        data = JSON.parse(rawText);
      } catch {
        data = null;
      }
    } else {
      try {
        data = JSON.parse(rawText);
      } catch {
        data = rawText;
      }
    }
  }

  // Backend restarts rotate the token: refresh it and retry the request once.
  if (response.status === 403 && needsCsrf && !_csrfRetried) {
    return apiRequest(endpoint, { ...options, _csrfRetried: true });
  }

  if (!response.ok) {
    const serverMessage =
      (data && typeof data === 'object' && (data.error || data.message)) ||
      (typeof data === 'string' && !data.trim().startsWith('<') ? data.trim() : '') ||
      `Request failed (${response.status}${response.statusText ? ` ${response.statusText}` : ''})`;

    const error = new Error(serverMessage);
    error.status = response.status;
    error.statusText = response.statusText;
    error.data = data;
    throw error;
  }

  return data;
}

// Profile/Resume Page
function ProfilePage({ resume, resumeLoading, onResumeUpload, onResumeRemove }) {
  const uploadedDateLabel = resume?.uploadedAt
    ? new Date(resume.uploadedAt).toLocaleDateString()
    : '';

  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-4xl mx-auto">
        <h1 className="text-3xl font-normal text-gray-900 mb-8">Profile & Resume</h1>

        {/* Resume Upload Section */}
        <div className="bg-white border border-gray-200 rounded-lg p-6 mb-6">
          <h2 className="text-xl font-medium text-gray-900 mb-4">Resume</h2>

          {!resume ? (
            <div className="border-2 border-dashed border-gray-300 rounded-lg p-8 text-center">
              <Upload className="w-12 h-12 text-gray-400 mx-auto mb-4" />
              <p className="text-gray-600 mb-4">Upload your resume (PDF only)</p>
              {resumeLoading ? (
                <p className="text-blue-600">Uploading resume...</p>
              ) : (
                <label className="inline-block">
                  <input
                    type="file"
                    accept=".pdf,application/pdf"
                    onChange={onResumeUpload}
                    className="hidden"
                    disabled={resumeLoading}
                  />
                  <span className="bg-blue-600 hover:bg-blue-700 text-white px-6 py-2 rounded cursor-pointer inline-block">
                    Choose File
                  </span>
                </label>
              )}
            </div>
          ) : (
            <div className="border border-gray-200 rounded-lg p-4">
              <div className="flex items-center justify-between mb-4">
                <div className="flex items-center gap-3">
                  <FileText className="w-8 h-8 text-red-600" />
                  <div>
                    <p className="font-medium text-gray-900">{resume.name}</p>
                    <p className="text-sm text-gray-500">
                      {resume.size}
                      {uploadedDateLabel ? ` • Uploaded ${uploadedDateLabel}` : ''}
                    </p>
                  </div>
                </div>
                <div className="flex gap-2">
                  <label className="p-2 hover:bg-blue-50 text-blue-600 rounded flex items-center gap-2 cursor-pointer">
                    <input
                      type="file"
                      accept=".pdf,application/pdf"
                      onChange={onResumeUpload}
                      className="hidden"
                      disabled={resumeLoading}
                    />
                    <Upload className="w-4 h-4" />
                    {resumeLoading ? 'Uploading...' : 'Replace'}
                  </label>
                  <button
                    onClick={onResumeRemove}
                    disabled={resumeLoading}
                    className="p-2 hover:bg-red-50 text-red-600 rounded flex items-center gap-2 disabled:opacity-50"
                  >
                    <Trash2 className="w-4 h-4" />
                    Remove
                  </button>
                </div>
              </div>

              <div className="bg-green-50 border border-green-200 rounded p-4 text-sm text-green-800 flex items-start gap-3">
                <div className="bg-green-100 p-1 rounded-full mt-0.5">
                  <Check className="w-4 h-4 text-green-600" />
                </div>
                <div>
                  <p className="font-semibold">Ready to Attach</p>
                  <p>This resume will be attached when "Attach Resume as PDF" is enabled on a campaign.</p>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// ============================================================================
// Campaign Scheduling, Timezone & Status Helpers
// ============================================================================

const LEGACY_TIMEZONE_ALIASES = {
  'Asia/Calcutta': 'Asia/Kolkata',
};

const PREFERRED_TIMEZONES = [
  'UTC',
  'Asia/Kolkata',
  'America/New_York',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
  'Europe/London',
  'Europe/Berlin',
  'Europe/Paris',
  'Asia/Dubai',
  'Asia/Singapore',
  'Asia/Tokyo',
  'Australia/Sydney',
];

export function normalizeTimezoneId(tz) {
  if (!tz || typeof tz !== 'string') return 'UTC';
  const trimmed = tz.trim();
  if (!trimmed) return 'UTC';
  if (trimmed.toUpperCase() === 'UTC') return 'UTC';
  return LEGACY_TIMEZONE_ALIASES[trimmed] || trimmed;
}

export function isValidTimezoneId(tz) {
  if (!tz || typeof tz !== 'string') return false;
  const normalized = normalizeTimezoneId(tz);
  if (!normalized || normalized.startsWith('/') || normalized.includes('..') || normalized.includes('\\')) {
    return false;
  }
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: normalized });
    return true;
  } catch {
    return false;
  }
}

export function detectUserTimezone() {
  try {
    const raw = Intl.DateTimeFormat().resolvedOptions().timeZone;
    const normalized = normalizeTimezoneId(raw);
    return isValidTimezoneId(normalized) ? normalized : 'UTC';
  } catch {
    return 'UTC';
  }
}

export function getAvailableTimezones(currentTz) {
  const seen = new Set();
  const list = [];
  const addZone = (z) => {
    const norm = normalizeTimezoneId(z);
    if (norm && !seen.has(norm) && isValidTimezoneId(norm)) {
      seen.add(norm);
      list.push(norm);
    }
  };

  if (currentTz) addZone(currentTz);
  addZone(detectUserTimezone());
  PREFERRED_TIMEZONES.forEach(addZone);

  if (typeof Intl !== 'undefined' && typeof Intl.supportedValuesOf === 'function') {
    try {
      Intl.supportedValuesOf('timeZone').forEach(addZone);
    } catch {
      // Ignore environments without supportedValuesOf('timeZone')
    }
  }

  return list;
}

function getWallPartsInTimezone(epochMs, timeZone) {
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  });

  const partsMap = {};
  formatter.formatToParts(new Date(epochMs)).forEach((part) => {
    if (part.type !== 'literal') {
      partsMap[part.type] = Number(part.value);
    }
  });

  const hour = partsMap.hour === 24 ? 0 : partsMap.hour;
  return {
    year: partsMap.year,
    month: partsMap.month,
    day: partsMap.day,
    hour,
    minute: partsMap.minute,
    second: partsMap.second,
    asUtcMs: Date.UTC(
      partsMap.year,
      partsMap.month - 1,
      partsMap.day,
      hour,
      partsMap.minute,
      partsMap.second
    ),
  };
}

function pad2(num) {
  return String(num).padStart(2, '0');
}

export function getDefaultScheduleInputs(timeZone, nowMs = Date.now()) {
  const safeTz = isValidTimezoneId(timeZone) ? normalizeTimezoneId(timeZone) : 'UTC';
  // Default to 1 hour ahead, rounded up to the next 15-minute mark
  const futureMs = nowMs + 60 * 60 * 1000;
  const roundedMs = Math.ceil(futureMs / (15 * 60 * 1000)) * (15 * 60 * 1000);
  const parts = getWallPartsInTimezone(roundedMs, safeTz);
  return {
    date: `${parts.year}-${pad2(parts.month)}-${pad2(parts.day)}`,
    time: `${pad2(parts.hour)}:${pad2(parts.minute)}`,
  };
}

export function resolveScheduledDateTime(dateStr, timeStr, timeZone, nowMs = Date.now()) {
  if (!dateStr || typeof dateStr !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(dateStr.trim())) {
    return { valid: false, error: 'Please select a valid date (YYYY-MM-DD).' };
  }
  if (!timeStr || typeof timeStr !== 'string' || !/^\d{2}:\d{2}(:\d{2})?$/.test(timeStr.trim())) {
    return { valid: false, error: 'Please select a valid time (HH:MM).' };
  }

  const normalizedTz = normalizeTimezoneId(timeZone);
  if (!isValidTimezoneId(normalizedTz)) {
    return { valid: false, error: 'Please select a valid timezone.' };
  }

  const [year, month, day] = dateStr.trim().split('-').map(Number);
  const timeParts = timeStr.trim().split(':').map(Number);
  const hour = timeParts[0];
  const minute = timeParts[1];
  const second = timeParts[2] || 0;

  if (
    month < 1 || month > 12 ||
    day < 1 || day > 31 ||
    hour < 0 || hour > 23 ||
    minute < 0 || minute > 59 ||
    second < 0 || second > 59
  ) {
    return { valid: false, error: 'Selected date or time values are out of range.' };
  }

  // Verify calendar date validity (e.g., reject Feb 30 / Feb 31)
  const calendarCheck = new Date(Date.UTC(year, month - 1, day));
  if (
    calendarCheck.getUTCFullYear() !== year ||
    calendarCheck.getUTCMonth() !== month - 1 ||
    calendarCheck.getUTCDate() !== day
  ) {
    return { valid: false, error: 'Selected calendar date is invalid.' };
  }

  const targetWallAsUtcMs = Date.UTC(year, month - 1, day, hour, minute, second);

  // Two-pass timezone offset resolution to accurately handle DST boundaries
  const offsetPass1 = getWallPartsInTimezone(targetWallAsUtcMs, normalizedTz).asUtcMs - targetWallAsUtcMs;
  const candidateUtcMs = targetWallAsUtcMs - offsetPass1;
  const offsetPass2 = getWallPartsInTimezone(candidateUtcMs, normalizedTz).asUtcMs - candidateUtcMs;
  const resolvedUtcMs = targetWallAsUtcMs - offsetPass2;

  const roundTrip = getWallPartsInTimezone(resolvedUtcMs, normalizedTz);
  if (
    roundTrip.year !== year ||
    roundTrip.month !== month ||
    roundTrip.day !== day ||
    roundTrip.hour !== hour ||
    roundTrip.minute !== minute
  ) {
    return {
      valid: false,
      error: 'Selected local time falls in a daylight-saving transition gap. Please pick another time.',
    };
  }

  if (resolvedUtcMs <= nowMs) {
    return { valid: false, error: 'Scheduled date and time must be in the future.' };
  }

  const offsetMinutes = Math.round((roundTrip.asUtcMs - resolvedUtcMs) / 60000);
  let offsetSuffix = 'Z';
  if (normalizedTz !== 'UTC' || offsetMinutes !== 0) {
    const sign = offsetMinutes >= 0 ? '+' : '-';
    const absMins = Math.abs(offsetMinutes);
    const offH = pad2(Math.floor(absMins / 60));
    const offM = pad2(absMins % 60);
    offsetSuffix = `${sign}${offH}:${offM}`;
  }

  const scheduledAt = `${year}-${pad2(month)}-${pad2(day)}T${pad2(hour)}:${pad2(minute)}:${pad2(second)}${offsetSuffix}`;
  const utcIso = new Date(resolvedUtcMs).toISOString().replace('.000Z', 'Z');

  const dateFormatter = new Intl.DateTimeFormat('en-US', {
    timeZone: normalizedTz,
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
  const timeFormatter = new Intl.DateTimeFormat('en-US', {
    timeZone: normalizedTz,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });

  const resolvedDateObj = new Date(resolvedUtcMs);
  return {
    valid: true,
    scheduledAt,
    scheduledTimezone: normalizedTz,
    utcIso,
    utcMs: resolvedUtcMs,
    dateLabel: dateFormatter.format(resolvedDateObj),
    timeLabel: timeFormatter.format(resolvedDateObj),
  };
}

export function formatCampaignSchedule(scheduledAt, scheduledTimezone) {
  if (!scheduledAt) return null;
  const parsed = new Date(scheduledAt);
  if (Number.isNaN(parsed.getTime())) {
    return {
      dateLabel: String(scheduledAt),
      timeLabel: '',
      timezoneLabel: scheduledTimezone || 'UTC',
      utcIso: String(scheduledAt),
    };
  }

  const displayTz = isValidTimezoneId(scheduledTimezone)
    ? normalizeTimezoneId(scheduledTimezone)
    : 'UTC';

  const dateLabel = new Intl.DateTimeFormat('en-US', {
    timeZone: displayTz,
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  }).format(parsed);

  const timeLabel = new Intl.DateTimeFormat('en-US', {
    timeZone: displayTz,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  }).format(parsed);

  return {
    dateLabel,
    timeLabel,
    timezoneLabel: scheduledTimezone || displayTz,
    utcIso: parsed.toISOString().replace('.000Z', 'Z'),
  };
}

export function getCampaignStatusMeta(campaign) {
  const rawStatus = (campaign?.status || 'draft').toLowerCase();
  if (rawStatus === 'scheduled') {
    return { label: 'Scheduled', badgeClass: 'bg-indigo-100 text-indigo-800' };
  }
  if (rawStatus === 'sending' || rawStatus === 'active') {
    if (campaign?.cancelRequested) {
      return { label: 'Sending (Stopping...)', badgeClass: 'bg-amber-100 text-amber-800' };
    }
    return { label: 'Sending', badgeClass: 'bg-blue-100 text-blue-700' };
  }
  if (rawStatus === 'completed') {
    if (campaign?.partialFailure) {
      return { label: 'Completed (Partial)', badgeClass: 'bg-amber-100 text-amber-800' };
    }
    return { label: 'Completed', badgeClass: 'bg-green-100 text-green-700' };
  }
  if (rawStatus === 'failed') {
    return { label: 'Failed', badgeClass: 'bg-red-100 text-red-700' };
  }
  if (rawStatus === 'cancelled') {
    return { label: 'Cancelled', badgeClass: 'bg-gray-200 text-gray-700' };
  }
  return { label: 'Draft', badgeClass: 'bg-gray-100 text-gray-700' };
}

export function getRecipientDeliveryMeta(deliveryRecord, campaignStatus) {
  const deliveryStatus = (deliveryRecord?.status || '').toLowerCase();
  if (deliveryStatus === 'sent') {
    return { status: 'sent', label: 'Sent', badgeClass: 'bg-green-100 text-green-700' };
  }
  if (deliveryStatus === 'failed') {
    return { status: 'failed', label: 'Failed', badgeClass: 'bg-red-100 text-red-700' };
  }
  const normalizedCampaignStatus = (campaignStatus || 'draft').toLowerCase();
  if (normalizedCampaignStatus === 'failed') {
    return { status: 'not_sent', label: 'Not Sent', badgeClass: 'bg-gray-200 text-gray-700' };
  }
  if (normalizedCampaignStatus === 'cancelled') {
    return { status: 'cancelled', label: 'Not Sent (Cancelled)', badgeClass: 'bg-gray-200 text-gray-700' };
  }
  return { status: 'pending', label: 'Pending', badgeClass: 'bg-gray-100 text-gray-600' };
}

export function buildCampaignSnapshotMap(campaigns) {
  const snap = new Map();
  if (!Array.isArray(campaigns)) return snap;
  campaigns.forEach((c) => {
    if (c && c.id !== undefined && c.id !== null) {
      snap.set(c.id, {
        status: (c.status || 'draft').toLowerCase(),
        sentCount: Number(c.stats?.sent ?? 0),
      });
    }
  });
  return snap;
}

export function shouldRefreshEmailsOnCampaignUpdate(prevSnapshotMap, nextCampaigns) {
  if (!(prevSnapshotMap instanceof Map) || !Array.isArray(nextCampaigns)) {
    return false;
  }
  for (const c of nextCampaigns) {
    if (!c || c.id === undefined || c.id === null) continue;
    const nextStatus = (c.status || 'draft').toLowerCase();
    const nextSent = Number(c.stats?.sent ?? 0);
    const prev = prevSnapshotMap.get(c.id);
    if (!prev) {
      if (nextStatus === 'completed' || nextSent > 0) {
        return true;
      }
      continue;
    }
    const wasActive = prev.status === 'scheduled' || prev.status === 'sending';
    if (wasActive && nextStatus === 'completed') {
      return true;
    }
    if (nextSent > prev.sentCount) {
      return true;
    }
  }
  return false;
}

export function createCampaignRefreshController({
  fetchCampaigns,
  onApply,
  onLoadingChange = () => {},
  onError = () => {},
  isMounted = () => true,
}) {
  let epoch = 0;
  let activeRunnerPromise = null;
  let queuedRequest = null;

  const invalidate = () => {
    epoch += 1;
    return epoch;
  };

  const runLoop = async (initialSilent) => {
    let currentSilent = initialSilent;
    let loadingActive = false;

    try {
      while (isMounted()) {
        if (!currentSilent && !loadingActive) {
          loadingActive = true;
          onLoadingChange(true);
        }

        const requestEpoch = epoch;
        try {
          const data = await fetchCampaigns();
          if (!isMounted()) {
            break;
          }
          if (requestEpoch === epoch && Array.isArray(data)) {
            onApply(data);
          }
        } catch (err) {
          if (isMounted()) {
            onError(err);
          }
        }

        if (!queuedRequest || !isMounted()) {
          break;
        }

        const nextReq = queuedRequest;
        queuedRequest = null;
        if (currentSilent && !nextReq.silent && !loadingActive) {
          loadingActive = true;
          onLoadingChange(true);
        }
        currentSilent = nextReq.silent;
      }
    } finally {
      activeRunnerPromise = null;
      queuedRequest = null;
      if (loadingActive && isMounted()) {
        onLoadingChange(false);
      }
    }
  };

  const refresh = ({ silent = false, force = false } = {}) => {
    if (!isMounted()) {
      return Promise.resolve();
    }

    if (activeRunnerPromise) {
      if (force) {
        queuedRequest = {
          silent: queuedRequest ? Boolean(queuedRequest.silent && silent) : Boolean(silent),
        };
      }
      return activeRunnerPromise;
    }

    activeRunnerPromise = runLoop(Boolean(silent));
    return activeRunnerPromise;
  };

  return {
    refresh,
    invalidate,
    isInFlight: () => activeRunnerPromise !== null,
  };
}

export async function executeCancelCampaignAction({
  campaign,
  currentActionType,
  confirmFn,
  requestFn,
  invalidateRefresh,
  applyCampaignUpdate,
  setAction,
  setNotice,
  refreshCampaigns,
}) {
  if (!campaign || campaign.id === undefined || currentActionType) {
    return { executed: false };
  }

  const isSending = campaign.status === 'sending';
  const confirmPrompt = isSending
    ? `"${campaign.name}" is currently sending. Request cancellation? Already-sent emails cannot be recalled, and sending will stop before the next recipient.`
    : `Are you sure you want to cancel the scheduled campaign "${campaign.name}"? No emails will be sent.`;

  if (!confirmFn(confirmPrompt)) {
    return { executed: false, declined: true };
  }

  setAction({ id: campaign.id, type: 'cancelling' });
  setNotice(null);

  try {
    const result = await requestFn(`/campaigns/${campaign.id}/cancel`, {
      method: 'POST',
    });

    invalidateRefresh();

    if (result && result.campaign) {
      applyCampaignUpdate(result.campaign);
    }

    if (result && result.cancelRequested) {
      setNotice({
        type: 'info',
        message:
          result.message ||
          'Cancellation requested; campaign will stop before sending the next recipient.',
      });
    } else {
      setNotice({
        type: 'success',
        message: `Campaign "${campaign.name}" has been cancelled.`,
      });
    }

    await refreshCampaigns({ silent: true, force: true });
    return { executed: true, result };
  } catch (error) {
    invalidateRefresh();
    let errMsg = (error && error.message) || 'Failed to cancel campaign.';
    if (error && error.status === 404) {
      errMsg = error.message || 'Campaign not found (it may have already been deleted).';
    } else if (error && error.status === 409) {
      errMsg = error.message || 'Campaign can no longer be cancelled because its status changed.';
    }
    setNotice({ type: 'error', message: errMsg });
    await refreshCampaigns({ silent: true, force: true });
    return { executed: true, error };
  } finally {
    setAction({ id: null, type: null });
  }
}

// Campaign Creation Page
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

  // Delivery & scheduling state
  const [deliveryMode, setDeliveryMode] = useState(initialDeliveryMode); // 'draft' | 'now' | 'schedule'
  const initialTimezone = React.useMemo(
    () => (
      initialScheduledTimezone && isValidTimezoneId(initialScheduledTimezone)
        ? normalizeTimezoneId(initialScheduledTimezone)
        : detectUserTimezone()
    ),
    [initialScheduledTimezone]
  );
  const initialScheduleDefaults = React.useMemo(
    () => getDefaultScheduleInputs(initialTimezone),
    [initialTimezone]
  );
  const [scheduledTimezone, setScheduledTimezone] = useState(initialTimezone);
  const [scheduleDate, setScheduleDate] = useState(initialScheduleDate ?? initialScheduleDefaults.date);
  const [scheduleTime, setScheduleTime] = useState(initialScheduleTime ?? initialScheduleDefaults.time);
  const [formError, setFormError] = useState('');

  const timezoneOptions = React.useMemo(
    () => getAvailableTimezones(scheduledTimezone),
    [scheduledTimezone]
  );

  const getUniqueRecipientEmails = (text) => {
    const seen = new Set();
    const result = [];
    text
      .split('\n')
      .map(line => line.trim())
      .filter(Boolean)
      .forEach((emailLine) => {
        const key = emailLine.toLowerCase();
        if (!seen.has(key)) {
          seen.add(key);
          result.push(emailLine);
        }
      });
    return result;
  };

  const handleFileUpload = async (e) => {
    const file = e.target.files[0];
    if (file) {
      setUploading(true);
      setUploadedFile(file);
      const formData = new FormData();
      formData.append('file', file);

      try {
        const data = await apiRequest('/recipients/upload', {
          method: 'POST',
          body: formData,
        });

        const nextRecords = { ...recipientRecords };
        const uploadedEmails = [];

        (data.recipients || []).forEach((item) => {
          const record = typeof item === 'string'
            ? {
                email: item.trim(),
                name: '',
                company: '',
                position: '',
                industry: '',
                location: '',
              }
            : {
                email: (item.email || '').trim(),
                name: (item.name || '').trim(),
                company: (item.company || '').trim(),
                position: (item.position || '').trim(),
                industry: (item.industry || '').trim(),
                location: (item.location || '').trim(),
              };

          if (!record.email) return;

          const key = record.email.toLowerCase();
          const existing = nextRecords[key] || {};
          nextRecords[key] = {
            email: record.email,
            name: record.name || existing.name || '',
            company: record.company || existing.company || '',
            position: record.position || existing.position || '',
            industry: record.industry || existing.industry || '',
            location: record.location || existing.location || '',
          };
          uploadedEmails.push(record.email);
        });

        const existingEmails = getUniqueRecipientEmails(recipients);
        const seen = new Set();
        const mergedEmails = [];

        [...existingEmails, ...uploadedEmails].forEach((emailAddr) => {
          const key = emailAddr.toLowerCase();
          if (!seen.has(key)) {
            seen.add(key);
            mergedEmails.push(nextRecords[key]?.email || emailAddr);
          }
        });

        setRecipientRecords(nextRecords);
        setRecipients(mergedEmails.join('\n'));
        alert(`Successfully loaded ${data.count} recipients from file`);
      } catch (error) {
        console.error('Error uploading file:', error);
        alert(error.status ? `Error: ${error.message}` : 'Failed to parse file');
      } finally {
        setUploading(false);
        e.target.value = '';
      }
    }
  };

  const uniqueEmails = getUniqueRecipientEmails(recipients);

  const schedulePreview =
    deliveryMode === 'schedule'
      ? resolveScheduledDateTime(scheduleDate, scheduleTime, scheduledTimezone)
      : null;

  const todayMinDate = React.useMemo(() => {
    const parts = getWallPartsInTimezone(Date.now(), scheduledTimezone);
    return `${parts.year}-${pad2(parts.month)}-${pad2(parts.day)}`;
  }, [scheduledTimezone]);

  const handleSelectDeliveryMode = (nextMode) => {
    setFormError('');
    if (nextMode === 'schedule' && (!scheduleDate || !scheduleTime)) {
      const defaults = getDefaultScheduleInputs(scheduledTimezone);
      setScheduleDate(defaults.date);
      setScheduleTime(defaults.time);
    }
    setDeliveryMode(nextMode);
  };

  const handleCreate = async () => {
    setFormError('');
    const trimmedName = campaignName.trim();
    if (!trimmedName) {
      setFormError('Campaign name is required.');
      return;
    }
    if (uniqueEmails.length === 0) {
      setFormError('At least one valid recipient email is required.');
      return;
    }

    const structuredRecipients = uniqueEmails.map((emailLine) => {
      const key = emailLine.toLowerCase();
      const stored = recipientRecords[key];
      return {
        email: stored?.email || emailLine,
        name: stored?.name || '',
        company: stored?.company || '',
        position: stored?.position || '',
        industry: stored?.industry || '',
        location: stored?.location || '',
      };
    });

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

    try {
      await onCreateCampaign(payload);
    } catch (err) {
      setFormError(err?.message || 'Failed to create campaign.');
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
              onChange={(e) => {
                setRecipients(e.target.value);
                if (formError) setFormError('');
              }}
              placeholder="john@google.com&#10;sarah@microsoft.com"
              className="w-full h-32 border border-gray-300 rounded px-3 py-2 outline-none focus:ring-2 focus:ring-blue-500 font-mono text-sm"
            />
            <p className="text-sm text-gray-500 mt-1">
              {uniqueEmails.length} recipients
            </p>
          </div>

          {/* Resume Attachment Option */}
          <div className="border border-gray-200 rounded-lg p-4">
            <div className="flex items-start gap-3">
              <input
                type="checkbox"
                checked={attachResume}
                onChange={(e) => {
                  setAttachResume(e.target.checked);
                  if (formError) setFormError('');
                }}
                className="mt-1"
              />
              <div>
                <p className="font-medium text-gray-900">Attach Resume as PDF</p>
                <p className="text-sm text-gray-500 mt-1">
                  When enabled, your active PDF resume will be attached to each email.
                  When disabled, emails will be sent without a resume attachment.
                </p>
                {attachResume && !resume && (
                  <p className="text-sm text-amber-600 mt-2">
                    No resume is currently uploaded. Upload a PDF in Profile &amp; Resume before sending this campaign.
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
                        <span className="font-medium">{campaignName.trim() || 'Untitled campaign'}</span>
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

function CampaignNoticeBanner({ notice, onDismiss }) {
  if (!notice || !notice.message) return null;
  const styles =
    notice.type === 'error'
      ? 'bg-red-50 border-red-200 text-red-800'
      : notice.type === 'info'
        ? 'bg-blue-50 border-blue-200 text-blue-800'
        : 'bg-green-50 border-green-200 text-green-800';

  return (
    <div className={`border rounded-lg p-4 mb-6 flex items-start justify-between gap-3 text-sm ${styles}`}>
      <div className="flex items-start gap-2">
        {notice.type === 'error' ? (
          <AlertCircle className="w-5 h-5 text-red-600 flex-shrink-0 mt-0.5" />
        ) : notice.type === 'info' ? (
          <Clock className="w-5 h-5 text-blue-600 flex-shrink-0 mt-0.5" />
        ) : (
          <Check className="w-5 h-5 text-green-600 flex-shrink-0 mt-0.5" />
        )}
        <span>{notice.message}</span>
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          className="text-gray-500 hover:text-gray-700"
          title="Dismiss"
        >
          <X className="w-4 h-4" />
        </button>
      )}
    </div>
  );
}

// Campaigns List Page
export function CampaignsPage({
  campaigns,
  campaignsLoading,
  resume,
  campaignNotice,
  onDismissNotice,
  actionCampaignId,
  actionType,
  onRefresh,
  onNewCampaign,
  onSelectCampaign,
  onSendCampaign,
  onCancelCampaign,
}) {
  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-6xl mx-auto">
        <div className="flex items-center justify-between mb-8">
          <h1 className="text-3xl font-normal text-gray-900">Campaigns</h1>
          <div className="flex gap-2">
            <button
              onClick={() => onRefresh({ force: true })}
              className="border border-gray-300 hover:bg-gray-50 px-4 py-2 rounded flex items-center gap-2"
            >
              <RefreshCw className="w-5 h-5" />
              Refresh
            </button>
            <button
              onClick={onNewCampaign}
              className="bg-blue-600 hover:bg-blue-700 text-white px-4 py-2 rounded flex items-center gap-2"
            >
              <Plus className="w-5 h-5" />
              New Campaign
            </button>
          </div>
        </div>

        <CampaignNoticeBanner notice={campaignNotice} onDismiss={onDismissNotice} />

        {campaignsLoading ? (
          <div className="bg-white border border-gray-200 rounded-lg p-12 text-center">
            <p className="text-gray-500">Loading campaigns...</p>
          </div>
        ) : campaigns.length === 0 ? (
          <div className="bg-white border border-gray-200 rounded-lg p-12 text-center">
            <Users className="w-16 h-16 text-gray-300 mx-auto mb-4" />
            <h2 className="text-xl font-medium text-gray-900 mb-2">No campaigns yet</h2>
            <p className="text-gray-500 mb-6">Create your first internship outreach campaign</p>
            <button
              onClick={onNewCampaign}
              className="bg-blue-600 hover:bg-blue-700 text-white px-6 py-2 rounded inline-flex items-center gap-2"
            >
              <Plus className="w-5 h-5" />
              Create Campaign
            </button>
          </div>
        ) : (
          <div className="space-y-4">
            {campaigns.map(campaign => {
              const statusMeta = getCampaignStatusMeta(campaign);
              const scheduleInfo = formatCampaignSchedule(
                campaign.scheduledAt,
                campaign.scheduledTimezone
              );
              const stats = campaign.stats || {};
              const totalCount = stats.total ?? (campaign.recipients ? campaign.recipients.length : 0);
              const sentCount = stats.sent ?? 0;
              const failedCount = stats.failed ?? 0;
              const openedCount = stats.opened ?? 0;
              const repliedCount = stats.replied ?? 0;
              const isThisCampaignBusy = actionCampaignId === campaign.id;
              const isAnyActionBusy = Boolean(actionType);

              return (
                <div
                  key={campaign.id}
                  className="bg-white border border-gray-200 rounded-lg p-6 hover:shadow-md transition-shadow cursor-pointer"
                  onClick={() => onSelectCampaign(campaign)}
                >
                  <div className="flex items-start justify-between mb-4">
                    <div>
                      <h3 className="text-lg font-medium text-gray-900">{campaign.name}</h3>
                      <p className="text-sm text-gray-500">
                        Created {campaign.createdAt ? new Date(campaign.createdAt).toLocaleDateString() : 'N/A'}
                        {' • '}
                        {totalCount} {totalCount === 1 ? 'recipient' : 'recipients'}
                      </p>
                    </div>
                    <span className={`px-3 py-1 rounded-full text-sm font-medium ${statusMeta.badgeClass}`}>
                      {statusMeta.label}
                    </span>
                  </div>

                  {scheduleInfo && (
                    <div
                      className={`mb-4 px-3 py-2 rounded border text-sm flex flex-wrap items-center gap-x-4 gap-y-1 ${
                        campaign.status === 'scheduled'
                          ? 'bg-indigo-50 border-indigo-200 text-indigo-900'
                          : 'bg-gray-50 border-gray-200 text-gray-700'
                      }`}
                    >
                      <span className="flex items-center gap-1.5 font-medium">
                        <Clock className="w-4 h-4 text-indigo-600" />
                        Scheduled:
                      </span>
                      <span>Date: <strong>{scheduleInfo.dateLabel}</strong></span>
                      <span>Time: <strong>{scheduleInfo.timeLabel}</strong></span>
                      <span>Timezone: <strong>{scheduleInfo.timezoneLabel}</strong></span>
                    </div>
                  )}

                  {campaign.status === 'sending' && campaign.cancelRequested && (
                    <div className="mb-4 px-3 py-2 rounded bg-amber-50 border border-amber-200 text-sm text-amber-800 flex items-center gap-2">
                      <AlertCircle className="w-4 h-4 text-amber-600 flex-shrink-0" />
                      <span>Cancellation requested — sending will stop before the next recipient.</span>
                    </div>
                  )}

                  {campaign.status === 'failed' && campaign.lastError && (
                    <div className="mb-4 px-3 py-2 rounded bg-red-50 border border-red-200 text-sm text-red-700 flex items-start gap-2">
                      <AlertCircle className="w-4 h-4 text-red-600 flex-shrink-0 mt-0.5" />
                      <span>{campaign.lastError}</span>
                    </div>
                  )}

                  <div className="grid grid-cols-2 sm:grid-cols-5 gap-4 mb-4">
                    <div className="text-center p-3 bg-gray-50 rounded">
                      <p className="text-2xl font-semibold text-gray-900">{totalCount}</p>
                      <p className="text-sm text-gray-500">Total</p>
                    </div>
                    <div className="text-center p-3 bg-blue-50 rounded">
                      <p className="text-2xl font-semibold text-blue-700">{sentCount}</p>
                      <p className="text-sm text-gray-500">Sent</p>
                    </div>
                    <div className="text-center p-3 bg-red-50 rounded">
                      <p className="text-2xl font-semibold text-red-700">{failedCount}</p>
                      <p className="text-sm text-gray-500">Failed</p>
                    </div>
                    <div className="text-center p-3 bg-green-50 rounded">
                      <p className="text-2xl font-semibold text-green-700">{openedCount}</p>
                      <p className="text-sm text-gray-500">Opened</p>
                    </div>
                    <div className="text-center p-3 bg-purple-50 rounded">
                      <p className="text-2xl font-semibold text-purple-700">{repliedCount}</p>
                      <p className="text-sm text-gray-500">Replied</p>
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-4">
                    <div className="flex items-center gap-2 text-sm text-gray-600">
                      {campaign.attachResume && campaign.resumeAttached !== false ? (
                        campaign.status === 'completed' || resume ? (
                          <span className="flex items-center gap-1">
                            <FileText className="w-4 h-4" />
                            Resume attached as PDF
                          </span>
                        ) : campaign.status === 'cancelled' || campaign.status === 'failed' ? (
                          <span className="flex items-center gap-1 text-gray-500">
                            <FileText className="w-4 h-4" />
                            Resume attachment was enabled
                          </span>
                        ) : (
                          <span className="flex items-center gap-1 text-amber-600">
                            <AlertCircle className="w-4 h-4" />
                            Resume attachment enabled (upload PDF before sending)
                          </span>
                        )
                      ) : (
                        <span className="flex items-center gap-1">
                          <Mail className="w-4 h-4" />
                          No resume attached
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
                      {campaign.status === 'draft' && (
                        <button
                          onClick={() => onSendCampaign(campaign.id)}
                          disabled={isAnyActionBusy}
                          className="bg-green-600 hover:bg-green-700 disabled:bg-gray-300 text-white px-4 py-2 rounded text-sm font-medium"
                        >
                          {isThisCampaignBusy && actionType === 'sending' ? 'Sending...' : 'Send Campaign'}
                        </button>
                      )}

                      {campaign.status === 'scheduled' && onCancelCampaign && (
                        <button
                          onClick={() => onCancelCampaign(campaign)}
                          disabled={isAnyActionBusy}
                          className="border border-red-300 hover:bg-red-50 text-red-700 disabled:opacity-50 px-4 py-2 rounded text-sm font-medium"
                        >
                          {isThisCampaignBusy && actionType === 'cancelling' ? 'Cancelling...' : 'Cancel Schedule'}
                        </button>
                      )}

                      {campaign.status === 'sending' && !campaign.cancelRequested && onCancelCampaign && (
                        <button
                          onClick={() => onCancelCampaign(campaign)}
                          disabled={isAnyActionBusy}
                          className="border border-amber-400 hover:bg-amber-50 text-amber-800 disabled:opacity-50 px-4 py-2 rounded text-sm font-medium"
                        >
                          {isThisCampaignBusy && actionType === 'cancelling' ? 'Requesting Stop...' : 'Stop Sending'}
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

// Campaign Detail View
export function CampaignDetailView({
  campaign,
  resume,
  campaignNotice,
  onDismissNotice,
  actionCampaignId,
  actionType,
  onBack,
  onRefresh,
  onSendCampaign,
  onCancelCampaign,
  onDeleteCampaign,
}) {
  const statusMeta = getCampaignStatusMeta(campaign);
  const scheduleInfo = formatCampaignSchedule(
    campaign.scheduledAt,
    campaign.scheduledTimezone
  );
  const stats = campaign.stats || {};
  const recipientsList = Array.isArray(campaign.recipients) ? campaign.recipients : [];
  const totalCount = stats.total ?? recipientsList.length;
  const sentCount = stats.sent ?? 0;
  const failedCount = stats.failed ?? 0;
  const openedCount = stats.opened ?? 0;
  const repliedCount = stats.replied ?? 0;
  const processedCount = Math.min(totalCount, sentCount + failedCount);
  const progressPct = totalCount > 0 ? Math.round((processedCount / totalCount) * 100) : 0;
  const isThisCampaignBusy = actionCampaignId === campaign.id;
  const isAnyActionBusy = Boolean(actionType);

  const deliveryByEmail = {};
  (Array.isArray(campaign.emails) ? campaign.emails : []).forEach((rec) => {
    if (rec && rec.recipient) {
      deliveryByEmail[String(rec.recipient).trim().toLowerCase()] = rec;
    }
  });

  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-5xl mx-auto space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <button
              onClick={onBack}
              className="p-2 hover:bg-gray-100 rounded-full"
              title="Back to Campaigns"
            >
              <ArrowLeft className="w-5 h-5 text-gray-700" />
            </button>
            <div>
              <div className="flex items-center gap-3">
                <h1 className="text-2xl font-medium text-gray-900">{campaign.name}</h1>
                <span className={`px-3 py-1 rounded-full text-sm font-medium ${statusMeta.badgeClass}`}>
                  {statusMeta.label}
                </span>
              </div>
              <p className="text-sm text-gray-500 mt-1">
                Created {campaign.createdAt ? new Date(campaign.createdAt).toLocaleString() : 'N/A'}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => onRefresh({ force: true })}
              className="border border-gray-300 hover:bg-gray-50 px-3 py-2 rounded text-sm flex items-center gap-1.5"
            >
              <RefreshCw className="w-4 h-4" />
              Refresh
            </button>

            {campaign.status === 'draft' && (
              <button
                onClick={() => onSendCampaign(campaign.id)}
                disabled={isAnyActionBusy}
                className="bg-green-600 hover:bg-green-700 disabled:bg-gray-300 text-white px-4 py-2 rounded text-sm font-medium"
              >
                {isThisCampaignBusy && actionType === 'sending' ? 'Sending...' : 'Send Campaign'}
              </button>
            )}

            {campaign.status === 'scheduled' && onCancelCampaign && (
              <button
                onClick={() => onCancelCampaign(campaign)}
                disabled={isAnyActionBusy}
                className="border border-red-300 hover:bg-red-50 text-red-700 disabled:opacity-50 px-4 py-2 rounded text-sm font-medium"
              >
                {isThisCampaignBusy && actionType === 'cancelling' ? 'Cancelling...' : 'Cancel Schedule'}
              </button>
            )}

            {campaign.status === 'sending' && !campaign.cancelRequested && onCancelCampaign && (
              <button
                onClick={() => onCancelCampaign(campaign)}
                disabled={isAnyActionBusy}
                className="border border-amber-400 hover:bg-amber-50 text-amber-800 disabled:opacity-50 px-4 py-2 rounded text-sm font-medium"
              >
                {isThisCampaignBusy && actionType === 'cancelling' ? 'Requesting Stop...' : 'Stop Sending'}
              </button>
            )}

            {campaign.status !== 'sending' && onDeleteCampaign && (
              <button
                onClick={() => onDeleteCampaign(campaign)}
                disabled={isAnyActionBusy}
                className="border border-gray-300 hover:bg-red-50 hover:text-red-700 text-gray-700 disabled:opacity-50 px-3 py-2 rounded text-sm flex items-center gap-1.5"
              >
                <Trash2 className="w-4 h-4" />
                {isThisCampaignBusy && actionType === 'deleting' ? 'Deleting...' : 'Delete'}
              </button>
            )}
          </div>
        </div>

        <CampaignNoticeBanner notice={campaignNotice} onDismiss={onDismissNotice} />

        {/* Cancellation State Banner */}
        {campaign.status === 'sending' && campaign.cancelRequested && (
          <div className="bg-amber-50 border border-amber-200 rounded-lg p-4 text-sm text-amber-900 flex items-start gap-3">
            <AlertCircle className="w-5 h-5 text-amber-600 flex-shrink-0 mt-0.5" />
            <div>
              <p className="font-semibold">Cooperative Cancellation Requested</p>
              <p className="mt-0.5">
                The backend will stop sending before the next recipient. Emails already sent remain recorded.
              </p>
            </div>
          </div>
        )}

        {campaign.status === 'cancelled' && (
          <div className="bg-gray-100 border border-gray-300 rounded-lg p-4 text-sm text-gray-800 flex items-start gap-3">
            <Clock className="w-5 h-5 text-gray-600 flex-shrink-0 mt-0.5" />
            <div>
              <p className="font-semibold">Campaign Cancelled</p>
              <p className="mt-0.5">
                {campaign.cancelledAt
                  ? `Cancelled at ${new Date(campaign.cancelledAt).toLocaleString()}. `
                  : 'This campaign was cancelled. '}
                {sentCount > 0
                  ? `${sentCount} recipient(s) had already been sent before cancellation.`
                  : 'No emails were sent.'}
              </p>
            </div>
          </div>
        )}

        {/* Last Error Banner */}
        {campaign.lastError && (
          <div className="bg-red-50 border border-red-200 rounded-lg p-4 text-sm text-red-800 flex items-start gap-3">
            <AlertCircle className="w-5 h-5 text-red-600 flex-shrink-0 mt-0.5" />
            <div>
              <p className="font-semibold">Last Error</p>
              <p className="mt-0.5">{campaign.lastError}</p>
            </div>
          </div>
        )}

        {/* Schedule & Configuration Details */}
        <div className="bg-white border border-gray-200 rounded-lg p-6">
          <h2 className="text-lg font-medium text-gray-900 mb-4">Schedule &amp; Delivery Details</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-sm">
            <div className="p-3 bg-gray-50 rounded">
              <p className="text-gray-500">Status</p>
              <p className="font-medium text-gray-900 mt-1">{statusMeta.label}</p>
            </div>
            <div className="p-3 bg-gray-50 rounded">
              <p className="text-gray-500">Scheduled Date &amp; Time</p>
              <p className="font-medium text-gray-900 mt-1">
                {scheduleInfo
                  ? `${scheduleInfo.dateLabel} at ${scheduleInfo.timeLabel}`
                  : 'Not scheduled (Manual / Draft)'}
              </p>
            </div>
            <div className="p-3 bg-gray-50 rounded">
              <p className="text-gray-500">Timezone</p>
              <p className="font-medium text-gray-900 mt-1">
                {scheduleInfo ? scheduleInfo.timezoneLabel : '—'}
              </p>
              {scheduleInfo && (
                <p className="text-xs text-gray-500 mt-0.5">UTC: {scheduleInfo.utcIso}</p>
              )}
            </div>
            <div className="p-3 bg-gray-50 rounded">
              <p className="text-gray-500">Resume Attachment</p>
              <p className="font-medium text-gray-900 mt-1">
                {campaign.attachResume
                  ? campaign.status === 'completed' || resume
                    ? 'PDF Attached'
                    : 'Enabled (No active PDF)'
                  : 'Disabled'}
              </p>
            </div>
          </div>
        </div>

        {/* Recipient Progress & Counts */}
        <div className="bg-white border border-gray-200 rounded-lg p-6 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-medium text-gray-900">Recipient Progress</h2>
            <span className="text-sm text-gray-600">
              {processedCount} of {totalCount} processed ({progressPct}%)
            </span>
          </div>

          <div className="w-full h-2.5 bg-gray-100 rounded-full overflow-hidden">
            <div
              className={`h-full transition-all ${
                failedCount > 0 && sentCount === 0
                  ? 'bg-red-500'
                  : failedCount > 0
                    ? 'bg-amber-500'
                    : 'bg-blue-600'
              }`}
              style={{ width: `${progressPct}%` }}
            />
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-5 gap-4">
            <div className="text-center p-3 bg-gray-50 rounded">
              <p className="text-2xl font-semibold text-gray-900">{totalCount}</p>
              <p className="text-sm text-gray-500">Total</p>
            </div>
            <div className="text-center p-3 bg-blue-50 rounded">
              <p className="text-2xl font-semibold text-blue-700">{sentCount}</p>
              <p className="text-sm text-gray-500">Sent</p>
            </div>
            <div className="text-center p-3 bg-red-50 rounded">
              <p className="text-2xl font-semibold text-red-700">{failedCount}</p>
              <p className="text-sm text-gray-500">Failed</p>
            </div>
            <div className="text-center p-3 bg-green-50 rounded">
              <p className="text-2xl font-semibold text-green-700">{openedCount}</p>
              <p className="text-sm text-gray-500">Opened</p>
            </div>
            <div className="text-center p-3 bg-purple-50 rounded">
              <p className="text-2xl font-semibold text-purple-700">{repliedCount}</p>
              <p className="text-sm text-gray-500">Replied</p>
            </div>
          </div>
        </div>

        {/* Recipients Table */}
        <div className="bg-white border border-gray-200 rounded-lg p-6">
          <h2 className="text-lg font-medium text-gray-900 mb-4">
            Recipients ({recipientsList.length})
          </h2>
          {recipientsList.length === 0 ? (
            <p className="text-sm text-gray-500">No recipients listed.</p>
          ) : (
            <div className="divide-y divide-gray-100 max-h-96 overflow-y-auto">
              {recipientsList.map((entry, idx) => {
                const emailAddr = typeof entry === 'string' ? entry : (entry?.email || '');
                const name = typeof entry === 'object' && entry ? entry.name : '';
                const company = typeof entry === 'object' && entry ? entry.company : '';
                const position = typeof entry === 'object' && entry ? entry.position : '';
                const delivery = deliveryByEmail[emailAddr.trim().toLowerCase()];
                const recMeta = getRecipientDeliveryMeta(delivery, campaign.status);

                return (
                  <div key={`${emailAddr}-${idx}`} className="py-3 flex items-center justify-between gap-4 text-sm">
                    <div className="min-w-0">
                      <p className="font-medium text-gray-900 truncate">
                        {name ? `${name} <${emailAddr}>` : emailAddr}
                      </p>
                      {(company || position) && (
                        <p className="text-xs text-gray-500 truncate">
                          {[position, company].filter(Boolean).join(' • ')}
                        </p>
                      )}
                      {delivery?.error && (
                        <p className="text-xs text-red-600 mt-0.5">{delivery.error}</p>
                      )}
                    </div>
                    <span
                      className={`px-2.5 py-0.5 rounded-full text-xs font-medium flex-shrink-0 ${recMeta.badgeClass}`}
                    >
                      {recMeta.label}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// Template Editor Page
function TemplatePage() {
  const [content, setContent] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    loadTemplate();
  }, []);

  const loadTemplate = async () => {
    try {
      const data = await apiRequest('/template');
      if (data && typeof data.content === 'string') {
        setContent(data.content);
      }
    } catch (error) {
      console.error('Error loading template:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await apiRequest('/template', {
        method: 'POST',
        body: { content },
      });
      alert('Template saved successfully!');
    } catch (error) {
      console.error('Error saving template:', error);
      alert(error.status ? `Failed to save template: ${error.message}` : 'Error saving template');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-4xl mx-auto">
        <div className="flex items-center justify-between mb-8">
          <h1 className="text-3xl font-normal text-gray-900">Email Template</h1>
          <button
            onClick={handleSave}
            disabled={saving}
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
              <li><code>{`{{ company_name }}`}</code> - Recipient's company</li>
              <li><code>{`{{ position }}`}</code> - Recipient's position</li>
              <li><code>{`{{ industry }}`}</code> - Company industry</li>
              <li><code>{`{{ location }}`}</code> - Company location</li>
            </ul>
            <p className="mt-3">The first line of the template starting with "Subject:" will be used as the email subject.</p>
          </div>

          {loading ? (
            <div className="text-center py-12 text-gray-500">Loading template...</div>
          ) : (
            <textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              className="w-full h-[600px] border border-gray-300 rounded-lg p-4 font-mono text-sm leading-relaxed outline-none focus:ring-2 focus:ring-blue-500"
              placeholder="Subject: Your Subject Here&#10;&#10;Hi There,&#10;&#10;Body of the email..."
            />
          )}
        </div>
      </div>
    </div>
  );
}

// Analytics Page
function AnalyticsPage({ campaigns }) {
  const [analytics, setAnalytics] = useState({
    totalCampaigns: 0,
    totalSent: 0,
    totalOpened: 0,
    totalReplied: 0,
    openRate: 0,
    replyRate: 0,
  });

  useEffect(() => {
    loadAnalytics();
  }, []);

  const loadAnalytics = async () => {
    try {
      const data = await apiRequest('/analytics');
      if (data) {
        setAnalytics(data);
      }
    } catch (error) {
      console.error('Error loading analytics:', error);
    }
  };

  const totalCampaigns = analytics.totalCampaigns;
  const totalSent = analytics.totalSent;
  const totalOpened = analytics.totalOpened;
  const totalReplied = analytics.totalReplied;

  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-6xl mx-auto">
        <h1 className="text-3xl font-normal text-gray-900 mb-8">Analytics</h1>

        {/* Overall Stats */}
        <div className="grid grid-cols-4 gap-6 mb-8">
          <div className="bg-white border border-gray-200 rounded-lg p-6">
            <div className="flex items-center gap-3 mb-2">
              <Users className="w-8 h-8 text-blue-600" />
              <p className="text-3xl font-semibold text-gray-900">{totalCampaigns}</p>
            </div>
            <p className="text-gray-600">Total Campaigns</p>
          </div>
          <div className="bg-white border border-gray-200 rounded-lg p-6">
            <div className="flex items-center gap-3 mb-2">
              <Send className="w-8 h-8 text-blue-600" />
              <p className="text-3xl font-semibold text-gray-900">{totalSent}</p>
            </div>
            <p className="text-gray-600">Emails Sent</p>
          </div>
          <div className="bg-white border border-gray-200 rounded-lg p-6">
            <div className="flex items-center gap-3 mb-2">
              <MousePointer className="w-8 h-8 text-green-600" />
              <p className="text-3xl font-semibold text-gray-900">{totalOpened}</p>
            </div>
            <p className="text-gray-600">Opened</p>
            <p className="text-sm text-gray-500">
              {analytics.openRate.toFixed(1)}% rate
            </p>
          </div>
          <div className="bg-white border border-gray-200 rounded-lg p-6">
            <div className="flex items-center gap-3 mb-2">
              <MessageSquare className="w-8 h-8 text-purple-600" />
              <p className="text-3xl font-semibold text-gray-900">{totalReplied}</p>
            </div>
            <p className="text-gray-600">Replied</p>
            <p className="text-sm text-gray-500">
              {analytics.replyRate.toFixed(1)}% rate
            </p>
          </div>
        </div>

        {/* Recent Activity */}
        <div className="bg-white border border-gray-200 rounded-lg p-6">
          <h2 className="text-xl font-medium text-gray-900 mb-4">Recent Activity</h2>
          {campaigns.length === 0 ? (
            <p className="text-gray-500 text-center py-8">No activity yet</p>
          ) : (
            <div className="space-y-3">
              {campaigns.slice(0, 5).map(campaign => (
                <div key={campaign.id} className="flex items-center justify-between p-3 hover:bg-gray-50 rounded">
                  <div>
                    <p className="font-medium text-gray-900">{campaign.name}</p>
                    <p className="text-sm text-gray-500">
                      {campaign.stats.sent} sent • {campaign.stats.opened} opened • {campaign.stats.replied} replied
                    </p>
                  </div>
                  <p className="text-sm text-gray-500">
                    {new Date(campaign.createdAt).toLocaleDateString()}
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// Email View Page
function EmailViewPage({ selectedEmail, onBack, onToggleRead, onToggleStar }) {
  const emailKey = selectedEmail.id ?? selectedEmail.gmail_id;
  const senderInitial = (selectedEmail.sender || '?').charAt(0).toUpperCase();

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="border-b border-gray-200 p-2 flex items-center gap-2">
        <button onClick={onBack} className="p-2 hover:bg-gray-100 rounded-full">
          <ArrowLeft className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <Archive className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <AlertCircle className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <Trash2 className="w-5 h-5 text-gray-700" />
        </button>
        <div className="w-px h-6 bg-gray-300 mx-2" />
        <button
          onClick={() => onToggleRead(emailKey)}
          title={selectedEmail.read ? 'Mark as unread' : 'Mark as read'}
          className="p-2 hover:bg-gray-100 rounded-full"
        >
          <Mail className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <Clock className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <MoreVertical className="w-5 h-5 text-gray-700" />
        </button>
      </div>

      <div className="max-w-4xl mx-auto p-8">
        <h1 className="text-2xl font-normal text-gray-900 mb-6">{selectedEmail.subject}</h1>

        <div className="flex items-start gap-4 mb-6">
          <div className="w-10 h-10 rounded-full bg-blue-500 flex items-center justify-center text-white font-medium">
            {senderInitial}
          </div>
          <div className="flex-1">
            <div className="flex items-center gap-2">
              <span className="font-medium text-gray-900">{selectedEmail.sender}</span>
              {selectedEmail.email && (
                <span className="text-gray-500 text-sm">&lt;{selectedEmail.email}&gt;</span>
              )}
            </div>
            <div className="text-gray-500 text-sm mt-1">
              {selectedEmail.folder === 'sent' ? `to ${selectedEmail.email || 'recipient'}` : 'to me'}
            </div>
          </div>
          <div className="text-gray-500 text-sm">{selectedEmail.time}</div>
          <button
            onClick={(e) => onToggleStar(emailKey, e)}
            className="p-1 hover:bg-gray-100 rounded-full"
          >
            <Star className={`w-5 h-5 ${selectedEmail.starred ? 'fill-yellow-400 text-yellow-400' : 'text-gray-400'}`} />
          </button>
          <button className="p-1 hover:bg-gray-100 rounded-full">
            <Reply className="w-5 h-5 text-gray-600" />
          </button>
          <button className="p-1 hover:bg-gray-100 rounded-full">
            <MoreVertical className="w-5 h-5 text-gray-600" />
          </button>
        </div>

        <div className="text-gray-700 whitespace-pre-wrap leading-relaxed">
          {selectedEmail.body}
        </div>

        <div className="mt-8 flex gap-2">
          <button className="px-6 py-2 border border-gray-300 rounded-full hover:bg-gray-50 flex items-center gap-2 text-gray-700">
            <Reply className="w-4 h-4" />
            Reply
          </button>
          <button className="px-6 py-2 border border-gray-300 rounded-full hover:bg-gray-50 flex items-center gap-2 text-gray-700">
            <Forward className="w-4 h-4" />
            Forward
          </button>
        </div>
      </div>
    </div>
  );
}

// Email List View
function EmailListView({ filteredEmails, activeFolder, onEmailClick, onToggleStar, onRefresh }) {
  return (
    <>
      <div className="border-b border-gray-200 p-2 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <input type="checkbox" className="w-4 h-4 rounded" />
          <button onClick={onRefresh} title="Refresh" className="p-2 hover:bg-gray-100 rounded-full">
            <RefreshCw className="w-5 h-5 text-gray-700" />
          </button>
          <button className="p-2 hover:bg-gray-100 rounded-full">
            <MoreVertical className="w-5 h-5 text-gray-700" />
          </button>
        </div>
        <div className="flex items-center gap-4 text-sm text-gray-600">
          <span>1-{filteredEmails.length} of {filteredEmails.length}</span>
          <div className="flex gap-1">
            <button className="p-2 hover:bg-gray-100 rounded-full disabled:opacity-50" disabled>
              <ChevronLeft className="w-4 h-4" />
            </button>
            <button className="p-2 hover:bg-gray-100 rounded-full disabled:opacity-50" disabled>
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto">
        {filteredEmails.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-full text-gray-500">
            <Mail className="w-16 h-16 mb-4 text-gray-300" />
            <p className="text-lg">No emails yet</p>
            <p className="text-sm mt-2">Your {activeFolder} is empty</p>
          </div>
        ) : (
          filteredEmails.map(email => (
            <div
              key={email.id || email.gmail_id}
              onClick={() => onEmailClick(email)}
              className={`group flex items-center gap-4 px-4 py-3 border-b border-gray-100 hover:shadow-md cursor-pointer transition-shadow ${!email.read ? 'bg-white' : 'bg-gray-50'
                }`}
            >
              <input
                type="checkbox"
                className="w-4 h-4 rounded"
                onClick={(e) => e.stopPropagation()}
              />
              <button
                onClick={(e) => onToggleStar(email.id ?? email.gmail_id, e)}
                className={`flex-shrink-0 ${email.starred ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'} transition-opacity`}
              >
                <Star className={`w-5 h-5 ${email.starred ? 'fill-yellow-400 text-yellow-400' : 'text-gray-400'}`} />
              </button>
              <div className={`flex-shrink-0 w-48 ${!email.read ? 'font-bold' : 'font-normal'} text-gray-900`}>
                {email.sender}
              </div>
              <div className="flex-1 flex items-center gap-2 min-w-0">
                <span className={`${!email.read ? 'font-semibold' : 'font-normal'} text-gray-900`}>
                  {email.subject}
                </span>
                <span className="text-gray-600 truncate">
                  {!email.read && '- '}
                  {email.preview}
                </span>
              </div>
              <div className={`flex-shrink-0 text-sm ${!email.read ? 'font-semibold' : 'font-normal'} text-gray-600`}>
                {email.time}
              </div>
            </div>
          ))
        )}
      </div>
    </>
  );
}

export default function MailCo() {
  const [currentPage, setCurrentPage] = useState('inbox');
  const [activeFolder, setActiveFolder] = useState('inbox');
  const [selectedEmail, setSelectedEmail] = useState(null);
  const [emails, setEmails] = useState([]);
  const [searchQuery, setSearchQuery] = useState('');
  const [isComposeOpen, setIsComposeOpen] = useState(false);
  const [composeMinimized, setComposeMinimized] = useState(false);

  // Resume state
  const [resume, setResume] = useState(null);
  const [resumeLoading, setResumeLoading] = useState(false);

  // Campaign state
  const [campaigns, setCampaigns] = useState([]);
  const [selectedCampaign, setSelectedCampaign] = useState(null);
  const [campaignsLoading, setCampaignsLoading] = useState(false);
  const [campaignAction, setCampaignAction] = useState({ id: null, type: null });
  const [campaignNotice, setCampaignNotice] = useState(null);
  const isMountedRef = React.useRef(true);
  const prevCampaignSnapRef = React.useRef(null);
  const suppressNextAutoEmailSyncRef = React.useRef(false);
  const campaignRefreshControllerRef = React.useRef(null);

  // Gmail state
  const [gmailConnected, setGmailConnected] = useState(false);
  const [gmailEmail, setGmailEmail] = useState('');
  const [syncing, setSyncing] = useState(false);

  // Compose state
  const [composeTo, setComposeTo] = useState('');
  const [composeSubject, setComposeSubject] = useState('');
  const [composeBody, setComposeBody] = useState('');
  const [composeAttachments, setComposeAttachments] = useState([]);
  const [sending, setSending] = useState(false);
  const fileInputRef = React.useRef(null);

  const handleAttachmentClick = () => {
    fileInputRef.current?.click();
  };

  const handleFileChange = (e) => {
    if (e.target.files && e.target.files.length > 0) {
      setComposeAttachments([...composeAttachments, ...Array.from(e.target.files)]);
    }
  };

  const removeAttachment = (index) => {
    setComposeAttachments(composeAttachments.filter((_, i) => i !== index));
  };

  const folders = [
    { id: 'inbox', name: 'Inbox', icon: Mail, count: emails.filter(e => e.folder === 'inbox').length },
    { id: 'starred', name: 'Starred', icon: Star, count: emails.filter(e => e.starred).length },
    { id: 'sent', name: 'Sent', icon: Send, count: emails.filter(e => e.folder === 'sent').length },
    { id: 'drafts', name: 'Drafts', icon: FileText, count: emails.filter(e => e.folder === 'drafts').length },
  ];

  const menuItems = [
    { id: 'inbox', name: 'Inbox', icon: Mail, page: 'inbox' },
    { id: 'profile', name: 'Profile & Resume', icon: Upload, page: 'profile' },
    { id: 'campaigns', name: 'Campaigns', icon: Users, page: 'campaigns' },
    { id: 'template', name: 'Edit Template', icon: FileText, page: 'template' },
    { id: 'analytics', name: 'Analytics', icon: BarChart3, page: 'analytics' },
  ];

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  // Load resume, campaigns, Gmail status, and emails on mount
  useEffect(() => {
    loadResume();
    loadCampaigns();
    checkGmailStatus();
    loadEmails();
  }, []);

  const loadResume = async () => {
    try {
      const data = await apiRequest('/resume');
      if (data) {
        setResume({
          name: data.filename || data.name,
          size: data.size || '',
          uploadedAt: data.uploadedAt || null,
        });
      }
    } catch (error) {
      if (error.status === 404) {
        // Resume might not exist yet, that's okay
        setResume(null);
        console.log('No resume found');
      } else if (!error.message.includes('Failed to fetch')) {
        console.error('Error loading resume:', error);
      }
    }
  };

  if (!campaignRefreshControllerRef.current) {
    campaignRefreshControllerRef.current = createCampaignRefreshController({
      fetchCampaigns: () => apiRequest('/campaigns'),
      onApply: (data) => {
        const shouldSyncSent =
          !suppressNextAutoEmailSyncRef.current &&
          shouldRefreshEmailsOnCampaignUpdate(prevCampaignSnapRef.current, data);
        suppressNextAutoEmailSyncRef.current = false;
        prevCampaignSnapRef.current = buildCampaignSnapshotMap(data);

        setCampaigns(data);
        setSelectedCampaign(prev => {
          if (!prev) return null;
          const updated = data.find(c => c.id === prev.id);
          return updated || null;
        });

        if (shouldSyncSent) {
          loadEmails();
        }
      },
      onLoadingChange: (isLoading) => {
        setCampaignsLoading(isLoading);
      },
      onError: (error) => {
        console.error('Error loading campaigns:', error);
        // Don't show alert for network errors - backend might not be running
        if (error && error.message && error.message.includes('Failed to fetch')) {
          console.warn('Backend server might not be running. Make sure Flask server is running on port 5001');
        }
      },
      isMounted: () => isMountedRef.current,
    });
  }

  const invalidateCampaignRefresh = () => {
    campaignRefreshControllerRef.current?.invalidate();
  };

  const loadCampaigns = async ({ silent = false, force = false, suppressEmailSync = false } = {}) => {
    if (suppressEmailSync) {
      suppressNextAutoEmailSyncRef.current = true;
    }
    return campaignRefreshControllerRef.current.refresh({ silent, force });
  };

  const hasLiveScheduledOrSending = campaigns.some(
    c => c && (c.status === 'scheduled' || c.status === 'sending')
  );

  // Passive read-only status refresh when viewing active scheduled/sending campaigns (never triggers sending)
  useEffect(() => {
    if (currentPage !== 'campaigns' || !hasLiveScheduledOrSending) {
      return undefined;
    }
    const intervalId = setInterval(() => {
      loadCampaigns({ silent: true });
    }, 5000);
    return () => clearInterval(intervalId);
  }, [currentPage, hasLiveScheduledOrSending]);

  // Resume upload handler
  const handleResumeUpload = async (event) => {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }

    const hasPdfExtension = Boolean(file.name && file.name.toLowerCase().endsWith('.pdf'));
    const normalizedMime = (file.type || '').toLowerCase();
    const allowedMimeTypes = ['application/pdf', 'application/x-pdf', 'application/octet-stream', ''];

    if (!hasPdfExtension || !allowedMimeTypes.includes(normalizedMime)) {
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

      setResume({
        name: data.filename || data.name,
        size: data.size || '',
        uploadedAt: data.uploadedAt || null,
      });
    } catch (error) {
      console.error('Error uploading resume:', error);
      alert(error.status ? `Error: ${error.message}` : 'Failed to upload resume');
    } finally {
      setResumeLoading(false);
      event.target.value = '';
    }
  };

  const handleResumeRemove = async () => {
    if (!resume) return;

    try {
      await apiRequest(`/resume/${encodeURIComponent(resume.name)}`, {
        method: 'DELETE',
      });

      setResume(null);
    } catch (error) {
      console.error('Error removing resume:', error);
      alert(error.status ? `Failed to remove resume: ${error.message}` : 'Failed to remove resume');
    }
  };

  // Campaign creation (Draft, Immediate Send Now, or Scheduled)
  const handleCreateCampaign = async (campaignData) => {
    if (campaignAction.type) {
      return;
    }

    const sendImmediately = Boolean(campaignData.sendImmediately);
    const isScheduled = Boolean(campaignData.scheduledAt);

    if (sendImmediately) {
      const recipientCount = Array.isArray(campaignData.recipients) ? campaignData.recipients.length : 0;
      if (!confirm(`Are you sure you want to send "${campaignData.name}" immediately to ${recipientCount} recipient(s)?`)) {
        return;
      }
    }

    setCampaignAction({ id: 'new', type: 'creating' });
    setCampaignNotice(null);

    try {
      const requestBody = {
        name: campaignData.name,
        recipients: campaignData.recipients,
        attachResume: campaignData.attachResume,
      };
      if (isScheduled) {
        requestBody.scheduledAt = campaignData.scheduledAt;
        requestBody.scheduledTimezone = campaignData.scheduledTimezone;
      }

      const created = await apiRequest('/campaigns', {
        method: 'POST',
        body: requestBody,
      });

      invalidateCampaignRefresh();
      setSelectedCampaign(null);
      setCurrentPage('campaigns');

      if (sendImmediately && created && created.id !== undefined) {
        setCampaignAction({ id: created.id, type: 'sending' });
        try {
          const sendResult = await apiRequest(`/campaigns/${created.id}/send`, {
            method: 'POST',
          });
          invalidateCampaignRefresh();
          setCampaignNotice({
            type: sendResult.partialFailure ? 'info' : 'success',
            message: `Campaign "${created.name}" sent: ${sendResult.sent} sent, ${sendResult.failed} failed.`,
          });
        } catch (sendError) {
          invalidateCampaignRefresh();
          console.error('Error sending newly created campaign:', sendError);
          setCampaignNotice({
            type: 'error',
            message: sendError.status
              ? `Campaign created as draft, but sending failed: ${sendError.message}`
              : 'Campaign created, but failed to send emails.',
          });
        } finally {
          await loadCampaigns({ force: true, suppressEmailSync: true });
          await loadEmails();
        }
        return;
      }

      if (isScheduled && created) {
        const info = formatCampaignSchedule(created.scheduledAt, created.scheduledTimezone);
        setCampaignNotice({
          type: 'success',
          message: info
            ? `Campaign "${created.name}" scheduled for ${info.dateLabel} at ${info.timeLabel} (${info.timezoneLabel}).`
            : `Campaign "${created.name}" scheduled successfully.`,
        });
      } else if (created) {
        setCampaignNotice({
          type: 'success',
          message: `Draft campaign "${created.name}" created.`,
        });
      }

      await loadCampaigns({ force: true });
    } catch (error) {
      console.error('Error creating campaign:', error);
      throw error;
    } finally {
      setCampaignAction({ id: null, type: null });
    }
  };

  const handleSendCampaign = async (campaignId) => {
    if (campaignAction.type) {
      return;
    }
    if (!confirm('Are you sure you want to send this campaign? This will send emails to all recipients.')) {
      return;
    }

    setCampaignAction({ id: campaignId, type: 'sending' });
    setCampaignNotice(null);
    try {
      const result = await apiRequest(`/campaigns/${campaignId}/send`, {
        method: 'POST',
      });

      invalidateCampaignRefresh();
      setCampaignNotice({
        type: result.partialFailure ? 'info' : 'success',
        message: `Campaign sent! ${result.sent} emails sent, ${result.failed} failed.`,
      });
      await loadCampaigns({ force: true, suppressEmailSync: true });
      await loadEmails();
    } catch (error) {
      invalidateCampaignRefresh();
      console.error('Error sending campaign:', error);
      const errText = error.status ? `Error: ${error.message}` : 'Failed to send campaign';
      setCampaignNotice({ type: 'error', message: errText });
      await loadCampaigns({ silent: true, force: true });
    } finally {
      setCampaignAction({ id: null, type: null });
    }
  };

  const handleCancelCampaign = async (campaign) => {
    return executeCancelCampaignAction({
      campaign,
      currentActionType: campaignAction.type,
      confirmFn: (msg) => confirm(msg),
      requestFn: apiRequest,
      invalidateRefresh: invalidateCampaignRefresh,
      applyCampaignUpdate: (updatedCampaign) => {
        setCampaigns(prev => prev.map(c => (c.id === updatedCampaign.id ? updatedCampaign : c)));
        setSelectedCampaign(prev => (prev && prev.id === updatedCampaign.id ? updatedCampaign : prev));
      },
      setAction: setCampaignAction,
      setNotice: setCampaignNotice,
      refreshCampaigns: loadCampaigns,
    });
  };

  const handleDeleteCampaign = async (campaign) => {
    if (!campaign || campaign.id === undefined || campaignAction.type) {
      return;
    }
    if (!confirm(`Delete campaign "${campaign.name}"? This action cannot be undone.`)) {
      return;
    }

    setCampaignAction({ id: campaign.id, type: 'deleting' });
    setCampaignNotice(null);

    try {
      await apiRequest(`/campaigns/${campaign.id}`, {
        method: 'DELETE',
      });
      invalidateCampaignRefresh();
      setSelectedCampaign(prev => (prev && prev.id === campaign.id ? null : prev));
      setCampaignNotice({
        type: 'success',
        message: `Campaign "${campaign.name}" deleted.`,
      });
      await loadCampaigns({ silent: true, force: true });
    } catch (error) {
      invalidateCampaignRefresh();
      console.error('Error deleting campaign:', error);
      setCampaignNotice({
        type: 'error',
        message: error.message || 'Failed to delete campaign.',
      });
      await loadCampaigns({ silent: true, force: true });
    } finally {
      setCampaignAction({ id: null, type: null });
    }
  };

  const checkGmailStatus = async () => {
    try {
      const data = await apiRequest('/gmail/status');
      if (data) {
        setGmailConnected(data.connected);
        setGmailEmail(data.email || '');
      }
    } catch (error) {
      // Don't show error for network issues - backend might not be running
      if (!error.message.includes('Failed to fetch')) {
        console.error('Error checking Gmail status:', error);
      }
    }
  };

  const connectGmail = async () => {
    try {
      const data = await apiRequest('/gmail/auth');
      if (data && data.auth_url) {
        window.location.href = data.auth_url;
      } else {
        alert('Error: No authorization URL received');
      }
    } catch (error) {
      if (error.status) {
        console.error('Gmail auth error:', error.data || error);
        alert(`Error: ${error.message || 'Failed to connect Gmail. Please check if client_secret.json file exists in the project root.'}`);
      } else {
        console.error('Error connecting Gmail:', error);
        alert(`Failed to connect Gmail: ${error.message}\n\nMake sure:\n1. client_secret.json file exists in project root\n2. Backend server is running\n3. Check browser console for details`);
      }
    }
  };

  const syncEmails = async () => {
    setSyncing(true);
    try {
      const data = await apiRequest('/emails/sync', {
        method: 'POST',
      });
      alert(`Synced ${data.synced} emails (${data.inbox} inbox, ${data.sent} sent)`);
      await loadEmails();
    } catch (error) {
      console.error('Error syncing emails:', error);
      alert(error.status ? `Error: ${error.message}` : 'Failed to sync emails');
    } finally {
      setSyncing(false);
    }
  };

  const matchesEmailIdentifier = (emailObj, targetId) => {
    if (!emailObj || targetId === undefined || targetId === null) return false;
    const targetStr = String(targetId);
    return (
      (emailObj.id !== undefined && emailObj.id !== null && String(emailObj.id) === targetStr) ||
      (emailObj.gmail_id !== undefined && emailObj.gmail_id !== null && String(emailObj.gmail_id) === targetStr)
    );
  };

  const loadEmails = async () => {
    try {
      const data = await apiRequest('/emails?folder=all');
      if (Array.isArray(data)) {
        setEmails(data);
      }
    } catch (error) {
      // Don't show error for network issues - backend might not be running
      if (!error.message.includes('Failed to fetch')) {
        console.error('Error loading emails:', error);
      }
    }
  };

  const toggleStar = async (emailId, e) => {
    if (e) e.stopPropagation();
    if (emailId === undefined || emailId === null) return;

    try {
      const data = await apiRequest(`/emails/${encodeURIComponent(emailId)}/star`, {
        method: 'POST',
      });
      if (data && typeof data.starred === 'boolean') {
        setEmails(prevEmails =>
          prevEmails.map(email =>
            matchesEmailIdentifier(email, emailId)
              ? { ...email, starred: data.starred }
              : email
          )
        );
        setSelectedEmail(prevSelected =>
          matchesEmailIdentifier(prevSelected, emailId)
            ? { ...prevSelected, starred: data.starred }
            : prevSelected
        );
      }
    } catch (error) {
      console.error('Error toggling star:', error);
    }
  };

  const toggleRead = async (emailId, explicitRead) => {
    if (emailId === undefined || emailId === null) return;

    const currentItem = emails.find(email => matchesEmailIdentifier(email, emailId)) ||
      (matchesEmailIdentifier(selectedEmail, emailId) ? selectedEmail : null);
    const previousRead = currentItem ? Boolean(currentItem.read) : false;
    const nextRead = typeof explicitRead === 'boolean' ? explicitRead : !previousRead;

    setEmails(prevEmails =>
      prevEmails.map(email =>
        matchesEmailIdentifier(email, emailId)
          ? { ...email, read: nextRead }
          : email
      )
    );
    setSelectedEmail(prevSelected =>
      matchesEmailIdentifier(prevSelected, emailId)
        ? { ...prevSelected, read: nextRead }
        : prevSelected
    );

    try {
      const data = await apiRequest(`/emails/${encodeURIComponent(emailId)}/read`, {
        method: 'POST',
        body: typeof explicitRead === 'boolean' ? { read: explicitRead } : {},
      });
      if (data && typeof data.read === 'boolean') {
        setEmails(prevEmails =>
          prevEmails.map(email =>
            matchesEmailIdentifier(email, emailId)
              ? { ...email, read: data.read }
              : email
          )
        );
        setSelectedEmail(prevSelected =>
          matchesEmailIdentifier(prevSelected, emailId)
            ? { ...prevSelected, read: data.read }
            : prevSelected
        );
      }
    } catch (error) {
      console.error('Error updating read status:', error);
      setEmails(prevEmails =>
        prevEmails.map(email =>
          matchesEmailIdentifier(email, emailId)
            ? { ...email, read: previousRead }
            : email
        )
      );
      setSelectedEmail(prevSelected =>
        matchesEmailIdentifier(prevSelected, emailId)
          ? { ...prevSelected, read: previousRead }
          : prevSelected
      );
    }
  };

  const handleEmailClick = (email) => {
    const emailKey = email.id ?? email.gmail_id;
    setSelectedEmail({ ...email, read: true });
    if (!email.read) {
      toggleRead(emailKey, true);
    }
  };

  const handleSendEmail = async () => {
    if (!composeTo || !composeSubject || !composeBody) {
      alert('Please fill in all fields');
      return;
    }

    setSending(true);
    const formData = new FormData();
    formData.append('to', composeTo);
    formData.append('subject', composeSubject);
    formData.append('body', composeBody);

    composeAttachments.forEach(file => {
      formData.append('files', file);
    });

    try {
      await apiRequest('/email/send', {
        method: 'POST',
        body: formData,
      });

      alert('Email sent successfully!');
      setIsComposeOpen(false);
      setComposeTo('');
      setComposeSubject('');
      setComposeBody('');
      setComposeAttachments([]);
      loadEmails(); // Refresh sent folder
    } catch (error) {
      console.error('Error sending email:', error);
      alert(error.status ? `Failed to send: ${error.message}` : 'Error sending email. Check console.');
    } finally {
      setSending(false);
    }
  };

  const handleBack = () => {
    setSelectedEmail(null);
  };

  const getFilteredEmails = () => {
    const byFolder = activeFolder === 'starred'
      ? emails.filter(e => e.starred)
      : emails.filter(e => e.folder === activeFolder);

    const query = searchQuery.trim().toLowerCase();
    if (!query) {
      return byFolder;
    }

    return byFolder.filter(e =>
      (e.subject || '').toLowerCase().includes(query) ||
      (e.sender || '').toLowerCase().includes(query) ||
      (e.email || '').toLowerCase().includes(query) ||
      (e.body || '').toLowerCase().includes(query)
    );
  };

  const filteredEmails = getFilteredEmails();

  // Render current page
  const renderPage = () => {
    if (currentPage === 'profile') {
      return (
        <ProfilePage
          resume={resume}
          resumeLoading={resumeLoading}
          onResumeUpload={handleResumeUpload}
          onResumeRemove={handleResumeRemove}
        />
      );
    }
    if (currentPage === 'create-campaign') {
      return (
        <CampaignCreationPage
          onCreateCampaign={handleCreateCampaign}
          onCancel={() => setCurrentPage('campaigns')}
          resume={resume}
          isSubmitting={campaignAction.type === 'creating' || campaignAction.type === 'sending'}
        />
      );
    }
    if (currentPage === 'campaigns') {
      const activeSelectedCampaign = selectedCampaign
        ? campaigns.find(c => c.id === selectedCampaign.id) || selectedCampaign
        : null;

      if (activeSelectedCampaign) {
        return (
          <CampaignDetailView
            campaign={activeSelectedCampaign}
            resume={resume}
            campaignNotice={campaignNotice}
            onDismissNotice={() => setCampaignNotice(null)}
            actionCampaignId={campaignAction.id}
            actionType={campaignAction.type}
            onBack={() => setSelectedCampaign(null)}
            onRefresh={loadCampaigns}
            onSendCampaign={handleSendCampaign}
            onCancelCampaign={handleCancelCampaign}
            onDeleteCampaign={handleDeleteCampaign}
          />
        );
      }

      return (
        <CampaignsPage
          campaigns={campaigns}
          campaignsLoading={campaignsLoading}
          resume={resume}
          campaignNotice={campaignNotice}
          onDismissNotice={() => setCampaignNotice(null)}
          actionCampaignId={campaignAction.id}
          actionType={campaignAction.type}
          onRefresh={loadCampaigns}
          onNewCampaign={() => {
            setCampaignNotice(null);
            setCurrentPage('create-campaign');
          }}
          onSelectCampaign={(c) => {
            setCampaignNotice(null);
            setSelectedCampaign(c);
          }}
          onSendCampaign={handleSendCampaign}
          onCancelCampaign={handleCancelCampaign}
        />
      );
    }
    if (currentPage === 'template') {
      return <TemplatePage />;
    }
    if (currentPage === 'analytics') {
      return <AnalyticsPage campaigns={campaigns} />;
    }
    if (currentPage === 'inbox') {
      if (selectedEmail) {
        return (
          <EmailViewPage
            selectedEmail={selectedEmail}
            onBack={handleBack}
            onToggleRead={toggleRead}
            onToggleStar={toggleStar}
          />
        );
      }
      return (
        <>
          <div className="border-b border-gray-200 p-4">
            <div className="flex items-center gap-4 mb-4">
              {!gmailConnected ? (
                <button
                  onClick={connectGmail}
                  className="bg-green-600 hover:bg-green-700 text-white px-4 py-2 rounded text-sm font-medium"
                >
                  Connect Gmail
                </button>
              ) : (
                <>
                  <div className="text-sm text-gray-600">
                    Connected: {gmailEmail}
                  </div>
                  <button
                    onClick={syncEmails}
                    disabled={syncing}
                    className="bg-blue-600 hover:bg-blue-700 disabled:bg-gray-400 text-white px-4 py-2 rounded text-sm font-medium flex items-center gap-2"
                  >
                    <RefreshCw className={`w-4 h-4 ${syncing ? 'animate-spin' : ''}`} />
                    {syncing ? 'Syncing...' : 'Sync Emails'}
                  </button>
                </>
              )}
            </div>
            <div className="flex-1 flex items-center bg-gray-100 rounded-lg px-4 py-2">
              <Search className="w-5 h-5 text-gray-600 mr-3" />
              <input
                type="text"
                placeholder="Search mail"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="flex-1 bg-transparent outline-none text-gray-700"
              />
            </div>
          </div>
          <EmailListView
            filteredEmails={filteredEmails}
            activeFolder={activeFolder}
            onEmailClick={handleEmailClick}
            onToggleStar={toggleStar}
            onRefresh={loadEmails}
          />
        </>
      );
    }
  };

  return (
    <div className="flex h-screen bg-white">
      {/* Sidebar */}
      <div className="w-64 border-r border-gray-200 flex flex-col">
        <div className="p-4 flex items-center gap-3">
          <Menu className="w-6 h-6 text-gray-600 cursor-pointer" />
          <Mail className="w-8 h-8 text-blue-600" />
          <span className="text-xl text-gray-700 font-medium">MAIL-CO</span>
        </div>

        <div className="px-4 mb-4">
          <button
            onClick={() => setIsComposeOpen(true)}
            className="bg-blue-100 hover:bg-blue-200 text-gray-800 font-medium py-3 px-6 rounded-2xl flex items-center gap-3 shadow-sm transition-all w-full"
          >
            <div className="w-10 h-10 flex items-center justify-center">
              <svg className="w-8 h-8" viewBox="0 0 24 24" fill="none">
                <path d="M3 3h18v18H3z" fill="#4285f4" />
                <path d="M3 3l9 9" stroke="white" strokeWidth="2" />
              </svg>
            </div>
            <span>Compose</span>
          </button>
        </div>

        <div className="flex-1 overflow-y-auto">
          {menuItems.map(item => {
            const Icon = item.icon;
            const isActive = currentPage === item.page;
            return (
              <div
                key={item.id}
                onClick={() => {
                  setCurrentPage(item.page);
                  if (item.page === 'inbox') {
                    setActiveFolder('inbox');
                    setSelectedEmail(null);
                    if (hasLiveScheduledOrSending) {
                      loadCampaigns({ silent: true });
                    }
                  }
                  if (item.page === 'campaigns') {
                    setSelectedCampaign(null);
                    loadCampaigns({ silent: true });
                  }
                }}
                className={`flex items-center gap-4 px-6 py-2 cursor-pointer hover:bg-gray-100 rounded-r-full mr-2 ${isActive ? 'bg-blue-100 text-blue-600 font-medium' : 'text-gray-700'
                  }`}
              >
                <Icon className="w-5 h-5" />
                <span className="flex-1">{item.name}</span>
              </div>
            );
          })}

          {currentPage === 'inbox' && (
            <div className="mt-4 pt-4 border-t border-gray-200">
              {folders.slice(1).map(folder => {
                const Icon = folder.icon;
                const isActive = activeFolder === folder.id;
                return (
                  <div
                    key={folder.id}
                    onClick={() => {
                      setActiveFolder(folder.id);
                      setSelectedEmail(null);
                      if (folder.id === 'sent' && hasLiveScheduledOrSending) {
                        loadCampaigns({ silent: true });
                      }
                    }}
                    className={`flex items-center gap-4 px-6 py-2 cursor-pointer hover:bg-gray-100 rounded-r-full mr-2 ${isActive ? 'bg-blue-100 text-blue-600 font-medium' : 'text-gray-700'
                      }`}
                  >
                    <Icon className="w-5 h-5" />
                    <span className="flex-1">{folder.name}</span>
                    {folder.count > 0 && (
                      <span className="text-sm">{folder.count}</span>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Main Content */}
      <div className="flex-1 flex flex-col">
        {renderPage()}
      </div>

      {/* Compose Window */}
      {isComposeOpen && (
        <div className={`fixed ${composeMinimized ? 'bottom-0 right-4' : 'bottom-0 right-4'} w-96 bg-white rounded-t-lg shadow-2xl border border-gray-300 z-50`}>
          <div className="bg-gray-900 text-white px-4 py-3 rounded-t-lg flex items-center justify-between">
            <span className="font-medium">New Message</span>
            <div className="flex items-center gap-2">
              <button
                onClick={() => setComposeMinimized(!composeMinimized)}
                className="hover:bg-gray-700 p-1 rounded"
              >
                <Minimize2 className="w-4 h-4" />
              </button>
              <button
                onClick={() => setIsComposeOpen(false)}
                className="hover:bg-gray-700 p-1 rounded"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          {!composeMinimized && (
            <div className="flex flex-col h-96">
              <div className="border-b border-gray-200 px-4 py-2">
                <input
                  type="text"
                  placeholder="Recipients"
                  className="w-full outline-none text-sm"
                  value={composeTo}
                  onChange={(e) => setComposeTo(e.target.value)}
                />
              </div>
              <div className="border-b border-gray-200 px-4 py-2">
                <input
                  type="text"
                  placeholder="Subject"
                  className="w-full outline-none text-sm"
                  value={composeSubject}
                  onChange={(e) => setComposeSubject(e.target.value)}
                />
              </div>

              <textarea
                className="flex-1 px-4 py-2 outline-none resize-none text-sm"
                placeholder="Compose email"
                value={composeBody}
                onChange={(e) => setComposeBody(e.target.value)}
              />

              {/* Attachments List */}
              {composeAttachments.length > 0 && (
                <div className="px-4 py-2 flex flex-wrap gap-2 border-t border-gray-100 bg-gray-50 max-h-24 overflow-y-auto">
                  {composeAttachments.map((file, index) => (
                    <div key={index} className="flex items-center gap-1 bg-white border border-gray-200 rounded px-2 py-1 text-xs text-gray-700">
                      <span className="truncate max-w-[150px]">{file.name}</span>
                      <button onClick={() => removeAttachment(index)} className="hover:text-red-500">
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                  ))}
                </div>
              )}

              <div className="border-t border-gray-200 px-4 py-3 flex items-center justify-between">
                <button
                  onClick={handleSendEmail}
                  disabled={sending}
                  className="bg-blue-600 hover:bg-blue-700 disabled:bg-gray-400 text-white px-4 py-2 rounded text-sm font-medium flex items-center gap-2"
                >
                  {sending ? 'Sending...' : 'Send'}
                  <Send className="w-4 h-4" />
                </button>
                <div className="flex items-center gap-2">
                  <input
                    type="file"
                    ref={fileInputRef}
                    onChange={handleFileChange}
                    className="hidden"
                    multiple
                  />
                  <button
                    onClick={handleAttachmentClick}
                    className="p-2 hover:bg-gray-100 rounded"
                    title="Attach file"
                  >
                    <Paperclip className="w-4 h-4 text-gray-600" />
                  </button>
                  <button className="p-2 hover:bg-gray-100 rounded">
                    <Trash2 className="w-4 h-4 text-gray-600" />
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
