// ============================================================
// MODULE: Email Matching and Filtering Utilities
// ============================================================
// PURPOSE:
// Pure helper functions for matching heterogeneous email IDs,
// computing mailbox folder counts, and filtering local emails
// by active folder and search query.
//
// RESPONSIBILITIES:
// - Compare email records across integer local IDs and Gmail hex IDs
// - Filter email arrays by folder ('inbox', 'starred', 'sent', 'drafts')
//   and case-insensitive search queries across subject/sender/email/body
// ============================================================

// SECTION 01: Email Identifier Matching

/**
 * Match an email object against a target ID across both `id` and `gmail_id`.
 *
 * Why string coercion is required:
 *   Campaign sends generate integer millisecond IDs, single compose sends generate
 *   `sent_<ms>` string IDs, and synced Gmail messages carry hexadecimal string IDs.
 *
 * @param {object|null|undefined} emailObj
 * @param {string|number|null|undefined} targetId
 * @returns {boolean}
 */
export function matchesEmailIdentifier(emailObj, targetId) {
  if (!emailObj || targetId === undefined || targetId === null) return false;
  const targetStr = String(targetId);
  return (
    (emailObj.id !== undefined && emailObj.id !== null && String(emailObj.id) === targetStr) ||
    (emailObj.gmail_id !== undefined &&
      emailObj.gmail_id !== null &&
      String(emailObj.gmail_id) === targetStr)
  );
}

// SECTION 02: Folder and Search Filtering

/**
 * Filter normalized email records by the active mailbox folder and search query.
 *
 * @param {Array<object>} emails - Full list of local email records.
 * @param {string} activeFolder - 'inbox' | 'starred' | 'sent' | 'drafts'.
 * @param {string} searchQuery - Raw search input text.
 * @returns {Array<object>}
 */
export function filterEmailsByFolderAndQuery(emails, activeFolder, searchQuery) {
  if (!Array.isArray(emails)) return [];

  const byFolder =
    activeFolder === 'starred'
      ? emails.filter((e) => e.starred)
      : emails.filter((e) => e.folder === activeFolder);

  const query = (searchQuery || '').trim().toLowerCase();
  if (!query) {
    return byFolder;
  }

  return byFolder.filter(
    (e) =>
      (e.subject || '').toLowerCase().includes(query) ||
      (e.sender || '').toLowerCase().includes(query) ||
      (e.email || '').toLowerCase().includes(query) ||
      (e.body || '').toLowerCase().includes(query)
  );
}
