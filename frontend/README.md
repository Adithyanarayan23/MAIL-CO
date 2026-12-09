# MAIL-CO Frontend (`frontend/`)

## 1. Directory Purpose

`frontend/` houses the modularized React source modules for MAIL-CO, separating API transport, concurrency-safe refresh orchestration, static configuration constants, pure domain utilities, reusable UI components, and top-level page views.

## 2. Current Transitional Architecture (Subphases A & B Complete)

The frontend modularization is executing incrementally across six gated subphases (`A` through `F`):

- **Subphase A — API Services, Constants, and Utilities (Completed)**
  - `frontend/constants/` — static navigation definitions and IANA timezone catalogs.
  - `frontend/services/` — centralized CSRF-aware `apiRequest()` client and epoch-guarded campaign refresh/cancellation coordinator.
  - `frontend/utils/` — DST-safe timezone math, campaign/recipient status mapping, email filtering, and recipient deduplication/merging helpers.
- **Subphase B — Page Component Extraction (Completed)**
  - `frontend/pages/` — all 8 top-level page views (`ProfilePage`, `CampaignCreationPage`, `CampaignsPage`, `CampaignDetailPage` / `CampaignDetailView`, `TemplatePage`, `AnalyticsPage`, `EmailViewPage`, `InboxPage`).
  - `frontend/components/` — minimal shared prerequisites (`campaigns/CampaignNoticeBanner.jsx`, `emails/EmailListView.jsx`) extracted unchanged so pages have zero circular imports back to `frontend.jsx`.
- **Subphase C — Shared Component Extraction (Pending)** *(Sidebar, ComposeModal, shared campaign/email subcomponents)*
- **Subphase D — State Management and Hook Extraction (Pending)**
- **Subphase E — Application Entry-Point Restructuring & Monolith Removal (Pending)**
- **Subphase F — Architecture Documentation & Full Verification (Pending)**

During this transitional stage, root `main.jsx` and root `frontend.jsx` remain the active Vite entry points. `frontend.jsx` now contains only the `MailCo` state/layout coordinator plus transitional re-exports for backward compatibility, with zero duplicated page or utility implementations.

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
├── components/
│   ├── README.md
│   ├── campaigns/
│   │   └── CampaignNoticeBanner.jsx      # Depends on: react, lucide-react
│   └── emails/
│       └── EmailListView.jsx             # Depends on: react, lucide-react
└── pages/
    ├── README.md
    ├── ProfilePage.jsx                   # Depends on: react, lucide-react
    ├── CampaignCreationPage.jsx          # Depends on: services/api, utils/{dateTime,recipientHelpers}
    ├── CampaignsPage.jsx                 # Depends on: components/campaigns/CampaignNoticeBanner, utils/{campaignStatus,dateTime}
    ├── CampaignDetailPage.jsx            # Depends on: components/campaigns/CampaignNoticeBanner, utils/{campaignStatus,dateTime}
    ├── TemplatePage.jsx                  # Depends on: services/api
    ├── AnalyticsPage.jsx                 # Depends on: services/api
    ├── EmailViewPage.jsx                 # Depends on: react, lucide-react
    └── InboxPage.jsx                     # Depends on: ./EmailViewPage, components/emails/EmailListView
```

The dependency graph is strictly acyclic (`frontend.jsx -> pages -> components -> services/utils -> constants`).

## 4. Relevant Tests

Run the permanent frontend regression suites from the repository root:

```bash
node tests/frontend/test_api_service.mjs
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
node tests/frontend/test_pages_rendering.mjs
```

And build the production bundle with:

```bash
npm run build
```

## 5. Extending Safely

- Keep all HTTP `fetch()` calls centralized inside `frontend/services/api.js` so `X-MailCo-Token` acquisition, caching, and `403` token-rotation retry apply uniformly.
- Pages in `frontend/pages/` must never import from root `frontend.jsx`; shared UI elements belong in `frontend/components/` and pure helpers belong in `frontend/utils/`.
