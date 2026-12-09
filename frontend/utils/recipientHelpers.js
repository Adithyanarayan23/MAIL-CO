// ============================================================
// MODULE: Recipient Parsing and Merging Utilities
// ============================================================
// PURPOSE:
// Pure helper functions for deduplicating manual recipient lines,
// merging spreadsheet-uploaded recipient metadata without data
// loss, and building structured campaign recipient payloads.
//
// RESPONSIBILITIES:
// - Parse newline-delimited recipient text case-insensitively
// - Merge uploaded CSV/Excel recipient objects with manual entries
//   while preserving first-seen ordering and backfilling metadata
// - Build canonical structured recipient objects for POST /api/campaigns
// ============================================================

// SECTION 01: Line Deduplication

/**
 * Extract trimmed, non-empty, case-insensitively deduplicated email lines
 * while preserving the user's original casing and first-seen line order.
 *
 * @param {string} text - Raw textarea value (one recipient email per line).
 * @returns {string[]}
 */
export function getUniqueRecipientEmails(text) {
  if (!text || typeof text !== 'string') return [];
  const seen = new Set();
  const result = [];
  text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .forEach((emailLine) => {
      const key = emailLine.toLowerCase();
      if (!seen.has(key)) {
        seen.add(key);
        result.push(emailLine);
      }
    });
  return result;
}

// SECTION 02: Uploaded Recipient Metadata Merging

/**
 * Merge newly uploaded recipient rows (from POST /api/recipients/upload) with
 * existing textarea text and stored structured metadata records.
 *
 * Why non-destructive field backfilling is used:
 *   A user may type an address manually before uploading a CSV that contains rich
 *   personalization fields (name, company, position, industry, location) for that
 *   same address—or upload multiple files. Preferring non-empty incoming fields
 *   while falling back to existing fields prevents losing personalization metadata.
 *
 * @param {string} currentRecipientsText - Current newline-delimited textarea text.
 * @param {Record<string, object>} currentRecords - Existing metadata map keyed by lowercase email.
 * @param {Array<string|object>} uploadedItems - `data.recipients` returned by the upload endpoint.
 * @returns {{ nextRecords: Record<string, object>, mergedText: string }}
 */
export function mergeUploadedRecipients(currentRecipientsText, currentRecords, uploadedItems) {
  const nextRecords = { ...(currentRecords || {}) };
  const uploadedEmails = [];

  (Array.isArray(uploadedItems) ? uploadedItems : []).forEach((item) => {
    const record =
      typeof item === 'string'
        ? {
            email: item.trim(),
            name: '',
            company: '',
            position: '',
            industry: '',
            location: '',
          }
        : {
            email: (item?.email || '').trim(),
            name: (item?.name || '').trim(),
            company: (item?.company || '').trim(),
            position: (item?.position || '').trim(),
            industry: (item?.industry || '').trim(),
            location: (item?.location || '').trim(),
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

  const existingEmails = getUniqueRecipientEmails(currentRecipientsText);
  const seen = new Set();
  const mergedEmails = [];

  [...existingEmails, ...uploadedEmails].forEach((emailAddr) => {
    const key = emailAddr.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      mergedEmails.push(nextRecords[key]?.email || emailAddr);
    }
  });

  return {
    nextRecords,
    mergedText: mergedEmails.join('\n'),
  };
}

// SECTION 03: Structured Campaign Payload Assembly

/**
 * Map deduplicated recipient email lines onto full structured recipient objects
 * suitable for the POST /api/campaigns request payload.
 *
 * @param {string[]} uniqueEmails - Deduplicated email list from getUniqueRecipientEmails().
 * @param {Record<string, object>} recipientRecords - Metadata lookup keyed by lowercase email.
 * @returns {Array<{email: string, name: string, company: string, position: string, industry: string, location: string}>}
 */
export function buildStructuredRecipients(uniqueEmails, recipientRecords) {
  const records = recipientRecords || {};
  return (Array.isArray(uniqueEmails) ? uniqueEmails : []).map((emailLine) => {
    const key = emailLine.toLowerCase();
    const stored = records[key];
    return {
      email: stored?.email || emailLine,
      name: stored?.name || '',
      company: stored?.company || '',
      position: stored?.position || '',
      industry: stored?.industry || '',
      location: stored?.location || '',
    };
  });
}
