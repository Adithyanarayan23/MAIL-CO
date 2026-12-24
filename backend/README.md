# MAIL-CO Backend Package (`backend/`)

## 1. Purpose

`backend/` implements the local Flask REST API server (`127.0.0.1:5001`), per-process Host/Origin/CSRF protection, atomic JSON persistence, sandboxed Jinja2 email rendering, Gmail App Password SMTP delivery, Gmail OAuth 2.0 reply/label synchronization, single-PDF resume storage, and the persistent background campaign scheduler.

Importing `backend` or calling `create_app()` (`backend/__init__.py`) has zero thread side effects (it creates runtime folders `uploads/`, `resumes/`, and `drafts/` and registers blueprints); background scheduler startup lives in root [app.py](../app.py).

- **Full Backend Architecture & Audit**: [docs/BACKEND_ARCHITECTURE.md](../docs/BACKEND_ARCHITECTURE.md)
- **REST API Reference**: [docs/API_REFERENCE.md](../docs/API_REFERENCE.md)
- **Storage & Locking Reference**: [docs/STORAGE.md](../docs/STORAGE.md)
- **Security Controls & Phase 1 Hardening**: [docs/SECURITY.md](../docs/SECURITY.md)

## 2. Module Inventory & Responsibilities

| File / Subpackage | Lines | Key Exports / Entry Points | Responsibility |
| :--- | ---: | :--- | :--- |
| `__init__.py` | 48 | `create_app`, `PROJECT_ROOT` | Builds the `Flask("app")` instance (`16 MB` upload cap), configures `CORS` on `/api/*`, ensures runtime folders exist, and registers all 9 blueprints. |
| `config.py` | 189 | `_get_smtp_credentials`, `_get_misfire_grace_seconds`, path/throttle/OAuth constants | Loads `.env`, resolves live SMTP credentials and misfire grace windows while honoring test `monkeypatch` overrides, and defines file paths and header aliases. |
| `security.py` | 97 | `bp`, `ALLOWED_ORIGINS`, `ALLOWED_HOSTS`, `SESSION_CSRF_TOKEN`, `_enforce_local_api_security`, `get_session_token` | Enforces DNS-rebinding `Host` checks, `Origin`/`Referer` validation, constant-time `X-MailCo-Token` CSRF checks, `GET /api/session`, and JSON `413` errors. |
| `storage.py` | 361 | `STORAGE_LOCK`, `atomic_write_bytes`, `atomic_write_text`, `cleanup_stale_temp_files`, `load_campaigns`, `save_campaigns`, `load_emails`, `save_emails` | Reentrant thread lock (`RLock`) with bidirectional lock-ordering checks against `CREDENTIALS_LOCK` and active SQLite transactions, plus crash-safe atomic JSON persistence (active throughout Step 2.1). |
| `db_schema.py` | 730 | `MAILCO_APPLICATION_ID`, `CURRENT_SCHEMA_VERSION`, `MigrationSpec`, `SCHEMA_MIGRATIONS`, `utc_now_canonical`, `validate_canonical_utc_timestamp`, `build_recipient_identity`, `inspect_schema_integrity_problems` | Step 2.1 SQLite `v1` `STRICT` DDL registry (6 tables, 9 triggers, 14 indexes), LF-normalized SHA-256 checksums, calendar UTC validator, and structural schema verifier. |
| `db.py` | 815 | `initialize_database`, `open_connection`, `read_transaction`, `write_transaction`, `allocate_next_campaign_id`, `compute_campaign_recipient_stats`, `backup_database`, `resolve_database_path` | Step 2.1 SQLite WAL foundation (`SQLite >= 3.37.0`), read-only pre-classification, atomic per-statement migrations, explicit Windows-safe connection cleanup, and online backup (not called on app startup until Step 2.2). |
| `helpers.py` | 134 | `_utc_now`, `_format_utc_iso`, `_validate_timezone_identifier`, `_parse_aware_utc_timestamp`, `_sanitize_header_text`, `_is_valid_recipient_email` | Aware UTC timestamp parsing, `zoneinfo` traversal-safe validation, spreadsheet cell normalization, and SMTP CR/LF header sanitization. |
| `mailer.py` | 52 | `send_email_smtp` | Sends plain-text outreach emails (with optional PDF attachment) over `smtplib.SMTP_SSL("smtp.gmail.com", 465)`. |
| `templates_engine.py` | 80 | `_SANDBOXED_JINJA_ENV`, `_validate_template_source`, `extract_template_subject_pattern` | Configures `SandboxedEnvironment`, trial-renders templates on save with line-accurate syntax errors, and extracts Gmail search subject stems. |
| `recipients.py` | 99 | `_normalize_recipient_entry`, `_normalize_recipients_list` | Maps CSV/Excel column aliases (`RECIPIENT_HEADER_ALIASES`), combines `first name` + `last name`, and case-insensitively deduplicates with non-destructive field backfilling. |
| `resume.py` | 42 | `_resolve_safe_resume_path`, `_list_resume_files`, `_get_active_resume_path` | Enforces `.pdf` extension and `RESUME_FOLDER` path containment, returning the most recently modified active resume. |
| `gmail_service.py` | 97 | `_store_oauth_state`, `_consume_oauth_state`, `get_gmail_service` | Manages 10-minute TTL PKCE OAuth state entries under `_OAUTH_STATE_LOCK` and builds/refreshes authenticated Gmail v1 clients. |
| [campaigns/](./campaigns/README.md) | 3 files | `execute_campaign_send`, `start_campaign_scheduler`, `run_scheduler_tick_once`, `recover_interrupted_campaigns` | Recipient delivery record accounting, shared 3-phase campaign send pipeline, OS lockfile, startup recovery, and 5s daemon scheduler. |
| [routes/](./routes/README.md) | 8 files | `campaigns_bp`, `compose_bp`, `emails_bp`, `gmail_bp`, `health_bp`, `recipients_bp`, `resume_bp`, `templates_bp` | Thin HTTP route blueprints mounted under `/api/*`. |

## 3. Dependency Boundaries

- Downward flow: `app.py -> backend/__init__.py -> backend/routes/* -> backend/campaigns/* -> backend/{storage,mailer,gmail_service,templates_engine,recipients,resume,security} -> backend/{helpers,config}`.
- Always import configuration as `from backend import config` and read `config.<ATTR>` at call time (never `from backend.config import CAMPAIGNS_FILE`) so test `monkeypatch` fixtures in [tests/conftest.py](../tests/conftest.py) redirect all file paths into `tmp_path`.
- Never hold `STORAGE_LOCK` during network I/O (`smtplib`, Gmail REST API) or `time.sleep()`.

## 4. Running & Testing

```bash
python app.py                                      # Start local API + scheduler on 127.0.0.1:5001
python -B -m pytest tests -q -p no:cacheprovider   # Run all 182 isolated backend tests
```
