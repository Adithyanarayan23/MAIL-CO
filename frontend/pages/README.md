# Frontend Pages (`frontend/pages/`)

## 1. Directory Purpose

`frontend/pages/` contains the top-level React page views rendered inside MAIL-CO's main content pane (`<div className="flex-1 flex flex-col">`). Each file owns one distinct user workflow while keeping cross-page application state (`campaigns`, `emails`, `resume`, `gmailConnected`, `currentPage`) owned by the top-level `MailCo` coordinator.

## 2. Pages, Props, State Ownership, and Dependencies

| File | Exported Component(s) | Props | Local State vs App State | API & Module Dependencies |
| :--- | :--- | :--- | :--- | :--- |
| `ProfilePage.jsx` | `ProfilePage` (named + default) | `resume`, `resumeLoading`, `onResumeUpload`, `onResumeRemove` | Stateless presentational view; `resume` and `resumeLoading` owned by `MailCo`. | `lucide-react` |
| `CampaignCreationPage.jsx` | `CampaignCreationPage` (named + default) | `onCreateCampaign`, `onCancel`, `resume`, `isSubmitting`, `initialDeliveryMode`, `initialScheduleDate`, `initialScheduleTime`, `initialScheduledTimezone` | **Local form state**: `campaignName`, `recipients`, `recipientRecords`, `attachResume`, `uploadedFile`, `uploading`, `deliveryMode`, `scheduledTimezone`, `scheduleDate`, `scheduleTime`, `formError`. Submission lock owned by `MailCo`. | `POST /api/recipients/upload` via `../services/api.js`; `../utils/dateTime.js`; `../utils/recipientHelpers.js` |
| `CampaignsPage.jsx` | `CampaignsPage` (named + default) | `campaigns`, `campaignsLoading`, `resume`, `campaignNotice`, `onDismissNotice`, `actionCampaignId`, `actionType`, `onRefresh`, `onNewCampaign`, `onSelectCampaign`, `onSendCampaign`, `onCancelCampaign` | Stateless view; list, polling, and mutation locks owned by `MailCo`. | `../components/campaigns/CampaignNoticeBanner.jsx`, `../utils/campaignStatus.js`, `../utils/dateTime.js` |
| `CampaignDetailPage.jsx` | `CampaignDetailView` (regression-compatible named + default), `CampaignDetailPage` | `campaign`, `resume`, `campaignNotice`, `onDismissNotice`, `actionCampaignId`, `actionType`, `onBack`, `onRefresh`, `onSendCampaign`, `onCancelCampaign`, `onDeleteCampaign` | Stateless view; computes derived progress percentage and `deliveryByEmail` lookup from `campaign`. | `../components/campaigns/CampaignNoticeBanner.jsx`, `../utils/campaignStatus.js`, `../utils/dateTime.js` |
| `TemplatePage.jsx` | `TemplatePage` (named + default) | None | **Local state**: `content`, `loading`, `saving` (fetches template on mount). | `GET /api/template`, `POST /api/template` via `../services/api.js` |
| `AnalyticsPage.jsx` | `AnalyticsPage` (named + default) | `campaigns` | **Local state**: `analytics` KPI object loaded on mount; recent activity list derived from `campaigns`. | `GET /api/analytics` via `../services/api.js` |
| `EmailViewPage.jsx` | `EmailViewPage` (named + default) | `selectedEmail`, `onBack`, `onToggleRead`, `onToggleStar` | Stateless reader view; `selectedEmail` and star/read mutations owned by `MailCo`. | `lucide-react` |
| `InboxPage.jsx` | `InboxPage` (named + default) | `selectedEmail`, `filteredEmails`, `activeFolder`, `searchQuery`, `onSearchQueryChange`, `gmailConnected`, `gmailEmail`, `syncing`, `onConnectGmail`, `onSyncEmails`, `onEmailClick`, `onBack`, `onToggleRead`, `onToggleStar`, `onRefreshEmails` | Stateless workspace router switching between `EmailViewPage` and the Gmail sync/search header + `EmailListView` (wrapped in a Fragment to preserve parent flex layout). | `./EmailViewPage.jsx`, `../components/emails/EmailListView.jsx` |

## 3. Shared Component Dependencies

To prevent circular imports back to root `frontend.jsx`, the two shared sub-views directly rendered by pages live in `frontend/components/`:
- `frontend/components/campaigns/CampaignNoticeBanner.jsx` (used by `CampaignsPage` and `CampaignDetailPage`)
- `frontend/components/emails/EmailListView.jsx` (used by `InboxPage`)

## 4. Relevant Tests

- `node tests/frontend/test_scheduled_campaigns_fe.mjs` — SSR rendering and prop-state tests for `CampaignCreationPage`, `CampaignsPage`, and `CampaignDetailView`.
- `node tests/frontend/test_pages_rendering.mjs` — SSR rendering coverage across all 8 extracted pages (`ProfilePage`, `InboxPage`, `EmailViewPage`, `TemplatePage`, `AnalyticsPage`, `CampaignCreationPage`, `CampaignsPage`, and `CampaignDetailView`).

## 5. How to Add a New Page Safely

1. Create `frontend/pages/<NewPageName>.jsx` with the standard module header banner, numbered sections, and named + default exports.
2. Route all HTTP calls through `apiRequest` from `../services/api.js` (never raw `fetch()`).
3. Add a navigation entry to `MENU_ITEMS` in `frontend/constants/navigation.js`.
4. Import the page in the root application coordinator (`frontend.jsx` during Subphases B–D; `frontend/App.jsx` from Subphase E onward) and add its `currentPage === '<page-id>'` branch inside `renderPage()`.
5. Add rendering and regression assertions under `tests/frontend/`.
