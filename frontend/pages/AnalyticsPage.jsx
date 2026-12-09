// ============================================================
// MODULE: Analytics Page
// ============================================================
// PURPOSE:
// Displays aggregate campaign outreach KPIs from GET /api/analytics
// alongside the five most recent campaigns.
//
// RESPONSIBILITIES:
// - Fetch summary totals and open/reply rates on mount
// - Render KPI cards (Total Campaigns, Emails Sent, Opened, Replied)
// - Render recent campaign activity summary rows
// ============================================================

// SECTION 01: Imports

import React, { useEffect, useState } from 'react';
import { MessageSquare, MousePointer, Send, Users } from 'lucide-react';

import { apiRequest } from '../services/api.js';

// SECTION 02: Component Definition, State, and Effects

/**
 * Campaign analytics overview page.
 *
 * @param {object} props
 * @param {Array<object>} props.campaigns
 * @returns {JSX.Element}
 */
export function AnalyticsPage({ campaigns }) {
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

  /**
   * Fetch aggregate outreach metrics from GET /api/analytics.
   */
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

  // SECTION 03: UI Rendering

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
            <p className="text-sm text-gray-500">{analytics.openRate.toFixed(1)}% rate</p>
          </div>
          <div className="bg-white border border-gray-200 rounded-lg p-6">
            <div className="flex items-center gap-3 mb-2">
              <MessageSquare className="w-8 h-8 text-purple-600" />
              <p className="text-3xl font-semibold text-gray-900">{totalReplied}</p>
            </div>
            <p className="text-gray-600">Replied</p>
            <p className="text-sm text-gray-500">{analytics.replyRate.toFixed(1)}% rate</p>
          </div>
        </div>

        {/* Recent Activity */}
        <div className="bg-white border border-gray-200 rounded-lg p-6">
          <h2 className="text-xl font-medium text-gray-900 mb-4">Recent Activity</h2>
          {campaigns.length === 0 ? (
            <p className="text-gray-500 text-center py-8">No activity yet</p>
          ) : (
            <div className="space-y-3">
              {campaigns.slice(0, 5).map((campaign) => (
                <div
                  key={campaign.id}
                  className="flex items-center justify-between p-3 hover:bg-gray-50 rounded"
                >
                  <div>
                    <p className="font-medium text-gray-900">{campaign.name}</p>
                    <p className="text-sm text-gray-500">
                      {campaign.stats.sent} sent • {campaign.stats.opened} opened •{' '}
                      {campaign.stats.replied} replied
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

export default AnalyticsPage;
