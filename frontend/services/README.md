# Frontend Services (`frontend/services/`)

## 1. Purpose

Encapsulates stateful client-to-backend communication and asynchronous request coordination (CSRF session bootstrap, HTTP parsing, polling race protection, and backend-confirmed campaign cancellation).

## 2. Files and Responsibilities

| File | Exports | Responsibilities |
| :--- | :--- | :--- |
| `api.js` | `API_BASE_URL`, `CSRF_HEADER`, `STATE_CHANGING_METHODS`, `ensureSessionToken`, `apiRequest` | Sole `fetch()` wrapper for `/api/*`. Caches the per-process `X-MailCo-Token` from `GET /api/session`, attaches it to `POST`/`PUT`/`PATCH`/`DELETE` requests, retries once on `403` token rotation, auto-serializes plain JSON bodies while preserving `FormData`/`Blob`, and normalizes JSON/HTML error payloads. |
| `campaignRefresh.js` | `createCampaignRefreshController`, `executeCancelCampaignAction` | Prevents overlapping `/api/campaigns` GET requests, discards stale pre-mutation poll responses via monotonic `epoch` invalidation, coalesces forced post-mutation refreshes, and executes scheduled cancellation or cooperative send stopping (`cancelRequested`) with `404`/`409` handling. |

## 3. Dependencies & Usage

- Neither service imports React, keeping transport and concurrency logic decoupled from component lifecycles.
- Domain hooks in `frontend/hooks/` and page views in `frontend/pages/` import `apiRequest` from `api.js`, while `frontend/hooks/useCampaigns.js` wires `createCampaignRefreshController` (`refresh`, `invalidate`, `resetLifecycle`) and `executeCancelCampaignAction` to hook state and lifecycle refs.

## 4. Relevant Tests

- `node tests/frontend/test_api_service.mjs` — verifies single-`fetch()` centralization, JSON & `FormData` handling, non-JSON/HTML `502` error safety, CSRF token caching, and `403` token-refresh retry.
- `node tests/frontend/test_scheduled_campaigns_fe.mjs` — verifies `createCampaignRefreshController` stale-poll discard, queued forced refresh coalescing, unmount guard, and `executeCancelCampaignAction` confirmation/loading/`cancelRequested`/`404`/`409` flows.

## 5. How to Extend Safely

- Never call `fetch()` directly in components or hooks; route every backend call through `apiRequest()`.
- Before mutating campaign records (`POST`, `DELETE`), call `invalidate()` on the refresh controller after the mutation resolves and follow up with `refresh({ force: true })` so in-flight polls cannot overwrite newer state.
