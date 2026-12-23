# Frontend Services (`frontend/services/`)

## 1. Purpose

Encapsulates framework-agnostic client-to-backend HTTP transport (`api.js`) and single-flight campaign refresh & cancellation coordination (`campaignRefresh.js`).

- **Architecture Reference**: [docs/FRONTEND_ARCHITECTURE.md §05](../../docs/FRONTEND_ARCHITECTURE.md#05-api-communication--security-boundaries) & [§07](../../docs/FRONTEND_ARCHITECTURE.md#07-concurrency--lifecycle-protection)
- **Parent Index**: [frontend/README.md](../README.md)

## 2. File Inventory & Responsibilities

| File | Lines | Exports | Responsibilities |
| :--- | ---: | :--- | :--- |
| `api.js` | 280 | `API_BASE_URL`, `CSRF_HEADER`, `STATE_CHANGING_METHODS`, `isAbortError`, `ensureSessionToken`, `apiRequest` | Sole `fetch()` wrapper in the frontend. Acquires, generation-tracks (`cachedCsrfGeneration`), and coalesces (`inflightSessionPromise`) the per-process `X-MailCo-Token` from `GET /api/session` (never inheriting an individual caller's `AbortSignal`), reuses already-rotated tokens on delayed `403`s, retries once only on CSRF `403` rejections when not aborted, surfaces `HTTP 429` `Retry-After` without auto-retrying, and normalizes JSON/plain-text/HTML `502` errors. |
| `campaignRefresh.js` | 232 | `createCampaignRefreshController`, `executeCancelCampaignAction` | Coordinates single-flight `GET /api/campaigns` polling, discards stale pre-mutation responses via monotonic `epoch` invalidation, detaches obsolete component lifecycles via `runnerId` / `resetLifecycle()`, coalesces forced post-mutation refreshes (`queuedRequest`), and runs backend-confirmed scheduled cancellation or cooperative send stopping (`cancelRequested`) with `404`/`409` handling. |

## 3. Dependency Boundaries

- Neither file imports `react` or any UI/hook module, keeping transport and concurrency primitives testable directly in Node.js.
- Consumed by domain hooks (`frontend/hooks/*`) and stateful page views (`CampaignCreationPage`, `TemplatePage`, `AnalyticsPage`).

## 4. Relevant Tests

Run from the repository root (see [tests/frontend/README.md](../../tests/frontend/README.md)):

```bash
node tests/frontend/test_api_service.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
npm run test:hooks
```

## 5. Extending Safely

- Never call `fetch()` directly in components, pages, or hooks; route every `/api/*` request through `apiRequest()`.
- For active-generation campaign mutations, call `invalidate()` on the refresh controller after the mutation resolves and follow up with `refresh({ force: true })`; on hook lifecycle cleanup, call `resetLifecycle()`.
