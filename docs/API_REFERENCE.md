# MAIL-CO REST API Reference (`docs/API_REFERENCE.md`)

> **Scope Notice**: Documents all **27 `/api/*` endpoints** (plus Flask's default `/static/<path:filename>`) currently mounted by `create_app()` ([backend/__init__.py](../backend/__init__.py)) and pinned by [tests/test_route_map.py](../tests/test_route_map.py). Planned Phase 2 background-sending changes (`HTTP 202` on `/send` and `/recipients/resolve`) are explicitly marked at the bottom and specified in [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md).

---

## 1. Transport, Headers & Security Rules

Enforced globally on `/api/*` by `_enforce_local_api_security()` ([backend/security.py](../backend/security.py), lines 60–81) and `apiRequest()` ([frontend/services/api.js](../frontend/services/api.js)):

- **Base URL**: `http://127.0.0.1:5001/api` (proxied from `http://localhost:3000/api` by Vite).
- **`Host` Allowlist (all methods except `OPTIONS`)**: Must be `localhost`, `localhost:5001`, `127.0.0.1`, or `127.0.0.1:5001`; otherwise returns `403 {"error": "Untrusted Host header"}`.
- **CSRF & `Origin` Protection (`POST`, `PUT`, `PATCH`, `DELETE`, plus `Origin`/`Referer` on `GET /api/session` and `GET /api/gmail/auth`)**:
  - Requires `Origin` (or `Referer` origin fallback) in `ALLOWED_ORIGINS` (`http://localhost:{3000,3001,5173}` or `http://127.0.0.1:{3000,3001,5173}`).
  - State-changing requests require header `X-MailCo-Token: <token>` matching `SESSION_CSRF_TOKEN`, else `403 {"error": "Missing or invalid CSRF token"}`.
- **Request & Attachment Limits**:
  - Global request body limit: `16 MB` (`MAX_CONTENT_LENGTH`), returning `413 {"error": "File too large. Maximum allowed upload size is 16 MB."}` (`request_entity_too_large` in `backend/security.py:94-97`).
  - Email attachments (`backend/config.py` & `backend/email_security.py`): max **`5` files** per email (`MAX_ATTACHMENTS_COUNT`), **`10 MB` per file** (`MAX_ATTACHMENT_SIZE_BYTES`, also enforced on `POST /api/resume/upload`), **`15 MB` combined** per email (`MAX_TOTAL_ATTACHMENTS_BYTES`), and allowlisted extensions **`ALLOWED_ATTACHMENT_EXTENSIONS`**: `.pdf`, `.doc`, `.docx`, `.txt`, `.md`, `.rtf`, `.png`, `.jpg`, `.jpeg`, `.csv`, `.xlsx`, `.ppt`, `.pptx`. Disallowed extensions, Windows reserved device names (`CON.pdf`, `NUL.pdf`), oversized files, missing files, path/symlink escapes outside `uploads/` or `resumes/`, or CR/LF/NUL control characters in filenames/headers return **`HTTP 400`**.

---

## 2. Session & Health Endpoints

| Method & Path | Handler (`file:function`) | CSRF Required | Request | Responses |
| :--- | :--- | :---: | :--- | :--- |
| `GET /api/health` | `backend/routes/health.py:health` | No | — | `200 {"status": "ok"}` |
| `GET /api/session` | `backend/security.py:get_session_token` | Trusted `Origin`/`Referer` required | — | `200 {"token": "<random-urlsafe-token>"}` (`Cache-Control: no-store`); `403` if untrusted origin |

---

## 3. Campaign & Analytics Endpoints (`backend/routes/campaigns.py`)

| Method & Path | Function | CSRF | Request Payload | Success & Error Responses |
| :--- | :--- | :---: | :--- | :--- |
| `GET /api/campaigns` | `get_campaigns` (`L25`) | No | — | `200 Array<Campaign>` |
| `POST /api/campaigns` | `create_campaign` (`L32`) | Yes | JSON `{ name: str, recipients: list[dict\|str], attachResume?: bool, scheduledAt?: str, scheduledTimezone?: str }` | `201 Campaign` (`status: "draft"` or `"scheduled"`); `400` if missing/oversized (`> 200` chars) or CR/LF-injected `name`, 0 valid emails, malformed email or CR/LF/control chars in any recipient field, naive/invalid/past `scheduledAt`, invalid IANA `scheduledTimezone`, or `scheduledTimezone` without `scheduledAt` |
| `GET /api/campaigns/<int:campaign_id>` | `get_campaign` (`L167`) | No | — | `200 Campaign`; `404 {"error": "Campaign not found"}` *(API-only; React UI reads list from `GET /api/campaigns`)* |
| `DELETE /api/campaigns/<int:campaign_id>` | `delete_campaign` (`L177`) | Yes | — | `200 {"success": true}`; `409` if `status == "sending"` |
| `POST /api/campaigns/<int:campaign_id>/send` | `send_campaign` (`L222`) -> `sender.py:execute_campaign_send` | Yes | — | **Current (synchronous)**: `200 { success: true, sent, skipped, failed, partialFailure?, cancelled?, resumeAttached, campaign }` (individual recipients rejected for header/template-variable validation are marked `status: "failed"` with reason while remaining recipients continue); `400` invalid `From` sender config, missing/oversized/uncontained resume PDF, 0 valid recipients, or 100% recipient validation failure; `404` not found; `409` already `sending` or `cancelled`; `500` missing `.env` creds, template error, or all recipients failed via SMTP |
| `POST /api/campaigns/<int:campaign_id>/cancel` | `cancel_campaign` (`L215`) | Yes | — | `200 { success: true, status: "cancelled", cancelRequested: false, campaign }` (when `scheduled`); `200 { success: true, status: "sending", cancelRequested: true, message, campaign }` (when `sending`); `404` not found; `409` if `draft`, `completed`, `failed`, or `cancelled` |
| `GET /api/analytics` | `get_analytics` (`L184`) | No | — | `200 { totalCampaigns, totalSent, totalOpened, totalReplied, openRate, replyRate }` *(Note: `opened`/`replied` currently remain `0`; no tracking pixel/reply matcher exists yet)* |

---

## 4. Recipient, Resume & Template Endpoints

| Method & Path | Handler (`file:function`) | CSRF | Request Payload | Success & Error Responses |
| :--- | :--- | :---: | :--- | :--- |
| `POST /api/recipients/upload` | `backend/routes/recipients.py:upload_recipients` | Yes | `multipart/form-data` (`file`: `.csv` or `.xlsx`) | `200 { success: true, recipients: Array<{email,name,company,position,industry,location}>, count }`; `400` missing/empty/unsupported file, parse error, or CR/LF/control chars in recipient cells; `500` sanitized unexpected error | |
| `GET /api/resume` | `backend/routes/resume.py:get_resume` | No | — | `200 { name, filename, filepath, size, uploadedAt, metadata: null }`; `404 {"error": "No resume found"}` |
| `POST /api/resume/upload` | `backend/routes/resume.py:upload_resume` | Yes | `multipart/form-data` (`file`: PDF starting with `%PDF-`) | `200 { success: true, name, filename, filepath, size, uploadedAt, metadata: null }`; `400` missing file, non-`.pdf`, invalid `%PDF-` magic bytes, 0-byte file, or `> 10 MB` PDF | |
| `DELETE /api/resume/<filename>` | `backend/routes/resume.py:delete_resume` | Yes | — | `200 {"success": true}`; `400` invalid/non-PDF filename; `404` file not found |
| `GET /api/template` | `backend/routes/templates.py:get_template` | No | — | `200 { success: true, content: str }`; `500` sanitized read error |
| `POST /api/template` | `backend/routes/templates.py:save_template` | Yes | JSON `{ content: str }` | `200 {"success": true}` (atomic UTF-8 write under `TEMPLATE_LOCK`); `400` invalid JSON body, Jinja2 syntax error (with line number), sandbox `SecurityError`, or sample-render failure; `503` template save lock busy; `500` sanitized write error (previous valid template preserved) |

---

## 5. Gmail OAuth, Mailbox & Compose Endpoints

| Method & Path | Handler (`file:function`) | CSRF | Request Payload | Success & Error Responses |
| :--- | :--- | :---: | :--- | :--- |
| `GET /api/gmail/status` | `backend/routes/gmail.py:gmail_status` | No | — | `200 {"connected": true, "email": "..."}` or `200 {"connected": false}` |
| `GET /api/gmail/auth` | `backend/routes/gmail.py:gmail_auth` | Trusted `Origin`/`Referer` required | — | `200 {"auth_url": "...", "state": "..."}` (uses fixed `config.GMAIL_REDIRECT_URI`); `400` missing `client_secret.json`; `403` missing/untrusted `Origin` or `Referer`; `429` `32` valid pending OAuth states already active (expired states purged first, valid states never evicted); `500` sanitized OAuth init error |
| `GET /api/gmail/callback` | `backend/routes/gmail.py:gmail_callback` | No (constant-time PKCE `state` validated) | Query `?code=...&state=...&scope=...` (or `?error=...`) | `200 text/html` (`Cache-Control: no-store`, `Referrer-Policy: no-referrer`) redirecting/postMessaging to `ALLOWED_ORIGINS`-validated frontend origin (never `"*"`); `400` `error=access_denied` (or provider error), missing/invalid `code`, invalid/expired/reused `state`, granted-scope mismatch against `config.SCOPES`, or missing `client_secret.json`; `503` credential lock timeout; `500` sanitized token exchange or persistence error (Werkzeug access-log query strings redacted) |
| `POST /api/emails/sync` | `backend/routes/emails.py:sync_emails` | Yes | — | `200 { success: true, synced, inbox, sent }`; `401 {"error": "Gmail not connected"}`; `500` sanitized Gmail API / sync error |
| `GET /api/emails` | `backend/routes/emails.py:get_emails` | No | Query `?folder=inbox\|sent\|drafts\|starred\|all` (default `inbox`) | `200 Array<EmailRecord>` |
| `POST /api/emails/<email_id>/star` | `backend/routes/emails.py:toggle_star_email` | Yes | — | `200 { success: true, starred: bool }`; `404` email not found |
| `POST /api/emails/<email_id>/read` | `backend/routes/emails.py:toggle_read_email` | Yes | Optional JSON `{ read?: bool }` (toggles if omitted) | `200 { success: true, read: bool }`; `404` email not found |
| `POST /api/email/send` | `backend/routes/compose.py:send_single_email` | Yes | `multipart/form-data` (`to`, `subject`, `body`, `files*`) | **Active UI compose route**: `200 { success: true, message: "Email sent successfully" }`; `400` missing creds/fields, malformed `to`, CR/LF/control chars in `From`/`to`/`subject`/filename, disallowed attachment extension, `> 5` files, `> 10 MB` file, or `> 15 MB` total attachments; `500` sanitized SMTP delivery error |
| `POST /api/compose/send` | `backend/routes/compose.py:send_composed_email` | Yes | JSON `{ to, subject, body, attachments?: list[str] }` | *(Legacy/API route — uses shared `email_security` builder)*: `200 { success: true, message }`; `400` invalid JSON/types, missing/malformed/CR-LF `From`/`to`/`subject`/filename, missing attachment file, disallowed extension, `> 5` files, `> 10 MB` file, `> 15 MB` total, or `realpath` path/symlink outside `uploads/`/`resumes/`; `500` missing creds or sanitized SMTP error (saves draft on SMTP failure) |
| `POST /api/compose/upload` | `backend/routes/compose.py:upload_compose_attachment` | Yes | `multipart/form-data` (`file`) | *(Legacy/API route — stores collision-safe `compose_<12hex>__<unicode_name>`)*: `200 { success: true, filepath, filename }`; `400` missing file, CR/LF/invalid filename, disallowed extension, or `> 10 MB` file; `500` sanitized save error |
| `GET /api/drafts` | `backend/routes/emails.py:get_drafts` | No | — | *(API route; UI reads drafts via `GET /api/emails?folder=all`)*: `200 Array<DraftRecord>` |
| `DELETE /api/drafts/<draft_id>` | `backend/routes/emails.py:delete_draft` | Yes | — | *(API route)*: `200 {"success": true}` |

---

## 6. Planned Phase 2 API Additions (Not Yet Implemented)

Approved in [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md) for Phase 2:
- `POST /api/campaigns/<int:campaign_id>/send` will return **`HTTP 202 Accepted`** (`{ success: true, accepted: true, status: "queued", campaign }`) after synchronous preflight validation, supporting `draft` and explicit `Retry Unsent` on `failed`/`cancelled` campaigns (returning `503` on worker unavailability).
- `POST /api/campaigns/<int:campaign_id>/recipients/resolve` (`{ email, action: "mark_sent" | "allow_resend" }`) will allow manual resolution of `uncertain` recipients.
