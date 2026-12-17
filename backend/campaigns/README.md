# Campaign Execution & Scheduler Package (`backend/campaigns/`)

## 1. Purpose

`backend/campaigns/` implements MAIL-CO's campaign delivery accounting, shared 3-phase SMTP send pipeline, cross-process OS lockfile, startup crash recovery, and persistent 5-second background scheduler for due `'scheduled'` campaigns.

- **Parent Package**: [backend/README.md](../README.md)
- **Architecture Reference**: [docs/BACKEND_ARCHITECTURE.md §05](../../docs/BACKEND_ARCHITECTURE.md#05-campaign-pipeline--background-scheduler)
- **Approved Phase 2 Async Redesign**: [docs/BACKGROUND_SENDING_DESIGN.md](../../docs/BACKGROUND_SENDING_DESIGN.md)

## 2. File Inventory & Public Interfaces

| File | Lines | Key Functions / Classes | Responsibilities |
| :--- | ---: | :--- | :--- |
| `__init__.py` | 1 | — | Package docstring marker. |
| `service.py` | 94 | `_upsert_campaign_recipient_record`, `_recompute_campaign_delivery_stats` | Upserts per-recipient outcomes into `campaign["emails"]` (keeping `'sent'` immutable across retries so delivered recipients are never downgraded or double-counted) and recomputes `stats["total"]`, `stats["sent"]`, and `stats["failed"]`. |
| `sender.py` | 430 | `execute_campaign_send(campaign_id, _claim_token=None, _execution_source="manual")` | Shared 3-phase send pipeline:<br>• **Phase 1 (under `STORAGE_LOCK`)**: Validates `claimToken`/status, cancellation flags, `.env` SMTP creds, `email_template.txt` Jinja2 syntax, active PDF resume (if `attachResume`), and unsent recipients; persists `status='sending'`.<br>• **Phase 2 (outside `STORAGE_LOCK`)**: Renders personalized templates, calls `send_email_smtp()`, checks `cancelRequested` before and after each recipient, flushes per-recipient state + `emails.json['sent']` under brief lock acquisitions, and sleeps `4–8s` (`DELAY_SECONDS_MIN`/`MAX`).<br>• **Phase 3 (under `STORAGE_LOCK`)**: Clears `claimToken` and persists `'completed'` (`partialFailure` if `failed > 0`), `'failed'`, or `'cancelled'`. |
| `scheduler.py` | 434 | `SchedulerFileLock`, `recover_interrupted_campaigns`, `run_scheduler_tick_once`, `should_start_scheduler`, `is_scheduler_running`, `start_campaign_scheduler`, `stop_campaign_scheduler` | Acquires non-blocking OS byte/flock descriptor lock (`scheduler.lock` via `msvcrt` on Windows / `fcntl` on POSIX), transitions stranded `'sending'` campaigns to `'failed'` on startup, evaluates `'scheduled'` campaigns every `5s` (expiring misfires beyond `SCHEDULE_MISFIRE_GRACE_SECONDS`), claims due campaigns with a UUID `claimToken`, and shuts down cleanly via `atexit`. |

## 3. Current Limitations (Scheduled for Phase 2)

- **Synchronous manual `/send`**: `POST /api/campaigns/<id>/send` currently calls `execute_campaign_send()` inline on the HTTP request thread, whereas scheduled sends run on `mailco-campaign-scheduler`. Phase 2 unifies both behind a single event-driven `mailco-delivery-worker` backed by SQLite WAL (see [docs/BACKGROUND_SENDING_DESIGN.md](../../docs/BACKGROUND_SENDING_DESIGN.md)).
- **Startup recovery trigger**: `recover_interrupted_campaigns()` currently runs inside `start_campaign_scheduler()`; if `DISABLE_SCHEDULER=1` is set, startup recovery is skipped.

## 4. Relevant Tests

```bash
python -B -m pytest tests/test_campaign_smoke.py tests/test_phase_a_security.py -q -p no:cacheprovider
node tests/frontend/test_scheduled_campaigns_fe.mjs
```
