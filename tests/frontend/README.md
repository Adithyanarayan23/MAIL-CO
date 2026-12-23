# Frontend Test Suites (`tests/frontend/`)

## 1. Purpose

`tests/frontend/` contains MAIL-CO's automated frontend verification suites, spanning static architectural boundary assertions, Node unit & `esbuild` bundle checks, `ReactDOMServer` static-markup (SSR) rendering, mounted `Vitest` + `jsdom` React 18 `StrictMode` hook and coordinator tests, and an isolated frontend-to-Flask HTTP contract round-trip.

For full architectural context on why each layer exists, see [docs/FRONTEND_ARCHITECTURE.md §09](../../docs/FRONTEND_ARCHITECTURE.md#09-testing-architecture) and [frontend/README.md](../../frontend/README.md).

## 2. Test Suite Inventory & Coverage

| File | Lines | Runner / Environment | Modules Under Test | Key Coverage |
| :--- | ---: | :--- | :--- | :--- |
| `test_api_service.mjs` | 259 | `node` + `esbuild` | `frontend/services/api.js`, `frontend/App.jsx`, `frontend/main.jsx`, all `frontend/**/*.{js,jsx}` | Single `fetch()` in `api.js`, zero hardcoded `localhost:5001` URLs, absence of deleted root `frontend.jsx`/`main.jsx`, zero duplicate components inside `MailCo()`, JSON vs. `FormData` serialization, `X-MailCo-Token` caching, `403` token-rotation single retry, and plain-text / JSON `400` / HTML `502` parsing. |
| `test_recipients_and_email_utils.mjs` | 127 | `node` (ESM) | `frontend/utils/recipientHelpers.js`, `frontend/utils/emailHelpers.js`, `CampaignCreationPage.jsx`, `App.jsx` | Case-insensitive recipient deduplication, non-destructive CSV/Excel metadata backfilling, structured payload generation, absence of legacy flattening code, mixed integer/string/hex email ID matching, and folder/query filtering. |
| `test_pages_rendering.mjs` | 515 | `node` + `esbuild` + `ReactDOMServer` | `index.html`, `frontend/main.jsx`, `frontend/App.jsx`, all 8 `frontend/pages/*`, `StatusBadge`, `CampaignStatsGrid`, `ComposeModal` | Acyclic entry boundary (only `frontend/main.jsx` imports `App.jsx`; nothing imports `main.jsx` or deleted `frontend.jsx`), `index.html` → `frontend/main.jsx` browser bundle compilation, and SSR markup assertions across all 8 pages and shared components. |
| `test_scheduled_campaigns_fe.mjs` | 800 | `node` + `esbuild` + `ReactDOMServer` + `python` (`Flask.test_client()`) | `useCampaigns.js` (static hygiene), `dateTime.js`, `campaignStatus.js`, `campaignRefresh.js`, `CampaignCreationPage`, `CampaignsPage`, `CampaignDetailView`, Flask `/api/campaigns*` & `/api/emails` | Passive-only polling timer (`!/send`), `!alert(` on `handleSendCampaign`, IANA alias (`Asia/Calcutta` → `Asia/Kolkata`) & path-traversal checks, DST spring-forward gap rejection & fall-back resolution, SSR rendering of all 6 campaign statuses + global busy locks + `Not Sent` recipient badges, refresh race regression, Sent-folder sync detector, `executeCancelCampaignAction` (`200`/`cancelRequested`/`404`/`409`), and live Flask round-trip. |
| `hooks_checkpoint1.test.jsx` | 430 | `vitest --environment jsdom` (`8` tests) | `useLatest`, `useResume`, `useEmails`, `useGmail`, `useCompose` | Cross-hook import isolation, `StrictMode` double-mount safety, referential callback stability, client-side PDF validation, post-unmount silence, Gmail popup `event.origin` & `event.source` validation, optimistic `toggleRead` rollback on API error, `useLatest` callback forwarding, and `FormData` compose submission. |
| `hooks_checkpoint2.test.jsx` | 1407 | `vitest --environment jsdom` (`20` tests) | `useCampaigns`, `campaignRefresh.js` | Initialization, silent vs. visible loading, `selectedCampaign` sync, 5s polling activation/stop/cleanup under `StrictMode`, epoch refresh races, Draft / `Send Now` / Scheduled creation, partial failure, cooperative stop, Sent-folder auto-sync, synchronous `actionLockRef` double-submit protection, token-owned lock release across `StrictMode` replay, `resetLifecycle()` stale-GET discard, and obsolete-mutation single silent reconciliation. |
| `step1_4_lifecycle_concurrency.test.jsx` | 970 | `vitest --environment jsdom` (`16` tests) | `useCompose`, `useResume`, `useGmail`, `useEmails`, `CampaignCreationPage`, `TemplatePage`, `AnalyticsPage` | Step 1.4 lifecycle generation, token-owned mutation locking, same-tick compose snapshot & draft-revision preservation, resume upload/delete serialization & stale-GET discard, Gmail OAuth/sync locks & 429 handling, single-flight + trailing email loading & field-level rollback isolation, manual recipient edit preservation during CSV upload & mid-upload submit block, template draft revision & `{{ name }}` legend, and analytics `'—'` unavailable vs. numeric `0` states. |
| `app_integration.test.jsx` | 434 | `vitest --environment jsdom` (`5` tests) | `frontend/App.jsx` (`MailCo`) + all 5 hooks + `Sidebar`, `ComposeModal`, and page views | `StrictMode` mount & 4-endpoint bootstrap (`/resume`, `/campaigns`, `/gmail/status`, `/emails?folder=all`), `Sidebar` page & folder switching (`Inbox` reset), `CampaignsPage` ↔ `CampaignDetailView` ↔ `CampaignCreationPage` (`onCampaignCreated` navigation & upload UX pre-checks), `ComposeModal` open/minimize/close/send & Gmail sync `refreshEmails` wiring, and page-gated 5s polling cleanup. |

## 3. Running the Suites

Run all commands from the repository root (`MAIL-CO/`):

```bash
# 1. Mounted React hook & page lifecycle/concurrency suites (44 tests across checkpoint1, checkpoint2 & step1_4)
npm run test:hooks

# 2. Mounted MailCo application coordinator integration suite (5 tests)
npm run test:app

# 3. Or target any single Vitest file directly
npx vitest run tests/frontend/hooks_checkpoint1.test.jsx --environment jsdom
npx vitest run tests/frontend/hooks_checkpoint2.test.jsx --environment jsdom
npx vitest run tests/frontend/step1_4_lifecycle_concurrency.test.jsx --environment jsdom
npx vitest run tests/frontend/app_integration.test.jsx --environment jsdom

# 4. Node static, utility, SSR, and Flask contract regression suites
node tests/frontend/test_api_service.mjs
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_pages_rendering.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs

# 5. Production Vite bundle verification
npm run build
```

> **Python environment note for `test_scheduled_campaigns_fe.mjs`**: Section 10 of `test_scheduled_campaigns_fe.mjs` invokes `python -B -c ...` via `child_process.execFileSync` to exercise Flask's `app.test_client()`. Ensure the Python environment with `requirements.txt` installed is active on `PATH` before running that script.

## 4. Mocking, Isolation & Temporary Artifact Rules

- **Zero live emails or external network calls**:
  - Vitest suites mock `../../frontend/services/api.js` (`vi.mock(...)`) and stub `window.alert` / `window.confirm`.
  - `test_api_service.mjs` stubs `globalThis.fetch` in memory.
  - `test_scheduled_campaigns_fe.mjs`'s Python bridge sets `os.environ["DISABLE_SCHEDULER"] = "1"`, redirects `CAMPAIGNS_FILE`, `EMAILS_FILE`, and `EMAIL_TEMPLATE_FILE` into `tempfile.TemporaryDirectory()`, patches `backend.campaigns.sender.send_email_smtp`, and patches `time.sleep`—never touching live `campaigns.json`, `emails.json`, `.env`, Gmail OAuth, or SMTP servers.
- **Temporary `esbuild` bundles in `os.tmpdir()`**:
  - `.mjs` suites that transpile JSX via `esbuild` write temporary entry/bundle files exclusively to `os.tmpdir()` using PID + timestamp filenames and remove them inside `finally { fs.rmSync(..., { force: true }); }` blocks so the repository working tree stays completely clean.

## 5. Adding New Tests & Known Limitations

- Place pure utility, service, or SSR static-markup tests in `.mjs` files (or add focused Vitest `*.test.jsx` suites when testing React state, `StrictMode` effects, fake timers, or DOM events).
- Always clean up timers and DOM trees in `afterEach` (`cleanup()`, `vi.useRealTimers()`, `vi.restoreAllMocks()`).
- **Environment limitations**: `ReactDOMServer` SSR tests do not execute `useEffect`, and `Vitest` + `jsdom` tests do not execute a real browser layout engine, Tailwind CDN stylesheet compilation, native `<input type="file">` / date-time pickers, or real Google OAuth browser redirects.
