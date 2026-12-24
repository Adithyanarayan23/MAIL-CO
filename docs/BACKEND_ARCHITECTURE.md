# MAIL-CO Backend Architecture (`docs/BACKEND_ARCHITECTURE.md`)

> **Scope Notice**: Documents the **currently implemented** Python/Flask backend ([app.py](../app.py) and [backend/](../backend/)), citing the exact source file and function for every claim. In **Phase 2, Step 2.1**, the SQLite WAL database foundation ([backend/db.py](../backend/db.py) and [backend/db_schema.py](../backend/db_schema.py)) is implemented and verified in isolation while active runtime routes continue operating on JSON persistence until Step 2.2 cutover (see [docs/STORAGE.md](./STORAGE.md), [docs/SECURITY.md](./SECURITY.md), [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md), and [docs/ROADMAP.md](./ROADMAP.md)).

---

## 01. Architecture Overview & Dependency Graph

MAIL-CO's backend is a single-process local Flask `3.1.2` REST server bound to `127.0.0.1:5001` (`app.py`, lines 16–19). During local development, the Vite dev server (`localhost:3000` in [vite.config.js](../vite.config.js)) proxies `/api/*` requests to `http://localhost:5001`.

### Layered Module Structure

```mermaid
flowchart TD
    ENTRY["app.py (CLI / __main__ entry + start_campaign_scheduler)"] --> FACTORY["backend/__init__.py (create_app)"]
    ENTRY --> SCHED["backend/campaigns/scheduler.py (daemon 5s scheduler)"]

    FACTORY --> SEC["backend/security.py (before_app_request Host/Origin/CSRF + /api/session)"]
    FACTORY --> ROUTES["backend/routes/{campaigns,compose,emails,gmail,health,recipients,resume,templates}.py"]

    ROUTES --> SENDER["backend/campaigns/sender.py (execute_campaign_send)"]
    ROUTES --> SVC["backend/campaigns/service.py (recipient logs & stats)"]
    SCHED --> SENDER
    SCHED --> SVC
    SENDER --> SVC

    ROUTES --> GMAIL["backend/gmail_service.py (PKCE state + Gmail v1 client)"]
    ROUTES --> TPL["backend/templates_engine.py (SandboxedEnvironment)"]
    ROUTES --> REC["backend/recipients.py (alias mapping + dedup)"]
    ROUTES --> RES["backend/resume.py (single active PDF)"]
    SENDER --> TPL
    SENDER --> REC
    SENDER --> RES
    SENDER --> MAILER["backend/mailer.py (SMTP_SSL :465)"]

    ROUTES --> STORE["backend/storage.py (STORAGE_LOCK + _atomic_write_json)"]
    SCHED --> STORE
    SENDER --> STORE

    SEC --> CFG["backend/config.py + backend/helpers.py"]
    STORE --> CFG
    MAILER --> CFG
    GMAIL --> CFG
    TPL --> CFG
    REC --> CFG
    RES --> CFG
```

---

## 02. Application Factory, Startup & Configuration

1. **Side-Effect-Free App Factory (`create_app` in `backend/__init__.py:28-48`)**:
   - Instantiates `Flask("app", root_path=str(PROJECT_ROOT))` so static/root resolution matches the repository root.
   - Enforces `app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024` (`16 MB`, converted to JSON `413` by `request_entity_too_large()` in `backend/security.py:94-97`).
   - Configures `flask_cors.CORS` (`backend/__init__.py:32-36`) scoped to `r"/api/*"` with `origins=ALLOWED_ORIGINS` and `allow_headers=["Content-Type", "X-MailCo-Token"]`.
   - Ensures runtime folders `UPLOAD_FOLDER` (`uploads/`), `RESUME_FOLDER` (`resumes/`), and `DRAFTS_FOLDER` (`drafts/`) exist (`os.makedirs(..., exist_ok=True)`).
   - Registers 9 blueprints: `security`, `health`, `compose`, `campaigns`, `recipients`, `templates`, `resume`, `gmail`, and `emails`.
2. **Process Startup (`app.py:8-19`)**:
   - Builds `app = create_app()` at import time.
   - Starts the daemon scheduler (`start_campaign_scheduler(debug_mode=...)`) either when invoked via `python app.py` (`__name__ == "__main__"`, binding `127.0.0.1:5001`) or when `FLASK_RUN_FROM_CLI=true` / `AUTO_START_SCHEDULER=1` (`flask --app app run`).
   - When Flask's debug reloader is active, `should_start_scheduler()` (`backend/campaigns/scheduler.py:302-318`) checks `os.environ.get("WERKZEUG_RUN_MAIN") == "true"` so the parent file-watcher process never acquires `scheduler.lock`.
3. **Dynamic Runtime Configuration (`backend/config.py:26-112`)**:
   - `_get_smtp_credentials()` (`config.py:26-70`) and `_get_misfire_grace_seconds()` (`config.py:100-111`) compare module globals against import-time snapshots (`_IMPORT_TIME_*`): if a test monkeypatched `config.SENDER_EMAIL` or `config.SCHEDULE_MISFIRE_GRACE_SECONDS`, the override wins; otherwise `.env` (`dotenv_values(".env")`) and `os.environ` are re-read at call time so `.env` credential edits apply without restarting Flask.

---

## 03. Outbound SMTP vs. Gmail OAuth Boundaries

- **Outbound SMTP (`backend/mailer.py:15-52` & `backend/routes/compose.py:22-201`)**:
  - Uses Gmail **App Passwords** (`SENDER_EMAIL`, `APP_PASSWORD`, `SENDER_NAME` from `.env`) over `smtplib.SMTP_SSL("smtp.gmail.com", 465)`.
  - `send_email_smtp()` (`mailer.py:15-52`) constructs a `MIMEMultipart` plain-text email, sanitizes `Subject` via `_sanitize_header_text()` (`helpers.py:105-113`), attaches the active PDF resume when `attachment_path` is provided, and authenticates per message.
- **Inbound Sync & Label Updates via Gmail OAuth 2.0 (`backend/gmail_service.py` & `backend/routes/gmail.py`)**:
  - Uses minimal scope `SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]` (`config.py:133`).
  - `gmail_auth()` (`routes/gmail.py:17-53`) creates a `google_auth_oauthlib.flow.Flow` from `client_secret.json`, stores `{ code_verifier, redirect_uri, created_at }` under `_OAUTH_STATE_LOCK` via `_store_oauth_state()` (`gmail_service.py:37-47`, `600s` TTL), and returns `{ auth_url, state }`.
  - `gmail_callback()` (`routes/gmail.py:56-115`) pops the one-time state via `_consume_oauth_state()` (`gmail_service.py:49-59`), restores PKCE `flow.code_verifier`, exchanges `code` for tokens, writes `gmail_credentials.json`, and returns an HTML script redirecting to `FRONTEND_URL` (or `window.opener.postMessage`) without placing tokens in URL query parameters.
  - `sync_emails()` (`routes/emails.py:20-141`) extracts the static subject stem from `email_template.txt` (`extract_template_subject_pattern()` in `templates_engine.py:18-41`), fetches up to `maxResults=50` matching Gmail messages **outside** `STORAGE_LOCK`, and merges unseen `gmail_id` records into `emails.json` under `STORAGE_LOCK`.
  - `toggle_star_email()` (`routes/emails.py:217-256`) and `toggle_read_email()` (`routes/emails.py:260-306`) update `emails.json` under `STORAGE_LOCK` first, then best-effort sync `STARRED` / `UNREAD` labels via `service.users().messages().modify(...)` outside `STORAGE_LOCK`.

---

## 04. Recipient, Resume & Sandboxed Template Pipelines

- **Recipient Normalization (`backend/recipients.py:16-99` & `backend/routes/recipients.py:16-55`)**:
  - `upload_recipients()` parses `.csv` (`pd.read_csv`) and `.xlsx` (`pd.read_excel(..., engine="openpyxl")`) uploads after rejecting empty or non-`.csv`/`.xlsx` files.
  - `_normalize_recipient_entry()` (`recipients.py:16-69`) normalizes column headers (`_normalize_header`, `helpers.py:116-122`), maps aliases from `config.RECIPIENT_HEADER_ALIASES` (`email`, `name`, `company`, `position`, `industry`, `location`), auto-combines `first name` + `last name`, validates `local@domain.tld` without whitespace/CR/LF (`_is_valid_recipient_email`, `helpers.py:125-134`), and strips CR/LF from all metadata fields.
  - `_normalize_recipients_list()` (`recipients.py:72-99`) deduplicates case-insensitively by email while non-destructively backfilling blank metadata fields.
- **Single Active PDF Resume (`backend/resume.py:10-42` & `backend/routes/resume.py:17-128`)**:
  - `_resolve_safe_resume_path()` (`resume.py:10-19`) applies `secure_filename()`, enforces `.pdf`, and verifies `abspath` containment inside `RESUME_FOLDER`.
  - `upload_resume()` (`routes/resume.py:17-82`) verifies the 5-byte `%PDF-` magic header and non-zero file size, writes a `.upload_<ms>.tmp` file in `resumes/`, atomically `os.replace()`s into `target_path`, and deletes prior PDFs using `os.path.normcase()` so case-only filename differences on Windows NTFS never delete the newly saved PDF.
- **Sandboxed Jinja2 Templates (`backend/templates_engine.py:15-80` & `backend/routes/templates.py:14-42`)**:
  - Uses `_SANDBOXED_JINJA_ENV = SandboxedEnvironment(undefined=Undefined, autoescape=False)` (`templates_engine.py:15`) to block Python attribute/MRO escapes while keeping `{{ var | default('...', true) }}` fallbacks working.
  - `_validate_template_source()` (`templates_engine.py:61-80`) compiles the template (reporting `exc.lineno` on syntax errors) and trial-renders against `_TEMPLATE_SAMPLE_RECIPIENT` with `resume_attached=True` and `False` before `save_template()` writes `email_template.txt`.

---

## 05. Campaign Pipeline & Background Scheduler

1. **Creation (`create_campaign` in `backend/routes/campaigns.py:32-148`)**:
   - Validates non-empty `name` and `>= 1` valid normalized recipient.
   - If `scheduledAt` is supplied, `_parse_aware_utc_timestamp()` (`helpers.py:51-82`) requires an explicit UTC offset/`Z`, `_validate_timezone_identifier()` (`helpers.py:25-49`) validates IANA `zoneinfo` while blocking traversal segments (`/`, `\`, `..`), and `scheduled_utc > _utc_now()` enforces future scheduling.
   - Generates a monotonic collision-free millisecond `id` under `STORAGE_LOCK` and saves `status = "scheduled"` or `"draft"`.
2. **Shared 3-Phase Send Execution (`execute_campaign_send` in `backend/campaigns/sender.py:36-430`)**:
   - **Phase 1 (under `STORAGE_LOCK`, `L68-213`)**: Verifies `claimToken` (when pre-claimed by scheduler) or rejects active `'sending'` (`409`); finalizes pre-cancelled campaigns; validates SMTP credentials, template readability/syntax, active PDF resume (if `attachResume=True`), and deduplicated unsent recipients (skipping `status == "sent"` records in `campaign["emails"]`); persists `status = "sending"` and `claimToken`.
   - **Phase 2 (outside `STORAGE_LOCK`, `L215-348`)**: Loops over `pending_recipients`, checking `cancelRequested` under `STORAGE_LOCK` before and after each SMTP send. Renders Jinja2 subject/body (omitting blank recipient keys so `default(..., true)` triggers cleanly), sends via `send_email_smtp()`, immediately persists `status="sent"` (immutable in `_upsert_campaign_recipient_record`, `service.py:34-35`) + `emails.json['sent']`, and sleeps `random.uniform(4, 8)` seconds (`DELAY_SECONDS_MIN`/`MAX`) outside `STORAGE_LOCK`.
   - **Phase 3 (under `STORAGE_LOCK`, `L350-430`)**: Clears `claimToken` and persists `'cancelled'`, `'failed'` (`0` sent and `failed > 0`), or `'completed'` (`partialFailure = True` when `sent > 0` and `failed > 0`).
3. **Scheduler & Crash Recovery (`backend/campaigns/scheduler.py:40-434`)**:
   - `SchedulerFileLock` (`L40-106`) acquires a non-blocking OS file-descriptor lock on `scheduler.lock` (`msvcrt.LK_NBLCK` byte `[0, 1)` on Windows; `fcntl.LOCK_EX | LOCK_NB` on POSIX).
   - `recover_interrupted_campaigns()` (`L109-143`) runs once when `start_campaign_scheduler()` acquires `scheduler.lock`, marking any campaign stranded in `'sending'` from a prior crash as `'failed'` while preserving already-`'sent'` recipient logs.
   - `run_scheduler_tick_once()` (`L160-300`) runs every `5s` (`SCHEDULER_POLL_INTERVAL_SECONDS`): expires overdue scheduled campaigns (`overdue > SCHEDULE_MISFIRE_GRACE_SECONDS`, default `3600s`) as `'failed'`, claims due campaigns one at a time under `STORAGE_LOCK` (`status = "sending"`, `claimToken`), and executes `execute_campaign_send(..., _claim_token=claim_token, _execution_source="scheduler")` outside `STORAGE_LOCK` inside a fault-isolating `try/except`.

---

## 06. Repository-Wide Backend, Test & Configuration Audit

> For the 26-module frontend audit, see [docs/FRONTEND_ARCHITECTURE.md §11](./FRONTEND_ARCHITECTURE.md#read-only-frontend-readability--maintainability-audit). Below is the complete read-only inventory and classified audit of all maintained backend, test, and root configuration files. **Zero production files were modified.**

### Complete Backend, Test & Root File Inventory

| File | Lines | Public Interface / Role | Key Dependencies | Audit Status |
| :--- | ---: | :--- | :--- | :--- |
| `app.py` | 19 | `app`, `__main__` runner | `backend.create_app`, `scheduler.start_campaign_scheduler` | Clean (`127.0.0.1:5001` local bind) |
| `backend/__init__.py` | 48 | `create_app`, `PROJECT_ROOT` | `flask`, `flask_cors`, `config`, 9 blueprints | Clean; unused `/static` route enabled by default |
| `backend/config.py` | 189 | `_get_smtp_credentials`, `_get_misfire_grace_seconds`, constants | `os`, `dotenv` | `BATCH_SIZE`/`BATCH_BREAK_SECONDS` unused; personal default `SENDER_NAME` |
| `backend/security.py` | 97 | `bp`, `ALLOWED_ORIGINS`, `ALLOWED_HOSTS`, `SESSION_CSRF_TOKEN`, `_enforce_local_api_security`, `get_session_token`, `request_entity_too_large` | `secrets`, `urllib.parse`, `flask` | Strong Host/Origin/CSRF; missing security response headers |
| `backend/storage.py` | 361 | `STORAGE_LOCK`, `atomic_write_bytes`, `atomic_write_text`, `cleanup_stale_temp_files`, `load_campaigns`, `save_campaigns`, `load_emails`, `save_emails` | `json`, `os`, `tempfile`, `threading`, `config` | Active JSON runtime + bidirectional lock-order guard against `CREDENTIALS_LOCK` and active SQLite transactions |
| `backend/db_schema.py` | 730 | `MAILCO_APPLICATION_ID`, `CURRENT_SCHEMA_VERSION`, `MigrationSpec`, `SCHEMA_MIGRATIONS`, `utc_now_canonical`, `validate_canonical_utc_timestamp`, `build_recipient_identity`, `inspect_schema_integrity_problems` | `dataclasses`, `datetime`, `email.utils`, `hashlib`, `re`, `sqlite3` | Step 2.1 `v1` `STRICT` DDL (6 tables, 9 triggers, 14 indexes), LF checksums, calendar UTC validator, and structural verifier |
| `backend/db.py` | 815 | `initialize_database`, `open_connection`, `read_transaction`, `write_transaction`, `allocate_next_campaign_id`, `compute_campaign_recipient_stats`, `backup_database`, `resolve_database_path`, `DatabaseError` hierarchy | `sqlite3`, `os`, `pathlib`, `struct`, `tempfile`, `threading`, `config`, `db_schema` | Step 2.1 SQLite WAL foundation (not invoked by `create_app()`/`app.py` until Step 2.2 cutover) |
| `backend/helpers.py` | 134 | `_utc_now`, `_format_utc_iso`, `_validate_timezone_identifier`, `_parse_aware_utc_timestamp`, `_format_file_size`, `_clean_cell_value`, `_sanitize_header_text`, `_normalize_header`, `_is_valid_recipient_email` | `datetime`, `zoneinfo`, `pandas` | Clean, well-tested |
| `backend/mailer.py` | 52 | `send_email_smtp` | `smtplib`, `email.mime.*`, `config`, `helpers` | Sanitizes `Subject`; `From` display name unsanitized; 1 SSL login/email |
| `backend/templates_engine.py` | 80 | `_SANDBOXED_JINJA_ENV`, `extract_template_subject_pattern`, `_validate_template_source` | `re`, `jinja2.sandbox`, `config` | Clean sandboxed validation |
| `backend/recipients.py` | 99 | `_normalize_recipient_entry`, `_normalize_recipients_list` | `config`, `helpers` | Clean alias mapping & non-destructive backfill |
| `backend/resume.py` | 42 | `_resolve_safe_resume_path`, `_list_resume_files`, `_get_active_resume_path` | `os`, `werkzeug.utils.secure_filename`, `config` | Clean containment checks |
| `backend/gmail_service.py` | 97 | `_store_oauth_state`, `_consume_oauth_state`, `get_gmail_service` | `threading`, `google.oauth2`, `googleapiclient`, `config` | Non-atomic unlocked `gmail_credentials.json` write; unbounded state dict |
| `backend/campaigns/service.py` | 94 | `_upsert_campaign_recipient_record`, `_recompute_campaign_delivery_stats` | `time`, `datetime` | Clean immutable `'sent'` accounting |
| `backend/campaigns/sender.py` | 430 | `execute_campaign_send` | `jinja2`, `config`, `service`, `helpers`, `mailer`, `recipients`, `resume`, `storage`, `templates_engine` | Manual `/send` allows `'completed'`/`'scheduled'`; `0s` error delay; raw `str(e)` in `lastError` |
| `backend/campaigns/scheduler.py` | 434 | `SchedulerFileLock`, `recover_interrupted_campaigns`, `run_scheduler_tick_once`, `should_start_scheduler`, `is_scheduler_running`, `start_campaign_scheduler`, `stop_campaign_scheduler` | `atexit`, `msvcrt`/`fcntl`, `threading`, `sender`, `storage` | Inline send blocks tick loop; recovery skipped when `DISABLE_SCHEDULER=1` |
| `backend/routes/campaigns.py` | 291 | `get_campaigns`, `create_campaign`, `get_campaign`, `delete_campaign`, `get_analytics`, `send_campaign`, `cancel_campaign` | `flask`, `sender`, `service`, `helpers`, `recipients`, `storage` | Sync `send_campaign` blocks HTTP; no max recipient/name cap |
| `backend/routes/compose.py` | 222 | `send_single_email`, `send_composed_email`, `upload_compose_attachment` | `smtplib`, `flask`, `secure_filename`, `config`, `storage` | **`send_composed_email` lacks CR/LF header sanitization**; raw `str(e)` `500`s; `uploads/` accumulation |
| `backend/routes/emails.py` | 326 | `sync_emails`, `get_emails`, `toggle_star_email`, `toggle_read_email`, `get_drafts`, `delete_draft` | `base64`, `flask`, `gmail_service`, `storage`, `templates_engine` | Raw `str(e)` on `500`; `maxResults=50` single-subject sync |
| `backend/routes/gmail.py` | 127 | `gmail_auth`, `gmail_callback`, `gmail_status` | `json`, `os`, `flask`, `Flow`, `gmail_service` | Non-atomic `gmail_credentials.json` write; `FRONTEND_URL` unvalidated; leaks `abspath('.')` |
| `backend/routes/health.py` | 11 | `health` | `flask` | Clean |
| `backend/routes/recipients.py` | 55 | `upload_recipients` | `pandas`, `flask`, `secure_filename`, `recipients` | Writes collision-prone persistent `uploads/<filename>`; no row cap |
| `backend/routes/resume.py` | 128 | `upload_resume`, `get_resume`, `delete_resume` | `os`, `flask`, `helpers`, `resume` | Clean `%PDF-` check + atomic `os.replace` |
| `backend/routes/templates.py` | 42 | `get_template`, `save_template` | `os`, `flask`, `config`, `templates_engine` | Non-atomic `open(..., "w")`; no template length cap |
| `tests/conftest.py` | 88 | `isolated_paths`, `client`, `csrf_headers`, `sym`, `owner` | `pytest`, `app`, `backend.config` | Clean `tmp_path` isolation |
| `tests/test_phase_a_security.py` | 193 | 19 security & AST tests | `ast`, `unittest.mock`, `conftest` | Strong security regression baseline |
| `tests/test_campaign_smoke.py` | 76 | 4 campaign & scheduler smoke tests | `smtplib`, `unittest.mock`, `conftest` | Clean mocked-SMTP smoke coverage |
| `tests/test_route_map.py` | 44 | `test_route_map_unchanged` | `app` | Clean URL-map pin |
| Root config (`requirements*.txt`, `.gitignore`, `.env.example`, `email_template.txt`, `package.json`, `vite.config.js`, `index.html`) | — | Dependency pins, ignore rules, template & Vite config | — | Pinned Python versions; `.gitignore` covers secrets & runtime data; `@supabase/supabase-js` unused in `package.json` |

### Prioritized Backend, Test & Root Audit Findings

- **Critical (`0`)**: No unauthenticated remote exposure, no circular dependencies, no committed secrets, no torn-JSON writes on `campaigns.json`/`emails.json`, and all 24 backend + 35 frontend test suites/groups pass.
- **High (`5` — resolve in Phase 1 Security & Phase 2 Background Sending)**:
  1. **SMTP Header Injection in Legacy `POST /api/compose/send` & Unsanitized `From` Display Name** (`backend/routes/compose.py:115-134`, `compose.py:55`, `backend/mailer.py:33`): `send_composed_email` sets `msg["To"] = to` and `msg["Subject"] = subject` without `_is_valid_recipient_email()` or `_sanitize_header_text()`, and `From` interpolates `sender_name` unsanitized. Fix in **Phase 1**.
  2. **Non-Atomic, Unlocked `gmail_credentials.json` Writes & Default File Permissions** (`backend/routes/gmail.py:93-94`, `backend/gmail_service.py:84-85`): Direct `open(..., "w")` without a lock, `os.replace`, or `0o600` owner-only permissions risks truncated OAuth tokens under concurrent refreshes. Fix in **Phase 1**.
  3. **Unvalidated `FRONTEND_URL` Redirect Target & Exception/Path Leakage in HTTP Responses** (`backend/routes/gmail.py:27, 52, 97-114`; `compose.py:104, 200, 222`; `emails.py:138-140`; `recipients.py:47, 55`; `templates.py:25, 42`): `gmail_callback` injects `FRONTEND_URL` without checking `ALLOWED_ORIGINS`, `gmail_auth` leaks `os.path.abspath('.')`, and `500` handlers return raw `str(e)`. Fix in **Phase 1**.
  4. **Collision-Prone Persistent Files in `uploads/`** (`backend/routes/recipients.py:31-32`, `backend/routes/compose.py:217-218`): `upload_recipients` writes directly to `uploads/<secure_filename>` without a unique temp name or `finally` cleanup, racing concurrent uploads and leaving recipient spreadsheets on disk indefinitely. Fix in **Phase 1**.
  5. **Synchronous HTTP `POST /api/campaigns/<id>/send` & Permissive Manual Source Statuses** (`backend/routes/campaigns.py:205-211`, `backend/campaigns/sender.py:74-101`): Blocks same-tab `Stop Sending`, holds an HTTP worker thread for `4–8s × N`, and does not reject `'completed'` or `'scheduled'` on manual `/send`. Fix in **Phase 2** per [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md).
- **Medium (`5`)**:
  1. **Non-Atomic `email_template.txt` Save & Missing Payload Length Caps** (`backend/routes/templates.py:38-39`, `routes/campaigns.py:49-56`, `routes/recipients.py:40-44`): Use atomic temp-file replacement for template saves and cap template size (`64 KB`), campaign name length, and spreadsheet row count (Phase 1).
  2. **Unbounded `_OAUTH_PENDING_STATES` & Missing Local Rate Limiting / Security Headers** (`backend/gmail_service.py:22-46`, `backend/security.py:60-92`): Cap pending OAuth states (e.g., `32`), add `X-Content-Type-Options: nosniff` / `X-Frame-Options: DENY` / callback `CSP`, and throttle `/api/email/send` & `/api/emails/sync` (Phase 1).
  3. **Symlink-Safe Path Containment & Payload Type Guards in `send_composed_email`** (`backend/routes/compose.py:115-156`): Validate `isinstance(attachments, list)` / `str` items and use `os.path.realpath` + `os.path.commonpath` (`normcase` on Windows) (Phase 1).
  4. **Startup Crash Recovery Coupled to `start_campaign_scheduler` & `0s` Error Delay in `sender.py`** (`backend/campaigns/scheduler.py:350-370`, `backend/campaigns/sender.py:325-348`, `backend/config.py:127-128`): Run recovery even when `DISABLE_SCHEDULER=1`, abort early on `SMTPAuthenticationError`, and add interruptible error backoff (Phase 2).
  5. **Backend Unit Test Granularity** (`tests/`): Add dedicated `pytest` suites for `compose.py`, `emails.py`, `resume.py`, and crash recovery alongside `test_phase_a_security.py` and `test_campaign_smoke.py` (Phases 1–2).
- **Low (`3`)**:
  1. **Hardcoded Personal Fallback Values** (`backend/config.py:18, 27`, `backend/campaigns/sender.py:241-243`, `backend/templates_engine.py:45-46`, `email_template.txt:14-15`): Move default sender name, skills, and interests into user profile configuration in Phase 4.
  2. **Unused Default Flask `/static/<path:filename>` Route** (`backend/__init__.py:30`, `tests/test_route_map.py:36`): Optionally pass `static_folder=None` when updating `EXPECTED_ROUTES` in a future phase.
  3. **Single-Connection-Per-Email SMTP Overhead** (`backend/mailer.py:50-52`): Acceptable at `4–8s` delays; connection reuse with reconnect-on-drop can be evaluated in Phase 6.
