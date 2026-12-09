// ============================================================
// MODULE: Inbox Page
// ============================================================
// PURPOSE:
// Renders the primary mailbox workspace, switching cleanly
// between a selected email (EmailViewPage) and the Gmail sync
// header, mail search input, and EmailListView without adding
// extra DOM wrapper elements that would alter flex layout.
//
// RESPONSIBILITIES:
// - Display EmailViewPage when an email is currently selected
// - Display Gmail OAuth connection status / Connect Gmail action
// - Trigger manual Gmail inbox synchronization (Sync Emails)
// - Bind search query input and delegate row rendering to EmailListView
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { RefreshCw, Search } from 'lucide-react';

import { EmailListView } from '../components/emails/EmailListView.jsx';
import { EmailViewPage } from './EmailViewPage.jsx';

// SECTION 02: Component Definition

/**
 * Primary mailbox page rendered when `currentPage === 'inbox'`.
 *
 * Returns a React Fragment around the header and `EmailListView` so direct
 * flex children inside MailCo's `<div className="flex-1 flex flex-col">`
 * remain structurally identical to the pre-extraction layout.
 *
 * @param {object} props
 * @param {object|null} props.selectedEmail
 * @param {Array<object>} props.filteredEmails
 * @param {string} props.activeFolder
 * @param {string} props.searchQuery
 * @param {(query: string) => void} props.onSearchQueryChange
 * @param {boolean} props.gmailConnected
 * @param {string} props.gmailEmail
 * @param {boolean} props.syncing
 * @param {() => void} props.onConnectGmail
 * @param {() => void} props.onSyncEmails
 * @param {(email: object) => void} props.onEmailClick
 * @param {() => void} props.onBack
 * @param {(emailId: string|number) => void} props.onToggleRead
 * @param {(emailId: string|number, event: React.MouseEvent) => void} props.onToggleStar
 * @param {() => void} props.onRefreshEmails
 * @returns {JSX.Element}
 */
export function InboxPage({
  selectedEmail,
  filteredEmails,
  activeFolder,
  searchQuery,
  onSearchQueryChange,
  gmailConnected,
  gmailEmail,
  syncing,
  onConnectGmail,
  onSyncEmails,
  onEmailClick,
  onBack,
  onToggleRead,
  onToggleStar,
  onRefreshEmails,
}) {
  if (selectedEmail) {
    return (
      <EmailViewPage
        selectedEmail={selectedEmail}
        onBack={onBack}
        onToggleRead={onToggleRead}
        onToggleStar={onToggleStar}
      />
    );
  }

  return (
    <>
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
      <EmailListView
        filteredEmails={filteredEmails}
        activeFolder={activeFolder}
        onEmailClick={onEmailClick}
        onToggleStar={onToggleStar}
        onRefresh={onRefreshEmails}
      />
    </>
  );
}

export default InboxPage;
