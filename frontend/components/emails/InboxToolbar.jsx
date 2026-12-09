// ============================================================
// MODULE: Inbox Toolbar Component
// ============================================================
// PURPOSE:
// Renders the top header bar of the Inbox workspace containing
// Gmail OAuth connection controls, the manual Sync Emails
// button, and the live mail search input.
//
// RESPONSIBILITIES:
// - Render "Connect Gmail" when Gmail OAuth is disconnected
// - Display connected Gmail address and spinning "Sync Emails" button
// - Bind search query text changes back to parent state
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { RefreshCw, Search } from 'lucide-react';

// SECTION 02: Component Definition

/**
 * Top Gmail connection and mail search bar for InboxPage.
 *
 * @param {object} props
 * @param {boolean} props.gmailConnected
 * @param {string} props.gmailEmail
 * @param {boolean} props.syncing
 * @param {() => void} props.onConnectGmail
 * @param {() => void} props.onSyncEmails
 * @param {string} props.searchQuery
 * @param {(query: string) => void} props.onSearchQueryChange
 * @returns {JSX.Element}
 */
export function InboxToolbar({
  gmailConnected,
  gmailEmail,
  syncing,
  onConnectGmail,
  onSyncEmails,
  searchQuery,
  onSearchQueryChange,
}) {
  return (
    <div className="border-b border-gray-200 p-4">
      <div className="flex items-center gap-4 mb-4">
        {!gmailConnected ? (
          <button
            onClick={onConnectGmail}
            className="bg-green-600 hover:bg-green-700 text-white px-4 py-2 rounded text-sm font-medium"
          >
            Connect Gmail
          </button>
        ) : (
          <>
            <div className="text-sm text-gray-600">Connected: {gmailEmail}</div>
            <button
              onClick={onSyncEmails}
              disabled={syncing}
              className="bg-blue-600 hover:bg-blue-700 disabled:bg-gray-400 text-white px-4 py-2 rounded text-sm font-medium flex items-center gap-2"
            >
              <RefreshCw className={`w-4 h-4 ${syncing ? 'animate-spin' : ''}`} />
              {syncing ? 'Syncing...' : 'Sync Emails'}
            </button>
          </>
        )}
      </div>
      <div className="flex-1 flex items-center bg-gray-100 rounded-lg px-4 py-2">
        <Search className="w-5 h-5 text-gray-600 mr-3" />
        <input
          type="text"
          placeholder="Search mail"
          value={searchQuery}
          onChange={(e) => onSearchQueryChange(e.target.value)}
          className="flex-1 bg-transparent outline-none text-gray-700"
        />
      </div>
    </div>
  );
}

export default InboxToolbar;
