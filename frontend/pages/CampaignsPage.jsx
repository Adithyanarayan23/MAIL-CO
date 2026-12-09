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
// - Render loading state, empty state, and CampaignCard list items
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { Plus, RefreshCw, Users } from 'lucide-react';

import { CampaignCard } from '../components/campaigns/CampaignCard.jsx';
import { CampaignNoticeBanner } from '../components/campaigns/CampaignNoticeBanner.jsx';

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
            {campaigns.map((campaign) => (
              <CampaignCard
                key={campaign.id}
                campaign={campaign}
                resume={resume}
                actionCampaignId={actionCampaignId}
                actionType={actionType}
                onSelectCampaign={onSelectCampaign}
                onSendCampaign={onSendCampaign}
                onCancelCampaign={onCancelCampaign}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export default CampaignsPage;
