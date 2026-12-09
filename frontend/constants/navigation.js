// ============================================================
// MODULE: Navigation Constants
// ============================================================
// PURPOSE:
// Defines static primary navigation items and mailbox folder
// metadata shared by the application shell and sidebar.
//
// RESPONSIBILITIES:
// - Declare primary sidebar navigation pages and icons
// - Declare mailbox folder identifiers, labels, and icons
//   (dynamic item counts and click handlers remain in React state)
// ============================================================

// SECTION 01: Imports

import { BarChart3, FileText, Mail, Send, Star, Upload, Users } from 'lucide-react';

// SECTION 02: Primary Navigation Items

/**
 * Static top-level navigation menu entries rendered in the left sidebar.
 */
export const MENU_ITEMS = [
  { id: 'inbox', name: 'Inbox', icon: Mail, page: 'inbox' },
  { id: 'profile', name: 'Profile & Resume', icon: Upload, page: 'profile' },
  { id: 'campaigns', name: 'Campaigns', icon: Users, page: 'campaigns' },
  { id: 'template', name: 'Edit Template', icon: FileText, page: 'template' },
  { id: 'analytics', name: 'Analytics', icon: BarChart3, page: 'analytics' },
];

// SECTION 03: Mailbox Folder Definitions

/**
 * Static mailbox folder definitions. Runtime message counts are
 * computed separately from live email state at render time.
 */
export const MAIL_FOLDER_DEFINITIONS = [
  { id: 'inbox', name: 'Inbox', icon: Mail },
  { id: 'starred', name: 'Starred', icon: Star },
  { id: 'sent', name: 'Sent', icon: Send },
  { id: 'drafts', name: 'Drafts', icon: FileText },
];
