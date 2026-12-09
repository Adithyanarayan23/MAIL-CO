// ============================================================
// MODULE: Campaign Detail Page
// ============================================================
// PURPOSE:
// Renders the detailed inspection view for a single campaign,
// including schedule metadata, cooperative cancellation state,
// last error diagnostics, progress bar, and per-recipient
// delivery statuses.
//
// RESPONSIBILITIES:
// - Display campaign status badge and Send/Cancel/Stop/Delete actions
// - Surface cooperative-stop, cancelled, and lastError alert banners
// - Summarize schedule date/time, timezone (with UTC ISO), and resume state
// - Render delivery progress bar and per-recipient delivery status list
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { AlertCircle, ArrowLeft, Clock, RefreshCw, Trash2 } from 'lucide-react';

import { CampaignNoticeBanner } from '../components/campaigns/CampaignNoticeBanner.jsx';
import { getCampaignStatusMeta, getRecipientDeliveryMeta } from '../utils/campaignStatus.js';
import { formatCampaignSchedule } from '../utils/dateTime.js';

// SECTION 02: Component Definition and Derived Metrics

/**
 * Detailed single-campaign inspection page.
 *
 * Exported as both `CampaignDetailView` (preserving regression test compatibility)
 * and `CampaignDetailPage` / default export.
 *
 * @param {object} props
 * @param {object} props.campaign
 * @param {{name: string}|null} props.resume
 * @param {{type: string, message: string}|null} props.campaignNotice
 * @param {() => void} props.onDismissNotice
 * @param {number|string|null} props.actionCampaignId
 * @param {string|null} props.actionType
 * @param {() => void} props.onBack
 * @param {(opts?: {force?: boolean, silent?: boolean}) => void} props.onRefresh
 * @param {(campaignId: number) => void} props.onSendCampaign
 * @param {((campaign: object) => void)|undefined} [props.onCancelCampaign]
 * @param {((campaign: object) => void)|undefined} [props.onDeleteCampaign]
 * @returns {JSX.Element}
 */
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

  // Index recorded delivery outcomes by lowercase email for O(1) recipient row lookup.
  const deliveryByEmail = {};
  (Array.isArray(campaign.emails) ? campaign.emails : []).forEach((rec) => {
    if (rec && rec.recipient) {
      deliveryByEmail[String(rec.recipient).trim().toLowerCase()] = rec;
    }
  });

  // SECTION 03: UI Rendering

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
                <span
                  className={`px-3 py-1 rounded-full text-sm font-medium ${statusMeta.badgeClass}`}
                >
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
                {isThisCampaignBusy && actionType === 'cancelling'
                  ? 'Cancelling...'
                  : 'Cancel Schedule'}
              </button>
            )}

            {campaign.status === 'sending' && !campaign.cancelRequested && onCancelCampaign && (
              <button
                onClick={() => onCancelCampaign(campaign)}
                disabled={isAnyActionBusy}
                className="border border-amber-400 hover:bg-amber-50 text-amber-800 disabled:opacity-50 px-4 py-2 rounded text-sm font-medium"
              >
                {isThisCampaignBusy && actionType === 'cancelling'
                  ? 'Requesting Stop...'
                  : 'Stop Sending'}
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
                The backend will stop sending before the next recipient. Emails already sent remain
                recorded.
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
          <h2 className="text-lg font-medium text-gray-900 mb-4">
            Schedule &amp; Delivery Details
          </h2>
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
                const emailAddr = typeof entry === 'string' ? entry : entry?.email || '';
                const name = typeof entry === 'object' && entry ? entry.name : '';
                const company = typeof entry === 'object' && entry ? entry.company : '';
                const position = typeof entry === 'object' && entry ? entry.position : '';
                const delivery = deliveryByEmail[emailAddr.trim().toLowerCase()];
                const recMeta = getRecipientDeliveryMeta(delivery, campaign.status);

                return (
                  <div
                    key={`${emailAddr}-${idx}`}
                    className="py-3 flex items-center justify-between gap-4 text-sm"
                  >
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

export const CampaignDetailPage = CampaignDetailView;
export default CampaignDetailView;
