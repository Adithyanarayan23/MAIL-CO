// ============================================================
// MODULE: Campaign Card Component
// ============================================================
// PURPOSE:
// Renders an individual campaign summary card on the Campaigns
// dashboard, displaying status, schedule details, alerts,
// delivery stats, resume attachment state, and action buttons.
//
// RESPONSIBILITIES:
// - Display campaign header, creation date, recipient total, and StatusBadge
// - Display formatted schedule banner, cooperative-stop notice, and lastError
// - Render CampaignStatsGrid and contextual Send/Cancel/Stop buttons
// - Stop click propagation on inline action buttons so card click opens details
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { AlertCircle, Clock, FileText, Mail } from 'lucide-react';

import { getCampaignStatusMeta } from '../../utils/campaignStatus.js';
import { formatCampaignSchedule } from '../../utils/dateTime.js';
import { StatusBadge } from '../common/StatusBadge.jsx';
import { CampaignStatsGrid } from './CampaignStatsGrid.jsx';

// SECTION 02: Component Definition

/**
 * Clickable campaign summary card rendered inside CampaignsPage.
 *
 * @param {object} props
 * @param {object} props.campaign
 * @param {{name: string}|null} props.resume
 * @param {number|string|null} props.actionCampaignId
 * @param {string|null} props.actionType
 * @param {(campaign: object) => void} props.onSelectCampaign
 * @param {(campaignId: number) => void} props.onSendCampaign
 * @param {((campaign: object) => void)|undefined} [props.onCancelCampaign]
 * @returns {JSX.Element}
 */
export function CampaignCard({
  campaign,
  resume,
  actionCampaignId,
  actionType,
  onSelectCampaign,
  onSendCampaign,
  onCancelCampaign,
}) {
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
  // Disable action buttons across all cards while any campaign mutation is active
  // to prevent concurrent conflicting send/cancel/delete requests.
  const isAnyActionBusy = Boolean(actionType);

  return (
    <div
      className="bg-white border border-gray-200 rounded-lg p-6 hover:shadow-md transition-shadow cursor-pointer"
      onClick={() => onSelectCampaign(campaign)}
    >
      <div className="flex items-start justify-between mb-4">
        <div>
          <h3 className="text-lg font-medium text-gray-900">{campaign.name}</h3>
          <p className="text-sm text-gray-500">
            Created{' '}
            {campaign.createdAt ? new Date(campaign.createdAt).toLocaleDateString() : 'N/A'}
            {' • '}
            {totalCount} {totalCount === 1 ? 'recipient' : 'recipients'}
          </p>
        </div>
        <StatusBadge label={statusMeta.label} badgeClass={statusMeta.badgeClass} />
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
          <span>
            Date: <strong>{scheduleInfo.dateLabel}</strong>
          </span>
          <span>
            Time: <strong>{scheduleInfo.timeLabel}</strong>
          </span>
          <span>
            Timezone: <strong>{scheduleInfo.timezoneLabel}</strong>
          </span>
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

      <CampaignStatsGrid
        totalCount={totalCount}
        sentCount={sentCount}
        failedCount={failedCount}
        openedCount={openedCount}
        repliedCount={repliedCount}
        className="mb-4"
      />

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
        </div>
      </div>
    </div>
  );
}

export default CampaignCard;
