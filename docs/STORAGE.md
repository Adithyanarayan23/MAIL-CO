# MAIL-CO Storage & Persistence Architecture (`docs/STORAGE.md`)

> **Scope Notice**: Documents MAIL-CO's **current** file-based persistence and locking implementation ([backend/storage.py](../backend/storage.py), [backend/config.py](../backend/config.py), [backend/campaigns/scheduler.py](../backend/campaigns/scheduler.py)), followed by the **approved Phase 2 SQLite WAL migration** summary (specified in [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md) and [docs/ROADMAP.md](./ROADMAP.md)).

---

## 1. Current Local File Layout & Git Isolation

All runtime data lives in the repository working directory (redirected into `tmp_path` during tests via `PATCHED_PATHS` in [tests/conftest.py](../tests/conftest.py), lines 18–28). Every user-data and credential path is excluded by [.gitignore](../.gitignore):

| Path (`backend/config.py`) | Format | Atomic Write? | Lock / Guard | Writer(s) & Reader(s) |
| :--- | :--- | :---: | :--- | :--- |
| `campaigns.json` (`CAMPAIGNS_FILE`) | JSON `list[Campaign]` | **Yes** (`_atomic_write_json`) | `STORAGE_LOCK` (`threading.RLock`) | `storage.py:{load_campaigns,save_campaigns}` |
| `emails.json` (`EMAILS_FILE`) | JSON `{"inbox": [], "sent": [], "drafts": []}` | **Yes** (`_atomic_write_json`) | `STORAGE_LOCK` (`threading.RLock`) | `storage.py:{load_emails,save_emails}` |
| `scheduler.lock` (`SCHEDULER_LOCK_FILE`) | 1-byte OS lockfile | OS descriptor lock | `SchedulerFileLock` (`msvcrt` / `fcntl`) | `campaigns/scheduler.py` (`start_campaign_scheduler`) |
| `resumes/<name>.pdf` (`RESUME_FOLDER`) | Single active PDF | **Yes** (`.upload_<ms>.tmp` + `os.replace`) | `_resolve_safe_resume_path` + `normcase` cleanup | `routes/resume.py`, `resume.py`, `campaigns/sender.py` |
| `email_template.txt` (`EMAIL_TEMPLATE_FILE`) | Plain-text Jinja2 *(tracked default)* | **No** (`open(..., "w")`) | `_validate_template_source` pre-check | `routes/templates.py`, `templates_engine.py`, `campaigns/sender.py` |
| `gmail_credentials.json` (`CREDENTIALS_FILE`) | Google OAuth JSON | **No** (`open(..., "w")`) | None *(Phase 1 fix)* | `routes/gmail.py:gmail_callback`, `gmail_service.py:get_gmail_service` |
| `client_secret.json` (`CLIENT_SECRETS_FILE`) | Google Cloud OAuth client JSON | Read-only | User-supplied | `routes/gmail.py` |
| `uploads/` (`UPLOAD_FOLDER`) | `.csv`/`.xlsx` & `compose_*` files | `file.save()` | `secure_filename` + `16 MB` cap | `routes/recipients.py`, `routes/compose.py` |
| `drafts/` (`DRAFTS_FOLDER`) | Directory created at boot | — | Currently unused on disk (drafts stored in `emails.json['drafts']`) | `backend/__init__.py:37-38` |

---

## 2. Crash-Safe JSON Persistence & `STORAGE_LOCK` (`backend/storage.py`)

1. **Reentrant In-Process Lock (`STORAGE_LOCK = threading.RLock()`, `storage.py:18`)**:
   - Protects every `load_campaigns()`, `save_campaigns()`, `load_emails()`, and `save_emails()` call (`storage.py:55-82`).
   - Uses `RLock` so compound transactional blocks (`with STORAGE_LOCK:` in `routes/campaigns.py`, `routes/emails.py`, `routes/compose.py`, `campaigns/sender.py`, and `campaigns/scheduler.py`) can safely call `load_*()` and `save_*()` without deadlocking.
   - **Strict Non-Blocking Rule**: `STORAGE_LOCK` is **never** held across `send_email_smtp()`, `time.sleep()`, or Gmail REST API calls (`sync_emails`, `toggle_star_email`, `toggle_read_email`).
2. **Atomic File Replacement (`_atomic_write_json`, `storage.py:21-53`)**:
   - Creates a sibling temporary file (`tempfile.mkstemp(prefix=".<name>.", suffix=".tmp", dir=parent_dir)`) on the **same filesystem volume** as the target path.
   - Writes formatted JSON, flushes Python buffers (`tmp_file.flush()`), forces disk sync (`os.fsync(tmp_file.fileno())`), and atomically swaps via `os.replace(temp_path, target_path)` (cleaning up `temp_path` on exception).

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

## 4. Current Storage Limitations (Addressed in Phases 1 & 2)

1. **Non-atomic writes on `gmail_credentials.json` and `email_template.txt`**: Fixed in **Phase 1** ([docs/SECURITY.md](./SECURITY.md)) using locked sibling temp-file + `os.fsync` + `os.replace` (with `0o600` permissions on credential files).
2. **Orphaned temporary files in `uploads/`**: `upload_recipients` writes persistent `uploads/<filename>` files; fixed in **Phase 1** by parsing via temporary files deleted in `finally`.
3. **Single-process memory lock & full-file rewrites**: `STORAGE_LOCK` is in-process only, `campaigns.json` and `emails.json` cannot commit in a single cross-file ACID transaction, and each recipient state change rewrites the full JSON array.

---

## 5. Approved Phase 2 Evolution: SQLite WAL (`mailco.db`)

Per [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md) and [docs/ROADMAP.md §Phase 2](./ROADMAP.md#phase-2--sqlite-migration--reliable-background-sending), Phase 2 migrates `campaigns.json` and `emails.json` to Python's built-in `sqlite3` (`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000`) with `BEGIN IMMEDIATE` row-level claiming (`queued` campaigns, `in_flight` and `uncertain` recipients), mandatory pre-migration JSON backups, verified one-time import preserving all `scheduled` campaigns, and a clean rollback path.
