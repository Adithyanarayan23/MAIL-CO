# MAIL-CO Test Suites (`tests/`)

## 1. Purpose

`tests/` houses both the **backend `pytest` verification suite** (`tests/*.py` — 182 tests) and the **frontend Node/Vitest test suites** ([tests/frontend/](./frontend/README.md) — 4 `.mjs` suites + 49 mounted `jsdom` tests). Every test runs completely offline against isolated temporary files and mocked SMTP/Gmail transports—never touching live `.env` credentials, `campaigns.json`, `emails.json`, `mailco.db`, `resumes/`, or external mail servers.

- **Frontend Testing Guide**: [tests/frontend/README.md](./frontend/README.md)
- **Backend Architecture Reference**: [docs/BACKEND_ARCHITECTURE.md](../docs/BACKEND_ARCHITECTURE.md)
- **Security Controls Tested**: [docs/SECURITY.md](../docs/SECURITY.md)

## 2. Backend `pytest` Inventory

| File | Tests | Coverage |
| :--- | ---: | :--- |
| `conftest.py` | Fixtures | Sets `DISABLE_SCHEDULER=1` before importing `app`; redirects all 10 `backend.config` storage/DB/OAuth paths (`DATABASE_FILE`, `CAMPAIGNS_FILE`, `EMAILS_FILE`, `UPLOAD_FOLDER`, `RESUME_FOLDER`, `DRAFTS_FOLDER`, `EMAIL_TEMPLATE_FILE`, `SCHEDULER_LOCK_FILE`, `CLIENT_SECRETS_FILE`, `CREDENTIALS_FILE`) into `tmp_path` (`autouse=True`); installs a fail-fast guard blocking any test from accessing `DEFAULT_PRODUCTION_DATABASE_FILE`; clears pending OAuth states & rate-limiter buckets around each test; sets `config.TESTING = True`; provides `client` (`Host: localhost:5001`), `csrf_headers` (`Origin` + `X-MailCo-Token`), and `sym()` / `owner()` lookup helpers. |
| `test_phase_a_security.py` | `19` | DNS-rebinding `Host` rejection (`403`), `/api/session` `Origin`/`Referer` + `Cache-Control: no-store`, CSRF token enforcement on `POST`, CORS `OPTIONS` preflight bypass, scheduler AST direct-call check, Jinja2 syntax line reporting & `__subclasses__()` sandbox escape rejection, CR/LF header rejection on recipients and `send_email_smtp`, `.xls` upload rejection, minimal `gmail.modify` OAuth scope, one-time PKCE `code_verifier` state restoration & TTL expiry, and AST ban on `print()` and bare `except:`. |
| `test_phase1_step1_1_email_security.py` | `41` | Step 1.1 outbound email security: CR/LF/NUL/multi-address header injection across manual compose, legacy compose, manual campaign, and scheduled campaign sends; single-AST Jinja2 `{% set %}` Subject/body boundary rendering; Unicode names with commas, subjects, multiline bodies & RFC 2231 attachment filenames; disallowed extensions, oversized files, missing attachments, out-of-folder traversal, symlink escapes, post-open TOCTOU swaps & Windows device stems; rejected campaign recipient stats & retry idempotency; and SMTP error redaction. |
| `test_phase1_step1_2_oauth_atomic_security.py` | `24` | Step 1.2 credential, OAuth & atomic persistence security: `atomic_write_bytes`/`atomic_write_text` UTF-8 & POSIX `0o600` behavior, pre- vs. post-replace failure semantics & Windows `PermissionError` retry, restricted `cleanup_stale_temp_files()` sweep safety, 8-thread barrier single-flight credential refresh, callback-vs-refresh race protection, implicit `AuthorizedHttp` transport refresh locking, bidirectional `STORAGE_LOCK`/`CREDENTIALS_LOCK` ordering & monotonic total refresh deadlines, invalid/expired/reused OAuth states (`secrets.compare_digest`), atomic 48-thread `32`-state capacity (`429` without eviction), `/api/gmail/auth` `Origin`/`Referer` checks & fixed `redirect_uri`, unapproved `FRONTEND_URL` fallback, `access_denied` (JSON & browser HTML `postMessage`) & trustworthy token-response scope verification, PKCE round-trip, sentinel secret redaction across emitted handler streams, descendant Google/OAuth loggers, percent-encoded Werkzeug access logs & HTTP responses, and atomic template saves. |
| `test_phase1_step1_3_upload_payload_security.py` | `16` | Step 1.3 upload security & payload validation: exact `5 MB`/`5 MB+1B` & chunked/headerless recipient upload bounds (`413`), `5,000`/`5,001` non-blank rows, `2,000`/`2,001` campaign recipients, `65,536`/`65,537` UTF-8 multibyte template bytes, XLSX zip/ratio/member bombs, fake `<dimension>` streaming, `.csv`<->`.xlsx` mismatches, NUL CSV & `.xls` rejection, Unicode BOM & formula cells, golden-file pandas parity, zero `uploads/` disk writes, sentinel recipient/filename log redaction, JSON type confusion (`415`, `NaN`/`Infinity`, non-object roots, deep nesting, bool-as-int, `365d` schedule horizon), hostile Jinja2 output amplification caps, and pre-lock byte-identical storage preservation. |
| `test_phase1_step1_3_followup.py` | `44` | Step 1.3 targeted completion & resource defenses: sliding-window rate limiter unit & integration tests (exact `ceil` `Retry-After`, window expiry, `max_keys` LRU + expired sweep, 32-thread barrier concurrency, `remote_addr`-only keying, cross-origin budget protection, unthrottled polling/toggles, pre-parse `429` ordering, scheduler isolation), global `nosniff`/`DENY`/`no-store`/`no-referrer` security headers across `200`/`400`/`403`/`404`/`405`/`413`/`429`/`500` & real Werkzeug server, raw-socket & WSGI chunked upload bounding, zero-tempfile multipart upload proof, iterative deep-JSON & duplicate-key rejection, XLSX forged ZIP sizes, `<!DOCTYPE`/`<!ENTITY` billion-laughs & cell-count bombs, `.xlsx`-renamed-to-`.xls` guidance, 14 hostile template filter/method/`%`/AST/loop amplification vectors, shipped template & macro compatibility, legacy saved campaign read/send compatibility, and non-echoing error/scheduler redaction. |
| `test_sqlite_db_foundation.py` | `33` | Step 2.1 SQLite WAL database foundation: SQLite `< 3.37.0` runtime rejection, CWD-independent local path resolution & `:memory:`/URI/UNC rejection, production-DB fail-fast test guard & JSON-only startup verification, WAL/`synchronous=FULL`/`foreign_keys=ON`/`recursive_triggers=ON`/`application_id`/`user_version` initialization & idempotency, read-only pre-classification leaving unrelated (`user_version=0`) and corrupt files byte-for-byte unchanged, LF checksum & structural tamper detection (dropped/altered tables, columns, `STRICT`, indexes, triggers), failed migration DDL + version rollback, `KeyboardInterrupt` rollback & Windows connection handle cleanup, `NULL`-safe historical campaign identity & campaign deletion tombstones (`INSERT OR REPLACE` & overwrite protection), invalid-recipient `invalid:*` namespace isolation & state-transition blocking, calendar UTC timestamp validation & microsecond ordering, thread + `spawn` multi-process initialization races, `DatabaseBusyError` vs. `DatabaseCorruptError`, bidirectional `CREDENTIALS_LOCK`/`STORAGE_LOCK` ordering, and online `Connection.backup()` WAL integrity, mid-backup collision protection, and deadline timeout cleanup. |
| `test_campaign_smoke.py` | `4` | End-to-end mocked-SMTP draft `Send Now` (`status='completed'`, `stats.sent == 3`, `emails.json['sent']` populated), scheduled campaign creation & immediate cancellation, `run_scheduler_tick_once()` claiming & delivering a due scheduled campaign, and `DELETE /api/campaigns/<id>`. |
| `test_route_map.py` | `1` | Pins all 28 `(rule, methods)` entries on `app.url_map` so refactors never accidentally drop or alter routes. |

## 3. Running All Verification Suites

Run from the repository root (`MAIL-CO/`):

```bash
# Backend pytest suite (149 tests)
python -B -m pytest tests -q -p no:cacheprovider

# Frontend mounted Vitest suites (28 hook tests + 5 coordinator integration tests)
npm run test:hooks
npm run test:app

# Frontend Node static, utility, SSR, and Flask test_client() contract suites
node tests/frontend/test_api_service.mjs
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_pages_rendering.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs

# Production bundle verification
npm run build
```

## 4. Known Test Coverage Gaps (Recorded in Phase 0 Audit)

- Dedicated backend unit tests for `backend/routes/{compose,emails,resume}.py` (e.g., `POST /api/compose/send` attachment containment, `POST /api/emails/sync` message parsing, `%PDF-` magic-header rejection, and `recover_interrupted_campaigns()` crash recovery) are not yet separated into standalone `pytest` modules (scheduled alongside Phase 1 & Phase 2 hardening in [docs/ROADMAP.md](../docs/ROADMAP.md)).
