// ============================================================
// MODULE: Sidebar Navigation Component
// ============================================================
// PURPOSE:
// Renders the left application navigation sidebar, including
// the MAIL-CO brand header, primary Compose action button,
// top-level page menu items, and contextual mailbox folders.
//
// RESPONSIBILITIES:
// - Display brand title and trigger opening the Compose modal
// - Highlight the active page and invoke onSelectPage(page)
// - Display Starred/Sent/Drafts mailbox folders with unread/item
//   counts when currentPage === 'inbox'
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { Mail, Menu } from 'lucide-react';

// SECTION 02: Component Definition

/**
 * Primary left-hand navigation sidebar.
 *
 * @param {object} props
 * @param {string} props.currentPage - Active page identifier.
 * @param {string} props.activeFolder - Active mailbox folder identifier.
 * @param {Array<{id: string, name: string, icon: React.ComponentType, page: string}>} props.menuItems
 * @param {Array<{id: string, name: string, icon: React.ComponentType, count: number}>} props.folders
 * @param {() => void} props.onOpenCompose - Opens the floating ComposeModal.
 * @param {(page: string) => void} props.onSelectPage - Switches top-level pages.
 * @param {(folderId: string) => void} props.onSelectFolder - Switches mailbox folders.
 * @returns {JSX.Element}
 */
export function Sidebar({
  currentPage,
  activeFolder,
  menuItems,
  folders,
  onOpenCompose,
  onSelectPage,
  onSelectFolder,
}) {
  return (
    <div className="w-64 border-r border-gray-200 flex flex-col">
      <div className="p-4 flex items-center gap-3">
        <Menu className="w-6 h-6 text-gray-600 cursor-pointer" />
        <Mail className="w-8 h-8 text-blue-600" />
        <span className="text-xl text-gray-700 font-medium">MAIL-CO</span>
      </div>

      <div className="px-4 mb-4">
        <button
          onClick={onOpenCompose}
          className="bg-blue-100 hover:bg-blue-200 text-gray-800 font-medium py-3 px-6 rounded-2xl flex items-center gap-3 shadow-sm transition-all w-full"
        >
          <div className="w-10 h-10 flex items-center justify-center">
            <svg className="w-8 h-8" viewBox="0 0 24 24" fill="none">
              <path d="M3 3h18v18H3z" fill="#4285f4" />
              <path d="M3 3l9 9" stroke="white" strokeWidth="2" />
            </svg>
          </div>
          <span>Compose</span>
        </button>
      </div>

      <div className="flex-1 overflow-y-auto">
        {menuItems.map((item) => {
          const Icon = item.icon;
          const isActive = currentPage === item.page;
          return (
            <div
              key={item.id}
              onClick={() => onSelectPage(item.page)}
              className={`flex items-center gap-4 px-6 py-2 cursor-pointer hover:bg-gray-100 rounded-r-full mr-2 ${
                isActive ? 'bg-blue-100 text-blue-600 font-medium' : 'text-gray-700'
              }`}
            >
              <Icon className="w-5 h-5" />
              <span className="flex-1">{item.name}</span>
            </div>
          );
        })}

        {currentPage === 'inbox' && (
          <div className="mt-4 pt-4 border-t border-gray-200">
            {folders.slice(1).map((folder) => {
              const Icon = folder.icon;
              const isActive = activeFolder === folder.id;
              return (
                <div
                  key={folder.id}
                  onClick={() => onSelectFolder(folder.id)}
                  className={`flex items-center gap-4 px-6 py-2 cursor-pointer hover:bg-gray-100 rounded-r-full mr-2 ${
                    isActive ? 'bg-blue-100 text-blue-600 font-medium' : 'text-gray-700'
                  }`}
                >
                  <Icon className="w-5 h-5" />
                  <span className="flex-1">{folder.name}</span>
                  {folder.count > 0 && <span className="text-sm">{folder.count}</span>}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

export default Sidebar;
