# MAIL-CO Engineering Roadmap (`docs/ROADMAP.md`)

> **Current Milestone**: **Phase 1 Complete — Steps 1.1, 1.2, 1.3 & 1.4 Verified** (Phase 0 complete; Step 1.1 Email Header, Template & Attachment Security, Step 1.2 Credential, OAuth & Atomic Persistence Security, Step 1.3 Upload Security, Payload Validation & API Hardening, and Step 1.4 Frontend Lifecycle, Concurrency & State Management Hardening completed).

---

## Roadmap Overview (Phases 0–8)

```mermaid
flowchart LR
    P0["Phase 0: Architecture & Docs (DONE)"] --> P1["Phase 1: Security Hardening"]
    P1 --> P2["Phase 2: SQLite WAL & Background Sending"]
    P2 --> P3["Phase 3: Gmail Integration & Real Analytics"]
    P3 --> P4["Phase 4: Recipient & Template Intelligence"]
    P4 --> P5["Phase 5: Company Outreach Tracker"]
    P5 --> P6["Phase 6: Deliverability Intelligence"]
    P6 --> P7["Phase 7: AI Recruiter Discovery Agents"]
    P7 --> P8["Phase 8: RAG & Multi-Agent Orchestration"]
```

| Phase | Scope Summary | Primary Artifacts / Prerequisites |
| :--- | :--- | :--- |
| **Phase 0 — Architecture & Documentation** *(Completed)* | Modularized React frontend (`frontend/`), hardened `useCampaigns` `StrictMode` & locking, pinned 24 backend + 35 frontend test groups, audited all source files, and authored full architecture/API/storage/security/background-send docs. | [FRONTEND_ARCHITECTURE.md](./FRONTEND_ARCHITECTURE.md), [BACKEND_ARCHITECTURE.md](./BACKEND_ARCHITECTURE.md), [API_REFERENCE.md](./API_REFERENCE.md), [STORAGE.md](./STORAGE.md), [SECURITY.md](./SECURITY.md), [BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md) |
| **Phase 1 — Security** | Resolve all High/Medium security & lifecycle findings (`P1-01`..`P1-11`): SMTP header injection parity, locked atomic `0o600` OAuth credential writes, `FRONTEND_URL` allowlist & OAuth state cap, sanitized error messages, ephemeral CSV/XLSX upload handling, `realpath` containment, input bounds, rate limits, security headers, and frontend mount/lock guards. | Detailed plan below & [docs/SECURITY.md](./SECURITY.md) |
| **Phase 2 — SQLite & Reliable Background Sending** | Migrate `campaigns.json` & `emails.json` to SQLite (`sqlite3` WAL) with verified backup/import/rollback, implement the single shared `mailco-delivery-worker`, `queued`/`in_flight`/`uncertain` state machines, `Retry Unsent`, manual `uncertain` resolution, and same-tab `Stop Sending`. | Detailed plan below & [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md) |
| **Phase 3 — Gmail Integration & Real Analytics** | Persist outbound RFC 5322 `Message-ID` / Gmail `threadId` mapping, match inbound replies accurately by thread/recipient rather than template subject prefix alone, implement cursor-based incremental Gmail sync (`historyId` / pagination beyond 50 messages), and compute real `stats.replied` / `replyRate` analytics. | Requires Phase 2 SQLite relational tables (`campaigns`, `campaign_recipients`, `emails`). |
| **Phase 4 — Recipient & Template Intelligence** | User profile configuration (replacing hardcoded sender/skills/interests defaults), live per-recipient template preview & missing-variable warnings, custom CSV column mapping UI, duplicate-across-campaigns detection, and reusable multi-template library. | Builds on Phase 2 SQLite + `templates_engine.py`. |
| **Phase 5 — Company Outreach Tracker** | Relational company & contact CRM pipeline (`Not Contacted`, `Queued`, `Contacted`, `Follow-Up Due`, `Replied`, `Interviewing`, `Closed`), per-company outreach history, follow-up reminders, and notes linked to campaigns and Gmail threads. | Builds on Phase 2–3 SQLite schema & thread tracking. |
| **Phase 6 — Deliverability Intelligence** | Domain DNS preflight diagnostics (`SPF`, `DKIM`, `DMARC`, `MX` syntax/lookup checks), bounce message detection from Gmail inbox sync, daily/hourly Gmail quota guardrails, adaptive batch breaks (`BATCH_SIZE`/`BATCH_BREAK_SECONDS`), and spam-trigger copy linting. | Builds on Phase 2 delivery worker & Phase 3 Gmail sync. |
| **Phase 7 — AI Recruiter Discovery Agents** | Opt-in, user-approved agent workflows for discovering relevant engineering/recruiting contacts and public role metadata, strict citation/provenance tracking, email format verification, and human-in-the-loop import staging (never auto-sending without user confirmation). | Builds on Phase 4–5 contact & company tables. |
| **Phase 8 — RAG & Multi-Agent Orchestration** | Local PDF resume & portfolio parsing/chunking + SQLite vector/FTS5 retrieval so drafting agents tailor outreach paragraphs to target company/role context, coordinated by durable multi-agent review (grounding check, tone/deliverability check, human approval queue). | Builds on Phase 2 SQLite + Phase 4–7 intelligence layers. |

---

## Phase 1 — Security & Lifecycle Hardening

> **Reference**: [docs/SECURITY.md §4](./SECURITY.md#4-priority-ordered-phase-1-fix-list) and [docs/FRONTEND_ARCHITECTURE.md §11](./FRONTEND_ARCHITECTURE.md#read-only-frontend-readability--maintainability-audit).

### Step 1.1 — Outbound Header & Attachment Sanitization (`P1-01`, `P1-06`) — **COMPLETED**
- **Implemented**:
  - Centralized header/address/template/attachment validator and `EmailMessage(policy=email.policy.SMTP)` builder in [backend/email_security.py](../backend/email_security.py), wired across [backend/mailer.py](../backend/mailer.py), `POST /api/email/send`, `POST /api/compose/send`, `POST /api/compose/upload`, `POST /api/campaigns`, `POST /api/campaigns/<id>/send`, and scheduled sends (`execute_campaign_send`).
  - Enforced `email.utils.formataddr` `From` construction (preserving Unicode names & commas), strict CR/LF/NUL/control-char rejection without silent stripping, single-AST boundary-sentinel Jinja2 Subject/body rendering (preserving `{% set %}`/`{% macro %}` scoping while blocking `\n\n` breakouts), RFC 2231 Unicode attachment filenames, `O_EXCL` collision-safe Unicode uploads (`compose_<12hex>__<name>`), `realpath` + `commonpath` + `fstat`/`samestat` TOCTOU-hardened containment, Windows device-name/`\\.\` guards, allowlisted extensions (`10 MB` per file / `15 MB` total / `5` files max, shared with `POST /api/resume/upload`), per-recipient campaign failure + continuation, and sanitized `500` delivery errors.
- **Verified Tests ([tests/test_phase1_step1_1_email_security.py](../tests/test_phase1_step1_1_email_security.py) & [tests/test_phase_a_security.py](../tests/test_phase_a_security.py))**:
  - Covered CR/LF/NUL/multi-address injection across all 4 sending paths, `{% set %}` Jinja compatibility, Unicode names/subjects/bodies/RFC 2231 attachments, missing/oversized/disallowed/out-of-folder/symlink-escaped/TOCTOU-swapped/Windows-device attachments, rejected campaign recipient stats & retry idempotency, and SMTP error redaction.

### Step 1.2 — Credential, OAuth & Atomic Persistence Security (`P1-02`, `P1-03`, `P1-04` OAuth/Template, `P1-07`, `P1-11`) — **COMPLETED**
- **Implemented**:
  - Unified crash-safe atomic file writer (`atomic_write_bytes` / `atomic_write_text` in [backend/storage.py](../backend/storage.py)) reused across `campaigns.json`, `emails.json`, `gmail_credentials.json`, and `email_template.txt` (sibling `.mailco-tmp-*.tmp` temp file, explicit UTF-8 binary write without OS newline translation, `flush()` + `os.fsync()`, bounded Windows `PermissionError` retry on `os.replace()`, POSIX `0o600` credential permissions + directory `fsync`, `finally` temp cleanup preserving previous valid files on failure, and restricted startup `cleanup_stale_temp_files()` in [app.py](../app.py) targeting only inactive MAIL-CO temp files older than 10 minutes).
  - Shared `CREDENTIALS_LOCK` in [backend/gmail_service.py](../backend/gmail_service.py) with bounded `10s` acquisition timeout, fail-fast `LockOrderingError` if `STORAGE_LOCK` is held, double-checked disk re-read on refresh so concurrent callers perform at most one HTTP refresh (`10s` `_BoundedTimeoutRequest`) and never overwrite fresh OAuth callback tokens, and `TEMPLATE_LOCK` atomic template persistence in [backend/routes/templates.py](../backend/routes/templates.py).
  - Hardened OAuth flow in [backend/routes/gmail.py](../backend/routes/gmail.py) & [backend/security.py](../backend/security.py): `Origin`/`Referer` validation (`403`) on `GET /api/gmail/auth`, fixed server-side `config.GMAIL_REDIRECT_URI`, `secrets.compare_digest` single-use PKCE state consumption (`600s` TTL), `32`-state pending capacity (`429` after purging expired entries, never evicting valid states), `error=access_denied` & granted-scope verification (`verify_granted_oauth_scopes`), `FRONTEND_URL` validation against `ALLOWED_ORIGINS` (exact `targetOrigin` in `postMessage`, never `"*"`), `Cache-Control: no-store` + `Referrer-Policy: no-referrer`, and `OAuthCallbackAccessLogFilter` + category-only OAuth exception logging (`classify_oauth_exception`).
- **Verified Tests ([tests/test_phase1_step1_2_oauth_atomic_security.py](../tests/test_phase1_step1_2_oauth_atomic_security.py))**:
  - Covered atomic bytes/UTF-8 writes, POSIX `0o600` enforcement, failed/interrupted swap preservation, Windows `PermissionError` retry, restricted stale-temp sweep safety, 8-thread barrier single-flight credential refresh, callback-vs-refresh race safety, lock-ordering & timeout protection, invalid/expired/reused OAuth states, `32`-slot capacity (`429` without eviction), `/api/gmail/auth` `Origin` checks, unapproved `FRONTEND_URL` fallback, `access_denied` & scope mismatch rejection, PKCE round-trip, sentinel secret redaction across app/Werkzeug logs & HTTP responses, and atomic template saves.

### Step 1.3 — Upload Security, Payload Validation & API Hardening (`P1-04`, `P1-05`, `P1-07`, `P1-08`, `P1-09`, `P1-10`) — **COMPLETED**
- **Implemented**:
  - Ephemeral, 100% in-memory (`_BoundedBytesIO` `stream_factory`) `.csv` and `.xlsx` recipient upload processing in [backend/recipients.py](../backend/recipients.py) and [backend/routes/recipients.py](../backend/routes/recipients.py) (zero files written to `uploads/` or OS temp dirs; legacy `.xls` rejected with clear rename guidance for `.xlsx`-as-`.xls`; `5 MB` stream-bounded file cap returning `413` even without `Content-Length` or over raw chunked sockets; actual-decompression XLSX ZIP inspection enforcing `<= 64` members, `<= 25 MB` uncompressed bytes, `<= 100:1` ratio, forged-size rejection, `<!DOCTYPE`/`<!ENTITY` XML entity-expansion blocking, `<= 350,000` `<c>` cells, and `<= 50,000` `<si>` shared strings before `openpyxl`; `WorkSheetParser` XML streaming ignoring fake `<dimension>`; `<= 5,000` non-blank data rows, `<= 64` columns, `<= 2,000`-char cells; additive row breakdown counts and `> 2,000` campaign-limit guidance; client-side UX pre-checks in [frontend/pages/CampaignCreationPage.jsx](../frontend/pages/CampaignCreationPage.jsx)).
  - Thread-safe, memory-bounded sliding-window endpoint rate limiter in [backend/rate_limit.py](../backend/rate_limit.py) (monotonic injectable clock, `4,096`-key LRU + expired-bucket sweep, keyed strictly on `request.remote_addr`, executed after `Host`/`Origin`/CSRF checks and before body reads/storage locks, returning `429` + integer `Retry-After`, leaving 5s campaign polling, inbox listing, star/read toggles, and background scheduler runs unthrottled; `Retry-After` display & zero auto-retry in [frontend/services/api.js](../frontend/services/api.js)) plus centralized HTTP security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, sensitive `Cache-Control: no-store`, and `Referrer-Policy: no-referrer` on `/api/session` & `/api/gmail/callback`) and sanitized JSON `404`/`405`/`413`/`500` handlers in [backend/security.py](../backend/security.py).
  - Centralized stdlib-only payload validation in [backend/payload_validation.py](../backend/payload_validation.py) (iterative JSON bracket-depth pre-check + non-recursive `_validate_json_tree`, duplicate-JSON-key rejection, `413` size, `415` media type, non-echoing `400` errors before `STORAGE_LOCK` acquisition, `365`-day new-campaign schedule horizon, non-echoing timestamp/timezone errors in [backend/helpers.py](../backend/helpers.py), sanitized scheduler `lastError` in [backend/campaigns/scheduler.py](../backend/campaigns/scheduler.py), and full read/send backward compatibility for pre-existing saved campaigns).
  - Hardened Jinja2 template AST and runtime bounds in [backend/templates_engine.py](../backend/templates_engine.py) (`64 KB` UTF-8 source, `<= 1,500` AST nodes, `<= 3` nested `{% for %}` loops, banned `include`/`import`/`from`/`extends`, bounded `range <= 1,000`, intercepted `+`/`*`/`**`/`%` operators, bounded `center`/`indent`/`wordwrap`/`truncate`/`format`/`replace` filters and `str` padding/format/replace methods, and `100 KB` UTF-8 rendered output cap).
- **Verified Tests ([tests/test_phase1_step1_3_upload_payload_security.py](../tests/test_phase1_step1_3_upload_payload_security.py), [tests/test_phase1_step1_3_followup.py](../tests/test_phase1_step1_3_followup.py), [tests/frontend/test_api_service.mjs](../tests/frontend/test_api_service.mjs) & [tests/frontend/app_integration.test.jsx](../tests/frontend/app_integration.test.jsx))**:
  - Covered rate-limiter concurrency (32 threads behind a barrier x 20 loops), window expiration, `4,096`/LRU bounds, `remote_addr`-only keying, cross-origin non-consumption, unthrottled polling/toggles, pre-parse `429` ordering, scheduler isolation, frontend `429` `Retry-After` without auto-retry, global headers across `200`/`400`/`403`/`404`/`405`/`413`/`429`/`500` & real Werkzeug server, raw-socket chunked upload bounding, zero-tempfile multipart upload, iterative deep-JSON & duplicate-key rejection, XLSX forged ZIP sizes, `<!DOCTYPE`/`<!ENTITY` billion-laughs & cell-count bombs, hostile template filter/method/`%`/AST/loop amplification, shipped template & macro compatibility, legacy campaign read/send compatibility, and non-echoing error/scheduler redaction.

### Step 1.4 — Frontend Lifecycle, Concurrency & State Management Hardening — **COMPLETED**
- **Implemented**:
  - Added monotonic `lifecycleGenRef` protection, token-owned synchronous `useRef` mutation locks, and bounded single-flight + trailing read reconciliation across [frontend/hooks/useCompose.js](../frontend/hooks/useCompose.js), [frontend/hooks/useResume.js](../frontend/hooks/useResume.js), [frontend/hooks/useGmail.js](../frontend/hooks/useGmail.js), and [frontend/hooks/useEmails.js](../frontend/hooks/useEmails.js) (synchronous draft snapshot & revision counter in `useCompose` preserving newer edits and preventing duplicate sends/auto-retries; serialized upload/delete + `readEpochRef` stale-GET discard in `useResume`; OAuth initiation & sync locks + read-only reconciliation in `useGmail`; per-email field-isolated `read`/`starred` ownership, rollback isolation, `selectedEmail` sync, and Map cleanup in `useEmails`).
  - Hardened stateful pages: [frontend/pages/CampaignCreationPage.jsx](../frontend/pages/CampaignCreationPage.jsx) (synchronous `recipientsSnapshotRef` merging uploads into latest manual edits, upload/submit locks, mid-upload submit prevention, post-unmount silence), [frontend/pages/TemplatePage.jsx](../frontend/pages/TemplatePage.jsx) (`draftRevisionRef` + `persistedRevisionRef` + `lastPersistedContent` tracking, synchronous save lock, `AbortController` load cleanup, backend-verified `{{ name }}` / `{{ company }}` / `{{ resume_attached }}` legend), and [frontend/pages/AnalyticsPage.jsx](../frontend/pages/AnalyticsPage.jsx) (loading/error/unavailable `'—'` vs. genuine numeric `0` distinction, `Retry` action, `AbortController` cleanup, safe `campaign.stats` / `createdAt` fallbacks).
  - Hardened CSRF session coordination in [frontend/services/api.js](../frontend/services/api.js): coalesced concurrent `/api/session` refreshes (`inflightSessionPromise`), token-generation tracking (`cachedCsrfGeneration`) reusing already-rotated tokens on delayed `403`s, CSRF-vs-origin `403` discrimination, `isAbortError` helper, and `AbortSignal` checks before retry without leaking caller signals to `/api/session`.
- **Verified Tests ([tests/frontend/step1_4_lifecycle_concurrency.test.jsx](../tests/frontend/step1_4_lifecycle_concurrency.test.jsx) & [tests/frontend/test_api_service.mjs](../tests/frontend/test_api_service.mjs))**:
  - `16` deterministic mounted `StrictMode` & deferred-promise tests + coalesced/stale-generation/abort CSRF unit tests in `test_api_service.mjs`, all demonstrated fail-first on `74b025f` and passing alongside all existing frontend & backend suites.

---

## Phase 2 — SQLite Migration & Reliable Background Sending

> **Approved Design Reference**: [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md).

### Step 2.1 — SQLite WAL Schema & Repository Layer (`backend/db.py`)
- **Implementation**:
  - Create stdlib `sqlite3` connection manager (`config.DATABASE_FILE = "mailco.db"`) configuring `PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;`.
  - Define normalized tables (`schema_migrations`, `campaigns`, `campaign_recipients`, `emails`) supporting all existing campaign/email fields plus `queued` campaign status (`queued_at`, `queue_source`, `recovery_reason`) and `in_flight` / `uncertain` recipient states (`claimed_at`, `attempt_count`, `resolved_at`, `resolution`).
  - Redirect `DATABASE_FILE` into `tmp_path` in `tests/conftest.py`.
- **Tests (`tests/test_sqlite_storage.py`)**:
  - WAL mode, foreign keys, and `BEGIN IMMEDIATE` atomic multi-table commits/rollbacks verified across concurrent threads.

### Step 2.2 — Safe JSON-to-SQLite Migration (Backup, Verified Import, Scheduled Preservation & Rollback)
- **Implementation**:
  1. **Mandatory Pre-Migration Backup First**: Before creating or importing into `mailco.db`, if `campaigns.json` or `emails.json` exists and migration marker `json_v1_imported` is absent, copy existing JSON files verbatim into timestamped read-only backups (`backups/pre_sqlite_<UTC_YYYYMMDDTHHMMSSZ>/campaigns.json` and `emails.json`, gitignored) and verify SHA-256 checksums match the originals. **Never delete or truncate the original `.json` files.**
  2. **One-Time Transactional Import & Post-Import Verification**: Inside a single `BEGIN IMMEDIATE` SQLite transaction, import all campaigns, structured recipients, delivery logs (`campaign["emails"]`), and mailbox records (`inbox`, `sent`, `drafts`). Before `COMMIT`, run automated parity assertions verifying:
     - Total campaign count and exact campaign IDs match `campaigns.json`.
     - **Future `scheduled` campaigns are preserved verbatim** (`status = 'scheduled'`, `scheduledAt` UTC ISO, `scheduledTimezone`, `attachResume`, and all recipient metadata).
     - Any campaign stranded in `'sending'` inside the legacy JSON file is safely imported via recovery rules (`status = 'failed'`, preserving `'sent'` recipient logs).
     - Per-campaign `stats.total`, `stats.sent`, `stats.failed` and total `inbox`/`sent`/`drafts` email counts match.
     - Record `json_v1_imported` in `schema_migrations` so subsequent startups are a fast no-op. If any verification check fails, `ROLLBACK` completely and abort startup with a clear diagnostic error leaving JSON files untouched.
  3. **Explicit Rollback Path**: Keep original `campaigns.json` / `emails.json` + `backups/pre_sqlite_<timestamp>/` intact on disk, and provide a CLI utility (`python -m backend.migrate --export-json` / `MAILCO_STORAGE_BACKEND=json` emergency fallback during the Phase 2 rollout window) so rolling back to pre-Phase-2 code or re-running import from backup requires zero manual data reconstruction.
- **Tests (`tests/test_json_to_sqlite_migration.py`)**:
  - Populated `campaigns.json` (containing `draft`, future `scheduled` with `Asia/Kolkata`, `completed` partial-failure, `cancelled`, and stranded `sending` campaigns) + `emails.json` (`inbox`, `sent`, `drafts`) creates verified SHA-256 backups, imports 100% of records, preserves future `scheduled` campaigns so `run_scheduler_tick_once()` still fires them on time, is idempotent on second boot, and rolls back cleanly leaving `mailco.db` uncommitted on simulated corrupt input.

### Step 2.3 — Recipient Pre-Claim (`in_flight`), `uncertain` Classification & Manual Resolution
- **Implementation**:
  - Commit `status = 'in_flight'` per recipient before `send_email_smtp()`, commit `sent` (+ `emails` `sent` row in the **same** SQLite transaction) on `250 OK`, commit `failed` on definite pre-accept errors (aborting early on `SMTPAuthenticationError`), and commit `uncertain` on mid-`sendmail` disconnects or startup recovery of `in_flight` rows.
  - Add `POST /api/campaigns/<int:campaign_id>/recipients/resolve` (`mark_sent` | `allow_resend`) and update `tests/test_route_map.py`.
- **Tests (`tests/test_uncertain_delivery.py`)**:
  - Crash/abort while recipient is `in_flight` recovers recipient to `uncertain` and campaign to `failed`.
  - `Retry Unsent` skips **both** `sent` and `uncertain` recipients (at-most-once automatic sending).
  - `mark_sent` transitions `uncertain -> sent` without SMTP calls; `allow_resend` transitions `uncertain -> failed` so a subsequent `Retry Unsent` sends only that recipient.

### Step 2.4 — Single Delivery Worker, `HTTP 202` `/send`, `Retry Unsent` & Interruptible Cancel
- **Implementation**:
  - Implement singleton `mailco-delivery-worker` (`_WORKER_WAKE_EVENT`, `_ACTIVE_CANCEL_EVENT`, `_WORKER_STOP_EVENT`), decouple `run_scheduler_tick_once()` (`scheduled -> queued` + wake), run `recover_interrupted_campaigns()` unconditionally on startup (marking interrupted `queued` campaigns `failed` with `recovery_reason = 'interrupted_queued'` so user confirmation is required), and return `HTTP 202 Accepted` from `POST /api/campaigns/<id>/send` (`503` rollback if worker unavailable).
- **Tests (`tests/test_background_worker.py`)**:
  - Manual + scheduled campaigns share the single worker FIFO with zero parallel SMTP calls and zero head-of-line misfires.
  - Interrupted `queued` campaign does **not** auto-send on restart until `POST /campaigns/<id>/send` (`Retry Unsent`) is called.
  - `POST /cancel` on `queued` cancels immediately (`0` sent); `POST /cancel` during throttle sleep wakes in `<200 ms`.

### Step 2.5 — Frontend Background Progress, `Retry Unsent`, `Uncertain` UI & Same-Tab `Stop Sending`
- **Implementation**:
  - Update `useCampaigns.js`, `campaignStatus.js`, `CampaignCard.jsx`, and `CampaignDetailPage.jsx` for `HTTP 202`, `Queued` / `Sending...` / `Uncertain (Review)` badges, per-recipient `Mark as Sent` & warning-gated `Allow Resend` buttons, `Retry Unsent` confirmation on `failed`/`cancelled` campaigns, and Campaigns-page-only 5s polling.
- **Tests (`hooks_checkpoint2.test.jsx`, `app_integration.test.jsx`, `test_scheduled_campaigns_fe.mjs`)**:
  - Mounted same-tab test: `Send Now` -> `202` -> lock released -> user clicks `Stop Sending` in the same tab -> cooperative stop & Sent-folder sync verified; `Uncertain (Review)` resolution actions & `Retry Unsent` verified; polling verified inactive outside `currentPage === 'campaigns'`.
