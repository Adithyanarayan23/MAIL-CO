// ============================================================
// MODULE: Campaign Stats Grid Component
// ============================================================
// PURPOSE:
// Renders the 5-column campaign delivery metrics grid (Total,
// Sent, Failed, Opened, Replied) shared by campaign list cards
// and the single-campaign detail page.
//
// RESPONSIBILITIES:
// - Display color-coded metric tiles with consistent typography
// - Support optional bottom spacing class for card embedding
// ============================================================

// SECTION 01: Imports

import React from 'react';

// SECTION 02: Component Definition

/**
 * Five-column delivery counter grid shared across campaign views.
 *
 * @param {object} props
 * @param {number} props.totalCount
 * @param {number} props.sentCount
 * @param {number} props.failedCount
 * @param {number} props.openedCount
 * @param {number} props.repliedCount
 * @param {string} [props.className=''] - Optional trailing container classes (e.g., 'mb-4').
 * @returns {JSX.Element}
 */
export function CampaignStatsGrid({
  totalCount,
  sentCount,
  failedCount,
  openedCount,
  repliedCount,
  className = '',
}) {
  const spacing = className ? ` ${className}` : '';
  return (
    <div className={`grid grid-cols-2 sm:grid-cols-5 gap-4${spacing}`}>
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
  );
}

export default CampaignStatsGrid;
