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
- **Global Response Security Headers (`backend/security.py:_apply_global_security_headers`)**:
  - **All responses (`200`, `400`, `403`, `404`, `405`, `413`, `429`, `500`)**: `X-Content-Type-Options: nosniff` and `X-Frame-Options: DENY`.
  - **Sensitive endpoints (`/api/session`, `/api/gmail/*`, `/api/emails*`, `/api/drafts*`)**: `Cache-Control: no-store`.
  - **Token & OAuth callback endpoints (`/api/session`, `/api/gmail/callback`)**: `Referrer-Policy: no-referrer`.
  - **Compatibility safeguards**: `Cross-Origin-Opener-Policy` is intentionally omitted so `window.opener.postMessage` continues working in the Gmail OAuth popup; the frontend HTML document's referrer policy is never set to `no-referrer` so `_request_origin_is_trusted()` retains its `Referer` fallback.
- **Endpoint Rate Limiting (`backend/rate_limit.py`, `frontend/services/api.js`)**:
  - Thread-safe in-process sliding-window rate limiter using `time.monotonic`, bounded to `4,096` tracked keys (LRU eviction + expired-bucket pruning), and keyed strictly on `request.remote_addr` (`X-Forwarded-For`, `X-Real-IP`, and `Forwarded` are ignored).
  - Runs **after** `Host`, `Origin`/`Referer`, and `X-MailCo-Token` validation (so cross-origin pages cannot consume the user's rate-limit budget) and **before** body reads, parsing, network calls, or storage mutations.
  - Exceeding a limit returns **`HTTP 429 Too Many Requests`** with header `Retry-After: <ceil_seconds>` and JSON `{"error": "Rate limit exceeded. Please wait <N> seconds before trying again.", "retryAfterSeconds": <N>}`. `frontend/services/api.js` surfaces the wait duration in `error.message` / `error.retryAfterSeconds` and **never** auto-retries `429` or triggers `403` CSRF rotation.
  - **Unthrottled routes**: 5-second `GET /api/campaigns` polling, `GET /api/emails` listing, `GET /api/analytics`, `GET /api/template`, `GET /api/resume`, `GET /api/gmail/status`, `GET /api/health`, `GET /api/session`, frequent `POST /api/emails/<id>/star` & `POST /api/emails/<id>/read` toggles, and direct Python background-scheduler calls to `execute_campaign_send()`.
- **Request, Upload & Payload Validation Limits (`backend/config.py`, `backend/payload_validation.py`)**:
  - **Validation Execution Order (all state-changing endpoints)**: `Host` + `Origin`/`Referer` + `X-MailCo-Token` (`403`) -> endpoint rate limit (`429`) -> bounded stream byte size (`413`, enforced even when `Content-Length` is omitted or chunked) -> `Content-Type` media check (`415`) -> strict RFC 8259 JSON object parse (iterative bracket-depth pre-check + non-recursive tree walk `<= 16`, rejecting **duplicate object keys**, `NaN`/`Infinity`, non-object roots, `> 2^53-1` integers, `bool`-as-`int`, and unknown keys with `400`) -> schema & semantic validation (`400`) — **all before acquiring `STORAGE_LOCK` or mutating disk files**.
  - **Standard Error Shape**: `{"error": "<safe human-readable message>"}` (`400` validation, `403` auth/CSRF, `404` not found, `405` method not allowed, `409` state conflict, `413` payload too large, `415` unsupported media type, `429` rate limit / OAuth state capacity, `500` sanitized server error, `503` lock timeout). Never echoes raw exception strings, invalid input values, file contents, or recipient lists.
  - **Email attachments (`backend/email_security.py`)**: max **`5` files** (`MAX_ATTACHMENTS_COUNT`), **`10 MB` per file** (`MAX_ATTACHMENT_SIZE_BYTES`, shared with `POST /api/resume/upload`), **`15 MB` combined** (`MAX_TOTAL_ATTACHMENTS_BYTES`), allowlisted **`ALLOWED_ATTACHMENT_EXTENSIONS`** (`.pdf`, `.doc`, `.docx`, `.txt`, `.md`, `.rtf`, `.png`, `.jpg`, `.jpeg`, `.csv`, `.xlsx`, `.ppt`, `.pptx`).

### Endpoint Rate Limits Table (`backend/rate_limit.py`)

| Endpoint | Limit / Window | Rationale Against Real UI Usage |
| :--- | :---: | :--- |
| `POST /api/recipients/upload` | `20` / `60s` | Allows rapid iterative CSV/XLSX fixes during campaign setup while bounding in-memory ZIP/XML decompression. |
| `POST /api/campaigns` | `20` / `60s` | Far above manual campaign creation frequency; blocks scripted campaign-file flooding. |
| `POST /api/campaigns/<int:campaign_id>/send` | `10` / `60s` | Protects SMTP login/delivery from tight-loop send retries while allowing manual retries across drafts. |
| `POST /api/campaigns/<int:campaign_id>/cancel` | `30` / `60s` | Permits responsive `Stop Sending` / scheduled cancellations across multiple campaigns. |
| `DELETE /api/campaigns/<int:campaign_id>` | `30` / `60s` | Allows batch cleanup of old draft/completed campaigns in the UI without throttling normal clicks. |
| `POST /api/template` | `30` / `60s` | Supports frequent `Ctrl+S` / Save clicks while editing templates (`TEMPLATE_LOCK` + dual trial renders). |
| `POST /api/resume/upload` / `DELETE /api/resume/<filename>` | `15` / `60s`, `20` / `60s` | Covers replacing/removing active `10 MB` PDF resumes on the Profile page. |
| `GET /api/gmail/auth` / `GET /api/gmail/callback` | `40` / `60s`, `40` / `60s` | Sized slightly above the `32`-slot pending PKCE state capacity so `32`-state OAuth capacity (`429`) and expired-slot purge remain independently reachable while bounding burst requests (`Origin` checked before `/api/gmail/auth` budget). |
| `POST /api/emails/sync` | `12` / `60s` | Each sync fetches up to `50` Gmail messages (`1` list + `50` message GETs); `12/min` (`1` every `5s`) protects Google API quota. |
| `POST /api/email/send` / `POST /api/compose/send` / `POST /api/compose/upload` | `20` / `60s`, `20` / `60s`, `30` / `60s` | Prevents accidental automated SMTP loops from the single-email compose modal while allowing multi-file uploads. |

### Payload & Resource Limits Justification Table

| Limit Constant (`backend/config.py`) | Value | Justification |
| :--- | :--- | :--- |
| `MAX_CONTENT_LENGTH` | `16 MB` | Global Flask ceiling covering a `15 MB` multi-attachment compose email + `100 KB` body + multipart headers. |
| `MAX_RECIPIENT_UPLOAD_BYTES` | `5 MB` (`5,242,880 B`) | Approved roadmap limit; comfortably fits 5,000 structured CSV/XLSX contact rows while bounding in-memory `BytesIO` usage. |
| `MAX_RECIPIENT_UPLOAD_ROWS` | `5,000` data rows | Approved roadmap limit (header excluded; blank visual spacer rows skipped up to a `25,100` physical-line anti-abuse ceiling). |
| `MAX_SPREADSHEET_COLUMNS` / `MAX_SPREADSHEET_CELL_CHARS` | `64` cols / `2,000` chars | Prevents wide-sheet and single-cell memory spikes while accommodating CRM exports with extra notes columns. |
| `MAX_XLSX_ZIP_MEMBERS` / `MAX_XLSX_UNCOMPRESSED_BYTES` / `MAX_XLSX_COMPRESSION_RATIO` / `MAX_XLSX_TOTAL_CELLS` / `MAX_XLSX_SHARED_STRINGS` | `64` / `25 MB` / `100:1` / `350,000` / `50,000` | Enforced on **actual decompressed byte streams** (rejecting forged ZIP headers and `<!DOCTYPE`/`<!ENTITY` XML declarations) before `openpyxl`/`ElementTree` parses XML. |
| `MAX_CAMPAIGN_RECIPIENTS` | `2,000` unique emails | Approved roadmap API payload cap (**not** a guarantee of Gmail daily sending quota—typically `500`/day consumer or `2,000`/day Workspace—or inbox deliverability). |
| `MAX_CAMPAIGN_NAME_CHARS` | `120` chars | Enforced on `POST /api/campaigns` creation; pre-existing saved campaigns (`121–200` chars) remain readable and sendable. |
| `MAX_EMAIL_ADDRESS_CHARS` | `254` chars | RFC 5321 path / addr-spec maximum octet length. |
| `MAX_RECIPIENT_FIELD_CHARS` / `MAX_RECIPIENT_INDUSTRY_CHARS` | `200` / `100` chars | Enforced on new uploads and campaign creation (`MAX_LEGACY_RECIPIENT_FIELD_CHARS = 1,000` preserves send compatibility for pre-existing saved campaigns). |
| `MAX_EMAIL_SUBJECT_CHARS` | `200` chars *(998 hard cap)* | Enforced on compose routes; campaign template rendering allows up to RFC 5322's `998`-char hard ceiling so legacy templates/campaigns remain sendable. |
| `MAX_EMAIL_BODY_BYTES` / `MAX_RENDERED_EMAIL_BYTES` | `100 KB` UTF-8 | Generous for plain-text outreach emails (~15,000 words) while stopping Jinja2 repetition/loop/filter amplification (`'a' * 10**9`, `center(10**9)`). |
| `MAX_TEMPLATE_BYTES` | `64 KB` (`65,536` UTF-8 B) | Approved roadmap limit measured strictly in UTF-8 bytes. |
| `MAX_TEMPLATE_RANGE_ITEMS` / `MAX_TEMPLATE_AST_NODES` / `MAX_TEMPLATE_LOOP_DEPTH` / `MAX_TEMPLATE_FILTER_WIDTH` | `1,000` / `1,500` / `3` / `4,000` | Bounds AST complexity, loop nesting, `range()`, printf `%` / `.format()` widths, padding filters, and `str` methods (note: bounds memory amplification, not wall-clock CPU time within the loop budget). |
| `MAX_SCHEDULE_HORIZON_DAYS` | `365` days | Enforced when creating new scheduled campaigns; pre-existing scheduled campaigns beyond 365 days remain readable and executable. |
| `MAX_CAMPAIGN_CREATE_JSON_BYTES` / `MAX_TEMPLATE_SAVE_JSON_BYTES` / `MAX_COMPOSE_SEND_JSON_BYTES` / `MAX_SMALL_JSON_BYTES` | `8 MB` / `512 KB` / `512 KB` / `16 KB` | Sized for maximum valid payloads including `\uXXXX` ASCII JSON escaping of multibyte UTF-8 characters. |
| `MAX_JSON_DEPTH` / `MAX_JSON_INT_ABS` | `16` levels / `2^53 - 1` | Blocks deeply nested parser recursion and IEEE-754 / JavaScript-unsafe integer precision loss. |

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
| `POST /api/campaigns` | `create_campaign` | Yes | JSON `{ name: str, recipients: list[dict\|str], attachResume?: bool, scheduledAt?: str, scheduledTimezone?: str }` | `201 Campaign` (`status: "draft"` or `"scheduled"`); `400` if non-object/malformed/NaN/deep JSON, unknown keys, missing/oversized (`> 120` chars) or CR/LF `name`, `> 2,000` unique recipients, 0 valid emails, malformed email (`> 254`), oversized metadata (`> 200` / `industry > 100`) or CR/LF/control chars, non-boolean `attachResume`, naive/invalid/past/`> 365d` `scheduledAt`, or invalid IANA `scheduledTimezone`; `413` body `> 8 MB`; `415` non-`application/json` |
| `GET /api/campaigns/<int:campaign_id>` | `get_campaign` | No | — | `200 Campaign`; `404 {"error": "Campaign not found"}` *(API-only; React UI reads list from `GET /api/campaigns`)* |
| `DELETE /api/campaigns/<int:campaign_id>` | `delete_campaign` | Yes | — | `200 {"success": true}`; `400` invalid `campaign_id`; `409` if `status == "sending"`; `413` unexpected body `> 16 KB` |
| `POST /api/campaigns/<int:campaign_id>/send` | `send_campaign` (`L222`) -> `sender.py:execute_campaign_send` | Yes | — | **Current (synchronous)**: `200 { success: true, sent, skipped, failed, partialFailure?, cancelled?, resumeAttached, campaign }` (individual recipients rejected for header/template-variable validation are marked `status: "failed"` with reason while remaining recipients continue); `400` invalid `From` sender config, missing/oversized/uncontained resume PDF, 0 valid recipients, or 100% recipient validation failure; `404` not found; `409` already `sending` or `cancelled`; `500` missing `.env` creds, template error, or all recipients failed via SMTP |
| `POST /api/campaigns/<int:campaign_id>/cancel` | `cancel_campaign` (`L215`) | Yes | — | `200 { success: true, status: "cancelled", cancelRequested: false, campaign }` (when `scheduled`); `200 { success: true, status: "sending", cancelRequested: true, message, campaign }` (when `sending`); `404` not found; `409` if `draft`, `completed`, `failed`, or `cancelled` |
| `GET /api/analytics` | `get_analytics` (`L184`) | No | — | `200 { totalCampaigns, totalSent, totalOpened, totalReplied, openRate, replyRate }` *(Note: `opened`/`replied` currently remain `0`; no tracking pixel/reply matcher exists yet)* |

---

## 4. Recipient, Resume & Template Endpoints

| Method & Path | Handler (`file:function`) | CSRF | Request Payload | Success & Error Responses |
| :--- | :--- | :---: | :--- | :--- |
| `POST /api/recipients/upload` | `backend/routes/recipients.py:upload_recipients` | Yes | `multipart/form-data` (`file`: `.csv` or `.xlsx` ONLY, `<= 5 MB`, `<= 5,000` non-blank data rows) | `200 { success: true, recipients, count, totalRows, validRows, invalidRows, duplicateRows, blankRowsSkipped, campaignRecipientLimit: 2000, exceedsCampaignLimit, warning? }` (parsed ephemerally in memory, 0 disk writes); `400` missing/empty/unsupported/legacy `.xls` file, content/extension mismatch, NUL bytes, ZIP bomb (`> 64` members, `> 25 MB` uncompressed, `> 100:1` ratio), `> 5,000` data rows, `> 64` cols, `> 2,000`-char cell, or CR/LF/control chars; `413` upload `> 5 MB`; `415` non-`multipart/form-data`; `500` sanitized error |
| `GET /api/resume` | `backend/routes/resume.py:get_resume` | No | — | `200 { name, filename, filepath, size, uploadedAt, metadata: null }`; `404 {"error": "No resume found"}` |
| `POST /api/resume/upload` | `backend/routes/resume.py:upload_resume` | Yes | `multipart/form-data` (`file`: PDF starting with `%PDF-`) | `200 { success: true, name, filename, filepath, size, uploadedAt, metadata: null }`; `400` missing file, non-`.pdf`, invalid `%PDF-` magic bytes, 0-byte file, or `> 10 MB` PDF; `413` request `> 10.06 MB`; `415` non-`multipart/form-data` |
| `DELETE /api/resume/<filename>` | `backend/routes/resume.py:delete_resume` | Yes | — | `200 {"success": true}`; `400` invalid/non-PDF/oversized filename; `404` file not found; `413` unexpected body `> 16 KB` |
| `GET /api/template` | `backend/routes/templates.py:get_template` | No | — | `200 { success: true, content: str }`; `500` sanitized read error |
| `POST /api/template` | `backend/routes/templates.py:save_template` | Yes | JSON `{ content: str }` (`<= 65,536` UTF-8 bytes) | `200 {"success": true}` (atomic UTF-8 write under `TEMPLATE_LOCK`); `400` non-object/malformed/NaN JSON, unknown keys, `> 64 KB` UTF-8 source, NUL/control chars, Jinja2 syntax error (with line number), sandbox/range/amplification error, or `> 100 KB` rendered trial output; `413` JSON body `> 512 KB`; `415` non-`application/json`; `503` lock busy; `500` sanitized write error |

---

## 5. Gmail OAuth, Mailbox & Compose Endpoints

| Method & Path | Handler (`file:function`) | CSRF | Request Payload | Success & Error Responses |
| :--- | :--- | :---: | :--- | :--- |
| `GET /api/gmail/status` | `backend/routes/gmail.py:gmail_status` | No | — | `200 {"connected": true, "email": "..."}` or `200 {"connected": false}` |
| `GET /api/gmail/auth` | `backend/routes/gmail.py:gmail_auth` | Trusted `Origin`/`Referer` required | — | `200 {"auth_url": "...", "state": "..."}` (uses fixed `config.GMAIL_REDIRECT_URI`); `400` missing `client_secret.json`; `403` missing/untrusted `Origin` or `Referer`; `429` `32` valid pending OAuth states already active (expired states purged first, valid states never evicted); `500` sanitized OAuth init error |
| `GET /api/gmail/callback` | `backend/routes/gmail.py:gmail_callback` | No (constant-time PKCE `state` validated) | Query `?code=...&state=...&scope=...` (or `?error=...`) | `200 text/html` (`Cache-Control: no-store`, `Referrer-Policy: no-referrer`) redirecting/postMessaging to `ALLOWED_ORIGINS`-validated frontend origin (never `"*"`); `400` `error=access_denied` (or provider error), missing/invalid `code`, invalid/expired/reused `state`, granted-scope mismatch against `config.SCOPES`, or missing `client_secret.json`; `503` credential lock timeout; `500` sanitized token exchange or persistence error (Werkzeug access-log query strings redacted) |
| `POST /api/emails/sync` | `backend/routes/emails.py:sync_emails` | Yes | — | `200 { success: true, synced, inbox, sent }`; `401 {"error": "Gmail not connected"}`; `500` sanitized Gmail API / sync error |
| `GET /api/emails` | `backend/routes/emails.py:get_emails` | No | Query `?folder=inbox\|sent\|drafts\|starred\|all` (default `inbox`) | `200 Array<EmailRecord>` |
| `POST /api/emails/<email_id>/star` | `backend/routes/emails.py:toggle_star_email` | Yes | — | `200 { success: true, starred: bool }`; `400` invalid `email_id`; `404` email not found; `413` unexpected body `> 16 KB` |
| `POST /api/emails/<email_id>/read` | `backend/routes/emails.py:toggle_read_email` | Yes | Optional JSON `{ read?: bool }` (toggles if omitted) | `200 { success: true, read: bool }`; `400` invalid `email_id`, non-object JSON, unknown keys, or non-boolean `read`; `404` email not found; `413` body `> 16 KB`; `415` non-empty non-`application/json` |
| `POST /api/email/send` | `backend/routes/compose.py:send_single_email` | Yes | `multipart/form-data` (`to`, `subject <= 200`, `body <= 100 KB`, `files*`) | **Active UI compose route**: `200 { success: true, message: "Email sent successfully" }`; `400` missing creds/fields, malformed `to`, `subject > 200` chars, `body > 100 KB`, CR/LF/control chars, disallowed attachment extension, `> 5` files, `> 10 MB` file, or `> 15 MB` total; `413` request `> 16 MB`; `415` non-`multipart/form-data`; `500` sanitized SMTP error |
| `POST /api/compose/send` | `backend/routes/compose.py:send_composed_email` | Yes | JSON `{ to, subject <= 200, body <= 100 KB, attachments?: list[str] }` | *(Legacy/API route — uses shared `email_security` builder)*: `200 { success: true, message }`; `400` invalid JSON/types/unknown keys, missing/malformed/CR-LF `From`/`to`/`subject`/filename, `subject > 200`, `body > 100 KB`, missing/disallowed/oversized/uncontained attachments; `413` JSON `> 512 KB`; `415` non-`application/json`; `500` missing creds or sanitized SMTP error |
| `POST /api/compose/upload` | `backend/routes/compose.py:upload_compose_attachment` | Yes | `multipart/form-data` (`file`) | *(Legacy/API route — stores collision-safe `compose_<12hex>__<unicode_name>`)*: `200 { success: true, filepath, filename }`; `400` missing file, CR/LF/invalid filename, disallowed extension, or `> 10 MB` file; `413` request `> 10.06 MB`; `415` non-`multipart/form-data`; `500` sanitized save error |
| `GET /api/drafts` | `backend/routes/emails.py:get_drafts` | No | — | *(API route; UI reads drafts via `GET /api/emails?folder=all`)*: `200 Array<DraftRecord>` |
| `DELETE /api/drafts/<draft_id>` | `backend/routes/emails.py:delete_draft` | Yes | — | *(API route)*: `200 {"success": true}`; `400` invalid `draft_id`; `413` unexpected body `> 16 KB` |

---

## 6. Planned Phase 2 API Additions (Not Yet Implemented)

Approved in [docs/BACKGROUND_SENDING_DESIGN.md](./BACKGROUND_SENDING_DESIGN.md) for Phase 2:
- `POST /api/campaigns/<int:campaign_id>/send` will return **`HTTP 202 Accepted`** (`{ success: true, accepted: true, status: "queued", campaign }`) after synchronous preflight validation, supporting `draft` and explicit `Retry Unsent` on `failed`/`cancelled` campaigns (returning `503` on worker unavailability).
- `POST /api/campaigns/<int:campaign_id>/recipients/resolve` (`{ email, action: "mark_sent" | "allow_resend" }`) will allow manual resolution of `uncertain` recipients.
