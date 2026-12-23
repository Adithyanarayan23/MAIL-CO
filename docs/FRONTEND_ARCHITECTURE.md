# MAIL-CO Frontend Architecture (`docs/FRONTEND_ARCHITECTURE.md`)

> **Scope Notice**: This document describes the **actual implemented architecture** of the MAIL-CO React frontend (`frontend/`, root Vite configuration, and `tests/frontend/`) and its verified runtime contracts with the local Flask backend (`app.py`, `backend/`). Planned or unimplemented capabilities are explicitly separated in [Section 11](#11-known-limitations-readability-audit--deferred-work).

---

## Table of Contents

1. [01. Architecture Overview](#01-architecture-overview)
2. [02. Application Lifecycle](#02-application-lifecycle)
3. [03. State Management & Custom Hooks](#03-state-management--custom-hooks)
4. [04. Pages, Shared Components & Module Inventory](#04-pages-shared-components--module-inventory)
5. [05. API Communication & Security Boundaries](#05-api-communication--security-boundaries)
6. [06. Campaign Lifecycle (Frontend & Verified Backend Contracts)](#06-campaign-lifecycle-frontend--verified-backend-contracts)
7. [07. Concurrency & Lifecycle Protection](#07-concurrency--lifecycle-protection)
8. [08. Utilities & Constants Reference](#08-utilities--constants-reference)
9. [09. Testing Architecture](#09-testing-architecture)
10. [10. Developer Extension Guide](#10-developer-extension-guide)
11. [11. Known Limitations, Readability Audit & Deferred Work](#11-known-limitations-readability-audit--deferred-work)

---

## 01. Architecture Overview

### Technology Stack & Runtime Topology

MAIL-CO is a local-first cold email outreach desktop web application split across two local processes during development:

- **Frontend (`http://localhost:3000`)**: React `18.2.0` single-page application bundled with Vite `4.x` (`@vitejs/plugin-react`), using `lucide-react` (`^0.263.1`) icons and Tailwind CSS utility classes loaded via `<script src="https://cdn.tailwindcss.com"></script>` in [index.html](../index.html).
- **Backend (`http://localhost:5001`)**: Local Flask API server ([app.py](../app.py) + `backend/` blueprints) persisting state atomically to local JSON files (`campaigns.json`, `emails.json`), managing a single active PDF resume in `resumes/`, executing Jinja2 personalized outbound campaigns via Gmail SMTP SSL (`smtp.gmail.com:465`), running a background daemon scheduler thread (`mailco-campaign-scheduler`), and syncing replies via the Gmail v1 REST API (`gmail.modify` OAuth scope).
- **Dev-Server Proxy**: [vite.config.js](../vite.config.js) configures Vite on port `3000` and proxies `/api` requests (`changeOrigin: true`) to `http://localhost:5001`.

### Directory Layout

```text
MAIL-CO/
├── index.html                                    # Root HTML shell mounting /frontend/main.jsx
├── vite.config.js                                # Vite dev server (port 3000) & /api -> :5001 proxy
├── package.json                                  # Scripts (dev, build, preview, test:hooks, test:app)
├── frontend/
│   ├── README.md                                 # Frontend quick-start & directory index
│   ├── main.jsx                                  # DOM #root bootstrap under React.StrictMode
│   ├── App.jsx                                   # MailCo root coordinator (navigation + hook wiring)
│   ├── constants/
│   │   ├── README.md
│   │   ├── navigation.js                         # MENU_ITEMS & MAIL_FOLDER_DEFINITIONS
│   │   └── timezones.js                          # LEGACY_TIMEZONE_ALIASES & PREFERRED_TIMEZONES
│   ├── services/
│   │   ├── README.md
│   │   ├── api.js                                # Sole fetch() client + X-MailCo-Token CSRF handling
│   │   └── campaignRefresh.js                    # Single-flight refresh controller & cancel action
│   ├── utils/
│   │   ├── README.md
│   │   ├── campaignStatus.js                     # Badge mapping & Sent-folder sync transition detector
│   │   ├── dateTime.js                           # IANA validation, two-pass DST math & formatting
│   │   ├── emailHelpers.js                       # String/int ID matching & folder/query filtering
│   │   └── recipientHelpers.js                   # Line deduplication & non-destructive CSV/XLSX merge
│   ├── hooks/
│   │   ├── README.md
│   │   ├── useLatest.js                          # Commit-synchronized ref wrapper (SSR-safe)
│   │   ├── useResume.js                          # Active PDF resume state & upload/delete handlers
│   │   ├── useEmails.js                          # Local mailbox state, counts, search & star/read toggles
│   │   ├── useGmail.js                           # Gmail OAuth status, consent redirect & manual sync
│   │   ├── useCompose.js                         # Floating one-off email modal & FormData submission
│   │   └── useCampaigns.js                       # Campaigns state, polling, refresh & locked mutations
│   ├── components/
│   │   ├── README.md
│   │   ├── common/StatusBadge.jsx                # Reusable 'md' & 'sm' status pill
│   │   ├── layout/Sidebar.jsx                    # Brand header, Compose CTA, pages & mailbox folders
│   │   ├── campaigns/CampaignNoticeBanner.jsx    # Dismissible error/info/success alert banner
│   │   ├── campaigns/CampaignStatsGrid.jsx       # 5-tile delivery counter grid
│   │   ├── campaigns/CampaignCard.jsx            # Dashboard campaign summary card & inline actions
│   │   ├── emails/InboxToolbar.jsx               # Gmail connect/sync controls & live search input
│   │   ├── emails/EmailListView.jsx              # Folder toolbar & clickable email rows
│   │   └── emails/ComposeModal.jsx               # Minimizable floating bottom-right compose window
│   └── pages/
│       ├── README.md
│       ├── InboxPage.jsx                         # Switches between EmailViewPage and toolbar + list
│       ├── EmailViewPage.jsx                     # Single-message plain-text reader view
│       ├── ProfilePage.jsx                       # Single-PDF resume upload, replace & remove view
│       ├── CampaignsPage.jsx                     # Campaigns list dashboard
│       ├── CampaignDetailPage.jsx                # Single-campaign progress, schedule & recipient table
│       ├── CampaignCreationPage.jsx              # Draft / Send Now / Schedule campaign builder
│       ├── TemplatePage.jsx                      # Jinja2 email_template.txt editor
│       └── AnalyticsPage.jsx                     # Aggregate outreach KPI cards & recent 5 campaigns
└── tests/frontend/                               # 4 Node .mjs suites + 3 Vitest jsdom suites
```

### Layered Separation of Concerns & Acyclic Dependency Graph

The frontend enforces a strict downward-only dependency hierarchy verified automatically by `tests/frontend/test_pages_rendering.mjs`, `tests/frontend/test_api_service.mjs`, and `tests/frontend/hooks_checkpoint2.test.jsx`:

1. **Bootstrap Layer (`index.html` → `frontend/main.jsx`)**: Mounts `<App />` inside `<React.StrictMode>`. Only `frontend/main.jsx` is permitted to import `frontend/App.jsx`.
2. **Coordinator Layer (`frontend/App.jsx` — `MailCo`)**: Owns only `currentPage` state (`'inbox'` default), initializes the five domain hooks, fires the four initial mount bootstrap loaders, wires cross-domain callbacks (`refreshEmails: loadEmails`, `isPollingEnabled: currentPage === 'campaigns'`, `onCampaignCreated: () => setCurrentPage('campaigns')`), and renders `<Sidebar />`, the active page view, and `<ComposeModal />`.
3. **Domain Hook Layer (`frontend/hooks/`)**: Five independent domain hooks (`useEmails`, `useResume`, `useCampaigns`, `useGmail`, `useCompose`) plus `useLatest`. No domain hook ever imports a sibling domain hook or receives `setCurrentPage`.
4. **Page View Layer (`frontend/pages/`)**: Top-level workspace views. Five pages are stateless/prop-driven (`InboxPage`, `EmailViewPage`, `ProfilePage`, `CampaignsPage`, `CampaignDetailPage`), while three own strictly page-scoped form or fetch state (`CampaignCreationPage`, `TemplatePage`, `AnalyticsPage`).
5. **Shared UI Component Layer (`frontend/components/`)**: Stateless, prop-driven UI building blocks. Shared components never call `apiRequest()` and never import from `pages/`, `hooks/`, or `App.jsx`.
6. **Transport & Coordination Services (`frontend/services/`)**: Framework-agnostic JS modules (`api.js` and `campaignRefresh.js`) with zero React imports. `api.js` contains the single `fetch()` call in the entire frontend codebase.
7. **Pure Domain Utilities & Static Constants (`frontend/utils/`, `frontend/constants/`)**: Deterministic functions and static lookup tables free of network I/O and React state.

```mermaid
flowchart TD
    HTML["index.html"] --> MAIN["frontend/main.jsx (React.StrictMode)"]
    MAIN --> APP["frontend/App.jsx (MailCo Coordinator)"]

    APP --> HOOKS["frontend/hooks/* (useEmails, useResume, useCampaigns, useGmail, useCompose)"]
    APP --> PAGES["frontend/pages/* (8 Top-Level Page Views)"]
    APP --> SHELL_COMP["frontend/components/{layout/Sidebar, emails/ComposeModal}"]

    PAGES --> SHARED_COMP["frontend/components/{campaigns/*, emails/*, common/StatusBadge}"]
    PAGES --> SERVICES["frontend/services/api.js"]
    PAGES --> UTILS["frontend/utils/{dateTime, campaignStatus, recipientHelpers}"]

    HOOKS --> LATEST["frontend/hooks/useLatest.js"]
    HOOKS --> SERVICES_ALL["frontend/services/{api, campaignRefresh}.js"]
    HOOKS --> HOOK_UTILS["frontend/utils/{campaignStatus, dateTime, emailHelpers}.js"]
    HOOKS --> CONST_NAV["frontend/constants/navigation.js"]

    SHARED_COMP --> COMP_UTILS["frontend/utils/{campaignStatus, dateTime}.js"]
    HOOK_UTILS --> CONST_TZ["frontend/constants/timezones.js"]
    SERVICES_ALL --> FLASK["Flask Backend (/api/* on localhost:5001)"]
```

---

## 02. Application Lifecycle

### 1. HTML Entry & React 18 Root Mount

1. The browser loads [index.html](../index.html), which provides `<div id="root"></div>` and executes `<script type="module" src="/frontend/main.jsx"></script>`.
2. [frontend/main.jsx](../frontend/main.jsx) calls `ReactDOM.createRoot(document.getElementById('root')).render(...)` wrapping `<App />` (`MailCo`) in `<React.StrictMode>`.
3. Under React 18 development mode, `<React.StrictMode>` intentionally mounts `MailCo`, runs every `useEffect` setup, immediately runs every `useEffect` cleanup, and re-runs every `useEffect` setup on the same component fiber to surface unsafe side effects. Every hook and controller in MAIL-CO is designed to survive this double-effect replay cleanly.

### 2. Hook Initialization Order & Initial Bootstrap Sequence

Inside `MailCo()` ([frontend/App.jsx](../frontend/App.jsx)), hooks initialize in a fixed deterministic order on every render:

1. `useState('inbox')` → `[currentPage, setCurrentPage]`
2. `useEmails()` → exposes referentially stable `loadEmails`
3. `useResume()` → exposes referentially stable `loadResume`
4. `useCampaigns({ refreshEmails: loadEmails, isPollingEnabled: currentPage === 'campaigns', onCampaignCreated: () => setCurrentPage('campaigns') })` → exposes referentially stable `loadCampaigns`
5. `useGmail({ refreshEmails: loadEmails })` → exposes referentially stable `checkGmailStatus`
6. `useCompose({ refreshEmails: loadEmails })`

Once mounted, `MailCo`'s bootstrap `useEffect` fires four concurrent initial `GET` requests without blocking initial shell rendering:

```text
1. loadResume()        -> GET /api/resume            (404 treated as no active resume)
2. loadCampaigns()     -> GET /api/campaigns         (epoch-guarded non-silent load)
3. checkGmailStatus()  -> GET /api/gmail/status      (populates gmailConnected & gmailEmail)
4. loadEmails()        -> GET /api/emails?folder=all (populates inbox/sent/drafts/starred counts)
```

Startup resilience: if the local Flask server on port `5001` is not running yet, `TypeError: Failed to fetch` network rejections are caught and suppressed (or logged as a `console.warn` hint in `useCampaigns`) rather than triggering blocking `window.alert()` dialogs.

### 3. Client-Side Navigation & Cross-View Synchronization

MAIL-CO uses state-driven routing (`currentPage` string in `MailCo`) rather than browser URL history (`react-router` is not used):

- `currentPage` values: `'inbox'` (default), `'profile'`, `'campaigns'`, `'create-campaign'`, `'template'`, `'analytics'`.
- **Sub-views without changing `currentPage`**:
  - On `'inbox'`, selecting an email sets `selectedEmail` inside `useEmails`, causing `InboxPage` to render `EmailViewPage` instead of `InboxToolbar` + `EmailListView`.
  - On `'campaigns'`, selecting a campaign sets `selectedCampaign` inside `useCampaigns`, causing `MailCo.renderPage()` to render `CampaignDetailView` instead of `CampaignsPage` using derived `activeSelectedCampaign`.
- **Proactive silent campaign sync on navigation** (`App.jsx:230-250`):
  - Switching to `'campaigns'` via `handleSelectPage('campaigns')` clears `selectedCampaign` and triggers `loadCampaigns({ silent: true })`.
  - Switching to `'inbox'` resets `activeFolder` to `'inbox'`, clears `selectedEmail`, and—if `hasLiveScheduledOrSending` is true—triggers `loadCampaigns({ silent: true })` so background scheduled deliveries immediately trigger Sent-folder email synchronization.
  - Selecting the `'sent'` folder in `Sidebar` (`handleSelectFolder('sent')`) similarly triggers `loadCampaigns({ silent: true })` when `hasLiveScheduledOrSending` is true.

### 4. Unmount & Cleanup

When `MailCo` (or any individual hook or stateful page) unmounts:
- `useResume`, `useEmails`, `useGmail`, and `useCompose` set `isMountedRef.current = false`, increment `lifecycleGenRef.current`, abort any active cancellable read (`AbortController` on `GET /api/resume` and `GET /api/emails?folder=all`), clear any Gmail OAuth popup monitor timers/listeners, and clear per-email pending operation maps so late promises never mutate state, trigger `alert()`s, or navigate.
- `CampaignCreationPage`, `TemplatePage`, and `AnalyticsPage` similarly increment their page-scoped `lifecycleGenRef.current` on cleanup (and abort active `GET /api/template` / `GET /api/analytics` reads) so navigating away mid-request suppresses obsolete state updates, alerts, and validation banners.
- `useCampaigns` clears its 5-second `setInterval` (if active), sets `isMountedRef.current = false`, increments `lifecycleGenRef.current`, resets `suppressNextAutoEmailSyncRef.current = false`, and calls `campaignRefreshControllerRef.current.resetLifecycle()` to detach any obsolete in-flight `GET /api/campaigns` runner.

---

## 03. State Management & Custom Hooks

### Complete State Ownership Map

| Layer / Owner | State Variables & Internal Refs | Scope & Lifetime | Consumers |
| :--- | :--- | :--- | :--- |
| **Coordinator Navigation** (`frontend/App.jsx`) | `currentPage` (`'inbox'` \| `'profile'` \| `'campaigns'` \| `'create-campaign'` \| `'template'` \| `'analytics'`) | App lifetime | `Sidebar`, `MailCo.renderPage()`, `useCampaigns` (`isPollingEnabled`) |
| **Mailbox Domain** (`useEmails.js`) | State: `activeFolder`, `selectedEmail`, `emails`, `searchQuery`<br>Derived (`useMemo`): `folderCounts`, `folders`, `filteredEmails`<br>Refs: `isMountedRef`, `latestMailRef` | App lifetime | `Sidebar` (`folders`, `activeFolder`), `InboxPage`, `EmailViewPage`; `loadEmails` injected into `useCampaigns`, `useGmail`, `useCompose` |
| **Resume Domain** (`useResume.js`) | State: `resume` (`{ name, size, uploadedAt } \| null`), `resumeLoading`<br>Refs: `isMountedRef`, `resumeRef` | App lifetime | `ProfilePage`, `CampaignCreationPage`, `CampaignsPage`, `CampaignDetailView` |
| **Campaigns Domain** (`useCampaigns.js`) | State: `campaigns`, `selectedCampaign`, `campaignsLoading`, `campaignAction` (`{ id, type }`), `campaignNotice` (`{ type, message } \| null`)<br>Derived (`useMemo`): `hasLiveScheduledOrSending`, `activeSelectedCampaign`<br>Refs: `isMountedRef`, `lifecycleGenRef`, `actionLockRef`, `prevCampaignSnapRef`, `suppressNextAutoEmailSyncRef`, `campaignRefreshControllerRef`, `refreshEmailsRef`, `onCampaignCreatedRef` | App lifetime | `CampaignsPage`, `CampaignDetailView`, `CampaignCreationPage` (`isSubmitting`), `AnalyticsPage` (`campaigns`) |
| **Gmail OAuth & Sync Domain** (`useGmail.js`) | State: `gmailConnected`, `gmailEmail`, `syncing`<br>Refs: `isMountedRef`, `refreshEmailsRef`, `navigateRef` | App lifetime | `InboxPage` → `InboxToolbar` |
| **Compose Modal Domain** (`useCompose.js`) | State: `isComposeOpen`, `composeMinimized`, `composeTo`, `composeSubject`, `composeBody`, `composeAttachments`, `sending`<br>Refs: `fileInputRef`, `isMountedRef`, `refreshEmailsRef`, `formSnapshotRef` | App lifetime (persists across page switches while modal is open/minimized) | `Sidebar` (`openCompose`), `ComposeModal` |
| **Campaign Creation Form** (`CampaignCreationPage.jsx`) | Local state: `campaignName`, `recipients`, `recipientRecords`, `attachResume`, `uploadedFile`, `uploading`, `deliveryMode`, `scheduledTimezone`, `scheduleDate`, `scheduleTime`, `formError` | Mounted only when `currentPage === 'create-campaign'` | `CampaignCreationPage` only |
| **Template Editor** (`TemplatePage.jsx`) | Local state: `content`, `loading`, `saving` | Mounted only when `currentPage === 'template'` | `TemplatePage` only |
| **Analytics KPIs** (`AnalyticsPage.jsx`) | Local state: `analytics` (`{ totalCampaigns, totalSent, totalOpened, totalReplied, openRate, replyRate }`) | Mounted only when `currentPage === 'analytics'` | `AnalyticsPage` only |

---

### Hook-by-Hook Reference

#### 1. `useLatest(value)` ([frontend/hooks/useLatest.js](../frontend/hooks/useLatest.js) — 30 lines)
- **Purpose**: Returns a stable `{ current: T }` ref object synchronized with the latest committed `value` inside `useLayoutEffect` (falling back to `useEffect` when `typeof window === 'undefined'` during Node SSR tests).
- **Why it exists**: Allows `useCallback` handlers, intervals, and singleton controllers (`campaignRefreshControllerRef`) to invoke the latest `refreshEmails` or `onCampaignCreated` callback and read latest state snapshots without mutating `ref.current` during render or destabilizing function identities.

#### 2. `useResume()` ([frontend/hooks/useResume.js](../frontend/hooks/useResume.js))
- **Purpose**: Manages the single active PDF resume lifecycle with serialized upload/delete mutations and epoch-guarded reads.
- **Inputs / Outputs**: Takes no arguments; returns `{ resume, resumeLoading, loadResume, handleResumeUpload, handleResumeRemove }`.
- **Handlers & API Interactions**:
  - `loadResume({ force = false })`: Single-flight `GET /api/resume` guarded by `readEpochRef`, `AbortController` cleanup on unmount/remount, and a bounded single-slot trailing read (`<= 2` passes, preventing infinite loops). Maps `{ filename, name, size, uploadedAt }` into `{ name, size, uploadedAt }` and treats `HTTP 404` as `resume = null`.
  - `handleResumeUpload(event)`: Acquires synchronous token-owned `mutationLockRef` (`type: 'uploading'`, driving `resumeLoading = true`), increments `readEpochRef` so older in-flight GETs cannot overwrite the result, validates `.pdf` + allowed PDF MIME types client-side, posts `FormData` (`file`) to `POST /api/resume/upload`, and clears `event.target.value = ''` in `finally`.
  - `handleResumeRemove()`: Shares `mutationLockRef` (`type: 'removing'`, driving `resumeLoading = true`), reads `resumeRef.current` via `useLatest`, sends `DELETE /api/resume/${encodeURIComponent(currentResume.name)}`, and clears `resume` to `null` (preserving `resume` on failure).
- **Concurrency & Lifecycle**: Uses `lifecycleGenRef` + token-owned `syncMutationLock`; if an obsolete-generation upload/delete completes while a newer generation is mounted, reconciles once via `loadResume({ force: true })`.

#### 3. `useEmails()` ([frontend/hooks/useEmails.js](../frontend/hooks/useEmails.js))
- **Purpose**: Owns local mailbox state, folder badge counts, live search filtering, single-flight mailbox loading, and field-isolated read/star mutations.
- **Inputs / Outputs**: Takes no arguments; returns `{ activeFolder, selectedEmail, emails, searchQuery, setSearchQuery, filteredEmails, folderCounts, folders, loadEmails, toggleStar, toggleRead, handleEmailClick, clearSelectedEmail, selectFolder, resetToInbox }`.
- **Derived State**:
  - `folderCounts`: Counts `inbox` (`folder === 'inbox'`), `starred` (`Boolean(e.starred)` across all folders), `sent` (`folder === 'sent'`), and `drafts` (`folder === 'drafts'`).
  - `folders`: Hydrates `MAIL_FOLDER_DEFINITIONS` from `navigation.js` with live `count` properties.
  - `filteredEmails`: Delegates to `filterEmailsByFolderAndQuery(emails, activeFolder, searchQuery)`.
- **Handlers & API Interactions**:
  - `loadEmails()`: Stable single-flight `GET /api/emails?folder=all` runner with `AbortController` cleanup and **one coalesced trailing refresh slot** (`trailingLoadRequestedRef`, capped at 2 passes). Preserves in-flight optimistic/just-settled `read` and `starred` field values across older server snapshots, synchronizes `selectedEmail` with its canonical updated record, and prunes settled tracking entries so memory stays bounded.
  - `toggleStar(emailId, event?)` & `toggleRead(emailId, explicitRead?)`: Use per-email, per-field synchronous token locks (`pendingStarOpsRef`, `pendingReadOpsRef`) and monotonic field revisions (`starFieldRevRef`, `readFieldRevRef`). Blocks duplicate same-field clicks on the same email while allowing concurrent `read` + `star` on the same email and independent actions on different emails; patches **only** the owned field (`starred` or `read`) and rolls back a failed `toggleRead` **only** if its revision was not superseded.
  - `handleEmailClick(email)`: Selects `{ ...email, read: true }` immediately and triggers `toggleRead(email.id ?? email.gmail_id, true)` when `!email.read`.

#### 4. `useGmail(options)` ([frontend/hooks/useGmail.js](../frontend/hooks/useGmail.js))
- **Purpose**: Manages Gmail OAuth connection status, locked OAuth consent initiation/popup monitoring, and single-flight manual inbox/sent message synchronization.
- **Inputs**: `{ refreshEmails, navigateToUrl, openPopup, popupPollMs = 500 }`.
- **Outputs**: `{ gmailConnected, gmailEmail, syncing, checkGmailStatus, connectGmail, syncEmails }`.
- **Handlers & API Interactions**:
  - `checkGmailStatus({ force = false })`: Single-flight, epoch-guarded `GET /api/gmail/status` with one trailing refresh slot.
  - `connectGmail()`: Guarded by synchronous `connectLockRef` (preventing duplicate `GET /api/gmail/auth` calls and duplicate popups); verifies `isActiveGeneration(opGen)` before opening a popup or calling `navigateToUrl`, and releases `connectLockRef` across popup `gmail_connected`, `gmail_oauth_error` (`access_denied`), manual popup closure, blocked-popup fallback, and API errors while preserving exact `event.origin` and `event.source` validation.
  - `syncEmails()`: Guarded by token-owned `syncLockRef` (`syncing = true`), calls `POST /api/emails/sync`, alerts `Synced N emails (X inbox, Y sent)`, and awaits `refreshEmailsRef.current()` only in the active generation (reconciling obsolete completions via read-only `checkGmailStatus({ force: true })` + `refreshEmails()`, never re-issuing `POST /api/emails/sync` or auto-retrying `HTTP 429`).

#### 5. `useCompose(options)` ([frontend/hooks/useCompose.js](../frontend/hooks/useCompose.js))
- **Purpose**: Owns the floating one-off email compose modal (`New Message`), multi-file attachment list, synchronous draft revision tracking, and locked `multipart/form-data` submission.
- **Inputs**: `{ refreshEmails }` (tracked via `useLatest`).
- **Outputs**: `{ isComposeOpen, composeMinimized, composeTo, setComposeTo, composeSubject, setComposeSubject, composeBody, setComposeBody, composeAttachments, sending, fileInputRef, openCompose, closeCompose, toggleComposeMinimized, handleAttachmentClick, handleFileChange, removeAttachment, handleSendEmail }`.
- **Handlers & API Interactions**:
  - `setComposeTo`, `setComposeSubject`, `setComposeBody`, `handleFileChange`, `removeAttachment`, and `openCompose` update `draftSnapshotRef` and increment `draftRevisionRef` **synchronously** so even same-tick input edits before a React re-render are reflected in `handleSendEmail()`.
  - `handleSendEmail()`: Acquires token-owned `sendLockRef` synchronously before `await apiRequest('/email/send', ...)`, capturing `opGen = lifecycleGenRef.current` and `submittedRevision = draftRevisionRef.current`. On success in the active generation, alerts `'Email sent successfully!'`, awaits `refreshEmailsRef.current()`, and closes/clears the modal **only if `draftRevisionRef.current === submittedRevision`** (preserving any newer draft edits made while sending). Never auto-retries network or ambiguous failures, and notes that frontend locking does not guarantee backend exactly-once SMTP delivery.

#### 6. `useCampaigns(options)` ([frontend/hooks/useCampaigns.js](../frontend/hooks/useCampaigns.js) — 616 lines)
- **Purpose**: Owns the campaign list, detail selection, single-flight refresh controller, passive 5-second status polling, automatic Sent-folder sync detection, synchronous single-flight mutation locking, and StrictMode-safe lifecycle generation tracking.
- **Inputs**: `{ refreshEmails, isPollingEnabled = false, onCampaignCreated }` (`refreshEmails` and `onCampaignCreated` tracked via `useLatest`).
- **Outputs**: `{ campaigns, selectedCampaign, activeSelectedCampaign, setSelectedCampaign, campaignsLoading, campaignAction, campaignNotice, setCampaignNotice, hasLiveScheduledOrSending, invalidateCampaignRefresh, loadCampaigns, handleCreateCampaign, handleSendCampaign, handleCancelCampaign, handleDeleteCampaign, dismissCampaignNotice, clearSelectedCampaign, selectCampaign }`.
- **API Interactions**: `GET /api/campaigns`, `POST /api/campaigns`, `POST /api/campaigns/:id/send`, `POST /api/campaigns/:id/cancel`, `DELETE /api/campaigns/:id`.
- **Concurrency & Lifecycle Guarantees**: Detailed in [Section 07](#07-concurrency--lifecycle-protection).

---

## 04. Pages, Shared Components & Module Inventory

### Page Views (`frontend/pages/`)

| Page Component | Composition & Children | Props Accepted | Local State & Direct API Calls | User Events & Navigation |
| :--- | :--- | :--- | :--- | :--- |
| `InboxPage` ([InboxPage.jsx](../frontend/pages/InboxPage.jsx)) | Renders `EmailViewPage` when `selectedEmail` is truthy; otherwise renders `<>` fragment with `InboxToolbar` + `EmailListView` to preserve parent flex layout | `selectedEmail`, `filteredEmails`, `activeFolder`, `searchQuery`, `onSearchQueryChange`, `gmailConnected`, `gmailEmail`, `syncing`, `onConnectGmail`, `onSyncEmails`, `onEmailClick`, `onBack`, `onToggleRead`, `onToggleStar`, `onRefreshEmails` | None (stateless workspace switcher) | Delegates row click (`onEmailClick`), reader back (`onBack`), star/read toggles, search edits, and Gmail connect/sync |
| `EmailViewPage` ([EmailViewPage.jsx](../frontend/pages/EmailViewPage.jsx)) | Leaf reader view (`lucide-react` icons) | `selectedEmail`, `onBack`, `onToggleRead`, `onToggleStar` | None | Back arrow (`onBack`), mark read/unread (`onToggleRead`), star button (`onToggleStar`). *(Archive/Trash/Snooze/Reply/Forward buttons are currently decorative; see Audit)* |
| `ProfilePage` ([ProfilePage.jsx](../frontend/pages/ProfilePage.jsx)) | Leaf view (`lucide-react` icons) | `resume`, `resumeLoading`, `onResumeUpload`, `onResumeRemove` | None | Hidden `<input type="file" accept=".pdf,application/pdf">` for initial upload and `Replace`, plus `Remove` button |
| `CampaignsPage` ([CampaignsPage.jsx](../frontend/pages/CampaignsPage.jsx)) | `CampaignNoticeBanner` + list of `CampaignCard` items (or loading / empty CTA state) | `campaigns`, `campaignsLoading`, `resume`, `campaignNotice`, `onDismissNotice`, `actionCampaignId`, `actionType`, `onRefresh`, `onNewCampaign`, `onSelectCampaign`, `onSendCampaign`, `onCancelCampaign` | None | `Refresh` (`onRefresh({ force: true })`), `New Campaign` / `Create Campaign` (`onNewCampaign` → `'create-campaign'`), card click (`onSelectCampaign`), inline card actions |
| `CampaignDetailView` / `CampaignDetailPage` ([CampaignDetailPage.jsx](../frontend/pages/CampaignDetailPage.jsx)) | `StatusBadge`, `CampaignNoticeBanner`, `CampaignStatsGrid`, progress bar, schedule summary, and per-recipient delivery list | `campaign`, `resume`, `campaignNotice`, `onDismissNotice`, `actionCampaignId`, `actionType`, `onBack`, `onRefresh`, `onSendCampaign`, `onCancelCampaign`, `onDeleteCampaign` | None (computes `processedCount`, `progressPct`, and O(1) lowercase `deliveryByEmail` lookup) | `Back to Campaigns` (`onBack`), `Refresh`, `Send Campaign` (draft), `Cancel Schedule` (scheduled), `Stop Sending` (sending & `!cancelRequested`), `Delete` (`status !== 'sending'`) |
| `CampaignCreationPage` ([CampaignCreationPage.jsx](../frontend/pages/CampaignCreationPage.jsx)) | Form builder with delivery mode cards (`Save as Draft`, `Send Now`, `Schedule for Later`) and live `Review Before Scheduling` card | `onCreateCampaign`, `onCancel`, `resume`, `isSubmitting`, plus optional test-seed props (`initialDeliveryMode`, `initialScheduleDate`, `initialScheduleTime`, `initialScheduledTimezone`) | 11 local `useState` fields (`campaignName`, `recipients`, `recipientRecords`, `attachResume`, `uploadedFile`, `uploading`, `deliveryMode`, `scheduledTimezone`, `scheduleDate`, `scheduleTime`, `formError`); calls `POST /api/recipients/upload` directly | Spreadsheet file upload (`handleFileUpload`), delivery mode switch, schedule re-validation against `Date.now()`, primary submit (`onCreateCampaign`), `Cancel` (`onCancel`) |
| `TemplatePage` ([TemplatePage.jsx](../frontend/pages/TemplatePage.jsx)) | Leaf Jinja2 template editor + variable legend | None | `content`, `loading`, `saving`; calls `GET /api/template` on mount and `POST /api/template` on save | Textarea edits and `Save Template` button |
| `AnalyticsPage` ([AnalyticsPage.jsx](../frontend/pages/AnalyticsPage.jsx)) | 4 KPI cards + 5-row `Recent Activity` list | `campaigns` | `analytics` state object loaded on mount via `GET /api/analytics` | Read-only dashboard |

### Shared Components (`frontend/components/`) & Reuse Boundaries

All eight modules under `frontend/components/` are pure presentational components. None own persistent domain state, none call `apiRequest()`, and none import from `frontend/pages/`, `frontend/hooks/`, or `frontend/App.jsx`:

- `common/StatusBadge.jsx`: Renders pill badges in standard `size="md"` (`px-3 py-1 text-sm`, used on `CampaignCard` and `CampaignDetailView` headers) and compact `size="sm"` (`px-2.5 py-0.5 text-xs`, used on per-recipient rows in `CampaignDetailView`).
- `layout/Sidebar.jsx`: Renders the MAIL-CO brand bar, `Compose` button, `MENU_ITEMS` list, and—only when `currentPage === 'inbox'`—the contextual mailbox folder list (`folders.slice(1)`: `Starred`, `Sent`, `Drafts`, since `Inbox` is already in `MENU_ITEMS`) with non-zero count badges.
- `campaigns/CampaignNoticeBanner.jsx`: Renders dismissible `error` (red + `AlertCircle`), `info` (blue + `Clock`), or `success` (green + `Check`) alert banners when `notice?.message` is non-empty.
- `campaigns/CampaignStatsGrid.jsx`: Renders the 5-column counter grid (`Total`, `Sent`, `Failed`, `Opened`, `Replied`).
- `campaigns/CampaignCard.jsx`: Renders a clickable campaign summary card. Wraps inline action buttons (`Send Campaign`, `Cancel Schedule`, `Stop Sending`) in `<div onClick={(e) => e.stopPropagation()}>` so clicking an action button never opens `CampaignDetailView`. Disables action buttons across **all** cards whenever `Boolean(actionType)` is true.
- `emails/InboxToolbar.jsx`: Renders `Connect Gmail` (when disconnected) or `Connected: <email>` + spinning `Sync Emails` button (when connected) above the live `Search mail` input.
- `emails/EmailListView.jsx`: Renders the folder action bar (`Refresh`, `1-N of N` indicator) and clickable email rows with unread bold styling (`!email.read`) and hover/active yellow star buttons (`e.stopPropagation()`).
- `emails/ComposeModal.jsx`: Fixed bottom-right (`fixed bottom-0 right-4 w-96 z-50`) compose dialog returning `null` when `!isOpen`, collapsing body inputs when `minimized` is true, rendering removable attachment chips, and forwarding a hidden `<input type="file" multiple ref={fileInputRef}>`.

---

### Complete Maintainer Module & Configuration Inventory

| Path | Lines | Layer | Public Exports | Internal Dependencies | State Owned / Side Effects / API Calls | Primary Test Coverage | Size / Audit Notes |
| :--- | ---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `index.html` | 15 | Root Config | — | `/frontend/main.jsx`, Tailwind CDN | Mount container `#root` | `test_pages_rendering.mjs`, `vite build` | Clean |
| `vite.config.js` | 16 | Root Config | `default` Vite config | `vite`, `@vitejs/plugin-react` | Dev port `3000`, `/api` → `http://localhost:5001` proxy | `vite build`, dev-server probe | Clean |
| `package.json` | 26 | Root Config | npm manifest | — | Scripts: `dev`, `build`, `preview`, `test:hooks`, `test:app` | All npm commands | `@supabase/supabase-js` unused |
| `frontend/main.jsx` | 19 | Entry | — | `react`, `react-dom/client`, `./App.jsx` | `ReactDOM.createRoot('#root')` under `<React.StrictMode>` | `test_pages_rendering.mjs`, `test_api_service.mjs` | Clean |
| `frontend/App.jsx` | 284 | Coordinator | `default MailCo` | `Sidebar`, `ComposeModal`, `MENU_ITEMS`, 5 domain hooks, 7 page modules | Owns `currentPage`; runs mount bootstrap `useEffect` | `app_integration.test.jsx`, `test_pages_rendering.mjs`, `test_api_service.mjs` | Clean (284 lines) |
| `frontend/constants/navigation.js` | 42 | Constants | `MENU_ITEMS`, `MAIL_FOLDER_DEFINITIONS` | `lucide-react` | Pure static constants | `hooks_checkpoint1.test.jsx`, `app_integration.test.jsx` | Clean |
| `frontend/constants/timezones.js` | 44 | Constants | `LEGACY_TIMEZONE_ALIASES`, `PREFERRED_TIMEZONES` | None | Pure static constants | `test_scheduled_campaigns_fe.mjs` | Clean |
| `frontend/services/api.js` | 148 | Services | `API_BASE_URL`, `CSRF_HEADER`, `STATE_CHANGING_METHODS`, `ensureSessionToken`, `apiRequest` | Browser `fetch`, `import.meta.env` | Module-scoped `sessionTokenPromise`; sole `fetch()` caller (`/api/*`) | `test_api_service.mjs` | Clean |
| `frontend/services/campaignRefresh.js` | 232 | Services | `createCampaignRefreshController`, `executeCancelCampaignAction` | None (dependency-injected) | Closure state (`epoch`, `runnerId`, `activeRunnerPromise`, `queuedRequest`) | `test_scheduled_campaigns_fe.mjs`, `hooks_checkpoint2.test.jsx` | Clean |
| `frontend/utils/campaignStatus.js` | 147 | Utils | `getCampaignStatusMeta`, `getRecipientDeliveryMeta`, `buildCampaignSnapshotMap`, `shouldRefreshEmailsOnCampaignUpdate` | None | Pure functions | `test_scheduled_campaigns_fe.mjs`, `hooks_checkpoint2.test.jsx` | Clean |
| `frontend/utils/dateTime.js` | 383 | Utils | `normalizeTimezoneId`, `isValidTimezoneId`, `detectUserTimezone`, `getAvailableTimezones`, `getDefaultScheduleInputs`, `getTodayDateInputInTimezone`, `resolveScheduledDateTime`, `formatCampaignSchedule` | `../constants/timezones.js`, `Intl.DateTimeFormat` | Pure functions (defaults `nowMs = Date.now()`) | `test_scheduled_campaigns_fe.mjs` | Large utility (383 lines), well-sectioned |
| `frontend/utils/emailHelpers.js` | 69 | Utils | `matchesEmailIdentifier`, `filterEmailsByFolderAndQuery` | None | Pure functions | `test_recipients_and_email_utils.mjs`, `hooks_checkpoint1.test.jsx` | Clean |
| `frontend/utils/recipientHelpers.js` | 141 | Utils | `getUniqueRecipientEmails`, `mergeUploadedRecipients`, `buildStructuredRecipients` | None | Pure functions | `test_recipients_and_email_utils.mjs` | Clean |
| `frontend/hooks/useLatest.js` | 30 | Hooks | `useLatest`, `default` | `react` | Stable ref synced in `useLayoutEffect`/`useEffect` | `hooks_checkpoint1.test.jsx` | Omits banner/section comments |
| `frontend/hooks/useResume.js` | 146 | Hooks | `useResume`, `default` | `react`, `services/api`, `./useLatest` | `resume`, `resumeLoading`; `GET /resume`, `POST /resume/upload`, `DELETE /resume/:name`; `window.alert` | `hooks_checkpoint1.test.jsx`, `app_integration.test.jsx` | No sync ref lock / `lifecycleGenRef` |
| `frontend/hooks/useEmails.js` | 229 | Hooks | `useEmails`, `default` | `react`, `constants/navigation`, `services/api`, `utils/emailHelpers`, `./useLatest` | `activeFolder`, `selectedEmail`, `emails`, `searchQuery`; `GET /emails?folder=all`, `POST /emails/:id/{star,read}` | `hooks_checkpoint1.test.jsx`, `app_integration.test.jsx` | No per-email mutation lock |
| `frontend/hooks/useGmail.js` | 128 | Hooks | `useGmail`, `default` | `react`, `services/api`, `./useLatest` | `gmailConnected`, `gmailEmail`, `syncing`; `GET /gmail/{status,auth}`, `POST /emails/sync`; `window.location.href`, `window.alert` | `hooks_checkpoint1.test.jsx`, `app_integration.test.jsx` | No sync ref lock / `lifecycleGenRef` |
| `frontend/hooks/useCompose.js` | 177 | Hooks | `useCompose`, `default` | `react`, `services/api`, `./useLatest` | Modal/form state + `fileInputRef`; `POST /email/send`; `window.alert` | `hooks_checkpoint1.test.jsx`, `app_integration.test.jsx` | No sync ref lock / `lifecycleGenRef` |
| `frontend/hooks/useCampaigns.js` | 616 | Hooks | `useCampaigns`, `default` | `react`, `services/{api,campaignRefresh}`, `utils/{campaignStatus,dateTime}`, `./useLatest` | Campaign list/selection/action/notice state, `lifecycleGenRef`, `actionLockRef`, 5s `setInterval`, `/campaigns*` endpoints, `window.confirm` | `hooks_checkpoint2.test.jsx` (20 tests), `app_integration.test.jsx` | **Oversized (616 lines)** — candidate for internal helper split |
| `frontend/components/common/StatusBadge.jsx` | 37 | Components | `StatusBadge`, `default` | `react` | Stateless UI | `test_pages_rendering.mjs`, `test_scheduled_campaigns_fe.mjs` | Clean |
| `frontend/components/layout/Sidebar.jsx` | 112 | Components | `Sidebar`, `default` | `react`, `lucide-react` | Stateless UI | `test_pages_rendering.mjs`, `app_integration.test.jsx` | Decorative `<Menu />` icon |
| `frontend/components/campaigns/CampaignNoticeBanner.jsx` | 65 | Components | `CampaignNoticeBanner`, `default` | `react`, `lucide-react` | Stateless UI | `test_scheduled_campaigns_fe.mjs`, `app_integration.test.jsx` | Clean |
| `frontend/components/campaigns/CampaignStatsGrid.jsx` | 67 | Components | `CampaignStatsGrid`, `default` | `react` | Stateless UI | `test_pages_rendering.mjs`, `test_scheduled_campaigns_fe.mjs` | Clean |
| `frontend/components/campaigns/CampaignCard.jsx` | 198 | Components | `CampaignCard`, `default` | `react`, `lucide-react`, `StatusBadge`, `CampaignStatsGrid`, `utils/{campaignStatus,dateTime}` | Stateless UI | `test_scheduled_campaigns_fe.mjs`, `app_integration.test.jsx` | Clean |
| `frontend/components/emails/InboxToolbar.jsx` | 82 | Components | `InboxToolbar`, `default` | `react`, `lucide-react` | Stateless UI | `test_pages_rendering.mjs`, `app_integration.test.jsx` | Clean |
| `frontend/components/emails/EmailListView.jsx` | 137 | Components | `EmailListView`, `default` | `react`, `lucide-react` | Stateless UI | `test_pages_rendering.mjs`, `app_integration.test.jsx` | Static checkboxes & pagination buttons |
| `frontend/components/emails/ComposeModal.jsx` | 160 | Components | `ComposeModal`, `default` | `react`, `lucide-react` | Stateless UI | `test_pages_rendering.mjs`, `app_integration.test.jsx` | Unwired Trash icon button |
| `frontend/pages/InboxPage.jsx` | 101 | Pages | `InboxPage`, `default` | `react`, `EmailViewPage`, `InboxToolbar`, `EmailListView` | Stateless router | `test_pages_rendering.mjs`, `app_integration.test.jsx` | Clean |
| `frontend/pages/EmailViewPage.jsx` | 135 | Pages | `EmailViewPage`, `default` | `react`, `lucide-react` | Stateless reader | `test_pages_rendering.mjs` | Unwired Archive/Trash/Reply/Forward buttons |
| `frontend/pages/ProfilePage.jsx` | 123 | Pages | `ProfilePage`, `default` | `react`, `lucide-react` | Stateless view | `test_pages_rendering.mjs`, `app_integration.test.jsx` | Clean |
| `frontend/pages/CampaignsPage.jsx` | 120 | Pages | `CampaignsPage`, `default` | `react`, `lucide-react`, `CampaignCard`, `CampaignNoticeBanner` | Stateless view | `test_scheduled_campaigns_fe.mjs`, `app_integration.test.jsx` | Clean |
| `frontend/pages/CampaignDetailPage.jsx` | 337 | Pages | `CampaignDetailView`, `CampaignDetailPage`, `default` | `react`, `lucide-react`, `CampaignNoticeBanner`, `CampaignStatsGrid`, `StatusBadge`, `utils/{campaignStatus,dateTime}` | Stateless view | `test_scheduled_campaigns_fe.mjs`, `test_pages_rendering.mjs`, `app_integration.test.jsx` | Large single render function (337 lines) |
| `frontend/pages/CampaignCreationPage.jsx` | 540 | Pages | `CampaignCreationPage`, `default` | `react`, `lucide-react`, `services/api`, `utils/{dateTime,recipientHelpers}` | 11 local `useState` hooks; `POST /recipients/upload`; `window.alert` | `test_scheduled_campaigns_fe.mjs`, `test_recipients_and_email_utils.mjs`, `app_integration.test.jsx` | **Oversized (540 lines)**; no unmount guard on `handleFileUpload` |
| `frontend/pages/TemplatePage.jsx` | 131 | Pages | `TemplatePage`, `default` | `react`, `services/api` | `content`, `loading`, `saving`; `GET /template`, `POST /template`; `window.alert` | `test_pages_rendering.mjs`, `app_integration.test.jsx` | No unmount guard or sync ref lock; legend omits `{{ name }}` |
| `frontend/pages/AnalyticsPage.jsx` | 136 | Pages | `AnalyticsPage`, `default` | `react`, `lucide-react`, `services/api` | `analytics` state; `GET /analytics` | `test_pages_rendering.mjs`, `app_integration.test.jsx` | No unmount guard; assumes `campaign.stats` defined |

---

## 05. API Communication & Security Boundaries

### Centralized Transport (`frontend/services/api.js`)

Every HTTP call in the frontend routes through `apiRequest(endpoint, options)` in [frontend/services/api.js](../frontend/services/api.js) (enforced by static assertion in `test_api_service.mjs` and `test_scheduled_campaigns_fe.mjs` checking that `\bfetch\s*\(` appears exactly **once** across all frontend files):

- **Base URL**: `API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '')`. No `http://localhost:5001` URLs are hardcoded in frontend modules.
- **Payload Serialization**:
  - Plain JavaScript objects (`typeof body === 'object'` and not `FormData`, `Blob`, or `URLSearchParams`) automatically receive `Content-Type: application/json` (if unset) and `JSON.stringify(body)`.
  - `FormData` uploads (`POST /api/resume/upload`, `POST /api/recipients/upload`, `POST /api/email/send`) leave `Content-Type` unset so the browser attaches the `multipart/form-data; boundary=...` header automatically.
- **Safe Response & Error Parsing**:
  - Reads `response.text()` first and parses JSON safely.
  - On non-2xx responses, extracts `data.error || data.message`, plain non-HTML text (`!data.trim().startsWith('<')`), or falls back to `'Request failed (<status> <statusText>)'`—ensuring HTML `502 Bad Gateway` proxy pages when Flask is offline never dump raw HTML into banners/alerts or throw `SyntaxError`.
  - Attaches `error.status`, `error.statusText`, and `error.data` to the thrown `Error`.

### Local API Security & Per-Process CSRF Token Flow

Verified against [backend/security.py](../backend/security.py) (`_enforce_local_api_security`, `get_session_token`):

1. **Host & Origin Protection**: Flask validates `Host` against `ALLOWED_HOSTS` (`localhost`, `localhost:5001`, `127.0.0.1`, `127.0.0.1:5001`) to block DNS-rebinding attacks, and validates `Origin` (or `Referer` fallback) against `ALLOWED_ORIGINS` (`localhost`/`127.0.0.1` on ports `3000`, `3001`, `5173`) on `GET /api/session` and all state-changing methods (`POST`, `PUT`, `PATCH`, `DELETE`).
2. **CSRF Token Acquisition, Generation Tracking & Coalesced Refresh**:
   - On the first state-changing call, `apiRequest()` calls `resolveSessionTokenEntry()` / `ensureSessionToken()`, which caches `{ cachedCsrfToken, cachedCsrfGeneration }` and coalesces concurrent fetches via `inflightSessionPromise` (`GET /api/session` with `_skipCsrf: true`, intentionally omitting any caller `AbortSignal` so one unmounting component never cancels a shared bootstrap).
3. **Automatic `403` Token-Rotation Recovery & Abort Guard**:
   - Restarting Flask rotates `SESSION_CSRF_TOKEN` in memory. When a state-changing request receives `HTTP 403` with a CSRF rejection payload (distinguished from non-CSRF `403`s like `Untrusted request origin`) and `_csrfRetried` is falsy, `apiRequest()` checks `signal?.aborted`, compares the request's `_staleTokenGen` against `cachedCsrfGeneration` (reusing an already-rotated newer token immediately if another concurrent request already refreshed `/api/session`, or coalescing onto one `inflightSessionPromise`), and retries **at most once** (`_csrfRetried: true`). `HTTP 429` (`Retry-After` surfaced via `error.retryAfterSeconds`) and ambiguous network failures are **never** auto-retried. `api.js` also exports `isAbortError(error)` so cancelled `GET` reads fail silently.

```mermaid
sequenceDiagram
    participant Hook as "Domain Hook / Page"
    participant API as "services/api.js"
    participant Vite as "Vite Proxy (:3000/api)"
    participant Flask as "Flask backend/security.py (:5001)"

    Hook->>API: apiRequest('/campaigns', { method: 'POST', body })
    alt No cached sessionTokenPromise
        API->>Vite: GET /api/session
        Vite->>Flask: GET /api/session (Origin: http://localhost:3000)
        Flask-->>API: 200 { token: "<per-process-random-token>" }
    end
    API->>Vite: POST /api/campaigns (X-MailCo-Token)
    Vite->>Flask: POST /api/campaigns
    alt Flask restarted (stale CSRF token -> 403)
        Flask-->>API: 403 { error: "Missing or invalid CSRF token" }
        API->>Vite: GET /api/session (forceRefresh=true)
        Vite->>Flask: GET /api/session
        Flask-->>API: 200 { token: "<rotated-token>" }
        API->>Vite: POST /api/campaigns (retry once, _csrfRetried=true)
        Vite->>Flask: POST /api/campaigns
    end
    Flask-->>API: 201 Created (campaign JSON)
    API-->>Hook: Resolved campaign object
```

### Gmail OAuth vs. Outbound SMTP Boundary

Verified against [backend/routes/gmail.py](../backend/routes/gmail.py) (`gmail_auth`, `gmail_callback`, `gmail_status`), [backend/config.py](../backend/config.py) (`SCOPES`, `_get_smtp_credentials`), and [backend/mailer.py](../backend/mailer.py):

- **Outbound Email Delivery (Campaigns & Compose)**: Uses Gmail **App Passwords** (`SENDER_EMAIL`, `APP_PASSWORD`, `SENDER_NAME` from `.env`) over `smtplib.SMTP_SSL('smtp.gmail.com', 465)`. The browser never handles or views SMTP credentials.
- **Inbound Sync & Read/Star Label Sync (Gmail OAuth 2.0)**:
  - `useGmail.connectGmail()` calls `GET /api/gmail/auth`. `gmail_auth()` builds a PKCE OAuth flow from local `client_secret.json` with scope `https://www.googleapis.com/auth/gmail.modify`, stores `{ code_verifier, redirect_uri }` in memory via `_store_oauth_state`, and returns `{ auth_url, state }`.
  - The browser navigates to Google's consent screen, which redirects back to `http://localhost:5001/api/gmail/callback`.
  - `gmail_callback()` consumes the one-time state, restores `code_verifier`, writes `gmail_credentials.json` locally on the backend, and returns an HTML redirect script (`window.location.href = targetOrigin` back to `http://localhost:3000`, or `window.opener.postMessage` if opened as a popup) **without exposing OAuth tokens in URL query parameters or frontend storage**.

### Complete Frontend-Consumed API Endpoint Table

| Method & Path | Caller(s) | Request Payload | Success Response |
| :--- | :--- | :--- | :--- |
| `GET /api/session` | `api.js` (`ensureSessionToken`) | — | `200 { token }` |
| `GET /api/resume` | `useResume.loadResume` | — | `200 { name, filename, size, uploadedAt }` or `404` |
| `POST /api/resume/upload` | `useResume.handleResumeUpload` | `FormData` (`file`: PDF) | `200 { success, name, filename, size, uploadedAt }` |
| `DELETE /api/resume/:filename` | `useResume.handleResumeRemove` | — | `200 { success: true }` |
| `POST /api/recipients/upload` | `CampaignCreationPage.handleFileUpload` | `FormData` (`file`: `.csv`/`.xlsx`) | `200 { success, recipients, count }` |
| `GET /api/campaigns` | `useCampaigns` (`fetchCampaigns`) | — | `200 Array<Campaign>` |
| `POST /api/campaigns` | `useCampaigns.handleCreateCampaign` | JSON `{ name, recipients, attachResume, scheduledAt?, scheduledTimezone? }` | `201 Campaign` |
| `POST /api/campaigns/:id/send` | `useCampaigns` (`handleCreateCampaign`, `handleSendCampaign`) | — | `200 { success, sent, skipped, failed, partialFailure?, cancelled?, campaign }` |
| `POST /api/campaigns/:id/cancel` | `useCampaigns.handleCancelCampaign` (`executeCancelCampaignAction`) | — | `200 { success, status, cancelRequested, message?, campaign }` (`404`/`409` on error) |
| `DELETE /api/campaigns/:id` | `useCampaigns.handleDeleteCampaign` | — | `200 { success: true }` (`409` if `status === 'sending'`) |
| `GET /api/analytics` | `AnalyticsPage` (`loadAnalytics`) | — | `200 { totalCampaigns, totalSent, totalOpened, totalReplied, openRate, replyRate }` |
| `GET /api/template` | `TemplatePage` (`loadTemplate`) | — | `200 { success, content }` |
| `POST /api/template` | `TemplatePage` (`handleSave`) | JSON `{ content }` | `200 { success: true }` (`400` on Jinja2 syntax/sandbox error) |
| `GET /api/gmail/status` | `useGmail.checkGmailStatus` | — | `200 { connected, email? }` |
| `GET /api/gmail/auth` | `useGmail.connectGmail` | — | `200 { auth_url, state }` |
| `POST /api/emails/sync` | `useGmail.syncEmails` | — | `200 { success, synced, inbox, sent }` |
| `GET /api/emails?folder=all` | `useEmails.loadEmails` | — | `200 Array<EmailRecord>` |
| `POST /api/emails/:id/star` | `useEmails.toggleStar` | — | `200 { success, starred }` |
| `POST /api/emails/:id/read` | `useEmails.toggleRead` | JSON `{ read?: boolean }` | `200 { success, read }` |
| `POST /api/email/send` | `useCompose.handleSendEmail` | `FormData` (`to`, `subject`, `body`, `files*`) | `200 { success, message }` |

*(Note: Backend routes `GET /api/campaigns/:id`, `GET /api/drafts`, `DELETE /api/drafts/:id`, `POST /api/compose/send`, `POST /api/compose/upload`, and `GET /api/health` exist in `backend/routes/` for API/contract completeness, though the React UI currently reads campaign details from `GET /api/campaigns` and sends compose emails via `POST /api/email/send`.)*

---

## 06. Campaign Lifecycle (Frontend & Verified Backend Contracts)

### Persisted Campaign Statuses vs. UI Display Labels

Verified against [backend/routes/campaigns.py](../backend/routes/campaigns.py), [backend/campaigns/sender.py](../backend/campaigns/sender.py), [backend/campaigns/scheduler.py](../backend/campaigns/scheduler.py), and [frontend/utils/campaignStatus.js](../frontend/utils/campaignStatus.js):

- **Persisted `campaign.status` values written by the backend**: `'draft'`, `'scheduled'`, `'sending'`, `'completed'`, `'failed'`, `'cancelled'`. *(Note: `getCampaignStatusMeta` in `campaignStatus.js:34` also defensively accepts `'active'` as an alias for `'sending'`, though the current backend writes `'sending'`.)*
- **Derived UI badges (`getCampaignStatusMeta`)**:
  - `status === 'draft'` → **`Draft`**
  - `status === 'scheduled'` → **`Scheduled`**
  - `status === 'sending'` and `!cancelRequested` → **`Sending`**
  - `status === 'sending'` and `cancelRequested === true` → **`Sending (Stopping...)`**
  - `status === 'completed'` and `!partialFailure` → **`Completed`**
  - `status === 'completed'` and `partialFailure === true` → **`Completed (Partial)`**
  - `status === 'failed'` → **`Failed`**
  - `status === 'cancelled'` → **`Cancelled`**

```mermaid
stateDiagram-v2
    [*] --> draft: "POST /api/campaigns (no scheduledAt)"
    [*] --> scheduled: "POST /api/campaigns (future scheduledAt)"

    draft --> sending: "POST /api/campaigns/:id/send (Phase 1 preflight OK)"
    scheduled --> sending: "scheduler.run_scheduler_tick_once() claims due campaign"
    scheduled --> cancelled: "POST /api/campaigns/:id/cancel"
    scheduled --> failed: "Misfire > SCHEDULE_MISFIRE_GRACE_SECONDS or invalid metadata"

    sending --> sending: "POST /api/campaigns/:id/cancel sets cancelRequested=true"
    sending --> cancelled: "execute_campaign_send() stops between recipients"
    sending --> completed: " >= 1 recipient sent (partialFailure=true if some failed)"
    sending --> failed: "0 sent & all failed, scheduler preflight error, or startup crash recovery"
```

### Step-by-Step Lifecycle Breakdown (Frontend vs. Backend)

1. **Recipient Import, Deduplication & Structured Metadata**:
   - **Frontend** (`CampaignCreationPage.handleFileUpload` → `recipientHelpers.js`): Uploads `.csv` or `.xlsx` to `POST /api/recipients/upload`, then merges returned structured records (`{ email, name, company, position, industry, location }`) with manual textarea lines via `mergeUploadedRecipients()` (case-insensitive email deduplication with non-destructive field backfilling). On submit, `buildStructuredRecipients()` attaches stored personalization fields to each unique email line.
   - **Backend** (`backend/routes/recipients.py:upload_recipients` & `backend/recipients.py:_normalize_recipients_list`): Parses CSV/Excel with `pandas` (`openpyxl` for `.xlsx`), maps column aliases from `config.RECIPIENT_HEADER_ALIASES`, rejects zero-byte or unsupported files (`400`), and deduplicates recipients again inside `create_campaign()` and `execute_campaign_send()`.
2. **Resume Attachment Contract**:
   - **Frontend**: `CampaignCreationPage` exposes `Attach Resume as PDF` (`attachResume` boolean). In `Send Now` mode (`deliveryMode === 'now'`), if `attachResume && !resume`, `CampaignCreationPage.handleCreate` blocks submission immediately with an inline `formError`. In `Draft` or `Schedule` mode, saving is permitted with an amber reminder to upload a PDF before send time.
   - **Backend** (`backend/campaigns/sender.py:execute_campaign_send`, lines 139–150): When `campaign['attachResume']` is `True`, resolves `_get_active_resume_path()`. If missing, `_fail_preflight` returns `HTTP 400`; for `_execution_source == 'manual'` the campaign stays `'draft'` with `lastError` populated, whereas for `_execution_source == 'scheduler'` it transitions to `'failed'` so the scheduler does not retry endlessly.
3. **Draft Creation vs. `Send Now` vs. Future Scheduling**:
   - **Draft (`deliveryMode === 'draft'`)**: `useCampaigns.handleCreateCampaign` posts `POST /api/campaigns` (`status: 'draft'`), calls `onCampaignCreated()` (navigating to `'campaigns'`), displays `'Draft campaign "<name>" created.'`, and runs `loadCampaigns({ force: true })`.
   - **Immediate `Send Now` (`deliveryMode === 'now'`, `sendImmediately: true`)**:
     - Prompts `window.confirm('Are you sure you want to send "<name>" immediately to N recipient(s)?')`.
     - Step 1: Calls `POST /api/campaigns` (creating a `'draft'` record on disk). Navigates to `'campaigns'` while keeping `actionLockRef` locked and transitioning `campaignAction` from `{ id: 'new', type: 'creating' }` to `{ id: created.id, type: 'sending' }`.
     - Step 2: Calls `POST /api/campaigns/${created.id}/send`, which synchronously runs `execute_campaign_send(campaign_id)` across all recipients (sleeping `random.uniform(4, 8)` seconds between recipients outside `STORAGE_LOCK` per `config.DELAY_SECONDS_MIN`/`MAX`). If `POST /send` fails, the created draft/failed campaign remains visible with an `'error'` notice; in `finally`, `useCampaigns` runs `await loadCampaigns({ force: true, suppressEmailSync: true })` followed by `await refreshEmails()`.
   - **Scheduled Creation (`deliveryMode === 'schedule'`)**:
     - **Frontend**: `CampaignCreationPage` re-runs `resolveScheduledDateTime(..., Date.now())` at click time and submits offset-explicit `scheduledAt` (e.g., `2027-12-01T09:30:00+05:30`) + canonical IANA `scheduledTimezone` (`Asia/Kolkata`).
     - **Backend**: `create_campaign()` (`backend/routes/campaigns.py:71-147`) parses and converts `scheduledAt` to UTC ISO (`2027-12-01T04:00:00Z`), validates `scheduledTimezone` via `zoneinfo`, verifies `scheduled_utc > _utc_now()`, and saves `status: 'scheduled'`. Every 5 seconds (`config.SCHEDULER_POLL_INTERVAL_SECONDS`), `run_scheduler_tick_once()` (`backend/campaigns/scheduler.py:160-300`) checks due `'scheduled'` campaigns under OS lockfile `scheduler.lock` (`SchedulerFileLock`): campaigns overdue beyond `SCHEDULE_MISFIRE_GRACE_SECONDS` (default `3600`s) are marked `'failed'`; valid due campaigns are atomically claimed (`status: 'sending'`, `claimToken: uuid4().hex`) before running `execute_campaign_send(..., _claim_token=claim_token, _execution_source='scheduler')`. On backend startup, `recover_interrupted_campaigns()` transitions any send stranded in `'sending'` by a prior crash/restart to `'failed'` without resending already-sent recipients.
4. **Cancellation vs. Cooperative Stopping**:
   - **Frontend** (`executeCancelCampaignAction` in `campaignRefresh.js:164-232`): Never optimistically sets `status = 'cancelled'` before the backend responds. Uses distinct confirmation prompts for `'scheduled'` vs. `'sending'`, calls `POST /api/campaigns/${id}/cancel`, applies `result.campaign`, shows `'info'` (`cancelRequested: true`) or `'success'` (`status: 'cancelled'`) banner, and handles `404` / `409` conflicts with an `'error'` banner + forced silent refresh.
   - **Backend** (`backend/routes/campaigns.py:cancel_campaign` & `backend/campaigns/sender.py:220-230, 316-320, 362-386`): If `'scheduled'`, transitions immediately to `'cancelled'` (`200`). If `'sending'`, sets `cancelRequested = True` while keeping `status = 'sending'` (`200`); `execute_campaign_send()` checks `cancelRequested` under `STORAGE_LOCK` before each recipient and immediately after each SMTP delivery (breaking before the 4–8s throttle sleep) and finalizes `status = 'cancelled'` in Phase 3.
5. **Per-Recipient Delivery Display (`getRecipientDeliveryMeta`)**:
   - Because `execute_campaign_send()` writes entries to `campaign.emails` only as each recipient attempt finishes (`_upsert_campaign_recipient_record` in `backend/campaigns/service.py`, where `'sent'` records are immutable across retries), unattempted recipients have no entry in `campaign.emails`.
   - `getRecipientDeliveryMeta(deliveryRecord, campaign.status)` maps recorded `'sent'` → `Sent`, recorded `'failed'` → `Failed`, and unrecorded recipients to `Not Sent` (when `campaign.status === 'failed'`), `Not Sent (Cancelled)` (when `campaign.status === 'cancelled'`), or `Pending` (when `'draft'`, `'scheduled'`, or `'sending'`), ensuring failed/cancelled campaigns never display misleading `Pending` badges.
6. **Sent-Folder Synchronization**:
   - Whenever `execute_campaign_send()` delivers an email (`backend/campaigns/sender.py:297-314`), it prepends a Sent email object into `emails.json['sent']`.
   - On the frontend, `campaignRefreshController.onApply` compares `prevCampaignSnapRef.current` against incoming campaign data via `shouldRefreshEmailsOnCampaignUpdate()`: when a campaign transitions from `'scheduled'`/`'sending'` to `'completed'` or its `stats.sent` count increases (and `suppressNextAutoEmailSyncRef.current` is false), `useCampaigns` invokes `refreshEmailsRef.current()` (`loadEmails()`) once so the local `Sent` folder reflects background deliveries without polling `/api/emails` every 5 seconds.

```mermaid
sequenceDiagram
    participant UI as "CampaignsPage / useCampaigns"
    participant Ctrl as "campaignRefreshController"
    participant API as "Flask /api/campaigns*"
    participant Sched as "Background Scheduler Thread"
    participant Mail as "useEmails (loadEmails)"

    UI->>API: POST /api/campaigns (scheduledAt, scheduledTimezone)
    API-->>UI: 201 { id, status: "scheduled" }
    UI->>Ctrl: refresh({ force: true })
    Ctrl->>API: GET /api/campaigns
    API-->>Ctrl: [{ id, status: "scheduled", stats: { sent: 0 } }]

    loop Passive 5s Poll (only while currentPage === 'campaigns' & active)
        UI->>Ctrl: loadCampaigns({ silent: true })
        Ctrl->>API: GET /api/campaigns
        Sched->>API: Claims due campaign -> SMTP send -> writes emails.json['sent']
        API-->>Ctrl: [{ id, status: "completed", stats: { sent: 2 } }]
        Ctrl->>Mail: shouldRefreshEmailsOnCampaignUpdate() === true -> refreshEmails()
        Mail->>API: GET /api/emails?folder=all
    end
```

---

## 07. Concurrency & Lifecycle Protection

`useCampaigns.js` and `campaignRefresh.js` coordinate five interacting concurrency primitives so background polling, user mutations, unmount events, and React 18 `StrictMode` double-mount replays cannot corrupt state.

### 1. Single-Flight Refresh Controller (`createCampaignRefreshController`)
- **Single-flight `activeRunnerPromise`**: Passive 5-second polls call `refresh({ silent: true, force: false })`. If a `GET /api/campaigns` request is already in flight, overlapping non-forced calls return the existing `activeRunnerPromise` without issuing duplicate network GETs.
- **Monotonic `epoch` invalidation**: When an active-generation mutation (`create`, `send`, `cancel`, `delete`) resolves on the server, it calls `invalidate()`, incrementing `epoch`. Any in-flight passive poll started under an older `requestEpoch !== epoch` discards its stale payload instead of overwriting newer post-mutation UI state.
- **Single-slot `queuedRequest` coalescing & loading escalation**: Calling `refresh({ force: true })` while a GET is in flight stores/merges a single `queuedRequest` (`silent: Boolean(prev.silent && silent)`). As soon as the in-flight GET settles, `runLoop` executes **one** coalesced follow-up GET—escalating `onLoadingChange(true)` if a non-silent refresh was queued behind a silent poll.
- **Runner identity (`runnerId`) & `resetLifecycle()`**: Each `runLoop` instance is tagged with `myRunnerId`. On hook cleanup, `resetLifecycle()` increments both `epoch` and `runnerId` and detaches `activeRunnerPromise = null` and `queuedRequest = null`. An obsolete runner from an earlier `StrictMode` mount exits immediately (`myRunnerId !== runnerId`) without applying stale data, firing `onLoadingChange(false)`, or blocking legitimate `loadCampaigns()` calls in the remounted lifecycle.

### 2. Monotonic Lifecycle Generations (`lifecycleGenRef`)
- Why `isMountedRef` boolean alone is insufficient: During `React.StrictMode` replay (Mount #1 → Cleanup #1 → Mount #2 on the same fiber), `isMountedRef.current` becomes `false` in Cleanup #1 and immediately `true` again in Mount #2. An async operation started in Mount #1 that settles during Mount #2 would see `isMountedRef.current === true`!
- `useCampaigns` increments `lifecycleGenRef.current` on every mount **and** again on every cleanup. Each mutation captures `const opGen = lifecycleGenRef.current` before its first `await` and checks `isActiveGeneration(opGen)` (`isMountedRef.current && lifecycleGenRef.current === opGen`) before touching `invalidateCampaignRefresh()`, `campaigns`, `selectedCampaign`, `campaignNotice`, `onCampaignCreated`, or `refreshEmails`.

### 3. Obsolete Mutation Reconciliation & `Send Now` Split-Unmount Completion
- **No cross-lifecycle invalidation**: Post-`await` `invalidateCampaignRefresh()` calls execute **only** when `isActiveGeneration(opGen)` is true, so an obsolete mutation finishing late never invalidates an active `GET /api/campaigns` belonging to a newer lifecycle.
- **Silent server reconciliation (`reconcileObsoleteMutation`)**: If an obsolete mutation completes while the hook is still mounted in a newer lifecycle (`!isActiveGeneration(opGen) && isMountedRef.current`), it skips notices, navigation, and direct result application, and calls `loadCampaigns({ silent: true, force: true })` **once** so the active UI silently reconciles with the server state.
- **Confirmed `Send Now` guarantee**: Once the user confirms `Send Now`, if the hook unmounts or replays after `POST /api/campaigns` returns `201`, `handleCreateCampaign` still dispatches `POST /api/campaigns/${created.id}/send` so a user-confirmed immediate send is never stranded on disk as an unsent draft.

### 4. Synchronous Token-Owned Mutation Lock (`actionLockRef` & `syncLockedAction`)
- **Synchronous acquisition**: React `campaignAction` state updates asynchronously on the next render, which cannot block two programmatic calls in the same JS tick. `actionLockRef.current` (`{ token: Symbol, id, type } | null`) is checked synchronously at handler entry (and re-checked after modal `window.confirm()`) and acquired synchronously before the first `await`.
- **Shared lock with cancellation**: `handleCancelCampaign` passes `currentActionType: actionLockRef.current?.type || null` and wires `setAction` to `syncLockedAction(lockToken, nextAction)`, sharing the exact same lock without double-acquisition or deadlock.
- **Token-owned persistence & release**: Cleanup intentionally does **not** clear `actionLockRef.current`. While an operation's request remains in flight across a `StrictMode` replay, the lock stays held and `campaignAction` stays busy. In `finally`, `syncLockedAction(lockToken, { id: null, type: null })` checks `actionLockRef.current?.token === lockToken` (independent of `lifecycleGenRef`): the owning operation always releases `actionLockRef` and (if mounted) resets `campaignAction` to `{ id: null, type: null }`, while a non-owning older operation can never overwrite, release, or clear a newer operation's lock.
- **Important Boundary**: Frontend locking (`actionLockRef`) is client-side UX concurrency protection for a single tab; it **does not guarantee backend idempotency**. Server-side mutual exclusion relies on `STORAGE_LOCK`, `claimToken` verification, `status == 'sending'` `409 Conflict` checks, `SchedulerFileLock`, and immutable `'sent'` recipient records in `backend/campaigns/`.

### 5. Passive 5-Second Polling Activation & Cleanup
- Runs inside `useEffect` in `useCampaigns.js` (`lines 229-237`) **only** when `isPollingEnabled && hasLiveScheduledOrSending` (`currentPage === 'campaigns'` and at least one campaign has `status === 'scheduled'` or `'sending'`).
- Calls `loadCampaigns({ silent: true })` every `5000` ms—strictly read-only (`GET /api/campaigns`), never calling `/send` and never acquiring `actionLockRef`.
- Immediately calls `clearInterval(intervalId)` when the user navigates away from `'campaigns'`, when all active campaigns reach terminal states (`'completed'`, `'failed'`, `'cancelled'`), or when the component unmounts.

---

## 08. Utilities & Constants Reference

### `frontend/constants/navigation.js` (42 lines)
- `MENU_ITEMS`: Array of `{ id, name, icon, page }` for `'inbox'`, `'profile'`, `'campaigns'`, `'template'`, `'analytics'`.
- `MAIL_FOLDER_DEFINITIONS`: Array of `{ id, name, icon }` for `'inbox'`, `'starred'`, `'sent'`, `'drafts'`.

### `frontend/constants/timezones.js` (44 lines)
- `LEGACY_TIMEZONE_ALIASES`: `{ 'Asia/Calcutta': 'Asia/Kolkata' }` so older ICU/OS timezone strings normalize to canonical identifiers accepted by Python's `zoneinfo.ZoneInfo`.
- `PREFERRED_TIMEZONES`: 13 priority IANA zones (`UTC`, `Asia/Kolkata`, US zones, European/APAC hubs) surfaced at the top of timezone `<select>` menus ahead of `Intl.supportedValuesOf('timeZone')`.

### `frontend/utils/dateTime.js` (383 lines)
- `normalizeTimezoneId(tz)`: Trims input, normalizes `'utc'` case-insensitively to `'UTC'`, maps `LEGACY_TIMEZONE_ALIASES`, and defaults empty/non-string inputs to `'UTC'`.
- `isValidTimezoneId(tz)`: Rejects path-traversal characters (`'..'`, leading `'/'`, `'\\'`) to mirror backend `zoneinfo` security checks, then verifies `new Intl.DateTimeFormat('en-US', { timeZone })`.
- `detectUserTimezone()` / `getAvailableTimezones(currentTz)`: Detects browser zone safely and builds a deduplicated IANA list.
- `getDefaultScheduleInputs(timeZone, nowMs)` / `getTodayDateInputInTimezone(timeZone, nowMs)`: Computes default `{ date, time }` 1 hour ahead rounded up to the next 15-minute boundary, and `YYYY-MM-DD` `min` date attribute. Both accept `nowMs` for deterministic testing and normalize `hour === 24` midnight ICU output to `0`.
- `resolveScheduledDateTime(dateStr, timeStr, timeZone, nowMs)`:
  - Validates `YYYY-MM-DD`, `HH:MM(:SS)`, range bounds, and real calendar dates (rejecting `Feb 30`/`31`).
  - Performs **two-pass timezone offset convergence**: computes `offsetPass1` at `targetWallAsUtcMs`, derives `candidateUtcMs`, recomputes `offsetPass2` at `candidateUtcMs`, and derives `resolvedUtcMs`. For ambiguous DST **fall-back** repeated hours (e.g., `01:30` `America/New_York` on Nov 7, 2027), this resolves deterministically to the **first occurrence** (`-04:00` EDT).
  - **Spring-forward DST gap detection**: Round-trips `resolvedUtcMs` back into local wall-clock parts; if they differ from the requested `hour`/`minute` (e.g., nonexistent `02:30` during spring-forward), returns `{ valid: false, error: 'Selected local time falls in a daylight-saving transition gap...' }`.
  - Rejects past or exact-now timestamps (`resolvedUtcMs <= nowMs`), and returns `{ valid: true, scheduledAt, scheduledTimezone, utcIso, utcMs, dateLabel, timeLabel }` with explicit `+HH:MM`/`-HH:MM`/`Z` ISO offset.
- `formatCampaignSchedule(scheduledAt, scheduledTimezone)`: Formats stored UTC ISO strings back into `{ dateLabel, timeLabel, timezoneLabel, utcIso }` in the campaign's saved IANA timezone (gracefully returning raw strings if unparseable).

### `frontend/utils/campaignStatus.js` (147 lines)
- `getCampaignStatusMeta(campaign)` & `getRecipientDeliveryMeta(deliveryRecord, campaignStatus)`: Pure badge mappers documented in [Section 06](#06-campaign-lifecycle-frontend--verified-backend-contracts).
- `buildCampaignSnapshotMap(campaigns)`: Builds `Map<campaignId, { status, sentCount }>`.
- `shouldRefreshEmailsOnCampaignUpdate(prevSnapshotMap, nextCampaigns)`: Returns `false` on initial mount (`prevSnapshotMap === null`) and idle polls; returns `true` when an existing `'scheduled'`/`'sending'` campaign becomes `'completed'`, any campaign's `stats.sent` increases, or a newly observed campaign already has `status === 'completed'` or `sent > 0`.

### `frontend/utils/emailHelpers.js` (69 lines)
- `matchesEmailIdentifier(emailObj, targetId)`: Compares `String(targetId)` against both `emailObj.id` and `emailObj.gmail_id` so integer campaign IDs (`1764234000001`), string compose IDs (`sent_1764234000001`), and hexadecimal Gmail IDs match reliably.
- `filterEmailsByFolderAndQuery(emails, activeFolder, searchQuery)`: Filters by `e.starred` when `activeFolder === 'starred'` (else `e.folder === activeFolder`) and case-insensitively matches `subject`, `sender`, `email`, or `body`.

### `frontend/utils/recipientHelpers.js` (141 lines)
- `getUniqueRecipientEmails(text)`: Splits newline-delimited text, trims, drops blank lines, and deduplicates case-insensitively while keeping first-seen casing and line order.
- `mergeUploadedRecipients(currentRecipientsText, currentRecords, uploadedItems)`: Merges CSV/Excel upload rows into `nextRecords` (keyed by lowercase email) with non-destructive field backfilling (`record.field || existing.field || ''`) and appends new addresses after existing manual lines.
- `buildStructuredRecipients(uniqueEmails, recipientRecords)`: Produces `{ email, name, company, position, industry, location }` objects for `POST /api/campaigns`.

---

## 09. Testing Architecture

MAIL-CO uses a multi-layered test pyramid combining fast Node `.mjs` static/SSR/contract suites, Vitest + `jsdom` mounted React suites, Vite production builds, and backend `pytest` suites. See [tests/frontend/README.md](../tests/frontend/README.md) for full per-file commands.

| Test Layer | Runner & Environment | Suites | What It Verifies | What It Cannot Verify |
| :--- | :--- | :--- | :--- | :--- |
| **1. Static & Module Graph Hygiene** | `node` (`fs` + `esbuild`) | `test_api_service.mjs`, `test_pages_rendering.mjs`, `test_recipients_and_email_utils.mjs`, `test_scheduled_campaigns_fe.mjs`, `hooks_checkpoint1/2.test.jsx` | Single `fetch()` in `api.js`, zero hardcoded `:5001` URLs, deleted root files stay absent, only `frontend/main.jsx` imports `App.jsx`, zero cross-hook imports, passive-only polling timer, `frontend/main.jsx` bundle resolution | Interactive DOM events or CSS visual layout |
| **2. Pure Unit & Service Logic** | `node` (`esbuild` bundle in `os.tmpdir()`) | `test_api_service.mjs`, `test_recipients_and_email_utils.mjs`, `test_scheduled_campaigns_fe.mjs` | CSRF token caching & `403` rotation retry, `FormData` boundary preservation, HTML `502` handling, DST spring-forward/fall-back math, refresh controller races, cancellation state machine | React state/effect lifecycles |
| **3. Server-Side Static Markup (SSR)** | `node` (`ReactDOMServer.renderToStaticMarkup`) | `test_pages_rendering.mjs`, `test_scheduled_campaigns_fe.mjs` | Deterministic HTML output across all 8 pages and shared components (`StatusBadge`, `CampaignStatsGrid`, `ComposeModal`, `Sidebar`) for empty, loaded, busy, failed, and cancelled props | Client effects (`useEffect` does not run in `renderToStaticMarkup`) |
| **4. Mounted Hook & App Integration** | `vitest --environment jsdom` (`@testing-library/react`) | `hooks_checkpoint1.test.jsx` (7), `hooks_checkpoint2.test.jsx` (20), `app_integration.test.jsx` (4) | Real React 18 `StrictMode` mount/cleanup/remount lifecycles, fake-timer 5s polling, deferred-promise races, synchronous `actionLockRef`, optimistic rollback, full `MailCo` page/modal navigation | Real browser CSS layout, Tailwind CDN rendering, native file picker dialogs, live Vite proxy sockets |
| **5. Frontend ↔ Flask Contract Bridge & Backend Pytest** | `node` → `python -B -c` (`Flask.test_client()`) + `pytest` | `test_scheduled_campaigns_fe.mjs` (§10), `tests/test_*.py` (24 tests) | Real HTTP/CSRF round-trip of frontend-generated schedule payloads into Flask routes (`tmp_path` storage, mocked `send_email_smtp`, scheduler disabled), Host/Origin/CSRF security, crash recovery | Real network SMTP/Gmail OAuth servers (intentionally mocked so tests never send real emails) |

> **Why `jsdom` does not replace a real browser**: `jsdom` emulates DOM trees in Node.js without a layout engine, real `<script src="https://cdn.tailwindcss.com">` execution, real browser `FormData` file streaming over HTTP sockets, native `<input type="date">` / `<input type="time">` pickers, or real cross-origin OAuth redirects. Final visual and OAuth smoke checks require a real browser against local Vite + Flask processes with isolated test data.

---

## 10. Developer Extension Guide

### Adding a New Page View
1. Create `frontend/pages/<FeatureName>Page.jsx` with the standard `// ============================================================` header banner, numbered `// SECTION NN:` blocks, JSDoc prop types, and both named and default exports.
2. Keep cross-page domain state in `frontend/hooks/`; only keep ephemeral form inputs inside the page component. Route any HTTP call through `apiRequest` from `../services/api.js`.
3. Register a sidebar entry (`{ id, name, icon, page }`) in `MENU_ITEMS` inside [frontend/constants/navigation.js](../frontend/constants/navigation.js).
4. Import the page in [frontend/App.jsx](../frontend/App.jsx) and add its `if (currentPage === '<page>')` branch in `renderPage()`.
5. Add SSR rendering assertions in `tests/frontend/test_pages_rendering.mjs`, component-isolation entry in `tests/frontend/test_api_service.mjs` (`expectedExtractedModules`), navigation coverage in `tests/frontend/app_integration.test.jsx`, and update `frontend/pages/README.md`.

### Adding a Shared UI Component
1. Place reusable presentational components under `frontend/components/{common,layout,campaigns,emails}/`.
2. Accept all data and callbacks via props. **Never** import from `frontend/pages/`, `frontend/hooks/`, `frontend/App.jsx`, or `frontend/services/api.js`.
3. Add SSR assertions in `tests/frontend/test_pages_rendering.mjs` and document the component in `frontend/components/README.md`.

### Adding or Extending a Domain Hook
1. Create `frontend/hooks/use<Domain>.js`. **Never** import another domain hook (`useEmails`, `useResume`, `useCampaigns`, `useGmail`, `useCompose`) and **never** accept `setCurrentPage`.
2. Accept cross-domain side effects (such as `refreshEmails` or `onCompleted`) as optional callback arguments and read them through `useLatest` from `./useLatest.js`.
3. Guard async continuations with monotonic lifecycle generation tracking (`lifecycleGenRef` + `isMountedRef`) so `React.StrictMode` double-mount replays cannot leak obsolete responses, and protect state-changing handlers with a synchronous `useRef` lock before the first `await`.
4. Wire the hook in `frontend/App.jsx`, add mounted `StrictMode` tests in `tests/frontend/`, update the cross-hook isolation list in `hooks_checkpoint2.test.jsx`, and document it in `frontend/hooks/README.md`.

### Adding a New API Endpoint Consumer or Pure Utility
- **API calls**: Call `apiRequest('/your-endpoint', { method: 'POST', body })` from `frontend/services/api.js`. Never call `fetch()` directly and never hardcode `http://localhost:5001`.
- **Utilities**: Add pure functions to `frontend/utils/` with explicit timestamp/environment parameters (e.g., `nowMs = Date.now()`) so Node unit tests remain deterministic without browser globals.

---

## 11. Known Limitations, Readability Audit & Deferred Work

### Implemented vs. Not Implemented / Planned Capabilities

To prevent architectural drift or false assumptions:
- **Implemented today**: Local JSON campaign & mailbox management, CSV/Excel recipient upload with alias normalization and non-destructive merge, single active PDF resume management, sandboxed Jinja2 template editing, synchronous `Send Now` and background-scheduled campaign delivery over Gmail App Password SMTP, scheduled cancellation & cooperative between-recipient send stopping, Gmail OAuth `gmail.modify` reply sync + read/star sync, and single-email floating compose with file attachments.
- **NOT implemented in this codebase** *(no source code exists for these)*: AI agents, LLM email generation, Retrieval-Augmented Generation (RAG), automated recruiter discovery/scraping, multi-step drip sequences / Outreach Tracker CRM pipelines, email open-tracking pixels, automated reply classification, or deliverability intelligence scoring. Specifically, `stats.opened` and `stats.replied` (`openRate` / `replyRate` in `GET /api/analytics`) are initialized to `0` in `create_campaign()` (`backend/routes/campaigns.py:123-124`) and have no automated tracking pixel or webhook updater in the current backend.

### Operational & Architectural Limitations (Deferred)

1. **Same-Tab `Stop Sending` Blocked During Synchronous `Send Now` / `Send Campaign`**:
   - `POST /api/campaigns/:id/send` executes `execute_campaign_send()` synchronously inside the HTTP request (including 4–8s inter-recipient sleeps) while `useCampaigns` holds `actionLockRef` (`type: 'sending'`). Consequently, clicking `Stop Sending` from the **same** browser tab is blocked until that HTTP request returns (`Stop Sending` works for background-scheduled sends in `'sending'` state or from a second browser tab). Deferred to Phase 2 background send execution.
2. **Frontend Lock Is Not Backend Idempotency**:
   - `actionLockRef` prevents same-tab double-clicks and overlapping mutations in React; multi-tab or multi-client safety depends on backend `STORAGE_LOCK`, `claimToken`, `409 Conflict` status checks, and immutable `'sent'` recipient logs.
3. **Sibling Hook & Page Lifecycle / Lock Parity *(Resolved in Phase 1, Step 1.4)***:
   - `useCompose`, `useResume`, `useGmail`, `useEmails`, `CampaignCreationPage`, `TemplatePage`, and `AnalyticsPage` now enforce monotonic `lifecycleGenRef` generation guards, token-owned synchronous `useRef` mutation locks, draft revision tracking (`useCompose`, `TemplatePage`, `CampaignCreationPage`), single-flight + bounded trailing refreshes (`useEmails`, `useResume`, `useGmail`), field-isolated optimistic rollback (`useEmails`), and non-fabricated `'—'` unavailable KPI indicators (`AnalyticsPage`).
4. **Local File & Sync Scaling Limits**:
   - All campaigns and synced emails reside in single local JSON files (`campaigns.json`, `emails.json`) rewritten atomically via `os.replace()` under `STORAGE_LOCK`.
   - Upload payloads are capped at `16 MB` (`backend/security.py:97` / `MAX_CONTENT_LENGTH`).
   - Manual Gmail sync (`POST /api/emails/sync` in `backend/routes/emails.py:39`) fetches at most `maxResults=50` messages matching the current template's `Subject:` prefix (`extract_template_subject_pattern()`).
5. **Headless `jsdom` vs. Real Browser Verification**:
   - Automated suites verify static boundaries, `esbuild` bundles, SSR HTML, `jsdom` mounted lifecycles, Vite production builds, and Flask `test_client()` contracts, but do not exercise a real browser rendering engine or live Google OAuth consent screens.

---

### Read-Only Frontend Readability & Maintainability Audit

Every maintained `.js` and `.jsx` file under `frontend/` (26 source modules) plus root `index.html`, `vite.config.js`, and `package.json` was audited read-only for oversized modules, complex functions, missing comments, sectioning, duplication, unused imports/exports, circular dependencies, naming consistency, lifecycle/concurrency risks, hardcoded configuration, and error handling. **Zero source files were modified during Subphase F.**

#### Severity Taxonomy
- **Critical** *(fix before further development)*: **None (`0`)** — zero circular dependencies, zero hardcoded backend URLs, zero dead/unused source exports inside `frontend/`, and `useCampaigns` + `campaignRefresh` concurrency/StrictMode hazards are already resolved and regression-tested. Phase 0 is ready to conclude without blocking feature, AI agent, or RAG work.
- **High** *(fix before building dependent features on those modules)*: Targeted lifecycle/lock hardening in pages and sibling hooks before extending them.
- **Medium** *(address during the relevant feature phase)*: Cohesive responsibility decomposition when workflows change, plus unwired UI chrome.
- **Low** *(optional polish)*: Comment banner conventions, unused manifest package, notification UX unification, and modules that are large by line count alone but structurally cohesive (**no split recommended for line count alone**).

| Severity | File(s) | Function / Section | Finding & Evidence | Practical Recommendation | Affects Runtime Behavior? |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **High** | `frontend/pages/CampaignCreationPage.jsx` (`540` lines) | `handleFileUpload` (`lines 118–149`) & form container (`lines 54–538`) | Navigating away (`Cancel`) while `POST /api/recipients/upload` is in flight leaves `setRecipientRecords`, `setRecipients`, `alert()`, and `setUploading(false)` without an unmount guard; component combines 11 `useState` hooks, upload transport, DST preview validation, and 300 lines of JSX. | Before adding AI/RAG recipient enrichment or template personalization controls to campaign creation, add a mount/lifecycle guard to `handleFileUpload` and extract recipient-import / schedule-review subcomponents only where new features attach. | **Yes** (suppresses post-unmount state updates/alerts if cancelled mid-upload). |
| **High** | `frontend/hooks/{useCompose,useResume,useGmail,useEmails}.js` | `handleSendEmail` (`useCompose.js:97`), `handleResumeUpload`/`Remove` (`useResume.js:70`), `syncEmails` (`useGmail.js:94`), `toggleRead` (`useEmails.js:125`) | Unlike `useCampaigns.js`, sibling hooks rely on UI `disabled` attributes rather than a synchronous `useRef` double-call lock, and use boolean `isMountedRef` (which resets to `true` on `StrictMode` remount) rather than monotonic `lifecycleGenRef` tracking. | Before building agentic compose, resume-RAG indexing, or automated Gmail sync features on these hooks, apply shared `lifecycleGenRef` and synchronous ref-lock guards to their mutation handlers. | **Yes** (blocks same-tick programmatic double-submits and stale replay continuations). |
| **High** | `frontend/pages/TemplatePage.jsx` & `frontend/pages/AnalyticsPage.jsx` | `loadTemplate` / `handleSave` (`TemplatePage.jsx:42–73`, legend `96–108`); `loadAnalytics` (`AnalyticsPage.jsx:47–56, 92, 119`) | Neither page guards post-`await` `setState` on unmount if the user switches pages mid-fetch; `TemplatePage.handleSave` lacks a sync ref lock and its variable legend omits `{{ name }}` (supported in `backend/campaigns/sender.py:247`); `AnalyticsPage.jsx:119` accesses `campaign.stats.sent` without a `campaign.stats \|\| {}` fallback. | Before extending `TemplatePage` (e.g., AI template drafting) or `AnalyticsPage`, add mount guards, a sync save lock, the `{{ name }}` legend item, and defensive `campaign.stats` fallbacks. | **Yes** (prevents unmounted `setState` and guards malformed stats payloads). |
| **Medium** | `frontend/hooks/useCampaigns.js` (`616` lines) | `SECTION 02`–`04`, especially `handleCreateCampaign` (`lines 251–393`, `143` lines) | Dense responsibility mix (state, token-lock primitive, refresh-controller wiring, 5s polling effect, and 4 mutation handlers; `handleCreateCampaign` branches across Draft, Scheduled, and two-phase `Send Now`). Well-commented and covered by 20 mounted tests. | **Do not split now for line count alone.** Decompose mutation helpers during Phase 2 when `POST /api/campaigns/:id/send` moves to background execution (which simplifies `Send Now` and unblocks same-tab `Stop Sending`). | **Low risk** when paired with Phase 2 send changes. |
| **Medium** | `frontend/pages/EmailViewPage.jsx`, `frontend/components/emails/{EmailListView,ComposeModal}.jsx`, `frontend/components/layout/Sidebar.jsx` | Toolbar & action icons (`EmailViewPage.jsx:52–60, 69–74, 108–128`; `EmailListView.jsx:44, 52, 61–67, 87–91`; `ComposeModal.jsx:149–151`; `Sidebar.jsx:48`) | Decorative buttons (Archive, Trash, Snooze, More, Reply, Forward, row checkboxes, disabled pagination arrows, Compose trash icon, Sidebar `<Menu />`) render without `onClick` handlers. | Wire (e.g., Reply → prefilled `openCompose`; Compose Trash → discard draft) or hide/disable unsupported controls during future Inbox/Compose UX work. | **Yes** (changes control interactivity/visibility). |
| **Low** | `frontend/pages/CampaignDetailPage.jsx` (`337` lines), `frontend/utils/dateTime.js` (`383` lines), `frontend/services/campaignRefresh.js` (`232` lines) | Module size & structure audit | Inspected specifically for complexity and cohesion: `campaignRefresh.js` (2 sections: single-flight controller + cancel action), `dateTime.js` (5 sections: pure ICU/DST helpers with thorough JSDoc), and `CampaignDetailPage.jsx` (stateless single-campaign view exporting `CampaignDetailView` + `CampaignDetailPage` alias) have clear boundaries, zero dead code, and strong test coverage. | **Keep as-is; do not split for line count alone.** Only extract subcomponents from `CampaignDetailPage.jsx` if future recipient-level analytics/actions materially expand the view. | **No** (no change needed). |
| **Low** | `frontend/hooks/{useLatest,useResume,useEmails,useGmail,useCompose}.js` & `frontend/pages/CampaignCreationPage.jsx` | Header comments & React imports (`CampaignCreationPage.jsx:19, 73`) | Checkpoint 1 hooks use JSDoc file headers without the `// ============================================================` banner and `// SECTION NN:` markers used in the other 21 `frontend/` modules; `CampaignCreationPage` mixes `import React, { useState }` with `React.useMemo`. | Optionally align comment banners and named React hook imports when touching those files in future phases. | **No** (comments/imports only). |
| **Low** | `package.json` | `dependencies` (`line 13`) | `"@supabase/supabase-js": "^2.87.1"` is never imported anywhere in `frontend/`, `backend/`, or `tests/`. | Optionally remove in a dedicated dependency-cleanup commit when dependencies are next updated. | **No** (unused package). |
| **Low** | `frontend/hooks/{useResume,useGmail,useCompose}.js`, `frontend/pages/{CampaignCreationPage,TemplatePage}.jsx` | `window.alert()` feedback vs. `CampaignNoticeBanner` | Campaign mutations surface feedback via inline `CampaignNoticeBanner`, whereas resume, CSV upload, template save, Gmail sync, and compose send use blocking `window.alert()`. | Optional UX polish in a future UI pass (requires updating alert assertions in hook/integration tests if changed). | **Yes** (changes notification UX). |
