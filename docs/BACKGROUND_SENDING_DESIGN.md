# MAIL-CO Background Campaign Sending Design (`docs/BACKGROUND_SENDING_DESIGN.md`)

> **Status**: **Approved Architecture Specification** (Scheduled for Phase 2 implementation in [docs/ROADMAP.md](./ROADMAP.md); zero production code modified in Phase 0)
> **Related References**: [docs/BACKEND_ARCHITECTURE.md](./BACKEND_ARCHITECTURE.md) · [docs/STORAGE.md](./STORAGE.md) · [docs/FRONTEND_ARCHITECTURE.md](./FRONTEND_ARCHITECTURE.md) · [docs/ROADMAP.md](./ROADMAP.md)

---

## 1. Approved Architectural Decisions

1. **SQLite WAL Migration First**: Migrate persistence from `campaigns.json` / `emails.json` to **SQLite (`sqlite3` stdlib, `PRAGMA journal_mode=WAL`)** with `BEGIN IMMEDIATE` transactional claiming *before* implementing background sending.
2. **Single Shared Delivery Worker**: Use **one** persistent background delivery worker (`mailco-delivery-worker`) shared by manual `Send Now`, `Retry Unsent`, and due `scheduled` campaigns. Never spawn an uncontrolled thread per campaign, and never hold DB transactions or locks across SMTP calls or throttle sleeps.
3. **Explicit `Retry Unsent` for `failed` and `cancelled` Campaigns**: Allow users to trigger `Retry Unsent` on `failed` and `cancelled` campaigns that still have `pending` or `failed` recipients.
4. **Never Auto-Retry `sent` or `uncertain` Recipients**: Recipients pre-claimed as `in_flight` whose SMTP outcome was not committed before a crash or mid-`sendmail` disconnect become `uncertain` and require explicit manual resolution (`Mark as Sent` or explicit warning-gated `Allow Resend`).
5. **No False "Exactly-Once" Claim**: SMTP over TCP and local SQLite commits are separate non-transactional systems; **exactly-once SMTP delivery is impossible**. Pre-claiming `in_flight` + defaulting unconfirmed attempts to `uncertain` enforces **at-most-once automatic sending**, failing safe toward manual review rather than silent duplicate cold emails.
6. **Interrupted `queued` Campaigns Require Confirmation**: Campaigns stranded in `queued` across an unexpected shutdown are marked `failed` (`recoveryReason = 'interrupted_queued'`, `0` sent) on startup so they **never restart without explicit user confirmation** (`Retry Unsent`).
7. **Preserve Future Scheduled Campaigns**: Future `scheduled` campaigns (`status = 'scheduled'`) are preserved intact across the JSON -> SQLite migration and across backend restarts.
8. **Campaigns-Page Polling Boundary**: Passive 5-second frontend status polling remains strictly restricted to the **Campaigns** page (`currentPage === 'campaigns'`).

---

## 2. Worker Lifecycle & FIFO Serialization

### Two Cooperative Singletons (`mailco-campaign-scheduler` + `mailco-delivery-worker`)

Both threads live in the single Flask server process under cross-process OS descriptor lock `SchedulerFileLock` (`scheduler.lock` in [backend/campaigns/scheduler.py](../backend/campaigns/scheduler.py)):

1. **Schedule Evaluator (`mailco-campaign-scheduler`, 5s tick)**:
   - Runs when `should_start_scheduler()` is `True` (disabled when `DISABLE_SCHEDULER=1` or `config.TESTING=True`).
   - Every `5s`, runs a fast SQLite `BEGIN IMMEDIATE` check on `campaigns WHERE status = 'scheduled'`:
     - Cancels `cancel_requested = 1` rows (`scheduled -> cancelled`).
     - Marks overdue rows (`overdue > SCHEDULE_MISFIRE_GRACE_SECONDS`) or invalid schedule metadata as `failed`.
     - Enqueues due campaigns **`scheduled -> queued`** (`queued_at = now_utc`, `queue_source = 'scheduler'`) in `<2 ms` (zero SMTP I/O, eliminating head-of-line misfires!) and pulses `_WORKER_WAKE_EVENT.set()`.
2. **Delivery Worker (`mailco-delivery-worker`, event-driven)**:
   - **Single daemon thread** protected by `_WORKER_STATE_LOCK`, woken by `_WORKER_WAKE_EVENT`, and stopped via `_WORKER_STOP_EVENT`.
   - Loops while not `_WORKER_STOP_EVENT.is_set()`:
     1. Opens a short `BEGIN IMMEDIATE` SQLite transaction to claim the oldest `status = 'queued'` campaign ordered by `(queued_at ASC, id ASC)` -> sets `status = 'sending'`, `claim_token = uuid4().hex`, `started_at = now_utc`, `attempt_count = attempt_count + 1`, and commits.
     2. If no `queued` row exists, blocks cleanly on `_WORKER_WAKE_EVENT.wait(timeout=5.0)`.
     3. Processes sendable recipients (`pending` or `failed` only) one by one **outside** any database lock, opening sub-millisecond transactions only to pre-claim `in_flight` and to commit `sent` / `failed` / `uncertain` + `emails` (`sent` folder) rows.

```mermaid
flowchart LR
    HTTP["POST /api/campaigns/:id/send (or /retry)"] -->|"1. Sync preflight + BEGIN IMMEDIATE -> status='queued'"| DB[("SQLite WAL (mailco.db)")]
    SCHED["mailco-campaign-scheduler (5s tick)"] -->|"Due scheduled -> status='queued'"| DB
    HTTP -->|"2. ensure_and_wake_worker() -> HTTP 202"| WAKE(("Wake Event"))
    SCHED -->|"wake_delivery_worker()"| WAKE
    WAKE --> WORKER["Single mailco-delivery-worker"]
    WORKER -->|"3. Claim FIFO queued -> sending"| DB
    WORKER -->|"4. Per-recipient: commit in_flight -> SMTP (no DB lock) -> commit sent/failed"| SMTP["Gmail SMTP SSL (:465)"]
    CANCEL["POST /api/campaigns/:id/cancel"] -->|"queued->cancelled OR sending->cancel_requested=1 + cancel_event.set()"| DB
    CANCEL -->|"Wakes 4-8s throttle wait"| WORKER
```

### Dispatch Failure, `DISABLE_SCHEDULER=1`, Shutdown & Restart
- **Synchronous Preflight & Dispatch Rollback**:
  - `POST /api/campaigns/<id>/send` validates source status (`draft`, or `failed`/`cancelled` via `Retry Unsent`), `.env` SMTP credentials, Jinja2 template syntax, active PDF resume (when `attach_resume=1`), and `>= 1` sendable (`pending`/`failed`) recipient *before* writing `status = 'queued'`. Preflight errors return `400`/`404`/`409`/`500` synchronously.
  - If `ensure_and_wake_delivery_worker()` cannot start or verify an active local worker (e.g., rival process holds `scheduler.lock` or thread spawn fails), the route immediately rolls the campaign back to its prior status (`draft` / `failed` / `cancelled`) with `last_error = "Background delivery worker unavailable"` and returns **`HTTP 503 Service Unavailable`**.
- **When `DISABLE_SCHEDULER=1`**:
  - Periodic scheduled ticks remain off (`future scheduled` campaigns stay untouched in `scheduled`).
  - When `config.TESTING` is `False`, manual `Send Now` / `Retry Unsent` lazily starts `mailco-delivery-worker` (running startup recovery once first) to drain manual `queued` campaigns and return to idle wait. In `pytest` (`TESTING=True`), tests invoke `drain_delivery_queue_once()` deterministically or start/stop the worker explicitly.
- **Graceful Shutdown & Restart**:
  - `atexit` signals `_WORKER_STOP_EVENT`, `_ACTIVE_CANCEL_EVENT`, and `_WORKER_WAKE_EVENT`.
  - Inter-recipient throttle waits (`4–8s`, plus a `2s` backoff on non-auth SMTP errors) wait on `_WORKER_STOP_EVENT` / `_ACTIVE_CANCEL_EVENT` instead of raw `time.sleep()`, waking in `<50 ms`.
  - Any single SMTP call already in flight (~0.5–2s) finishes and commits its recipient status before `join(timeout=5.0)` returns.

---

## 3. Persistence Decision Record (SQLite WAL Approved)

| Criterion | Option 1: Extend JSON Temporarily | **Option 2: SQLite (`sqlite3` WAL) First (APPROVED)** | Option 3: PostgreSQL Now |
| :--- | :--- | :--- | :--- |
| **Effort & Dependencies** | Low initial diff, but throwaway work before Phase 3–5. | **Moderate, zero new pip packages** (Python stdlib `sqlite3`). | High (external server, driver, migrations). |
| **Crash Recovery** | Single-file `os.replace`; `campaigns.json` + `emails.json` cannot commit atomically together. | **ACID WAL recovery** across `campaigns`, `campaign_recipients`, and `emails` in one commit. | Full ACID MVCC, heavy operational footprint. |
| **Transactional Claiming** | Rewrites entire JSON (`2 × N` full-file writes/campaign); single-process `RLock` only. | **Database-level single-writer `BEGIN IMMEDIATE`** B-tree page updates in microseconds (not row-level write locks; WAL readers stay unblocked, `busy_timeout=5000`). | Row locks (`FOR UPDATE SKIP LOCKED`), overkill locally. |
| **Future AI / Outreach / RAG Fit** | Poor (O(N) full-file scans, no foreign keys). | **Strong** (relational joins for Outreach Tracker, Gmail thread matching, agent runs, FTS5/RAG metadata). | Strong for cloud SaaS, poor for zero-setup local desktop. |

---

## 4. Idempotency, Recipient Pre-Claiming & Uncertain Delivery Resolution

### Campaign & Recipient State Diagram

```mermaid
stateDiagram-v2
    state "Campaign Statuses" as CS {
        [*] --> draft: "POST /api/campaigns (draft / Send Now step 1)"
        [*] --> scheduled: "POST /api/campaigns (future scheduledAt)"

        draft --> queued: "POST /api/campaigns/:id/send (preflight OK)"
        scheduled --> queued: "Scheduler tick (due within grace)"
        scheduled --> cancelled: "POST /api/campaigns/:id/cancel"
        scheduled --> failed: "Misfire > grace or invalid metadata"

        queued --> sending: "Worker FIFO claim (BEGIN IMMEDIATE + claim_token)"
        queued --> cancelled: "POST /api/campaigns/:id/cancel (0 sent)"
        queued --> failed: "Startup recovery (interrupted_queued; requires user confirm)"

        sending --> sending: "POST /api/campaigns/:id/cancel (cancel_requested=1)"
        sending --> cancelled: "Worker stops between recipients"
        sending --> completed: "sent >= 1 (partial_failure=1 if failed>0 or uncertain>0)"
        sending --> failed: "sent == 0, preflight error, or startup crash recovery"

        failed --> queued: "Explicit user 'Retry Unsent' (pending/failed > 0)"
        cancelled --> queued: "Explicit user 'Retry Unsent' (pending/failed > 0)"
    }

    state "Recipient Statuses" as RS {
        [*] --> pending: "Inserted with campaign"
        pending --> in_flight: "Committed BEFORE send_email_smtp()"
        in_flight --> sent: "SMTP 250 OK committed (+ emails.sent row)"
        in_flight --> failed: "Definite pre-accept error (auth/connect/render/refused)"
        in_flight --> uncertain: "Process crash while in_flight OR mid-sendmail drop"
        failed --> in_flight: "Explicit campaign 'Retry Unsent'"
        uncertain --> sent: "Manual user resolution: 'Mark as Sent'"
        uncertain --> failed: "Manual user resolution: 'Allow Resend' (explicit warning)"
    }
```

### Why At-Most-Once Automatic Sending Replaces "Exactly-Once"
Because `smtplib.SMTP_SSL.sendmail()` and SQLite `COMMIT` cannot participate in a distributed two-phase commit, a power loss or `SIGKILL` occurring in the milliseconds *after* Gmail accepts `DATA` (`250 OK`) and *before* SQLite commits `status = 'sent'` leaves delivery unconfirmed:
1. **Pre-Claim**: Before calling `send_email_smtp()`, the worker commits `status = 'in_flight'`, `claimed_at = now_utc`, `attempt_count = attempt_count + 1` for that single recipient row (`WHERE is_listed_recipient = 1 AND is_valid_email = 1 AND status IN ('pending', 'failed')`). Invalid legacy recipient entries (`is_valid_email = 0`) are enforced at the SQLite `CHECK` level to stay in `('pending', 'failed')` and can never enter `in_flight` or bypass validation via manual `Allow Resend`.
2. **Definite Failure vs. Uncertain Outcome**:
   - Template render errors, missing attachment files, DNS/TCP connect errors, `SMTPAuthenticationError` (`535` — which also aborts remaining recipients immediately to avoid Gmail account lockouts), and `SMTPRecipientsRefused` / `SMTPSenderRefused` commit **`in_flight -> failed`**.
   - An unexpected `SMTPServerDisconnected` / socket timeout *after* `login()` inside `sendmail()`, or a backend crash leaving a row in `in_flight` at next startup, commits **`in_flight -> uncertain`**.
3. **Strict Retry Exclusion**: `Retry Unsent` selects strictly `WHERE status IN ('pending', 'failed')`. Rows in `sent` and `uncertain` are **never** automatically retried.

### User Resolution Workflow for `uncertain` Recipients
In `CampaignDetailPage`, any recipient with `status === 'uncertain'` displays an amber **`Uncertain (Review)`** badge, diagnostic context, and two explicit resolution controls backed by `POST /api/campaigns/<int:campaign_id>/recipients/resolve` (`{ email, action: "mark_sent" | "allow_resend" }`):
1. **`Mark as Sent`** *(safe no-send confirmation after user checks Gmail Sent mail / `Sync Emails`)*:
   - Atomically transitions recipient `uncertain -> sent` (`resolved_at = now_utc`, `resolution = 'manual_mark_sent'`), updates campaign `stats` (`sent + 1`, `uncertain - 1`), and—if all recipients are now accounted for with `sent >= 1` and `failed == 0`—clears `partialFailure` / updates campaign status if appropriate.
2. **`Allow Resend`** *(explicit duplicate-risk warning required)*:
   - Prompts: *"Delivery to `<email>` could not be confirmed after an interrupted send and the message may have already arrived. Allowing resend will include `<email>` the next time you click Retry Unsent and may send a duplicate email. Proceed?"*
   - On confirmation, transitions recipient `uncertain -> failed` (`last_error = "Marked for retry by user after uncertain delivery"`, `resolution = 'manual_allow_resend'`) so the user can then trigger `Retry Unsent`.

### Startup Crash Recovery Rules (`recover_interrupted_campaigns()`)
Executed once at process startup (under `BEGIN IMMEDIATE` before scheduler or worker threads accept jobs):
- **`status = 'sending'` campaigns**:
  - Converts all `in_flight` recipients to `uncertain`, recomputes `stats`, clears `claim_token` and `cancel_requested`, and marks the campaign `status = 'failed'` (`recovery_reason = 'interrupted_sending'`).
- **`status = 'queued'` campaigns**:
  - Marks the campaign `status = 'failed'` (`recovery_reason = 'interrupted_queued'`, `last_error = "Queued send was interrupted before delivery started. Click Retry Unsent to confirm restarting."`). Requires explicit user confirmation (`Retry Unsent`) before restarting.
- **`status = 'scheduled'` campaigns**:
  - **Untouched** — future scheduled campaigns stay `scheduled` and execute normally when due (misfire window `SCHEDULE_MISFIRE_GRACE_SECONDS` applies as today).

---

## 5. Cooperative Cancellation & Frontend Contract

### Backend API Contracts
1. **`POST /api/campaigns/<int:campaign_id>/send`** (initial send from `draft`, or explicit `Retry Unsent` from `failed` / `cancelled` when `pending + failed > 0`):
   - **Success (`HTTP 202 Accepted`)**: `{ "success": true, "accepted": true, "status": "queued", "campaign": { ... } }`
   - **Conflict (`HTTP 409`)**: Returned when campaign is `scheduled`, `queued`, `sending`, `completed`, or has `0` sendable (`pending`/`failed`) recipients (e.g., only `uncertain` recipients remain — message instructs user to resolve `uncertain` recipients first).
   - **Preflight / Worker Errors**: `400` / `404` / `500` / `503` synchronously before returning.
2. **`POST /api/campaigns/<int:campaign_id>/cancel`**:
   - `scheduled` or `queued` -> immediate `status = 'cancelled'` (`HTTP 200`, `cancelRequested: false`, `0` new emails sent).
   - `sending` -> sets `cancel_requested = 1` and pulses `_ACTIVE_CANCEL_EVENT.set()` (`HTTP 200`, `status: 'sending'`, `cancelRequested: true`), waking any inter-recipient sleep in `<50 ms` without killing an active SMTP socket mid-message.
3. **`POST /api/campaigns/<int:campaign_id>/recipients/resolve`**:
   - Resolves an `uncertain` recipient via `action = "mark_sent"` or `"allow_resend"` (`HTTP 200` with updated `campaign`; `409` if campaign is actively `queued`/`sending` or recipient is not `uncertain`).
4. **`DELETE /api/campaigns/<int:campaign_id>`**:
   - Returns `HTTP 409` while `status` is `queued` or `sending`.

### Frontend Contract (Campaigns-Page Polling Preserved)
- **Polling boundary unchanged**: `isPollingEnabled` in `frontend/App.jsx` stays `currentPage === 'campaigns'`, and `hasLiveScheduledOrSending` in `useCampaigns.js` becomes `c.status === 'scheduled' || c.status === 'queued' || c.status === 'sending'`.
- **Same-tab `Stop Sending`**: `handleCreateCampaign` (`Send Now`) and `handleSendCampaign` (`Send Campaign` / `Retry Unsent`) release `actionLockRef` immediately when `POST /send` returns `202`, leaving `Stop Sending` clickable in the same tab while the 5-second Campaigns-page poll updates progress bars, recipient badges (`Pending`, `Sending...`, `Sent`, `Failed`, `Uncertain (Review)`), and Sent-folder email sync (`shouldRefreshEmailsOnCampaignUpdate`).
- **Interrupted `queued` confirmation**: Clicking `Retry Unsent` prompts confirmation (`"Restart sending unsent recipients for '<name>'? Previously sent and uncertain recipients will not be emailed."`).

---

## 6. Risks & Implementation Phasing

- **SQLite migration safety**: Mitigated by mandatory pre-migration timestamped backups of `campaigns.json` and `emails.json`, row-count & field-hash verification, preservation of `scheduled` campaigns, and keeping untouched JSON backups for rollback (detailed step-by-step in [docs/ROADMAP.md §Phase 2](./ROADMAP.md#phase-2--sqlite-migration--reliable-background-sending)).
- **SMTP rate & auth protection**: `SMTPAuthenticationError` (`535`) aborts remaining recipients immediately instead of failing 100 logins in a row, and transient per-recipient errors apply a `2s` interruptible backoff.
- **Route-map snapshot test (`tests/test_route_map.py`)**: Adding `POST /api/campaigns/<int:campaign_id>/recipients/resolve` in Phase 2 must update `EXPECTED_ROUTES` intentionally in the same commit.
