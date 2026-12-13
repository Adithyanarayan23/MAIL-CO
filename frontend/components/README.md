# Frontend Shared Components (`frontend/components/`)

## 1. Purpose

Holds reusable, stateless, prop-driven React UI components grouped by domain (`common/`, `layout/`, `campaigns/`, `emails/`) so page views and `frontend/App.jsx` stay concise, free of duplicated markup, and free of circular dependencies.

- **Architecture Reference**: [docs/FRONTEND_ARCHITECTURE.md §04](../../docs/FRONTEND_ARCHITECTURE.md#04-pages-shared-components--module-inventory)
- **Parent Index**: [frontend/README.md](../README.md)

## 2. File Inventory & Responsibilities

| Subdirectory / File | Lines | Exported Component | Consumed By | Responsibilities |
| :--- | ---: | :--- | :--- | :--- |
| `common/StatusBadge.jsx` | 37 | `StatusBadge` (named + default) | `CampaignCard`, `CampaignDetailPage` | Renders rounded status pills in standard (`size="md"`) and compact recipient (`size="sm"`) variants. |
| `layout/Sidebar.jsx` | 112 | `Sidebar` (named + default) | `MailCo` (`frontend/App.jsx`) | Renders the MAIL-CO brand bar, primary `Compose` CTA, top-level `MENU_ITEMS`, and contextual mailbox folders with counts when `currentPage === 'inbox'`. |
| `campaigns/CampaignNoticeBanner.jsx` | 65 | `CampaignNoticeBanner` (named + default) | `CampaignsPage`, `CampaignDetailPage` | Renders dismissible `error`, `info`, and `success` alert banners. |
| `campaigns/CampaignStatsGrid.jsx` | 67 | `CampaignStatsGrid` (named + default) | `CampaignCard`, `CampaignDetailPage` | Renders the 5-tile delivery counter grid (`Total`, `Sent`, `Failed`, `Opened`, `Replied`). |
| `campaigns/CampaignCard.jsx` | 198 | `CampaignCard` (named + default) | `CampaignsPage` | Renders a clickable campaign summary card (`StatusBadge`, schedule banner, cooperative-stop/error alerts, `CampaignStatsGrid`, resume indicator, and propagation-isolated `Send`/`Cancel`/`Stop` buttons). |
| `emails/InboxToolbar.jsx` | 82 | `InboxToolbar` (named + default) | `InboxPage` | Renders Gmail connect/connected status, spinning `Sync Emails` button, and live mail search input. |
| `emails/EmailListView.jsx` | 137 | `EmailListView` (named + default) | `InboxPage` | Renders the mailbox folder toolbar (`Refresh`, `1-N of N` count) and clickable email rows with unread emphasis and star toggles. |
| `emails/ComposeModal.jsx` | 160 | `ComposeModal` (named + default) | `MailCo` (`frontend/App.jsx`) | Renders the minimizable fixed bottom-right `New Message` compose window with attachment chips, hidden multi-file `<input>`, and `Send` button. |

## 3. Dependency Boundaries

- Components in `frontend/components/` never call `apiRequest()` and never import from `frontend/pages/`, `frontend/hooks/`, or `frontend/App.jsx`.
- `CampaignCard` depends on `../../utils/{campaignStatus,dateTime}.js`, `../common/StatusBadge.jsx`, and `./CampaignStatsGrid.jsx`; all other shared components depend only on `react` and `lucide-react`.

## 4. Relevant Tests

Run from the repository root (see [tests/frontend/README.md](../../tests/frontend/README.md)):

```bash
node tests/frontend/test_api_service.mjs
node tests/frontend/test_pages_rendering.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
npm run test:app
```

## 5. Extending Safely

- Keep shared components pure and controlled via props so state ownership stays in `frontend/hooks/` (or page-local forms) and SSR tests require zero network mocks.
