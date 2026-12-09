// ============================================================
// MODULE: Email List View Component
// ============================================================
// PURPOSE:
// Renders the mailbox folder toolbar and scrollable list of
// email rows for the active folder ('inbox', 'starred', 'sent',
// or 'drafts').
//
// RESPONSIBILITIES:
// - Display bulk-select checkbox, manual refresh button, and row count
// - Render empty-folder state when filteredEmails is empty
// - Render clickable email rows with unread emphasis and star toggle
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { ChevronLeft, ChevronRight, Mail, MoreVertical, RefreshCw, Star } from 'lucide-react';

// SECTION 02: Component Definition

/**
 * Mailbox list view consumed by InboxPage.
 *
 * @param {object} props
 * @param {Array<object>} props.filteredEmails - Emails matching the active folder and search query.
 * @param {string} props.activeFolder - Active folder identifier ('inbox' | 'starred' | 'sent' | 'drafts').
 * @param {(email: object) => void} props.onEmailClick - Opens an email in EmailViewPage.
 * @param {(emailId: string|number, event: React.MouseEvent) => void} props.onToggleStar - Toggles star state.
 * @param {() => void} props.onRefresh - Reloads local emails from GET /api/emails?folder=all.
 * @returns {JSX.Element}
 */
export function EmailListView({
  filteredEmails,
  activeFolder,
  onEmailClick,
  onToggleStar,
  onRefresh,
}) {
  return (
    <>
      <div className="border-b border-gray-200 p-2 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <input type="checkbox" className="w-4 h-4 rounded" />
          <button
            onClick={onRefresh}
            title="Refresh"
            className="p-2 hover:bg-gray-100 rounded-full"
          >
            <RefreshCw className="w-5 h-5 text-gray-700" />
          </button>
          <button className="p-2 hover:bg-gray-100 rounded-full">
            <MoreVertical className="w-5 h-5 text-gray-700" />
          </button>
        </div>
        <div className="flex items-center gap-4 text-sm text-gray-600">
          <span>
            1-{filteredEmails.length} of {filteredEmails.length}
          </span>
          <div className="flex gap-1">
            <button className="p-2 hover:bg-gray-100 rounded-full disabled:opacity-50" disabled>
              <ChevronLeft className="w-4 h-4" />
            </button>
            <button className="p-2 hover:bg-gray-100 rounded-full disabled:opacity-50" disabled>
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto">
        {filteredEmails.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-full text-gray-500">
            <Mail className="w-16 h-16 mb-4 text-gray-300" />
            <p className="text-lg">No emails yet</p>
            <p className="text-sm mt-2">Your {activeFolder} is empty</p>
          </div>
        ) : (
          filteredEmails.map((email) => (
            <div
              key={email.id || email.gmail_id}
              onClick={() => onEmailClick(email)}
              className={`group flex items-center gap-4 px-4 py-3 border-b border-gray-100 hover:shadow-md cursor-pointer transition-shadow ${
                !email.read ? 'bg-white' : 'bg-gray-50'
              }`}
            >
              <input
                type="checkbox"
                className="w-4 h-4 rounded"
                onClick={(e) => e.stopPropagation()}
              />
              <button
                onClick={(e) => onToggleStar(email.id ?? email.gmail_id, e)}
                className={`flex-shrink-0 ${
                  email.starred ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'
                } transition-opacity`}
              >
                <Star
                  className={`w-5 h-5 ${
                    email.starred ? 'fill-yellow-400 text-yellow-400' : 'text-gray-400'
                  }`}
                />
              </button>
              <div
                className={`flex-shrink-0 w-48 ${
                  !email.read ? 'font-bold' : 'font-normal'
                } text-gray-900`}
              >
                {email.sender}
              </div>
              <div className="flex-1 flex items-center gap-2 min-w-0">
                <span
                  className={`${!email.read ? 'font-semibold' : 'font-normal'} text-gray-900`}
                >
                  {email.subject}
                </span>
                <span className="text-gray-600 truncate">
                  {!email.read && '- '}
                  {email.preview}
                </span>
              </div>
              <div
                className={`flex-shrink-0 text-sm ${
                  !email.read ? 'font-semibold' : 'font-normal'
                } text-gray-600`}
              >
                {email.time}
              </div>
            </div>
          ))
        )}
      </div>
    </>
  );
}

export default EmailListView;
