# MAIL-CO Test Suites (`tests/`)

## 1. Purpose

`tests/` houses both the **backend `pytest` verification suite** (`tests/*.py` — 24 tests) and the **frontend Node/Vitest test suites** ([tests/frontend/](./frontend/README.md) — 4 `.mjs` suites + 31 mounted `jsdom` tests). Every test runs completely offline against isolated temporary files and mocked SMTP/Gmail transports—never touching live `.env` credentials, `campaigns.json`, `emails.json`, `resumes/`, or external mail servers.

- **Frontend Testing Guide**: [tests/frontend/README.md](./frontend/README.md)
- **Backend Architecture Reference**: [docs/BACKEND_ARCHITECTURE.md](../docs/BACKEND_ARCHITECTURE.md)
- **Security Controls Tested**: [docs/SECURITY.md](../docs/SECURITY.md)

## 2. Backend `pytest` Inventory

| File | Lines | Tests | Coverage |
| :--- | ---: | ---: | :--- |
| `conftest.py` | 88 | Fixtures | Sets `DISABLE_SCHEDULER=1` before importing `app`; redirects all 9 `backend.config` storage/OAuth paths (`CAMPAIGNS_FILE`, `EMAILS_FILE`, `UPLOAD_FOLDER`, `RESUME_FOLDER`, `DRAFTS_FOLDER`, `EMAIL_TEMPLATE_FILE`, `SCHEDULER_LOCK_FILE`, `CLIENT_SECRETS_FILE`, `CREDENTIALS_FILE`) into `tmp_path` (`autouse=True`); sets `config.TESTING = True`; provides `client` (`Host: localhost:5001`), `csrf_headers` (`Origin` + `X-MailCo-Token`), and `sym()` / `owner()` lookup helpers. |
| `test_phase_a_security.py` | 193 | `19` | DNS-rebinding `Host` rejection (`403`), `/api/session` `Origin`/`Referer` + `Cache-Control: no-store`, CSRF token enforcement on `POST`, CORS `OPTIONS` preflight bypass, scheduler AST direct-call check, Jinja2 syntax line reporting & `__subclasses__()` sandbox escape rejection, CR/LF header sanitization on recipients and `send_email_smtp`, `.xls` upload rejection, minimal `gmail.modify` OAuth scope, one-time PKCE `code_verifier` state restoration & TTL expiry, and AST ban on `print()` and bare `except:`. |
| `test_campaign_smoke.py` | 76 | `4` | End-to-end mocked-SMTP draft `Send Now` (`status='completed'`, `stats.sent == 3`, `emails.json['sent']` populated), scheduled campaign creation & immediate cancellation, `run_scheduler_tick_once()` claiming & delivering a due scheduled campaign, and `DELETE /api/campaigns/<id>`. |
| `test_route_map.py` | 44 | `1` | Pins all 28 `(rule, methods)` entries on `app.url_map` so refactors never accidentally drop or alter routes. |

## 3. Running All Verification Suites

Run from the repository root (`MAIL-CO/`):

```bash
# Backend pytest suite (24 tests)
python -B -m pytest tests -q -p no:cacheprovider

# Frontend mounted Vitest suites (27 hook tests + 4 coordinator integration tests)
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
