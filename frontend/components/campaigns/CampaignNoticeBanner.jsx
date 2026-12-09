// ============================================================
// MODULE: Campaign Notice Banner Component
// ============================================================
// PURPOSE:
// Renders a dismissible status feedback banner ('success',
// 'info', or 'error') above campaign list and detail views.
//
// RESPONSIBILITIES:
// - Map notice severity type to Tailwind color styles and icon
// - Render an optional dismiss button when onDismiss is supplied
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { AlertCircle, Check, Clock, X } from 'lucide-react';

// SECTION 02: Component Definition

/**
 * Dismissible alert banner shared by CampaignsPage and CampaignDetailView.
 *
 * @param {object} props
 * @param {{type?: 'error'|'info'|'success', message?: string}|null} props.notice
 * @param {(() => void)|undefined} [props.onDismiss]
 * @returns {JSX.Element|null}
 */
export function CampaignNoticeBanner({ notice, onDismiss }) {
  if (!notice || !notice.message) return null;
  const styles =
    notice.type === 'error'
      ? 'bg-red-50 border-red-200 text-red-800'
      : notice.type === 'info'
        ? 'bg-blue-50 border-blue-200 text-blue-800'
        : 'bg-green-50 border-green-200 text-green-800';

  return (
    <div
      className={`border rounded-lg p-4 mb-6 flex items-start justify-between gap-3 text-sm ${styles}`}
    >
      <div className="flex items-start gap-2">
        {notice.type === 'error' ? (
          <AlertCircle className="w-5 h-5 text-red-600 flex-shrink-0 mt-0.5" />
        ) : notice.type === 'info' ? (
          <Clock className="w-5 h-5 text-blue-600 flex-shrink-0 mt-0.5" />
        ) : (
          <Check className="w-5 h-5 text-green-600 flex-shrink-0 mt-0.5" />
        )}
        <span>{notice.message}</span>
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          className="text-gray-500 hover:text-gray-700"
          title="Dismiss"
        >
          <X className="w-4 h-4" />
        </button>
      )}
    </div>
  );
}

export default CampaignNoticeBanner;
