# MAIL-CO Storage & Persistence Architecture (`docs/STORAGE.md`)

> **Scope Notice**: Documents MAIL-CO's **active JSON runtime persistence** ([backend/storage.py](../backend/storage.py), [backend/config.py](../backend/config.py), [backend/campaigns/scheduler.py](../backend/campaigns/scheduler.py)) alongside the **implemented Phase 2, Step 2.1 SQLite WAL database foundation** ([backend/db.py](../backend/db.py), [backend/db_schema.py](../backend/db_schema.py)), followed by the **planned Step 2.2 JSON-to-SQLite migration & cutover design** (see [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md) and [docs/ROADMAP.md](./ROADMAP.md)). Throughout Step 2.1, application startup and HTTP routes continue operating exclusively on JSON files without creating a production `mailco.db`.

---

## 1. Current Local File Layout & Git Isolation

All runtime data lives in the repository working directory (redirected into `tmp_path` during tests via `PATCHED_PATHS` in [tests/conftest.py](../tests/conftest.py), lines 18–28). Every user-data and credential path is excluded by [.gitignore](../.gitignore):

| Path (`backend/config.py`) | Format | Atomic Write? | Lock / Guard | Writer(s) & Reader(s) |
| :--- | :--- | :---: | :--- | :--- |
| `campaigns.json` (`CAMPAIGNS_FILE`) | JSON `list[Campaign]` | **Yes** (`atomic_write_text`) | `STORAGE_LOCK` (`threading.RLock`) | `storage.py:{load_campaigns,save_campaigns}` |
| `emails.json` (`EMAILS_FILE`) | JSON `{"inbox": [], "sent": [], "drafts": []}` | **Yes** (`atomic_write_text`) | `STORAGE_LOCK` (`threading.RLock`) | `storage.py:{load_emails,save_emails}` |
| `scheduler.lock` (`SCHEDULER_LOCK_FILE`) | 1-byte OS lockfile | OS descriptor lock | `SchedulerFileLock` (`msvcrt` / `fcntl`) | `campaigns/scheduler.py` (`start_campaign_scheduler`) |
| `resumes/<name>.pdf` (`RESUME_FOLDER`) | Single active PDF | **Yes** (`.upload_<ms>.tmp` + `os.replace`) | `_resolve_safe_resume_path` + `normcase` cleanup | `routes/resume.py`, `resume.py`, `campaigns/sender.py` |
| `email_template.txt` (`EMAIL_TEMPLATE_FILE`) | Plain-text UTF-8 Jinja2 *(tracked default)* | **Yes** (`atomic_write_text`) | `TEMPLATE_LOCK` (`10s` timeout) + `_validate_template_source` | `routes/templates.py`, `templates_engine.py`, `campaigns/sender.py` |
| `gmail_credentials.json` (`CREDENTIALS_FILE`) | Google OAuth JSON (`0o600` on POSIX) | **Yes** (`atomic_write_text`) | `CREDENTIALS_LOCK` (`10s` timeout, disjoint from `STORAGE_LOCK`) | `gmail_service.py:{persist_gmail_credentials,get_gmail_service}`, `routes/gmail.py` |
| `client_secret.json` (`CLIENT_SECRETS_FILE`) | Google Cloud OAuth client JSON | Read-only | User-supplied | `routes/gmail.py` |
| `uploads/` (`UPLOAD_FOLDER`) | `compose_<12hex>__*` attachments *(recipient CSV/XLSX uploads are now 100% in-memory)* | `O_EXCL` (`compose_*`) | `email_security.py` (`compose_*`, `10 MB`) | `routes/compose.py:upload_compose_attachment` |
| `drafts/` (`DRAFTS_FOLDER`) | Directory created at boot | — | Currently unused on disk (drafts stored in `emails.json['drafts']`) | `backend/__init__.py:37-38` |

---

## 2. Shared Atomic Persistence, Startup Temp Cleanup & Lock Hierarchy (`backend/storage.py`)

1. **Single Shared Atomic Writer (`atomic_write_bytes` / `atomic_write_text`, `storage.py:83-172`)**:
   - Reused across `campaigns.json`, `emails.json` (`_atomic_write_json`), `gmail_credentials.json` (`persist_gmail_credentials` / `get_gmail_service`), and `email_template.txt` (`save_template`).
   - Creates a sibling temporary file named `.mailco-tmp-<basename>.<random>.tmp` (gitignored) in the **same parent directory** as the destination file, registers its normalized path in `_ACTIVE_TEMP_PATHS`, applies `0o600` on POSIX when `restrictive_permissions=True`, writes raw bytes (`wb` — no OS `\r\n` newline translation), calls `flush()` + `os.fsync()`, and atomically swaps via `os.replace()` (with bounded 5-attempt Windows `PermissionError` retry and POSIX parent-directory `fsync`).
   - Always removes unswapped temporary files in `finally` (including on `OSError` and `KeyboardInterrupt`), preserving the previous valid file untouched.
2. **Restricted Startup Temp Sweep (`cleanup_stale_temp_files`, `storage.py:192-276`, wired in `app.py`)**:
   - Runs once at server startup in the active worker process (`_should_run_startup_maintenance` in `app.py` skips the Werkzeug reloader watcher and `config.TESTING`).
   - Non-recursively scans only the immediate parent directories of managed files (`CAMPAIGNS_FILE`, `EMAILS_FILE`, `CREDENTIALS_FILE`, `EMAIL_TEMPLATE_FILE`), removing **only** regular files matching `.mailco-tmp-*.tmp` or legacy `.<campaigns.json|emails.json>.*.tmp` that are older than `STALE_TEMP_MIN_AGE_SECONDS` (`600s` / 10 minutes) and absent from `_ACTIVE_TEMP_PATHS`. Never touches `.env`, `*.json` data files, `uploads/`, `resumes/`, `drafts/`, `backups/`, or unrelated `.tmp` files.
3. **Disjoint Bidirectional In-Process Lock Hierarchy**:
   - `STORAGE_LOCK` (`_StorageReentrantLock` wrapping `threading.RLock`, `storage.py:24-61`): Protects `campaigns.json` and `emails.json` read-modify-write blocks; never held across SMTP sends, `time.sleep()`, or Gmail network calls. Rejects acquisition (`RuntimeError`) if the current thread already holds `CREDENTIALS_LOCK`.
   - `CREDENTIALS_LOCK` (`threading.Lock`, `gmail_service.py:56`): Serializes OAuth callback persistence, double-checked token refreshes, and implicit `AuthorizedHttp` transport refreshes (`10s` lock timeout, `10s` monotonic total refresh deadline). `acquire_credentials_lock()` fails fast with `LockOrderingError` if `STORAGE_LOCK` is held, enforcing bidirectional disjointness without circular imports.
   - `TEMPLATE_LOCK` (`threading.Lock`, `routes/templates.py:17`): Serializes `POST /api/template` writes (`10s` timeout -> `503`) independently of `STORAGE_LOCK` and `CREDENTIALS_LOCK`.

---

## 3. Persisted JSON Data Schemas (Current)

### `Campaign` Object (`campaigns.json`)
- **Core fields** (`routes/campaigns.py:111-126`): `id` (`int` ms), `name` (`str`), `recipients` (`list[{email, name, company, position, industry, location}]`), `attachResume` (`bool`), `status` (`"draft" | "scheduled" | "sending" | "completed" | "failed" | "cancelled"`), `createdAt` (`ISO str`), `emails` (`list[RecipientDeliveryRecord]`), `stats` (`{ total, sent, failed, opened, replied }`).
- **Scheduling & execution fields** (`routes/campaigns.py:129-142`, `sender.py`, `scheduler.py`): `sendMode` (`"scheduled"`), `scheduledAt` (`UTC ISO Z`), `scheduledTimezone` (`IANA str`), `scheduledCreatedAt` (`UTC ISO Z`), `claimedAt`, `claimToken` (`UUID hex | null`), `startedAt`, `completedAt`, `cancelledAt`, `failedAt`, `misfiredAt`, `cancelRequested` (`bool`), `partialFailure` (`bool`), `resumeAttached` (`bool`), `attemptCount` (`int`), `lastError` (`str | null`).
- **`RecipientDeliveryRecord`** (`campaigns/service.py:43-59`): `{ id: int, recipient: str, status: "sent" | "failed", resumeAttached?: bool, error?: str, sentAt: str }` (`"sent"` records are immutable across retries).

### `EmailRecord` Object (`emails.json`)
- Keyed under `"inbox"`, `"sent"`, and `"drafts"`.
- Normalized on read by `_normalize_email_record()` (`routes/emails.py:143-164`) to guarantee `{ id, gmail_id?, subject, sender, email, body, preview, time, date?, folder, read, starred, threadId?, campaign_id? }`.

---

## 4. Current Storage Limitations & Legacy `uploads/` Cleanup

1. **Windows NTFS ACLs & `Downloads/` Workspace Location**: While POSIX credential writes enforce `0o600`, Python's `os.chmod` on Windows does not set NTFS DACLs (relying instead on user-profile folder ACLs), and keeping `gmail_credentials.json`, `client_secret.json`, and `.env` inside `Downloads/` (or a cloud-synced directory) risks unintended cloud backup/indexing until relocated to `%LOCALAPPDATA%\MAIL-CO` (see [docs/SECURITY.md §3](./SECURITY.md#3-windows-file-permission-location--multi-process-security-caveats)).
2. **Ephemeral Recipient Uploads, Legacy `.xls` Policy & Manual Cleanup of Pre-Existing `uploads/` Files**:
   - As of **Phase 1, Step 1.3**, `POST /api/recipients/upload` parses `.csv` and `.xlsx` files **completely in memory (`_BoundedBytesIO` `stream_factory`)**—bypassing Werkzeug's default 500 KB `SpooledTemporaryFile` disk spooling and writing **zero** files to `uploads/` or OS temp directories.
   - Legacy binary `.xls` (OLE2) was never genuinely parseable by MAIL-CO's `openpyxl`-backed reader and was removed in Phase A (`6267e0b`); `.xls` remains rejected with `400`, with specific guidance to rename the file to `.xlsx` when an OOXML ZIP workbook was saved with a `.xls` suffix.
   - MAIL-CO intentionally **never auto-deletes** pre-existing files inside `uploads/` from earlier versions. If you used an older version of MAIL-CO and want to remove leftover `.csv` or `.xlsx` contact lists from `uploads/`, inspect and delete them manually when no legacy `/api/compose/send` request is active:
     - **PowerShell (Windows)**: `Get-ChildItem .\uploads\ -File` (inspect), then `Remove-Item .\uploads\*.csv, .\uploads\*.xlsx`
     - **POSIX shell**: `ls -la uploads/` (inspect), then `rm -f uploads/*.csv uploads/*.xlsx`
3. **Single-process memory locks & full-file JSON rewrites**: `STORAGE_LOCK`, `CREDENTIALS_LOCK`, `TEMPLATE_LOCK`, and `_ACTIVE_TEMP_PATHS` coordinate threads within **one backend OS process only** (never claim cross-process safety). Phase 2 SQLite WAL resolves campaign and mailbox persistence/locking, whereas `gmail_credentials.json` file locking, `email_template.txt` writes, and `_OAUTH_PENDING_STATES` remain bound to the single-process deployment model unless explicitly migrated later.

---

## 5. Implemented SQLite WAL Foundation (`backend/db.py` & `backend/db_schema.py` — Step 2.1)

> **Runtime Requirements**: Python `>= 3.11` with built-in `sqlite3` linked against **SQLite `>= 3.37.0`** (required for `STRICT` tables; verified on Python `3.13.3` / SQLite `3.49.1`). Runtimes below `3.37.0` fail closed with `UnsupportedSQLiteRuntimeError`.

1. **Database Identity, Immutable Migration Registry & Pre-Write Classification**:
   - **Header Identity**: Initialized MAIL-CO databases stamp `PRAGMA application_id = 0x4D4C434F` (`1296843599`, ASCII `'MLCO'`) and `PRAGMA user_version = 1`, backed by `schema_migrations` (`0001_initial_foundation`, 64-char hex SHA-256 computed over LF-normalized SQL text). Released migrations are immutable; schema changes require a new forward migration (`v2`, `v3`, ...).
   - **Zero-Mutation Pre-Write Classification (`classify_existing_database_file`)**: Before any write or `PRAGMA journal_mode = WAL` switch, existing files are classified in read-only mode. A database is treated as **fresh** *only* if `application_id == 0`, `user_version == 0`, and `sqlite_master` contains zero objects. Unrelated SQLite files (even with `user_version == 0`) raise `UnsupportedSchemaVersionError`, and malformed/non-SQLite files raise `DatabaseCorruptError` — leaving unknown and corrupt files **byte-for-byte unchanged**.
   - **Deep Structural Verification (`inspect_schema_integrity_problems`)**: Validates `application_id`, `user_version`, contiguous `schema_migrations` checksums, all 6 `STRICT` tables, exact column names/types/nullability/PKs, all 14 indexes (including uniqueness and partial `WHERE` clauses), all 9 triggers, foreign-key `ON DELETE` rules, and critical `CHECK`/`UNIQUE` clauses without ever silently recreating missing objects.
2. **Implemented `v1` Schema (`STRICT` Tables, Triggers & Indexes)**:
   - `schema_migrations` & `migration_metadata`: Tracks immutable DDL versions and future Step 2.2 import provenance (`json_v1_imported`, source SHA-256 hashes).
   - `campaigns` & `deleted_campaign_ids` (+ 9 triggers): Preserves integer campaign IDs (`1 .. 2^53-1`), nullable tri-state `resume_attached` (`NULL` before first send), verbatim legacy timestamps alongside fixed-width 27-char canonical UTC ordering columns (`scheduled_at_utc`, `queued_at`, `claimed_at_utc`, `updated_at` in `YYYY-MM-DDTHH:MM:SS.ffffffZ`, calendar-validated in Python), and `legacy_opened_count` / `legacy_replied_count`. Deleting a campaign atomically records an immutable tombstone in `deleted_campaign_ids`; triggers block ID mutation, deleted-ID reuse, `INSERT OR REPLACE` overwrites, and tombstone tampering, while `allocate_next_campaign_id()` allocates strictly above `MAX(campaigns.id, deleted_campaign_ids.campaign_id, emails.original_campaign_id)`.
   - `campaign_recipients`: Unified recipient metadata + current attempt state (`status`, `attempt_count`, `claimed_at`, `sent_at`, `error_message`, `resolved_at`, `resolution`, `smtp_message_id`, `gmail_message_id`, `gmail_thread_id`, `opened_at`, `replied_at`; append-only attempt history can be added in a future migration without altering v1 PKs). `ON DELETE CASCADE` from `campaigns(id)`. Listed recipients (`is_listed_recipient = 1`) enforce unique non-negative `position_index`, while unlisted historical delivery records (`is_listed_recipient = 0`, `position_index IS NULL`) are excluded from listed `stats.total` (`compute_campaign_recipient_stats`). Invalid legacy recipients (`is_valid_email = 0`) use disjoint `invalid:<ordinal>:<escaped_lower>` normalized keys (`build_recipient_identity`) so they never collide with valid addresses and are blocked by `CHECK` constraints from entering `in_flight`, `sent`, `uncertain`, or manual resolution.
   - `emails`: Preserves integer vs. string `email_id` (`email_id_is_int`), per-folder uniqueness (`UNIQUE (folder, email_id)` and partial `UNIQUE (folder, gmail_id) WHERE gmail_id IS NOT NULL` preserving multi-folder Gmail membership), `ON DELETE SET NULL` on `campaign_id` paired with immutable `original_campaign_id` and nullable non-fabricated `campaign_name_snapshot` (`CHECK (campaign_id IS NULL OR (original_campaign_id IS NOT NULL AND original_campaign_id = campaign_id))`).
3. **Connection Lifecycle, WAL Semantics, Lock Ordering & Online Backup**:
   - **Per-Operation Connections (`isolation_level=None`)**: `resolve_database_path()` anchors relative paths to `config.PROJECT_ROOT` (independent of CWD) and rejects `:memory:`, `file:` URIs, and UNC/network shares (where WAL shared-memory `-shm` locking is unsafe). Every connection enables `busy_timeout = 5000`, `foreign_keys = ON`, `synchronous = FULL`, and `recursive_triggers = ON` outside any transaction, forbids shared cross-thread use and implicit transaction nesting, rolls back on `BaseException` (`KeyboardInterrupt` included), and closes explicitly in `finally` so Windows never holds open `.db`/`-wal`/`-shm` handles (`WinError 32`).
   - **Database-Level Single-Writer WAL Concurrency (Not Row-Level Locking)**: SQLite WAL mode allows concurrent snapshot readers (`read_transaction` / `BEGIN DEFERRED`) alongside **one** active database-level writer (`write_transaction` / `BEGIN IMMEDIATE`), replacing full-file JSON rewrites with fast B-tree page updates. Never run SMTP, Gmail API calls, or sleeps inside transactions.
   - **Lock Ordering & Single-Process Caveats**: `CREDENTIALS_LOCK` is bidirectionally disjoint from both `STORAGE_LOCK` (`LockOrderingError`) and SQLite operations (`DatabaseLockOrderingError`), and `STORAGE_LOCK` cannot be newly acquired inside an active SQLite transaction. SQLite coordinates database access, **not** `gmail_credentials.json`, `email_template.txt`, or in-memory `_OAUTH_PENDING_STATES`, so MAIL-CO remains a single-backend-process deployment. On POSIX, newly created `.db` and backup files use `0o600`; on Windows, confidentiality relies on user-profile NTFS ACLs.
   - **Online Backup (`backup_database`)**: Uses `sqlite3.Connection.backup()` from a read-only source connection into a sibling `.mailco-db-backup-*.tmp` file (gitignored alongside `*.db*` and `backups/`) with incremental page steps and a monotonic timeout deadline, verifies `PRAGMA integrity_check` and `PRAGMA foreign_key_check`, closes handles, and publishes atomically **without `os.replace()`** (`os.rename` on Windows, `os.link` + `os.unlink` on POSIX) so existing backups are never overwritten even on mid-backup collisions.

---

## 6. Planned Step 2.2 JSON-to-SQLite Migration & Cutover Design (Not Yet Implemented)

Step 2.2 will transition runtime storage from JSON to SQLite without dual writes:
1. **Quiesced Cutover & Pre-Migration Backup**: Quiesce the application and scheduler (`SchedulerFileLock` + `STORAGE_LOCK` held so zero concurrent legacy JSON writes can occur), copy `campaigns.json` and `emails.json` verbatim into `backups/pre_sqlite_<UTC_YYYYMMDDTHHMMSSZ>/`, verify SHA-256 digests match, and leave original JSON files untouched.
2. **Conservative Interrupted-Campaign & Overdue-Schedule Handling**:
   - Stranded `"sending"` (or legacy `"active"`) campaigns map to `'failed'` (`recovery_reason = 'legacy_json_interrupted_sending'`): confirmed `"sent"` logs stay `'sent'`; after auditing historical recipient iteration, deduplication, skipped rows, and persistence timing, mark only the first unrecorded recipient `'uncertain'` if provably safe, otherwise classify all potentially attempted unrecorded recipients as `'uncertain'` (never auto-retried; requires explicit manual resolution).
   - Scheduled campaigns that became overdue while the application was quiesced for migration must **not** fire automatically on cutover without explicit user approval.
   - Future `scheduled` campaigns (`scheduled_at_utc > cutover_utc`) are preserved verbatim; missing/unparseable `scheduledAt` values leave `scheduled_at_utc = NULL` (never eligible for automatic scheduler sending: `WHERE status = 'scheduled' AND scheduled_at_utc IS NOT NULL AND scheduled_at_utc <= ?`).
3. **Fail-Closed Conflict Policy, Parity Verification & Safe Rollback**:
   - Deduplicate only demonstrably equivalent records; fail closed and report conflicting duplicate campaign IDs, conflicting recipient metadata, or distinct messages colliding on `(folder, email_id)`.
   - Verify field-level parity (not only counts), document any discrepancy between drifted legacy `campaign["stats"]` and recomputed listed-recipient statistics, tombstone pre-deleted `emails.original_campaign_id` values in `deleted_campaign_ids` without fabricating campaign names, and commit source SHA-256 hashes + `json_v1_imported` transactionally in `migration_metadata`.
   - Before any post-cutover SQLite delivery occurs, rollback can switch back to the untouched verified JSON backup; **after** new SQLite sends or resolutions occur, rollback must export current SQLite state rather than reverting to stale pre-migration JSON files that would lose newly recorded delivery outcomes (and runs risk duplicate sends).
