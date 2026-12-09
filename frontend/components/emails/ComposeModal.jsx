// ============================================================
// MODULE: Floating Compose Modal Component
// ============================================================
// PURPOSE:
// Renders the minimizable floating "New Message" compose window
// fixed at the bottom-right corner of the application shell.
//
// RESPONSIBILITIES:
// - Toggle minimized/expanded window chrome and close control
// - Bind Recipients, Subject, and Body inputs to compose state
// - Display attached file chips with per-attachment removal
// - Trigger hidden multi-file picker and Send submission handler
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { Minimize2, Paperclip, Send, Trash2, X } from 'lucide-react';

// SECTION 02: Component Definition

/**
 * Floating bottom-right one-off email compose dialog.
 *
 * @param {object} props
 * @param {boolean} props.isOpen
 * @param {boolean} props.minimized
 * @param {() => void} props.onToggleMinimize
 * @param {() => void} props.onClose
 * @param {string} props.to
 * @param {(value: string) => void} props.onToChange
 * @param {string} props.subject
 * @param {(value: string) => void} props.onSubjectChange
 * @param {string} props.body
 * @param {(value: string) => void} props.onBodyChange
 * @param {Array<File>} props.attachments
 * @param {React.RefObject<HTMLInputElement>} props.fileInputRef
 * @param {() => void} props.onAttachmentClick
 * @param {(event: React.ChangeEvent<HTMLInputElement>) => void} props.onFileChange
 * @param {(index: number) => void} props.onRemoveAttachment
 * @param {() => void} props.onSend
 * @param {boolean} props.sending
 * @returns {JSX.Element|null}
 */
export function ComposeModal({
  isOpen,
  minimized,
  onToggleMinimize,
  onClose,
  to,
  onToChange,
  subject,
  onSubjectChange,
  body,
  onBodyChange,
  attachments,
  fileInputRef,
  onAttachmentClick,
  onFileChange,
  onRemoveAttachment,
  onSend,
  sending,
}) {
  if (!isOpen) return null;

  return (
    <div className="fixed bottom-0 right-4 w-96 bg-white rounded-t-lg shadow-2xl border border-gray-300 z-50">
      <div className="bg-gray-900 text-white px-4 py-3 rounded-t-lg flex items-center justify-between">
        <span className="font-medium">New Message</span>
        <div className="flex items-center gap-2">
          <button onClick={onToggleMinimize} className="hover:bg-gray-700 p-1 rounded">
            <Minimize2 className="w-4 h-4" />
          </button>
          <button onClick={onClose} className="hover:bg-gray-700 p-1 rounded">
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {!minimized && (
        <div className="flex flex-col h-96">
          <div className="border-b border-gray-200 px-4 py-2">
            <input
              type="text"
              placeholder="Recipients"
              className="w-full outline-none text-sm"
              value={to}
              onChange={(e) => onToChange(e.target.value)}
            />
          </div>
          <div className="border-b border-gray-200 px-4 py-2">
            <input
              type="text"
              placeholder="Subject"
              className="w-full outline-none text-sm"
              value={subject}
              onChange={(e) => onSubjectChange(e.target.value)}
            />
          </div>

          <textarea
            className="flex-1 px-4 py-2 outline-none resize-none text-sm"
            placeholder="Compose email"
            value={body}
            onChange={(e) => onBodyChange(e.target.value)}
          />

          {/* Attachments List */}
          {attachments.length > 0 && (
            <div className="px-4 py-2 flex flex-wrap gap-2 border-t border-gray-100 bg-gray-50 max-h-24 overflow-y-auto">
              {attachments.map((file, index) => (
                <div
                  key={index}
                  className="flex items-center gap-1 bg-white border border-gray-200 rounded px-2 py-1 text-xs text-gray-700"
                >
                  <span className="truncate max-w-[150px]">{file.name}</span>
                  <button onClick={() => onRemoveAttachment(index)} className="hover:text-red-500">
                    <X className="w-3 h-3" />
                  </button>
                </div>
              ))}
            </div>
          )}

          <div className="border-t border-gray-200 px-4 py-3 flex items-center justify-between">
            <button
              onClick={onSend}
              disabled={sending}
              className="bg-blue-600 hover:bg-blue-700 disabled:bg-gray-400 text-white px-4 py-2 rounded text-sm font-medium flex items-center gap-2"
            >
              {sending ? 'Sending...' : 'Send'}
              <Send className="w-4 h-4" />
            </button>
            <div className="flex items-center gap-2">
              <input
                type="file"
                ref={fileInputRef}
                onChange={onFileChange}
                className="hidden"
                multiple
              />
              <button
                onClick={onAttachmentClick}
                className="p-2 hover:bg-gray-100 rounded"
                title="Attach file"
              >
                <Paperclip className="w-4 h-4 text-gray-600" />
              </button>
              <button className="p-2 hover:bg-gray-100 rounded">
                <Trash2 className="w-4 h-4 text-gray-600" />
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default ComposeModal;
