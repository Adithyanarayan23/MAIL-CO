// ============================================================
// MODULE: Analytics Page
// ============================================================
// PURPOSE:
// Displays aggregate campaign outreach KPIs from GET /api/analytics
// alongside the five most recent campaigns.
//
// RESPONSIBILITIES:
// - Fetch summary totals and open/reply rates on mount with
//   lifecycle generation and AbortController cleanup
// - Clearly distinguish loading, unavailable, error, empty, and
//   loaded KPI states without fabricating `0` for missing/null data
// - Render recent campaign activity rows safely even when campaign
//   stats or createdAt timestamps are missing or malformed
// ============================================================

// SECTION 01: Imports & Safe Formatting Helpers

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, MessageSquare, MousePointer, Send, Users } from 'lucide-react';

import { apiRequest } from '../services/api.js';

function isAbortErr(error) {
  return Boolean(
    error &&
      typeof error === 'object' &&
      (error.name === 'AbortError' || error.code === 'ABORT_ERR')
  );
}

function isFiniteMetric(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function formatCountMetric(value) {
  return isFiniteMetric(value) ? String(value) : '—';
}

function formatRateLabel(value) {
  return isFiniteMetric(value) ? `${value.toFixed(1)}% rate` : '—';
}

function formatSafeCampaignDate(rawDate) {
  if (!rawDate) {
    return '—';
  }
  const parsed = new Date(rawDate);
  if (Number.isNaN(parsed.getTime())) {
    return '—';
  }
  return parsed.toLocaleDateString();
}

// SECTION 02: Component Definition, Lifecycle Generation & Fetch Logic

/**
 * Campaign analytics overview page.
 *
 * @param {object} props
 * @param {Array<object>} [props.campaigns=[]]
 * @returns {JSX.Element}
 */
export function AnalyticsPage({ campaigns = [] }) {
  // `analytics` starts `null` (unavailable while loading or on error) so missing/pending
  // metrics display `'—'` rather than fabricated numeric zeros.
  const [analytics, setAnalytics] = useState(null);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState('');

  const isMountedRef = useRef(true);
  const lifecycleGenRef = useRef(0);
  const activeControllerRef = useRef(null);
  const requestSeqRef = useRef(0);

  const isActiveGeneration = useCallback(
    (gen) => isMountedRef.current && lifecycleGenRef.current === gen,
    []
  );

  const fetchAnalytics = useCallback(
    async (expectedGen) => {
      if (activeControllerRef.current) {
        activeControllerRef.current.abort();
      }
      const controller = typeof AbortController === 'function' ? new AbortController() : null;
      activeControllerRef.current = controller;
      requestSeqRef.current += 1;
      const mySeq = requestSeqRef.current;

      if (isActiveGeneration(expectedGen)) {
        setLoading(true);
        setErrorMessage('');
      }

      try {
        const reqOpts = controller ? { signal: controller.signal } : undefined;
        const data = reqOpts
          ? await apiRequest('/analytics', reqOpts)
          : await apiRequest('/analytics');

        if (!isActiveGeneration(expectedGen) || requestSeqRef.current !== mySeq) {
          return;
        }
        if (data && typeof data === 'object') {
          setAnalytics(data);
        } else {
          setAnalytics(null);
        }
      } catch (error) {
        if (isAbortErr(error)) {
          return;
        }
        if (!isActiveGeneration(expectedGen) || requestSeqRef.current !== mySeq) {
          return;
        }
        console.error('Error loading analytics:', error);
        setAnalytics(null);
        setErrorMessage(error?.message || 'Failed to load analytics.');
      } finally {
        if (isActiveGeneration(expectedGen) && requestSeqRef.current === mySeq) {
          setLoading(false);
        }
      }
    },
    [isActiveGeneration]
  );

  useEffect(() => {
    lifecycleGenRef.current += 1;
    const opGen = lifecycleGenRef.current;
    isMountedRef.current = true;
    fetchAnalytics(opGen);

    return () => {
      isMountedRef.current = false;
      lifecycleGenRef.current += 1;
      if (activeControllerRef.current) {
        activeControllerRef.current.abort();
        activeControllerRef.current = null;
      }
    };
  }, [fetchAnalytics]);

  const safeCampaigns = Array.isArray(campaigns) ? campaigns.filter(Boolean) : [];

  const totalCampaignsDisplay = formatCountMetric(analytics?.totalCampaigns);
  const totalSentDisplay = formatCountMetric(analytics?.totalSent);
  const totalOpenedDisplay = formatCountMetric(analytics?.totalOpened);
  const totalRepliedDisplay = formatCountMetric(analytics?.totalReplied);
  const openRateDisplay = formatRateLabel(analytics?.openRate);
  const replyRateDisplay = formatRateLabel(analytics?.replyRate);

  // SECTION 03: UI Rendering

  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-6xl mx-auto">
        <div className="flex items-center justify-between mb-8">
          <h1 className="text-3xl font-normal text-gray-900">Analytics</h1>
          {loading && <span className="text-sm text-gray-500">Loading analytics...</span>}
        </div>

        {errorMessage && (
          <div className="mb-6 bg-red-50 border border-red-200 rounded-lg p-4 text-sm text-red-700 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <AlertCircle className="w-5 h-5 text-red-600 flex-shrink-0" />
              <span>{errorMessage}</span>
            </div>
            <button
              type="button"
              onClick={() => fetchAnalytics(lifecycleGenRef.current)}
              className="px-3 py-1 bg-white border border-red-300 rounded text-red-700 hover:bg-red-100 text-xs font-medium"
            >
              Retry
            </button>
          </div>
        )}

        {/* Overall Stats */}
        <div className="grid grid-cols-4 gap-6 mb-8">
          <div className="bg-white border border-gray-200 rounded-lg p-6">
            <div className="flex items-center gap-3 mb-2">
              <Users className="w-8 h-8 text-blue-600" />
              <p className="text-3xl font-semibold text-gray-900">{totalCampaignsDisplay}</p>
            </div>
            <p className="text-gray-600">Total Campaigns</p>
          </div>
          <div className="bg-white border border-gray-200 rounded-lg p-6">
            <div className="flex items-center gap-3 mb-2">
              <Send className="w-8 h-8 text-blue-600" />
              <p className="text-3xl font-semibold text-gray-900">{totalSentDisplay}</p>
            </div>
            <p className="text-gray-600">Emails Sent</p>
          </div>
          <div className="bg-white border border-gray-200 rounded-lg p-6">
            <div className="flex items-center gap-3 mb-2">
              <MousePointer className="w-8 h-8 text-green-600" />
              <p className="text-3xl font-semibold text-gray-900">{totalOpenedDisplay}</p>
            </div>
            <p className="text-gray-600">Opened</p>
            <p className="text-sm text-gray-500">{openRateDisplay}</p>
          </div>
          <div className="bg-white border border-gray-200 rounded-lg p-6">
            <div className="flex items-center gap-3 mb-2">
              <MessageSquare className="w-8 h-8 text-purple-600" />
              <p className="text-3xl font-semibold text-gray-900">{totalRepliedDisplay}</p>
            </div>
            <p className="text-gray-600">Replied</p>
            <p className="text-sm text-gray-500">{replyRateDisplay}</p>
          </div>
        </div>

        {/* Recent Activity */}
        <div className="bg-white border border-gray-200 rounded-lg p-6">
          <h2 className="text-xl font-medium text-gray-900 mb-4">Recent Activity</h2>
          {safeCampaigns.length === 0 ? (
            <p className="text-gray-500 text-center py-8">No activity yet</p>
          ) : (
            <div className="space-y-3">
              {safeCampaigns.slice(0, 5).map((campaign, idx) => {
                const stats =
                  campaign.stats && typeof campaign.stats === 'object' ? campaign.stats : null;
                const sentLabel = formatCountMetric(stats?.sent);
                const openedLabel = formatCountMetric(stats?.opened);
                const repliedLabel = formatCountMetric(stats?.replied);
                return (
                  <div
                    key={campaign.id ?? `campaign-${idx}`}
                    className="flex items-center justify-between p-3 hover:bg-gray-50 rounded"
                  >
                    <div>
                      <p className="font-medium text-gray-900">
                        {campaign.name || 'Untitled Campaign'}
                      </p>
                      <p className="text-sm text-gray-500">
                        {sentLabel} sent • {openedLabel} opened • {repliedLabel} replied
                      </p>
                    </div>
                    <p className="text-sm text-gray-500">
                      {formatSafeCampaignDate(campaign.createdAt)}
                    </p>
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

export default AnalyticsPage;
