# Frontend Pages (`frontend/pages/`)

## 1. Purpose

`frontend/pages/` contains the eight top-level React page views routed inside `MailCo`'s main workspace pane (`<div className="flex-1 flex flex-col">`). Cross-page domain state (`campaigns`, `emails`, `resume`, `gmailConnected`, `currentPage`) stays in `frontend/hooks/` and `frontend/App.jsx`, while page-local form/fetch state stays scoped to the owning view.

- **Architecture Reference**: [docs/FRONTEND_ARCHITECTURE.md §04](../../docs/FRONTEND_ARCHITECTURE.md#04-pages-shared-components--module-inventory)
- **Parent Index**: [frontend/README.md](../README.md)

## 2. File Inventory, State Scope & Dependencies

| File | Lines | Exports | Local vs. Coordinator State | Internal Dependencies |
| :--- | ---: | :--- | :--- | :--- |
| `InboxPage.jsx` | 101 | `InboxPage` (named + default) | Stateless router switching between `EmailViewPage` and `<>` (`InboxToolbar` + `EmailListView`). | `./EmailViewPage.jsx`, `../components/emails/{InboxToolbar,EmailListView}.jsx` |
| `EmailViewPage.jsx` | 135 | `EmailViewPage` (named + default) | Stateless single-email reader (`selectedEmail`, star/read callbacks from `MailCo`). | `lucide-react` |
| `ProfilePage.jsx` | 123 | `ProfilePage` (named + default) | Stateless PDF resume upload/replace/remove view (`resume`, `resumeLoading` from `MailCo`). | `lucide-react` |
| `CampaignsPage.jsx` | 120 | `CampaignsPage` (named + default) | Stateless campaigns list dashboard (`campaigns`, `campaignNotice`, `campaignAction` from `MailCo`). | `../components/campaigns/{CampaignCard,CampaignNoticeBanner}.jsx` |
| `CampaignDetailPage.jsx` | 337 | `CampaignDetailView` (named + default), `CampaignDetailPage` | Stateless detail view; computes derived progress `%` and lowercase `deliveryByEmail` lookup. | `../components/campaigns/{CampaignNoticeBanner,CampaignStatsGrid}.jsx`, `../components/common/StatusBadge.jsx`, `../utils/{campaignStatus,dateTime}.js` |
| `CampaignCreationPage.jsx` | 665 | `CampaignCreationPage` (named + default) | **Page-local state**: `campaignName`, `recipients`, `recipientRecords`, `attachResume`, `uploadedFile`, `uploading`, `deliveryMode`, `scheduledTimezone`, `scheduleDate`, `scheduleTime`, `formError` + `lifecycleGenRef`, `uploadLockRef`, `submitLockRef`, and synchronous `recipientsSnapshotRef` (merges uploads into latest manual edits, blocks mid-upload submit, suppresses post-unmount alerts). Submission lock (`isSubmitting`) from `MailCo`. | `POST /api/recipients/upload` via `../services/api.js`, `../utils/{dateTime,recipientHelpers}.js` |
| `TemplatePage.jsx` | 240 | `TemplatePage` (named + default) | **Page-local state**: `content`, `lastPersistedContent`, `loading`, `saving` + `lifecycleGenRef`, `saveLockRef`, `draftRevisionRef`, `persistedRevisionRef`, and `AbortController` load cleanup (protects unsaved edits from stale GETs/older saves and displays backend-verified Jinja2 variables including `{{ name }}`). | `GET /api/template`, `POST /api/template` via `../services/api.js` |
| `AnalyticsPage.jsx` | 228 | `AnalyticsPage` (named + default) | **Page-local state**: `analytics` (`null` while loading/error), `loading`, `errorMessage` + `lifecycleGenRef` and `AbortController` cleanup; renders `'—'` for unavailable/null metrics vs. genuine numeric `0`, with safe `campaign.stats` / `createdAt` fallbacks. | `GET /api/analytics` via `../services/api.js`, `lucide-react` |

## 3. Dependency Boundaries

- Pages may import shared components from `../components/*`, utilities from `../utils/*`, and `apiRequest` from `../services/api.js` (never raw `fetch()`).
- Pages must never import domain hooks (`../hooks/*`), `../App.jsx`, or `../main.jsx`.

## 4. Relevant Tests

Run from the repository root (see [tests/frontend/README.md](../../tests/frontend/README.md)):

```bash
node tests/frontend/test_pages_rendering.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
npm run test:app
```

## 5. Adding a New Page Safely

1. Create `frontend/pages/<NewPageName>.jsx` with numbered sections and named + default exports.
2. Route any HTTP calls through `apiRequest` from `../services/api.js`.
3. Add a sidebar entry to `MENU_ITEMS` in `frontend/constants/navigation.js`.
4. Import the page in `frontend/App.jsx` and add its `currentPage === '<page-id>'` branch in `renderPage()`.
5. Add SSR assertions in `tests/frontend/test_pages_rendering.mjs`, component-isolation entry in `tests/frontend/test_api_service.mjs`, and navigation coverage in `tests/frontend/app_integration.test.jsx`.
