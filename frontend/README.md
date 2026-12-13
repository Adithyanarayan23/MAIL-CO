# MAIL-CO Frontend (`frontend/`)

## 1. Directory Purpose

`frontend/` houses the modularized React source modules for MAIL-CO, separating API transport, concurrency-safe refresh orchestration, static configuration constants, pure domain utilities, domain state hooks, reusable UI components, and top-level page views.

## 2. Current Transitional Architecture (Subphases A, B, C & D Complete)

The frontend modularization is executing incrementally across six gated subphases (`A` through `F`):

- **Subphase A — API Services, Constants, and Utilities (Completed)**
  - `frontend/constants/` — static navigation definitions and IANA timezone catalogs.
  - `frontend/services/` — centralized CSRF-aware `apiRequest()` client and epoch-guarded campaign refresh/cancellation coordinator.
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
- **Subphase E — Application Entry-Point Restructuring & Monolith Removal (Pending)**
- **Subphase F — Architecture Documentation & Full Verification (Pending)**

During this transitional stage, root `main.jsx` and root `frontend.jsx` remain the active Vite entry points. `frontend.jsx` now owns only `currentPage` navigation, initial mount bootstrapping, hook composition, and prop routing across `<Sidebar />`, `<ComposeModal />`, and the 8 page components.

## 3. Directory Map & Dependencies

```text
frontend/
├── README.md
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

The dependency graph is strictly acyclic (`frontend.jsx -> {pages, hooks, components} -> services/utils -> constants`), and domain hooks never import one another.

## 4. Relevant Tests

Run the permanent frontend regression suites and mounted hook suites from the repository root:

```bash
node tests/frontend/test_api_service.mjs
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
node tests/frontend/test_pages_rendering.mjs
npx vitest run tests/frontend/hooks_checkpoint1.test.jsx --environment jsdom
npx vitest run tests/frontend/hooks_checkpoint2.test.jsx --environment jsdom
npm run test:hooks
```

And build the production bundle with:

```bash
npm run build
```

## 5. Extending Safely

- Keep all HTTP `fetch()` calls centralized inside `frontend/services/api.js` so `X-MailCo-Token` acquisition, caching, and `403` token-rotation retry apply uniformly.
- Domain hooks in `frontend/hooks/` must never import other domain hooks or accept `setCurrentPage`; pass explicit callbacks or boolean flags from the root coordinator and read callbacks via `useLatest`.
- Components in `frontend/components/` must remain prop-driven and must never import from `frontend/pages/`, `frontend/hooks/`, or root `frontend.jsx`.
