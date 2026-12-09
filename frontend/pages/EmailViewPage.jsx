// ============================================================
// MODULE: Email View Page
// ============================================================
// PURPOSE:
// Displays the full plain-text content, sender metadata, and
// action toolbar for a selected email message.
//
// RESPONSIBILITIES:
// - Render back navigation and read/unread toggle controls
// - Display sender avatar initial, display name, address, and folder context
// - Toggle message star status and render Reply/Forward action controls
// ============================================================

// SECTION 01: Imports

import React from 'react';
import {
  AlertCircle,
  Archive,
  ArrowLeft,
  Clock,
  Forward,
  Mail,
  MoreVertical,
  Reply,
  Star,
  Trash2,
} from 'lucide-react';

// SECTION 02: Component Definition

/**
 * Single email reader view.
 *
 * @param {object} props
 * @param {object} props.selectedEmail
 * @param {() => void} props.onBack
 * @param {(emailId: string|number) => void} props.onToggleRead
 * @param {(emailId: string|number, event: React.MouseEvent) => void} props.onToggleStar
 * @returns {JSX.Element}
 */
export function EmailViewPage({ selectedEmail, onBack, onToggleRead, onToggleStar }) {
  const emailKey = selectedEmail.id ?? selectedEmail.gmail_id;
  const senderInitial = (selectedEmail.sender || '?').charAt(0).toUpperCase();

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="border-b border-gray-200 p-2 flex items-center gap-2">
        <button onClick={onBack} className="p-2 hover:bg-gray-100 rounded-full">
          <ArrowLeft className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <Archive className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <AlertCircle className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <Trash2 className="w-5 h-5 text-gray-700" />
        </button>
        <div className="w-px h-6 bg-gray-300 mx-2" />
        <button
          onClick={() => onToggleRead(emailKey)}
          title={selectedEmail.read ? 'Mark as unread' : 'Mark as read'}
          className="p-2 hover:bg-gray-100 rounded-full"
        >
          <Mail className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <Clock className="w-5 h-5 text-gray-700" />
        </button>
        <button className="p-2 hover:bg-gray-100 rounded-full">
          <MoreVertical className="w-5 h-5 text-gray-700" />
        </button>
      </div>

      <div className="max-w-4xl mx-auto p-8">
        <h1 className="text-2xl font-normal text-gray-900 mb-6">{selectedEmail.subject}</h1>

        <div className="flex items-start gap-4 mb-6">
          <div className="w-10 h-10 rounded-full bg-blue-500 flex items-center justify-center text-white font-medium">
            {senderInitial}
          </div>
          <div className="flex-1">
            <div className="flex items-center gap-2">
              <span className="font-medium text-gray-900">{selectedEmail.sender}</span>
              {selectedEmail.email && (
                <span className="text-gray-500 text-sm">&lt;{selectedEmail.email}&gt;</span>
              )}
            </div>
            <div className="text-gray-500 text-sm mt-1">
              {selectedEmail.folder === 'sent'
                ? `to ${selectedEmail.email || 'recipient'}`
                : 'to me'}
            </div>
          </div>
          <div className="text-gray-500 text-sm">{selectedEmail.time}</div>
          <button
            onClick={(e) => onToggleStar(emailKey, e)}
            className="p-1 hover:bg-gray-100 rounded-full"
          >
            <Star
              className={`w-5 h-5 ${
                selectedEmail.starred ? 'fill-yellow-400 text-yellow-400' : 'text-gray-400'
              }`}
            />
          </button>
          <button className="p-1 hover:bg-gray-100 rounded-full">
            <Reply className="w-5 h-5 text-gray-600" />
          </button>
          <button className="p-1 hover:bg-gray-100 rounded-full">
            <MoreVertical className="w-5 h-5 text-gray-600" />
          </button>
        </div>

        <div className="text-gray-700 whitespace-pre-wrap leading-relaxed">
          {selectedEmail.body}
        </div>

        <div className="mt-8 flex gap-2">
          <button className="px-6 py-2 border border-gray-300 rounded-full hover:bg-gray-50 flex items-center gap-2 text-gray-700">
            <Reply className="w-4 h-4" />
            Reply
          </button>
          <button className="px-6 py-2 border border-gray-300 rounded-full hover:bg-gray-50 flex items-center gap-2 text-gray-700">
            <Forward className="w-4 h-4" />
            Forward
          </button>
        </div>
      </div>
    </div>
  );
}

export default EmailViewPage;
