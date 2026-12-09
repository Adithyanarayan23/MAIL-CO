// ============================================================
// MODULE: Timezone Constants
// ============================================================
// PURPOSE:
// Provides static IANA timezone alias mappings and a curated
// priority list of common timezones for campaign scheduling.
//
// RESPONSIBILITIES:
// - Map deprecated/legacy IANA identifiers to canonical zones
// - Define preferred timezones displayed at the top of selectors
// ============================================================

// SECTION 01: Legacy Timezone Aliases

/**
 * Legacy IANA timezone aliases reported by older browsers or OS
 * locales mapped to their modern canonical IANA identifiers so
 * frontend display and backend zoneinfo validation stay aligned.
 */
export const LEGACY_TIMEZONE_ALIASES = {
  'Asia/Calcutta': 'Asia/Kolkata',
};

// SECTION 02: Preferred Timezone Ordering

/**
 * Curated list of frequently used IANA timezones surfaced ahead
 * of the full Intl.supportedValuesOf('timeZone') catalog.
 */
export const PREFERRED_TIMEZONES = [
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
