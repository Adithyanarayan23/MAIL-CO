# MAIL-CO Frontend (`frontend/`)

## 1. Directory Purpose & Entry-Point Flow

`frontend/` houses the complete modularized React application for MAIL-CO: the Vite DOM bootstrap entry (`main.jsx`), the top-level `MailCo` application coordinator (`App.jsx`), static configuration constants, CSRF-aware API and refresh services, pure domain utilities, domain state hooks, reusable UI components, and top-level page views.

### Application Entry-Point Flow

```text
index.html  (<script type="module" src="/frontend/main.jsx">)
  └── frontend/main.jsx  (ReactDOM.createRoot('#root') + <React.StrictMode>)
        └── frontend/App.jsx  (export default function MailCo())
```

Root `index.html`, `vite.config.js`, `package.json`, and `package-lock.json` remain at the repository root while all React source modules live exclusively under `frontend/`.

## 2. Architecture Status (Subphases A–E Complete)

- **Subphase A — API Services, Constants, and Utilities (Completed)**
  - `frontend/constants/` — static navigation definitions and IANA timezone catalogs.
  - `frontend/services/` — centralized CSRF-aware `apiRequest()` client and epoch/runner-guarded campaign refresh/cancellation coordinator.
  - `frontend/utils/` — DST-safe timezone math, campaign/recipient status mapping, email filtering, and recipient deduplication/merging helpers.
- **Subphase B — Page Component Extraction (Completed)**
  - `frontend/pages/` — all 8 top-level page views (`ProfilePage`, `CampaignCreationPage`, `CampaignsPage`, `CampaignDetailPage` / `CampaignDetailView`, `TemplatePage`, `AnalyticsPage`, `EmailViewPage`, `InboxPage`).
- **Subphase C — Shared Component Extraction (Completed)**
  - `frontend/components/common/` — `StatusBadge.jsx`
  - `frontend/components/layout/` — `Sidebar.jsx`
  - `frontend/components/campaigns/` — `CampaignNoticeBanner.jsx`, `CampaignStatsGrid.jsx`, `CampaignCard.jsx`
  - `frontend/components/emails/` — `InboxToolbar.jsx`, `EmailListView.jsx`, `ComposeModal.jsx`
- **Subphase D — State Management and Hook Extraction (Completed)**
  - `frontend/hooks/` — `useLatest.js`, `useResume.js`, `useEmails.js`, `useGmail.js`, `useCompose.js`, and `useCampaigns.js`.
- **Subphase E — Permanent Application Entry-Point Restructuring (Completed)**
  - `frontend/main.jsx` & `frontend/App.jsx` — permanent entry point and `MailCo` coordinator; transitional root `main.jsx`, root `frontend.jsx`, and transitional re-exports removed.
- **Subphase F — Architecture Documentation & Full Verification (Pending)**

## 3. `frontend/App.jsx` (`MailCo`) Responsibilities

`frontend/App.jsx` exports `default function MailCo()` and owns strictly:
1. Top-level `currentPage` navigation state (`'inbox'`, `'profile'`, `'campaigns'`, `'create-campaign'`, `'template'`, `'analytics'`).
2. Composition of the five domain hooks (`useEmails`, `useResume`, `useCampaigns`, `useGmail`, `useCompose`) and cross-domain callback wiring (`refreshEmails: loadEmails`, `isPollingEnabled: currentPage === 'campaigns'`, `onCampaignCreated: () => setCurrentPage('campaigns')`).
3. Initial mount bootstrap sequence (`loadResume()`, `loadCampaigns()`, `checkGmailStatus()`, `loadEmails()`).
4. Page- and folder-selection coordination (`handleSelectPage`, `handleSelectFolder`) and shell rendering (`<Sidebar />`, active page view, and `<ComposeModal />`).

## 4. Directory Map & Acyclic Dependency Graph

```text
frontend/
├── README.md
├── main.jsx                              # Depends on: react, react-dom/client, ./App.jsx
├── App.jsx                               # Depends on: react, ./components/*, ./constants/navigation, ./hooks/*, ./pages/*
├── constants/
│   ├── README.md
│   ├── navigation.js                     # Depends on: lucide-react
│   └── timezones.js                      # Depends on: none
├── services/
│   ├── README.md
│   ├── api.js                            # Depends on: browser fetch, import.meta.env
│   └── campaignRefresh.js                # Depends on: injected callbacks
├── utils/
│   ├── README.md
│   ├── dateTime.js                       # Depends on: ../constants/timezones.js, Intl
│   ├── campaignStatus.js                 # Depends on: none
│   ├── emailHelpers.js                   # Depends on: none
│   └── recipientHelpers.js               # Depends on: none
├── hooks/
│   ├── README.md
│   ├── useLatest.js                      # Depends on: react
│   ├── useResume.js                      # Depends on: react, services/api, ./useLatest
│   ├── useEmails.js                      # Depends on: react, constants/navigation, services/api, utils/emailHelpers, ./useLatest
│   ├── useGmail.js                       # Depends on: react, services/api, ./useLatest
│   ├── useCompose.js                     # Depends on: react, services/api, ./useLatest
│   └── useCampaigns.js                   # Depends on: react, services/{api,campaignRefresh}, utils/{campaignStatus,dateTime}, ./useLatest
├── components/
│   ├── README.md
│   ├── common/
│   │   └── StatusBadge.jsx               # Depends on: react
│   ├── layout/
│   │   └── Sidebar.jsx                   # Depends on: react, lucide-react
│   ├── campaigns/
│   │   ├── CampaignNoticeBanner.jsx      # Depends on: react, lucide-react
│   │   ├── CampaignStatsGrid.jsx         # Depends on: react
│   │   └── CampaignCard.jsx              # Depends on: common/StatusBadge, ./CampaignStatsGrid, utils/{campaignStatus,dateTime}
│   └── emails/
│       ├── InboxToolbar.jsx              # Depends on: react, lucide-react
│       ├── EmailListView.jsx             # Depends on: react, lucide-react
│       └── ComposeModal.jsx              # Depends on: react, lucide-react
└── pages/
    ├── README.md
    ├── ProfilePage.jsx                   # Depends on: react, lucide-react
    ├── CampaignCreationPage.jsx          # Depends on: services/api, utils/{dateTime,recipientHelpers}
    ├── CampaignsPage.jsx                 # Depends on: components/campaigns/{CampaignCard,CampaignNoticeBanner}
    ├── CampaignDetailPage.jsx            # Depends on: components/campaigns/{CampaignNoticeBanner,CampaignStatsGrid}, components/common/StatusBadge, utils/{campaignStatus,dateTime}
    ├── TemplatePage.jsx                  # Depends on: services/api
    ├── AnalyticsPage.jsx                 # Depends on: services/api
    ├── EmailViewPage.jsx                 # Depends on: react, lucide-react
    └── InboxPage.jsx                     # Depends on: ./EmailViewPage, components/emails/{InboxToolbar,EmailListView}
```

The dependency graph is strictly acyclic (`main.jsx -> App.jsx -> {pages, hooks, components} -> services/utils -> constants`):
- Only `frontend/main.jsx` may import `frontend/App.jsx`.
- Domain hooks never import one another or `App.jsx`.
- Components in `frontend/components/` never import from `frontend/pages/`, `frontend/hooks/`, or `frontend/App.jsx`.

## 5. Development, Build & Test Commands

Run from the repository root:

```bash
# Start local Vite dev server on http://localhost:3000 (proxies /api -> http://localhost:5001)
npm run dev

# Build production bundle into dist/
npm run build

# Run mounted jsdom hook suites (Checkpoints 1 & 2)
npm run test:hooks

# Run mounted jsdom App coordinator integration suite (frontend/App.jsx)
npm run test:app

# Run Node + esbuild + SSR + Flask contract regression suites
node tests/frontend/test_api_service.mjs
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_pages_rendering.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
```

## 6. Extending Safely

- Keep all HTTP `fetch()` calls centralized inside `frontend/services/api.js` so `X-MailCo-Token` acquisition, caching, and `403` token-rotation retry apply uniformly.
- Domain hooks in `frontend/hooks/` must never import sibling domain hooks or accept `setCurrentPage`; pass explicit callbacks or boolean flags from `frontend/App.jsx` and read callbacks via `useLatest`.
- Components in `frontend/components/` must remain prop-driven and must never import from `frontend/pages/`, `frontend/hooks/`, or `frontend/App.jsx`.
