# MAIL-CO Storage & Persistence Architecture (`docs/STORAGE.md`)

> **Scope Notice**: Documents MAIL-CO's **current** file-based persistence and locking implementation ([backend/storage.py](../backend/storage.py), [backend/config.py](../backend/config.py), [backend/campaigns/scheduler.py](../backend/campaigns/scheduler.py)), followed by the **approved Phase 2 SQLite WAL migration** summary (specified in [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md) and [docs/ROADMAP.md](./ROADMAP.md)).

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

## 5. Approved Phase 2 Evolution: SQLite WAL (`mailco.db`)

Per [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md) and [docs/ROADMAP.md §Phase 2](./ROADMAP.md#phase-2--sqlite-migration--reliable-background-sending), Phase 2 migrates `campaigns.json` and `emails.json` to Python's built-in `sqlite3` (`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000`) with `BEGIN IMMEDIATE` row-level claiming (`queued` campaigns, `in_flight` and `uncertain` recipients), mandatory pre-migration JSON backups, verified one-time import preserving all `scheduled` campaigns, and a clean rollback path.
