# MAIL-CO Frontend (`frontend/`)

## 1. Directory Purpose & Entry-Point Flow

`frontend/` houses the modularized React 18 single-page application for MAIL-CO: the Vite DOM bootstrap entry (`main.jsx`), the top-level `MailCo` application coordinator (`App.jsx`), static configuration constants, CSRF-aware API and refresh services, pure domain utilities, domain state hooks, reusable UI components, and top-level page views.

- **Full Architecture Reference**: [docs/FRONTEND_ARCHITECTURE.md](../docs/FRONTEND_ARCHITECTURE.md)
- **Frontend Test Guide**: [tests/frontend/README.md](../tests/frontend/README.md)

```text
index.html  (<script type="module" src="/frontend/main.jsx">)
  └── frontend/main.jsx  (ReactDOM.createRoot('#root') + <React.StrictMode>)
        └── frontend/App.jsx  (export default function MailCo())
```

Root `index.html`, `vite.config.js`, `package.json`, and `package-lock.json` remain at the repository root while all React source modules live under `frontend/`.

## 2. Modularization Status (Subphases A–F Complete)

- **Subphase A — API Services, Constants, and Utilities**: [constants/README.md](./constants/README.md), [services/README.md](./services/README.md), [utils/README.md](./utils/README.md)
- **Subphase B — Page Component Extraction**: [pages/README.md](./pages/README.md)
- **Subphase C — Shared Component Extraction**: [components/README.md](./components/README.md)
- **Subphase D — State Management & Lifecycle-Hardened Hooks**: [hooks/README.md](./hooks/README.md)
- **Subphase E — Permanent Entry-Point Restructuring**: `frontend/main.jsx` & `frontend/App.jsx` active; legacy root `main.jsx` and `frontend.jsx` removed
- **Subphase F — Frontend Architecture Documentation & Readability Audit**: [docs/FRONTEND_ARCHITECTURE.md](../docs/FRONTEND_ARCHITECTURE.md) & [tests/frontend/README.md](../tests/frontend/README.md)

## 3. File Inventory & Acyclic Dependency Boundaries

| Path | Lines | Responsibility | Allowed Downward Dependencies |
| :--- | ---: | :--- | :--- |
| `main.jsx` | 19 | Mounts `<App />` into `#root` inside `<React.StrictMode>`. | `react`, `react-dom/client`, `./App.jsx` |
| `App.jsx` | 284 | `MailCo` root coordinator: owns `currentPage`, composes 5 domain hooks, runs 4-endpoint mount bootstrap, and routes `<Sidebar />`, active page, and `<ComposeModal />`. | `react`, `./components/*`, `./constants/navigation.js`, `./hooks/*`, `./pages/*` |
| `constants/` | 2 files | `navigation.js` (42 lines), `timezones.js` (44 lines). | `lucide-react` (`navigation.js` only) |
| `services/` | 2 files | `api.js` (148 lines — sole `fetch()` + CSRF), `campaignRefresh.js` (232 lines — single-flight refresh & cancel). | Browser `fetch`, `import.meta.env` (zero React imports) |
| `utils/` | 4 files | `campaignStatus.js` (147), `dateTime.js` (383), `emailHelpers.js` (69), `recipientHelpers.js` (141). | `../constants/timezones.js`, `Intl` |
| `hooks/` | 6 files | `useLatest.js` (30), `useResume.js` (146), `useEmails.js` (229), `useGmail.js` (128), `useCompose.js` (177), `useCampaigns.js` (616). | `react`, `./useLatest.js`, `../services/*`, `../utils/*`, `../constants/navigation.js` |
| `components/` | 8 files | `StatusBadge` (37), `Sidebar` (112), `CampaignNoticeBanner` (65), `CampaignStatsGrid` (67), `CampaignCard` (198), `InboxToolbar` (82), `EmailListView` (137), `ComposeModal` (160). | `react`, `lucide-react`, `./common/StatusBadge`, `./CampaignStatsGrid`, `../../utils/{campaignStatus,dateTime}` |
| `pages/` | 8 files | `InboxPage` (101), `EmailViewPage` (135), `ProfilePage` (123), `CampaignsPage` (120), `CampaignDetailPage` (337), `CampaignCreationPage` (540), `TemplatePage` (131), `AnalyticsPage` (136). | `react`, `lucide-react`, `../components/*`, `../services/api.js`, `../utils/*` |

Strict acyclic graph (`main.jsx -> App.jsx -> {pages, hooks, components} -> services/utils -> constants`):
- Only `frontend/main.jsx` may import `frontend/App.jsx`.
- Domain hooks never import sibling domain hooks or receive `setCurrentPage`.
- Shared components in `frontend/components/` never call `apiRequest()` and never import from `pages/`, `hooks/`, or `App.jsx`.

## 4. Development, Build & Test Commands

Run from the repository root:

```bash
npm run dev          # Vite dev server on http://localhost:3000 (proxies /api -> :5001)
npm run build        # Production bundle into dist/
npm run test:hooks   # 44 mounted jsdom hook & page lifecycle/concurrency tests (checkpoint1, checkpoint2 & step1_4)
npm run test:app     # 5 mounted jsdom MailCo coordinator integration tests (app_integration.test.jsx)

node tests/frontend/test_api_service.mjs
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_pages_rendering.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
```

## 5. Extending Safely

Follow the step-by-step checklists in [docs/FRONTEND_ARCHITECTURE.md §10](../docs/FRONTEND_ARCHITECTURE.md#10-developer-extension-guide) when adding pages, shared components, domain hooks, API consumers, or pure utilities.
