# MAIL-CO Background Campaign Sending Design (`docs/BACKGROUND_SENDING_DESIGN.md`)

> **Status**: Proposed Design (Phase 0 Final Gate — **Awaiting Approval**, zero application code changed)
> **Related References**: [docs/FRONTEND_ARCHITECTURE.md](./FRONTEND_ARCHITECTURE.md)

---

## 1. Problem Statement & Goals

Today, `POST /api/campaigns/<int:campaign_id>/send` ([backend/routes/campaigns.py](../backend/routes/campaigns.py)) executes `execute_campaign_send()` ([backend/campaigns/sender.py](../backend/campaigns/sender.py)) synchronously on the HTTP request thread—sleeping `4–8s` between recipients (`DELAY_SECONDS_MIN`/`MAX`) while `useCampaigns` ([frontend/hooks/useCampaigns.js](../frontend/hooks/useCampaigns.js)) holds its synchronous `actionLockRef` (`type: 'sending'`). Meanwhile, due scheduled campaigns run inline on the `mailco-campaign-scheduler` thread ([backend/campaigns/scheduler.py](../backend/campaigns/scheduler.py)).

### Design Goals
1. **Unblock Same-Tab `Stop Sending`**: Return `HTTP 202 Accepted` immediately after synchronous preflight validation and queue/claim persistence so `actionLockRef` releases within milliseconds.
2. **One Shared Bounded Delivery Worker**: Route both manual `Send Now` and due `scheduled` campaigns through **one** persistent background delivery worker—never spawning an uncontrolled thread per campaign and never holding `STORAGE_LOCK` across SMTP calls or throttle sleeps.
3. **Eliminate Scheduler Head-of-Line Misfires**: Decouple 5-second schedule evaluation from multi-minute SMTP loops so a long running campaign never causes subsequent due campaigns to exceed `SCHEDULE_MISFIRE_GRACE_SECONDS`.
4. **Strict Recipient Idempotency & Uncertain-Delivery Safety**: Pre-claim each recipient (`in_flight`) before SMTP transmission; if the process dies before recording the SMTP response, classify the recipient as `uncertain` for manual review and **never auto-resend**.
5. **Safe Foundation for Future AI Agents**: Give future agent tools deterministic synchronous preflight errors (`400`/`404`/`409`/`500`/`503`), explicit transition guards, and observable background states.

---

## 2. Section A — Worker Lifecycle & Serialization Architecture

### Single Delivery Worker (`mailco-delivery-worker`) vs. Scheduler (`mailco-campaign-scheduler`)

Instead of spawning a `threading.Thread` per `POST /send` request or blocking `run_scheduler_tick_once()` during SMTP I/O, background execution splits cleanly into two lightweight cooperative singletons sharing cross-process `SchedulerFileLock` (`scheduler.lock` in [backend/campaigns/scheduler.py](../backend/campaigns/scheduler.py)):

1. **Schedule Evaluator (`mailco-campaign-scheduler`, 5s tick)**:
   - Runs **only** when `should_start_scheduler()` is `True` (disabled when `DISABLE_SCHEDULER=1` or `config.TESTING=True`).
   - Every `5s`, scans `status == "scheduled"` under `STORAGE_LOCK`:
     - Cancels `cancelRequested` items (`scheduled -> cancelled`).
     - Marks invalid metadata or overdue items (`> SCHEDULE_MISFIRE_GRACE_SECONDS`) as `failed`.
     - Transitions due campaigns **`scheduled -> queued`** (`queuedAt = now_utc`, `queueSource = "scheduler"`) in `<5 ms` (zero SMTP I/O!) and pulses `wake_delivery_worker()`.
2. **Singleton Delivery Worker (`mailco-delivery-worker`, event-driven)**:
   - **Single daemon thread** guarded by `_WORKER_STATE_LOCK`, woken immediately via `_WORKER_WAKE_EVENT` (`threading.Event`), and stopped via `_WORKER_STOP_EVENT` (`threading.Event`).
   - Loops while not `_WORKER_STOP_EVENT.is_set()`:
     1. Acquires `STORAGE_LOCK` briefly to select the oldest campaign with `status == "queued"` ordered by `(queuedAt, id)` (FIFO).
     2. If none exist, releases `STORAGE_LOCK` and blocks on `_WORKER_WAKE_EVENT.wait(timeout=5.0)` (zero busy-waiting).
     3. Atomically claims the campaign under `STORAGE_LOCK` (`queued -> sending`, `claimToken = uuid4().hex`, `startedAt = now_utc`, `attemptCount += 1`), releases `STORAGE_LOCK`, and executes recipient delivery sequentially.
     4. Never holds `STORAGE_LOCK` during `send_email_smtp()` ([backend/mailer.py](../backend/mailer.py)) or inter-recipient throttle waits.

```mermaid
flowchart LR
    HTTP["POST /api/campaigns/:id/send"] -->|"1. Sync preflight + status='queued' (STORAGE_LOCK)"| STORE[("Campaign Store")]
    SCHED["mailco-campaign-scheduler (5s tick)"] -->|"Due scheduled -> status='queued' (STORAGE_LOCK)"| STORE
    HTTP -->|"2. ensure_and_wake_worker() -> HTTP 202"| WAKE(("Wake Event"))
    SCHED -->|"wake_delivery_worker()"| WAKE
    WAKE --> WORKER["Single mailco-delivery-worker Thread"]
    WORKER -->|"3. FIFO claim queued -> sending"| STORE
    WORKER -->|"4. Per-recipient: in_flight -> SMTP (no lock) -> sent/failed"| SMTP["Gmail SMTP SSL (:465)"]
    CANCEL["POST /api/campaigns/:id/cancel"] -->|"queued->cancelled OR sending->cancelRequested + cancel_event.set()"| STORE
    CANCEL -->|"Interrupts 4-8s sleep"| WORKER
```

### Serialization & Persistent Queue Representation
- Concurrent campaign requests (e.g., user or AI agent triggers Campaign B while Campaign A is `sending`, or two scheduled campaigns become due at `09:00 UTC`) are serialized **FIFO** via persisted `status = "queued"` (`queuedAt` UTC ISO timestamp, `queueSource = "manual" | "scheduler"`).
- Representing the queue in persistent storage rather than an in-memory `queue.Queue`:
  - Guarantees **at most one active Gmail SMTP stream** across manual and scheduled runs (protecting Gmail App Password rate limits).
  - Eliminates RAM-vs-disk drift and makes queued state directly visible to `GET /api/campaigns` and `POST /api/campaigns/<id>/cancel`.

### Dispatch Failures, Disabled Scheduler, Shutdown & Restart
- **Preflight & Dispatch Failure Handling**:
  - `POST /api/campaigns/<id>/send` runs preflight validation (allowed status, `.env` SMTP credentials, Jinja2 template compile, active PDF resume if `attachResume=True`, and `>= 1` sendable recipient) **synchronously before returning**. Preflight failures return `400`/`404`/`409`/`500` immediately and leave a `draft` campaign in `draft` with `lastError` set.
  - After persisting `status = "queued"`, the route calls `ensure_and_wake_delivery_worker()`. If the worker cannot start or acquire cross-process lock ownership (e.g., rival process owns `scheduler.lock` and no local worker is active, or thread creation raises `RuntimeError`), the route atomically rolls `status` back to its prior state (`draft`/`failed`) with `lastError = "Background delivery worker is unavailable"` and returns **`HTTP 503 Service Unavailable`**—never stranding an unserviced `queued` campaign.
- **When `DISABLE_SCHEDULER=1`**:
  - Periodic 5s scheduled-campaign ticks stay disabled.
  - When `config.TESTING` is `False` and `DISABLE_SCHEDULER=1`, manual `POST /api/campaigns/<id>/send` lazily starts the single `mailco-delivery-worker` thread (running `recover_interrupted_campaigns()` once before its first claim) so manual background sends still work while scheduled polling stays off.
  - When `config.TESTING` is `True`, tests can either invoke `drain_delivery_queue_once()` deterministically or start/stop the worker explicitly in concurrency tests.
- **Graceful Shutdown & Restart**:
  - `atexit.register(stop_background_workers)` sets `_WORKER_STOP_EVENT`, `_ACTIVE_CANCEL_EVENT`, and `_WORKER_WAKE_EVENT`.
  - Inter-recipient throttle delays use `_wait_interruptible(delay_seconds)` (`_WORKER_STOP_EVENT` / `_ACTIVE_CANCEL_EVENT`) instead of raw `time.sleep()`, waking in `<50 ms` on shutdown.
  - If an SMTP call is mid-flight during graceful shutdown, `join(timeout=5.0)` lets that single recipient finish and persist `sent`/`failed` before the worker exits; it does **not** claim the next recipient or next `queued` campaign.
  - On next startup, `recover_interrupted_campaigns()` runs **unconditionally** when the backend initializes worker/scheduler ownership (see Section C).

---

## 3. Section B — Persistence Comparison & Recommendation

| Criterion | Option 1: Extend JSON Files Temporarily (`campaigns.json`, `emails.json`) | Option 2: SQLite (`sqlite3` stdlib, WAL mode) Before Background Sending | Option 3: PostgreSQL Now |
| :--- | :--- | :--- | :--- |
| **Implementation Effort** | **Low** — Reuses `STORAGE_LOCK` and `_atomic_write_json` ([backend/storage.py](../backend/storage.py)); zero schema migration or test-fixture rewrites. | **Medium** — Uses Python stdlib `sqlite3` (zero new dependencies), but requires schema DDL, JSON->SQLite migration utility, and updating all routes + `conftest.py` + `test_scheduled_campaigns_fe.mjs` path fixtures. | **Very High** — Requires external Postgres server/Docker, `psycopg`, connection pooling, migrations (`alembic`), and `.env` DB credentials. |
| **Crash Recovery** | **Good (single-file)** — Sibling `mkstemp` + `os.fsync` + `os.replace` prevents torn JSON files; startup `recover_interrupted_campaigns()` resolves stranded states. Cross-file writes (`campaigns.json` + `emails.json`) are not one atomic commit. | **Excellent** — SQLite WAL (`PRAGMA journal_mode=WAL; synchronous=FULL`) provides battle-tested ACID crash recovery across all tables simultaneously. | **Excellent** — Full MVCC / WAL ACID crash recovery. |
| **Transactional Claiming** | **Adequate for single-process** — `STORAGE_LOCK` (`threading.RLock`) + `SchedulerFileLock` serializes claims in-process, but rewrites the full JSON file on each recipient `in_flight` claim and `sent`/`failed` update (`2 × N` writes/campaign; ~20 writes/min at 4–8s SMTP throttle). Windows NTFS `os.replace` needs a brief retry on transient `WinError 5`. | **Excellent** — `BEGIN IMMEDIATE` row-level `UPDATE` claims a single recipient or campaign in microseconds and commits `(recipient='sent' + sent_email)` in one ACID transaction across threads and processes (`busy_timeout`). | **Excellent** — `SELECT ... FOR UPDATE SKIP LOCKED`, overkill for 1 local worker. |
| **Migration & Regression Risk** | **Lowest** — Isolates Phase 1 strictly to the sync->async execution change without touching mailbox/compose/analytics storage paths simultaneously. | **Moderate** — Couples a full storage-layer replacement across 8 route blueprints with the sync->async execution refactor unless staged as its own pre-phase. | **High** — Breaks MAIL-CO's zero-setup local workflow and every existing test fixture. |
| **Future AI / RAG Integration** | **Poor long-term** — Cannot efficiently index Outreach Tracker threads, agent run logs, embeddings/chunks, or relational queries across thousands of records. | **Strong** — Relational tables for campaigns, recipients, threads, agent runs, and local RAG metadata (`sqlite-vec` / FTS5 compatible) in a single portable `.db` file. | **Strongest for cloud SaaS**, unnecessary overhead for local-first desktop execution. |
| **Local Deployment Fit** | **Zero setup** (plain local files). | **Zero setup** (single local `mailco.db` file via Python stdlib `sqlite3`). | **Poor** — Requires running & managing a local database server. |

### Recommendation: **Option 1 Now (Phase 1), Followed by Option 2 (SQLite WAL) in a Dedicated Storage Phase Before AI/RAG**

- **Why Option 1 is the simplest reliable choice for Phase 1**:
  1. Gmail SMTP outreach is throttled to `1` recipient every `4–8` seconds (`~10` emails/min, `<= 500`/day). At `~0.33` JSON writes/sec in a single local Flask process, `STORAGE_LOCK` + `_atomic_write_json` (hardened with a 3-attempt `50 ms` Windows `PermissionError` retry around `os.replace`) easily handles pre-claim (`in_flight`) and post-send (`sent`/`failed`) persistence.
  2. Keeping JSON in Phase 1 **decouples concurrency refactoring from storage migration**: all 24 `pytest` tests, `conftest.py`, and `test_scheduled_campaigns_fe.mjs` continue testing one variable at a time.
- **Why PostgreSQL is rejected now**: Violates MAIL-CO's zero-daemon `100% Local` architecture (`README.md`) and adds external service management with zero benefit for a single-user Gmail client.
- **When to move to SQLite (Option 2)**: Execute a dedicated, behavior-preserving **JSON -> SQLite (`sqlite3` WAL)** storage phase *after* background sending stabilizes and *before* building AI Agent runs, Outreach Tracker threads, and RAG indexing. *(See Open Question #1 if you prefer running the SQLite migration first.)*

---

## 4. Section C — Idempotency, Pre-Claiming & Uncertain Delivery

### Campaign & Recipient State Machines

```mermaid
stateDiagram-v2
    state "Campaign Lifecycle" as CL {
        [*] --> draft: "POST /api/campaigns (manual/draft)"
        [*] --> scheduled: "POST /api/campaigns (scheduledAt)"

        draft --> queued: "POST /api/campaigns/:id/send (preflight OK)"
        scheduled --> queued: "Scheduler tick (due within misfire grace)"
        scheduled --> cancelled: "POST /api/campaigns/:id/cancel"
        scheduled --> failed: "Misfire > grace or invalid metadata"

        queued --> sending: "Delivery worker claims FIFO (claimToken)"
        queued --> cancelled: "POST /api/campaigns/:id/cancel (0 sent)"
        queued --> failed: "Startup recovery after backend crash"

        sending --> sending: "POST /api/campaigns/:id/cancel (cancelRequested=true)"
        sending --> cancelled: "Worker stops between recipients"
        sending --> completed: "sent >= 1 (partialFailure=true if failed>0 or uncertain>0)"
        sending --> failed: "sent == 0, unhandled error, or startup crash recovery"

        failed --> queued: "Explicit retry (unsent/failed recipients > 0)"
        cancelled --> queued: "Explicit retry (unsent/failed recipients > 0)"
    }

    state "Per-Recipient Lifecycle" as RL {
        [*] --> pending: "Campaign created"
        pending --> in_flight: "Worker pre-claims before SMTP"
        in_flight --> sent: "SMTP 250 OK (terminal, immutable)"
        in_flight --> failed: "Definite pre-accept error (auth/connect/render/refused)"
        in_flight --> uncertain: "Crash while in_flight OR mid-sendmail disconnect"
        failed --> in_flight: "Explicit campaign retry"
    }
```

### 1. Pre-Send Recipient Claiming (`in_flight`) & Allowed Transitions
Before opening an SMTP connection for `email_addr`:
1. Under `STORAGE_LOCK`, the worker re-reads the live campaign, verifies `campaign["claimToken"] == active_claim_token` and `not campaign.get("cancelRequested")`, and inspects the recipient's existing record in `campaign["emails"]`:
   - If `status == "sent"`: **skip** (immutable terminal success).
   - If `status == "uncertain"`: **skip** (blocked from automatic resend; requires manual review).
   - If `status == "in_flight"`: **skip / mark `uncertain`** (defensive guard; should never occur under single-worker claim ownership).
   - If unrecorded (`pending`) or `status == "failed"`: upsert `{ id, recipient: email_addr, status: "in_flight", claimedAt: now_utc_iso, attemptCount: prev + 1 }` and call `save_campaigns()`.
2. Outside `STORAGE_LOCK`, render Jinja2 template and execute `send_email_smtp()`.

### 2. The Uncertain Delivery Case (Default: No Automatic Resend)
An **uncertain delivery** occurs when SMTP may have accepted the message (`250 OK` after `DATA`), or was mid-`sendmail()`, and the result could not be confirmed on disk:
- **Case 1 — Process crash / kill while recipient is `in_flight`**:
  - The pre-claim (`status: "in_flight"`) is already persisted on disk before `send_email_smtp()` starts.
  - If the process dies before post-send `save_campaigns()` completes, `recover_interrupted_campaigns()` finds `rec["status"] == "in_flight"` on next startup and transitions it **`in_flight -> uncertain`** with:
    `"error": "Delivery outcome uncertain: backend stopped while email transmission was in flight. Check your Gmail Sent folder before retrying."`
- **Case 2 — Mid-`sendmail` connection drop after authentication**:
  - Distinguish definite pre-DATA failures (`TemplateError`, `FileNotFoundError`, TCP/DNS `OSError` on connect, `SMTPAuthenticationError` on `server.login()`, `SMTPRecipientsRefused` / `SMTPSenderRefused` before message body acceptance → `status = "failed"`) from ambiguous `SMTPServerDisconnected` / socket timeout raised *inside* `server.sendmail()` after login (`status = "uncertain"`).
- **Default Protection Rule**:
  - Recipients in `status == "uncertain"` are **never automatically resent** on campaign retries or restarts.
  - If a campaign finishes with `sent >= 1` and `uncertain > 0`, `status` becomes `"completed"` with `partialFailure = True` and `lastError` noting how many recipients require manual review; if `sent == 0` and `uncertain > 0`, `status` becomes `"failed"` with the same manual-review warning.
  - Future manual resolution (optional Phase 1B/2 endpoint, not automatic): allow the user to explicitly click `"Mark as Sent"` or `"Reset to Failed for Retry"` on an `uncertain` recipient after checking Gmail Sent mail.

### 3. Retries, Overlapping Manual/Scheduled Sends & Startup Recovery
- **Strict manual `/send` source-status guard**:
  - `POST /api/campaigns/<id>/send` accepts `status == "draft"` (and `status in ("failed", "cancelled")` when unsent `pending`/`failed` recipients remain — see Open Question #2).
  - Returns **`409 Conflict`** when `status` is `"scheduled"` (`"Cancel the schedule before sending immediately"`), `"queued"` (`"Campaign is already queued for sending"`), `"sending"` (`"Campaign is already currently sending"`), or `"completed"` (`"Campaign is already completed"`), or when all non-`sent` recipients are `"uncertain"` (`"All remaining recipients are marked uncertain and require manual review"`).
- **Zero manual vs. scheduled overlap**:
  - Both `POST /api/campaigns/<id>/send` and `run_scheduler_tick_once()` transition to `"queued"` under `STORAGE_LOCK`. Once one transitions a campaign out of `"scheduled"` or `"draft"`, the other sees the new status under `STORAGE_LOCK` and cannot double-enqueue it.
- **Startup Crash Recovery (`recover_interrupted_campaigns()`)**:
  - Invoked at startup before accepting background work (even if `DISABLE_SCHEDULER=1`):
    1. Any campaign in `status == "sending"`: converts any `in_flight` recipient to `uncertain`, recomputes `stats` (`total`, `sent`, `failed`, `uncertain`), clears `claimToken` and `cancelRequested`, and marks the campaign `status = "failed"` (`failedAt = now_utc`).
    2. Any campaign stranded in `status == "queued"` across a hard crash/power-off: transitions `queued -> failed` (`lastError = "Queued campaign was interrupted by backend shutdown before sending started."`, `0` recipients affected) rather than surprise-sending outreach hours later when the user reopens the app.

---

## 5. Section D — Cooperative Cancellation & Frontend Contract

### How `Stop Sending` Reaches the Worker
`POST /api/campaigns/<int:campaign_id>/cancel`:
1. **When `status in ("scheduled", "queued")`**:
   - Under `STORAGE_LOCK`, immediately transitions `status = "cancelled"`, `cancelledAt = now_utc`, `cancelRequested = False`, `claimToken = None`, saves `campaigns.json`, and returns `HTTP 200` (`{ success: true, status: "cancelled", cancelRequested: false, campaign }`). Because the worker re-checks `status == "queued"` under `STORAGE_LOCK` when claiming, it will never start.
2. **When `status == "sending"`**:
   - Under `STORAGE_LOCK`, sets `campaign["cancelRequested"] = True`, saves `campaigns.json`, and signals `_ACTIVE_CANCEL_EVENT.set()`.
   - Returns `HTTP 200` (`{ success: true, status: "sending", cancelRequested: true, message: "Cancellation requested; campaign will stop before sending the next recipient.", campaign }`).
   - **Why in-flight SMTP sockets are not forcibly killed**: Aborting a TCP socket mid-`sendmail()` would create an avoidable `uncertain` delivery. Instead, any currently transmitting email (~0.5–2s) finishes and records `sent`/`failed`; if the worker is in its `4–8s` throttle delay, `_ACTIVE_CANCEL_EVENT` wakes it in `<50 ms`, skips remaining recipients, and Phase 3 persists `status = "cancelled"`.
3. **When `status in ("draft", "completed", "failed", "cancelled")`**:
   - Returns `HTTP 409 Conflict`.

### Frontend Contract (Specification Only — No Frontend Edits in Phase 0)
1. **`POST /api/campaigns/<id>/send` Response**:
   - **Accepted (`HTTP 202`)**:
     ```json
     {
       "success": true,
       "accepted": true,
       "status": "queued",
       "campaign": { "id": 1765000000000, "status": "queued", "queuedAt": "2026-12-16T18:30:00Z", "...": "..." }
     }
     ```
   - **Rejected (`HTTP 400` / `404` / `409` / `500` / `503`)**: Same `{ "error": "...", "campaign"?: {...} }` JSON contract already parsed by `apiRequest()` ([frontend/services/api.js](../frontend/services/api.js)).
2. **Campaign & Recipient Payload Fields (`GET /api/campaigns`)**:
   - `campaign.status`: `'draft' | 'scheduled' | 'queued' | 'sending' | 'completed' | 'failed' | 'cancelled'`
   - `campaign.queuedAt`: `string | null` (UTC ISO-8601)
   - `campaign.cancelRequested`: `boolean`
   - `campaign.partialFailure`: `boolean` (`true` on `completed` when `stats.failed > 0 || stats.uncertain > 0`)
   - `campaign.stats`: `{ total, sent, failed, uncertain, opened, replied }` (`uncertain` defaults to `0`)
   - `campaign.emails[i].status`: `'in_flight' | 'sent' | 'failed' | 'uncertain'`
3. **Required Frontend Adjustments During Phase 1 Implementation**:
   - `useCampaigns.js`:
     - Update `hasLiveScheduledOrSending` to `c.status === 'scheduled' || c.status === 'queued' || c.status === 'sending'` so the existing 5-second passive `GET /api/campaigns` poll runs until terminal completion.
     - In `handleCreateCampaign` (`Send Now`) and `handleSendCampaign`: handle `202` (`status === 'queued' || status === 'sending'`) by updating `campaigns` immediately, displaying an `'info'` notice (`'Campaign "<name>" started in the background...'`), releasing `actionLockRef` in `finally`, and letting `shouldRefreshEmailsOnCampaignUpdate` auto-sync the `Sent` folder during polling.
   - `campaignStatus.js`, `CampaignCard.jsx`, `CampaignDetailPage.jsx`:
     - Render `Queued` campaign badge, `Sending...` (`in_flight`) and `Uncertain (Review)` (`uncertain`) recipient badges, include `stats.uncertain` in `processedCount` progress bar math, enable `Stop Sending` / `Cancel Send` when `status === 'queued'` or `'sending'`, and block `Delete` while `status === 'queued'` or `'sending'`.

---

## 6. Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| **Windows NTFS `PermissionError` during `os.replace()`** when antivirus or concurrent reader briefly holds target JSON | Could fail a per-recipient state flush | Add a bounded 3-attempt (`25–50 ms` backoff) retry around `os.replace()` in `_atomic_write_json()` ([backend/storage.py](../backend/storage.py)). |
| **Consecutive SMTP failures hammering Gmail (`0s` delay on `except`)** | Rapid failures across 100 recipients in `<2s` can trigger Gmail temporary IP/account lockouts | Apply the same interruptible throttle delay (or a `2s` error backoff) after per-recipient SMTP errors unless `cancelRequested` or `_WORKER_STOP_EVENT` is set, and abort early if `SMTPAuthenticationError` (`535`) occurs on recipient #1. |
| **Multi-process WSGI invocation (`gunicorn -w 4`)** | Second process cannot acquire `scheduler.lock` and has separate `STORAGE_LOCK` / CSRF token | Return `HTTP 503` if neither an in-process worker nor lock acquisition succeeds, and document single-process requirement until SQLite migration. |
| **Existing synchronous tests expecting `POST /send` -> `200 completed`** | `test_campaign_smoke.py` and `test_scheduled_campaigns_fe.mjs` (§9) currently assert `200` + immediate `sent == N` | Update route tests to assert `202` + `drain_delivery_queue_once()` (or worker completion helper) while keeping direct unit tests on synchronous `execute_campaign_send` / worker functions. |

---

## 7. Phased Implementation Plan & Test Matrix

### Phase 1A — Storage Hardening & Recipient Pre-Claim / Uncertain Model (Backend Core)
- **Changes**:
  - Add bounded Windows `os.replace` retry in `backend/storage.py` (and atomic temp-file writes for `gmail_credentials.json` and `email_template.txt`).
  - Add `in_flight` pre-claim, `uncertain` classification, `stats.uncertain`, `SMTPAuthenticationError` fast-fail / error backoff, and `in_flight -> uncertain` startup crash recovery in `backend/campaigns/{service,sender,scheduler}.py`.
- **Tests (`pytest`)**:
  - Pre-claim writes `in_flight` to disk *before* mocked `send_email_smtp` executes.
  - Simulated crash while recipient is `in_flight` recovers recipient to `uncertain` and campaign to `failed`.
  - Subsequent retry skips both `sent` and `uncertain` recipients, retrying only `failed`/`pending`.
  - Definite `SMTPAuthenticationError` / `SMTPRecipientsRefused` marks `failed` (not `uncertain`), while mid-`sendmail` `SMTPServerDisconnected` marks `uncertain`.

### Phase 1B — Single Delivery Worker, `queued` State & `HTTP 202` Endpoint (Backend Async)
- **Changes**:
  - Implement `CampaignDeliveryWorker` (`mailco-delivery-worker`) with `_WORKER_WAKE_EVENT`, `_ACTIVE_CANCEL_EVENT`, `_WORKER_STOP_EVENT`, and lazy start when `DISABLE_SCHEDULER=1` (`TESTING=False`).
  - Update `run_scheduler_tick_once()` to enqueue due `scheduled -> queued` campaigns and wake the worker instead of blocking inline on SMTP.
  - Update `POST /api/campaigns/<id>/send` (`202 Accepted` after sync preflight + `queued` persistence; `409` on disallowed statuses; `503` rollback on worker dispatch failure), `POST /api/campaigns/<id>/cancel` (supports `queued -> cancelled` + wakes sleeping `sending` worker), and `DELETE /api/campaigns/<id>` (`409` when `queued` or `sending`).
- **Tests (`pytest`)**:
  - Two concurrent `POST /send` campaigns serialize FIFO (`Campaign 1: sending`, `Campaign 2: queued -> sending`), never running parallel SMTP calls.
  - Long-running `sending` campaign does not cause a due `scheduled` campaign to misfire.
  - `POST /cancel` on `queued` cancels immediately (`0` sent); `POST /cancel` during `4–8s` throttle wait wakes and exits in `<200 ms`.
  - Preflight failures (`missing resume`, `bad creds`, `completed`/`scheduled` `409`) fail synchronously before `202`.
  - Simulated worker-unavailable failure rolls back `queued` and returns `503`.

### Phase 1C — Frontend Background Progress & Same-Tab `Stop Sending`
- **Changes**:
  - Update `useCampaigns.js`, `campaignStatus.js`, `CampaignCard.jsx`, and `CampaignDetailPage.jsx` for `202` background start, `'queued'` / `'in_flight'` / `'uncertain'` badges, and immediate `actionLockRef` release.
- **Tests (`Vitest` + `.mjs`)**:
  - Mounted same-tab flow: `Send Now` -> `202` (`status: 'queued'/'sending'`) -> `actionLockRef` released -> user clicks `Stop Sending` in the **same tab** -> `POST /cancel` succeeds -> 5s poll transitions to `Cancelled` and auto-refreshes `Sent` folder.
  - SSR & badge coverage for `Queued`, `Sending...`, and `Uncertain (Review)` in `test_scheduled_campaigns_fe.mjs` and `hooks_checkpoint2.test.jsx`.

---

## 8. Open Questions for Approval

1. **Persistence Timing (Option 1 vs. Option 2)**: Do you approve keeping **JSON persistence for Phase 1** (with a dedicated **SQLite `sqlite3` WAL** migration right after Phase 1 before AI agents/RAG), or would you prefer migrating to **SQLite first** before implementing the background worker?
2. **Manual Retry from `failed` / `cancelled` in UI**: Should Phase 1 also enable a **`Retry Unsent`** button on `failed` / `cancelled` campaigns (which skips `sent` and `uncertain` recipients and retries only `failed`/`pending` ones), or restrict `POST /api/campaigns/<id>/send` strictly to `draft` campaigns in Phase 1?
3. **Polling Scope Across Pages**: Should passive 5-second campaign polling remain gated strictly to `currentPage === 'campaigns'` (preserving current `App.jsx` behavior), or stay active across all pages whenever `hasLiveCampaignActivity` (`scheduled` / `queued` / `sending`) is `true` so `Inbox -> Sent` updates live without switching tabs?
4. **Stranded `queued` Campaigns After Hard Crash**: On backend restart after an unexpected crash, do you agree with marking stranded `queued` campaigns as `failed` (matching `sending -> failed` so emails never surprise-send hours later), rather than auto-draining them on boot?
