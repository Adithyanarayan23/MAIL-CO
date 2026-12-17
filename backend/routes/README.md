# Backend API Blueprints (`backend/routes/`)

## 1. Purpose

`backend/routes/` contains the eight domain Flask blueprints registered by `create_app()` in [backend/__init__.py](../__init__.py) (alongside `security.bp` in [backend/security.py](../security.py)). Route modules parse HTTP payloads, enforce endpoint validation, delegate business/storage work to `backend/*` services, and return JSON responses (plus one HTML post-OAuth redirect in `gmail_callback`).

- **Complete Endpoint Contracts**: [docs/API_REFERENCE.md](../../docs/API_REFERENCE.md)
- **Security & CSRF Rules**: [docs/SECURITY.md](../../docs/SECURITY.md)
- **Parent Package**: [backend/README.md](../README.md)

## 2. Blueprint Inventory

| File | Lines | Blueprint | Mounted Endpoints | Responsibilities |
| :--- | ---: | :--- | :--- | :--- |
| `__init__.py` | 1 | — | — | Package docstring marker. |
| `campaigns.py` | 291 | `campaigns` | `GET/POST /api/campaigns`<br>`GET/DELETE /api/campaigns/<int:campaign_id>`<br>`POST /api/campaigns/<int:campaign_id>/send`<br>`POST /api/campaigns/<int:campaign_id>/cancel`<br>`GET /api/analytics` | Draft & scheduled campaign creation (UTC/IANA validation), retrieval, deletion (`409` while `'sending'`), synchronous `Send Now`, scheduled/cooperative cancellation, and aggregate analytics KPIs. |
| `compose.py` | 222 | `compose` | `POST /api/email/send`<br>`POST /api/compose/send`<br>`POST /api/compose/upload` | Active multipart compose sender (`POST /api/email/send` used by React `useCompose`), plus JSON attachment-path compose (`POST /api/compose/send` with `UPLOAD_FOLDER`/`RESUME_FOLDER` containment and draft-on-error fallback) and attachment upload (`POST /api/compose/upload`). |
| `emails.py` | 326 | `emails` | `POST /api/emails/sync`<br>`GET /api/emails`<br>`POST /api/emails/<email_id>/star`<br>`POST /api/emails/<email_id>/read`<br>`GET /api/drafts`<br>`DELETE /api/drafts/<draft_id>` | Syncs up to 50 template-subject Gmail messages outside `STORAGE_LOCK`, normalizes local folder queries (`inbox`, `sent`, `drafts`, `starred`, `all`), toggles `starred`/`read` with best-effort Gmail label sync, and manages saved drafts. |
| `gmail.py` | 127 | `gmail` | `GET /api/gmail/auth`<br>`GET /api/gmail/callback`<br>`GET /api/gmail/status` | Starts PKCE Google OAuth 2.0 flows (`client_secret.json`), exchanges authorization codes into `gmail_credentials.json` without leaking tokens in redirect URLs, and verifies live Gmail profile status. |
| `health.py` | 11 | `health` | `GET /api/health` | Liveness check (`{"status": "ok"}`). |
| `recipients.py` | 55 | `recipients` | `POST /api/recipients/upload` | Parses `.csv` and `.xlsx` uploads (`openpyxl`) via `pandas` and returns normalized, deduplicated recipient objects. |
| `resume.py` | 128 | `resume` | `GET /api/resume`<br>`POST /api/resume/upload`<br>`DELETE /api/resume/<filename>` | Validates `%PDF-` magic bytes and non-zero size, atomically replaces the single active PDF in `resumes/` (`os.path.normcase`-safe on Windows), returns metadata, and deletes active/orphaned PDFs. |
| `templates.py` | 42 | `templates` | `GET/POST /api/template` | Reads and saves `email_template.txt` after sandboxed Jinja2 syntax and sample-data trial rendering (`_validate_template_source`). |

*(Note: `GET /api/session` is registered on `security.bp` in [backend/security.py](../security.py). The full URL map is pinned by [tests/test_route_map.py](../../tests/test_route_map.py).)*

## 3. Adding or Changing a Route

1. Every `/api/*` request passes through `_enforce_local_api_security()` (`Host` allowlist on all methods; `Origin`/`Referer` + `X-MailCo-Token` on `POST`/`PUT`/`PATCH`/`DELETE`).
2. Wrap compound JSON read-modify-write operations in `with STORAGE_LOCK:` and perform all SMTP/Gmail network calls outside `STORAGE_LOCK`.
3. Update [tests/test_route_map.py](../../tests/test_route_map.py) and [docs/API_REFERENCE.md](../../docs/API_REFERENCE.md) whenever adding, removing, or changing a route or HTTP method.
