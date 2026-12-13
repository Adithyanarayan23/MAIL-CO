# Frontend Shared Components (`frontend/components/`)

## 1. Directory Purpose

Holds reusable, prop-driven React UI components organized by domain (`common/`, `layout/`, `campaigns/`, `emails/`) so page views and the root application coordinator remain concise, free of duplicated markup, and free of circular imports.

## 2. Subdirectories, Files, and Responsibilities

| Subdirectory / File | Exported Component | Consumed By | Responsibilities |
| :--- | :--- | :--- | :--- |
| `common/StatusBadge.jsx` | `StatusBadge` | `CampaignCard`, `CampaignDetailPage` | Renders rounded pill status badges in standard (`size="md"`) and compact recipient (`size="sm"`) variants. |
| `layout/Sidebar.jsx` | `Sidebar` | `MailCo` (`frontend/App.jsx`) | Renders the MAIL-CO brand header, primary Compose button, top-level navigation items, and contextual mailbox folders with badge counts when `currentPage === 'inbox'`. |
| `campaigns/CampaignNoticeBanner.jsx` | `CampaignNoticeBanner` | `CampaignsPage`, `CampaignDetailPage` | Renders dismissible `error`, `info`, and `success` feedback banners with matching icons and Tailwind alert classes. |
| `campaigns/CampaignStatsGrid.jsx` | `CampaignStatsGrid` | `CampaignCard`, `CampaignDetailPage` | Renders the 5-column delivery counter grid (`Total`, `Sent`, `Failed`, `Opened`, `Replied`). |
| `campaigns/CampaignCard.jsx` | `CampaignCard` | `CampaignsPage` | Renders an individual clickable campaign summary card (header, `StatusBadge`, schedule banner, cooperative-stop/error alerts, `CampaignStatsGrid`, resume indicator, and `Send`/`Cancel`/`Stop` buttons with click-propagation isolation). |
| `emails/InboxToolbar.jsx` | `InboxToolbar` | `InboxPage` | Renders the Gmail OAuth connect/connected status bar, spinning `Sync Emails` button, and live mail search input. |
| `emails/EmailListView.jsx` | `EmailListView` | `InboxPage` | Renders the mailbox folder toolbar (checkbox, refresh, `1-N of N` count, pagination controls) and clickable email rows with unread emphasis and star toggles. |
| `emails/ComposeModal.jsx` | `ComposeModal` | `MailCo` (`frontend/App.jsx`) | Renders the minimizable fixed bottom-right `New Message` compose dialog with Recipients/Subject/Body fields, attachment chips, hidden multi-file `<input>`, and Send button. |

## 3. Dependencies & Boundaries

- Components in `frontend/components/` never call `apiRequest` directly and never import from `frontend/pages/`, `frontend/hooks/`, or `frontend/App.jsx`.
- `CampaignCard` imports pure formatting/status helpers from `../../utils/{campaignStatus,dateTime}.js`, `../common/StatusBadge.jsx`, and `./CampaignStatsGrid.jsx`. All other shared components depend solely on `react` and `lucide-react`.

## 4. Relevant Tests

- `node tests/frontend/test_api_service.mjs` — verifies all 8 shared components and 8 page components are exported from their dedicated modules and never duplicated inside `MailCo()`.
- `node tests/frontend/test_scheduled_campaigns_fe.mjs` — verifies `CampaignsPage` (`CampaignCard` + `CampaignStatsGrid` + `StatusBadge`) and `CampaignDetailView` SSR output.
- `node tests/frontend/test_pages_rendering.mjs` — verifies SSR rendering across all pages plus direct rendering of `Sidebar`, `ComposeModal` (closed, expanded with attachments, minimized), `InboxToolbar`, `StatusBadge`, and `CampaignStatsGrid`.

## 5. How to Extend Safely

- Extract a new shared component only when it represents a self-contained layout block (such as `Sidebar` or `ComposeModal`) or eliminates genuine markup duplication across views (such as `StatusBadge` and `CampaignStatsGrid`).
- Keep components stateless and controlled via props so state ownership remains unambiguous and SSR tests require no global mocks.
