// ============================================================
// MODULE: Inbox Page
// ============================================================
// PURPOSE:
// Renders the primary mailbox workspace, switching cleanly
// between a selected email (EmailViewPage) and the InboxToolbar
// + EmailListView without adding extra DOM wrapper elements
// that would alter parent flex layout.
//
// RESPONSIBILITIES:
// - Display EmailViewPage when an email is currently selected
// - Delegate Gmail OAuth/sync controls and mail search to InboxToolbar
// - Delegate folder toolbar and email rows to EmailListView
// ============================================================

// SECTION 01: Imports

import React from 'react';

import { EmailListView } from '../components/emails/EmailListView.jsx';
import { InboxToolbar } from '../components/emails/InboxToolbar.jsx';
import { EmailViewPage } from './EmailViewPage.jsx';

// SECTION 02: Component Definition

/**
 * Primary mailbox page rendered when `currentPage === 'inbox'`.
 *
 * Returns a React Fragment around `InboxToolbar` and `EmailListView` so direct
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
      <InboxToolbar
        gmailConnected={gmailConnected}
        gmailEmail={gmailEmail}
        syncing={syncing}
        onConnectGmail={onConnectGmail}
        onSyncEmails={onSyncEmails}
        searchQuery={searchQuery}
        onSearchQueryChange={onSearchQueryChange}
      />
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
