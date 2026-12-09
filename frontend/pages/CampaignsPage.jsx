// ============================================================
// MODULE: Campaigns Dashboard Page
// ============================================================
// PURPOSE:
// Displays all outreach campaigns with real-time status badges,
// schedule metadata, delivery counters, and inline Send, Cancel
// Schedule, and Stop Sending controls.
//
// RESPONSIBILITIES:
// - Render header Refresh and New Campaign controls
// - Surface dismissible CampaignNoticeBanner notifications
// - Render loading state, empty state, and clickable campaign cards
// - Enforce cross-card global action disabled states during mutations
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { AlertCircle, Clock, FileText, Mail, Plus, RefreshCw, Users } from 'lucide-react';

import { CampaignNoticeBanner } from '../components/campaigns/CampaignNoticeBanner.jsx';
import { getCampaignStatusMeta } from '../utils/campaignStatus.js';
import { formatCampaignSchedule } from '../utils/dateTime.js';

// SECTION 02: Component Definition and UI Rendering

/**
 * Campaign dashboard list page.
 *
 * @param {object} props
 * @param {Array<object>} props.campaigns
 * @param {boolean} props.campaignsLoading
 * @param {{name: string}|null} props.resume
 * @param {{type: string, message: string}|null} props.campaignNotice
 * @param {() => void} props.onDismissNotice
 * @param {number|string|null} props.actionCampaignId
 * @param {string|null} props.actionType
 * @param {(opts?: {force?: boolean, silent?: boolean}) => void} props.onRefresh
 * @param {() => void} props.onNewCampaign
 * @param {(campaign: object) => void} props.onSelectCampaign
 * @param {(campaignId: number) => void} props.onSendCampaign
 * @param {((campaign: object) => void)|undefined} [props.onCancelCampaign]
 * @returns {JSX.Element}
 */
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
            {campaigns.map((campaign) => {
              const statusMeta = getCampaignStatusMeta(campaign);
              const scheduleInfo = formatCampaignSchedule(
                campaign.scheduledAt,
                campaign.scheduledTimezone
              );
              const stats = campaign.stats || {};
              const totalCount =
                stats.total ?? (campaign.recipients ? campaign.recipients.length : 0);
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
                  key={campaign.id}
                  className="bg-white border border-gray-200 rounded-lg p-6 hover:shadow-md transition-shadow cursor-pointer"
                  onClick={() => onSelectCampaign(campaign)}
                >
                  <div className="flex items-start justify-between mb-4">
                    <div>
                      <h3 className="text-lg font-medium text-gray-900">{campaign.name}</h3>
                      <p className="text-sm text-gray-500">
                        Created{' '}
                        {campaign.createdAt
                          ? new Date(campaign.createdAt).toLocaleDateString()
                          : 'N/A'}
                        {' • '}
                        {totalCount} {totalCount === 1 ? 'recipient' : 'recipients'}
                      </p>
                    </div>
                    <span
                      className={`px-3 py-1 rounded-full text-sm font-medium ${statusMeta.badgeClass}`}
                    >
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
                      <span>
                        Cancellation requested — sending will stop before the next recipient.
                      </span>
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

                    <div
                      className="flex items-center gap-2"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {campaign.status === 'draft' && (
                        <button
                          onClick={() => onSendCampaign(campaign.id)}
                          disabled={isAnyActionBusy}
                          className="bg-green-600 hover:bg-green-700 disabled:bg-gray-300 text-white px-4 py-2 rounded text-sm font-medium"
                        >
                          {isThisCampaignBusy && actionType === 'sending'
                            ? 'Sending...'
                            : 'Send Campaign'}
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

                      {campaign.status === 'sending' &&
                        !campaign.cancelRequested &&
                        onCancelCampaign && (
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
            })}
          </div>
        )}
      </div>
    </div>
  );
}

export default CampaignsPage;
