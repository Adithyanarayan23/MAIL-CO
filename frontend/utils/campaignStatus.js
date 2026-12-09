// ============================================================
// MODULE: Campaign Status and Transition Utilities
// ============================================================
// PURPOSE:
// Maps backend campaign and recipient delivery states into UI
// display metadata and detects meaningful delivery transitions
// for local Sent-folder synchronization.
//
// RESPONSIBILITIES:
// - Map campaign statuses (including cooperative stop & partial failure)
//   to human-readable labels and Tailwind badge classes
// - Map per-recipient delivery records so terminal failed/cancelled
//   campaigns never display unsent recipients as 'Pending'
// - Snapshot campaign status/sent counts and detect completion or
//   new sent emails without triggering redundant /api/emails calls
// ============================================================

// SECTION 01: Campaign and Recipient Badge Metadata

/**
 * Derive human-readable status label and Tailwind pill classes for a campaign.
 *
 * Distinguishes cooperative stop in progress (`status === 'sending'` with
 * `cancelRequested === true`) from a completed cancellation (`status === 'cancelled'`).
 *
 * @param {object|null|undefined} campaign
 * @returns {{label: string, badgeClass: string}}
 */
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

/**
 * Derive delivery badge metadata for an individual campaign recipient.
 *
 * Why `campaignStatus` is consulted for unrecorded recipients:
 *   The backend only writes per-recipient entries to `campaign.emails` as each send
 *   attempt completes. If a campaign fails during preflight/recovery or is cancelled
 *   mid-run, remaining recipients have no delivery record and must appear as
 *   'Not Sent' or 'Not Sent (Cancelled)' rather than 'Pending'.
 *
 * @param {object|undefined} deliveryRecord
 * @param {string|undefined} campaignStatus
 * @returns {{status: string, label: string, badgeClass: string}}
 */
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
    return {
      status: 'cancelled',
      label: 'Not Sent (Cancelled)',
      badgeClass: 'bg-gray-200 text-gray-700',
    };
  }
  return { status: 'pending', label: 'Pending', badgeClass: 'bg-gray-100 text-gray-600' };
}

// SECTION 02: Sent-Folder Sync Transition Detection

/**
 * Build a compact lookup map of `{ status, sentCount }` keyed by campaign ID.
 *
 * @param {Array<object>} campaigns
 * @returns {Map<any, {status: string, sentCount: number}>}
 */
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

/**
 * Determine whether a fresh campaign list update warrants refreshing local Sent emails.
 *
 * Returns false on the initial mount snapshot (`prevSnapshotMap === null`) and on idle
 * polls so `/api/emails?folder=all` is only queried when background sending actually
 * delivers new messages or transitions an active campaign to `completed`.
 *
 * @param {Map<any, {status: string, sentCount: number}>|null} prevSnapshotMap
 * @param {Array<object>} nextCampaigns
 * @returns {boolean}
 */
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
