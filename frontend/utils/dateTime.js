// ============================================================
// MODULE: Date, Time, and Timezone Utilities
// ============================================================
// PURPOSE:
// Provides IANA timezone normalization, validation, DST-safe
// wall-clock to UTC conversion, and human-readable schedule
// formatting for scheduled email campaigns.
//
// RESPONSIBILITIES:
// - Normalize and validate IANA timezone identifiers via Intl
// - Detect the user's browser timezone and build selector options
// - Compute default future schedule inputs and today's min date
// - Resolve local wall-clock dates/times across DST boundaries
// - Format stored UTC ISO timestamps back into target timezones
// ============================================================

// SECTION 01: Imports

import { LEGACY_TIMEZONE_ALIASES, PREFERRED_TIMEZONES } from '../constants/timezones.js';

// SECTION 02: Internal Formatting Helpers

/**
 * Zero-pad a non-negative integer to at least two digits.
 *
 * @param {number} num
 * @returns {string}
 */
function pad2(num) {
  return String(num).padStart(2, '0');
}

/**
 * Extract numeric wall-clock calendar components for a UTC epoch timestamp
 * rendered inside a validated IANA timezone.
 *
 * Why 'h23' + hour===24 normalization is used:
 *   Some V8/ICU builds emit "24" for midnight under en-CA formatToParts;
 *   coercing 24 -> 0 ensures Date.UTC() never rolls forward to the next day.
 *
 * @param {number} epochMs - Milliseconds since Unix epoch.
 * @param {string} timeZone - Validated IANA timezone identifier.
 * @returns {{year: number, month: number, day: number, hour: number, minute: number, second: number, asUtcMs: number}}
 */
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

// SECTION 03: Timezone Normalization and Discovery

/**
 * Normalize an IANA timezone string, resolving legacy aliases and falling back to 'UTC'.
 *
 * @param {string|null|undefined} tz
 * @returns {string}
 */
export function normalizeTimezoneId(tz) {
  if (!tz || typeof tz !== 'string') return 'UTC';
  const trimmed = tz.trim();
  if (!trimmed) return 'UTC';
  if (trimmed.toUpperCase() === 'UTC') return 'UTC';
  return LEGACY_TIMEZONE_ALIASES[trimmed] || trimmed;
}

/**
 * Check whether an identifier is a safe, supported IANA timezone recognized by Intl.
 *
 * Rejects path-traversal sequences ('..', leading '/', '\') so values match backend
 * zoneinfo validation rules.
 *
 * @param {string|null|undefined} tz
 * @returns {boolean}
 */
export function isValidTimezoneId(tz) {
  if (!tz || typeof tz !== 'string') return false;
  const normalized = normalizeTimezoneId(tz);
  if (
    !normalized ||
    normalized.startsWith('/') ||
    normalized.includes('..') ||
    normalized.includes('\\')
  ) {
    return false;
  }
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: normalized });
    return true;
  } catch {
    return false;
  }
}

/**
 * Detect the browser's active IANA timezone, falling back to 'UTC' if unavailable.
 *
 * @returns {string}
 */
export function detectUserTimezone() {
  try {
    const raw = Intl.DateTimeFormat().resolvedOptions().timeZone;
    const normalized = normalizeTimezoneId(raw);
    return isValidTimezoneId(normalized) ? normalized : 'UTC';
  } catch {
    return 'UTC';
  }
}

/**
 * Build a deduplicated list of selectable IANA timezones, prioritizing the
 * currently selected zone, detected user zone, and PREFERRED_TIMEZONES.
 *
 * @param {string} [currentTz]
 * @returns {string[]}
 */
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

// SECTION 04: Schedule Input Defaults and Calendar Bounds

/**
 * Compute default { date, time } schedule inputs 1 hour ahead, rounded up to 15 minutes.
 *
 * @param {string} timeZone
 * @param {number} [nowMs=Date.now()]
 * @returns {{date: string, time: string}}
 */
export function getDefaultScheduleInputs(timeZone, nowMs = Date.now()) {
  const safeTz = isValidTimezoneId(timeZone) ? normalizeTimezoneId(timeZone) : 'UTC';
  const futureMs = nowMs + 60 * 60 * 1000;
  const roundedMs = Math.ceil(futureMs / (15 * 60 * 1000)) * (15 * 60 * 1000);
  const parts = getWallPartsInTimezone(roundedMs, safeTz);
  return {
    date: `${parts.year}-${pad2(parts.month)}-${pad2(parts.day)}`,
    time: `${pad2(parts.hour)}:${pad2(parts.minute)}`,
  };
}

/**
 * Compute the YYYY-MM-DD minimum selectable date string in the given timezone.
 *
 * @param {string} timeZone
 * @param {number} [nowMs=Date.now()]
 * @returns {string}
 */
export function getTodayDateInputInTimezone(timeZone, nowMs = Date.now()) {
  const safeTz = isValidTimezoneId(timeZone) ? normalizeTimezoneId(timeZone) : 'UTC';
  const parts = getWallPartsInTimezone(nowMs, safeTz);
  return `${parts.year}-${pad2(parts.month)}-${pad2(parts.day)}`;
}

// SECTION 05: Scheduled Timestamp Resolution and Formatting

/**
 * Validate and convert a local wall-clock date/time + IANA timezone into an
 * offset-explicit ISO-8601 timestamp matching the backend's scheduledAt contract.
 *
 * Why two-pass offset resolution + round-trip verification is used:
 * - A single offset lookup at targetWallAsUtcMs can pick the pre-transition offset
 *   when the target time sits near a DST boundary. Recomputing the offset at
 *   candidateUtcMs converges accurately onto the true UTC instant (resolving
 *   fall-back repeated-hour times deterministically to their first occurrence).
 * - Round-tripping resolvedUtcMs back into wall-clock parts detects nonexistent
 *   spring-forward DST gap times (e.g., 02:30 during US spring-forward) and rejects them.
 *
 * @param {string} dateStr - YYYY-MM-DD string.
 * @param {string} timeStr - HH:MM or HH:MM:SS string.
 * @param {string} timeZone - IANA timezone identifier.
 * @param {number} [nowMs=Date.now()] - Reference epoch milliseconds for future validation.
 * @returns {{valid: boolean, error?: string, scheduledAt?: string, scheduledTimezone?: string, utcIso?: string, utcMs?: number, dateLabel?: string, timeLabel?: string}}
 */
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
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > 31 ||
    hour < 0 ||
    hour > 23 ||
    minute < 0 ||
    minute > 59 ||
    second < 0 ||
    second > 59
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
  const offsetPass1 =
    getWallPartsInTimezone(targetWallAsUtcMs, normalizedTz).asUtcMs - targetWallAsUtcMs;
  const candidateUtcMs = targetWallAsUtcMs - offsetPass1;
  const offsetPass2 =
    getWallPartsInTimezone(candidateUtcMs, normalizedTz).asUtcMs - candidateUtcMs;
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
      error:
        'Selected local time falls in a daylight-saving transition gap. Please pick another time.',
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

/**
 * Format a campaign's stored ISO-8601 scheduledAt timestamp in its scheduledTimezone.
 *
 * @param {string|null|undefined} scheduledAt
 * @param {string|null|undefined} scheduledTimezone
 * @returns {{dateLabel: string, timeLabel: string, timezoneLabel: string, utcIso: string}|null}
 */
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
