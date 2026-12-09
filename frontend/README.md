# MAIL-CO Frontend (`frontend/`)

## 1. Directory Purpose

`frontend/` houses the modularized React source modules for MAIL-CO. It separates API transport, concurrency-safe refresh orchestration, static configuration constants, and pure domain utilities from React view and state logic.

## 2. Current Transitional Architecture (Subphase A Complete)

The frontend modularization is executing incrementally across six gated subphases (`A` through `F`):

- **Subphase A — API Services, Constants, and Utilities (Completed)**
  - `frontend/constants/` — static navigation definitions and IANA timezone catalogs.
  - `frontend/services/` — centralized CSRF-aware `apiRequest()` client and epoch-guarded campaign refresh/cancellation coordinator.
  - `frontend/utils/` — DST-safe timezone math, campaign/recipient status mapping, email filtering, and recipient deduplication/merging helpers.
- **Subphase B — Page Component Extraction (Pending)**
- **Subphase C — Shared Component Extraction (Pending)**
- **Subphase D — State Management and Hook Extraction (Pending)**
- **Subphase E — Application Entry-Point Restructuring & Monolith Removal (Pending)**
- **Subphase F — Architecture Documentation & Full Verification (Pending)**

During this transitional stage, root `main.jsx` and root `frontend.jsx` remain the active Vite entry points. `frontend.jsx` imports all extracted services, constants, and utilities from `frontend/` (and re-exports public helper symbols for backward compatibility) with zero duplicated implementation logic.

## 3. Directory Map & Dependencies

```text
frontend/
├── README.md
├── constants/
│   ├── README.md
│   ├── navigation.js        # Depends on: lucide-react
│   └── timezones.js         # Depends on: none
├── services/
│   ├── README.md
│   ├── api.js               # Depends on: browser fetch, import.meta.env
│   └── campaignRefresh.js   # Depends on: injected callbacks (no direct fetch/React dependency)
└── utils/
    ├── README.md
    ├── dateTime.js          # Depends on: ../constants/timezones.js, Intl.DateTimeFormat
    ├── campaignStatus.js    # Depends on: none
    ├── emailHelpers.js      # Depends on: none
    └── recipientHelpers.js  # Depends on: none
```

The dependency graph is strictly acyclic (`utils/dateTime.js -> constants/timezones.js`; all other Subphase A modules have zero internal cross-imports).

## 4. Relevant Tests

Run the permanent frontend regression suite from the repository root:

```bash
node tests/frontend/test_api_service.mjs
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
```

And build the production bundle with:

```bash
npm run build
```

## 5. Extending Safely

- Keep all HTTP `fetch()` calls centralized inside `frontend/services/api.js` so `X-MailCo-Token` acquisition, caching, and `403` token-rotation retry apply uniformly.
- Keep `frontend/utils/` modules pure and framework-agnostic (no React state or DOM globals) so they remain directly unit-testable in Node.js.
