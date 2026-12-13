# Frontend Utilities (`frontend/utils/`)

## 1. Purpose

Contains pure, deterministic, framework-agnostic helper functions for IANA timezone & DST scheduling math, campaign/recipient status mapping, Sent-folder sync transition detection, heterogeneous email ID matching, and non-destructive CSV/Excel recipient merging.

- **Architecture Reference**: [docs/FRONTEND_ARCHITECTURE.md §08](../../docs/FRONTEND_ARCHITECTURE.md#08-utilities--constants-reference)
- **Parent Index**: [frontend/README.md](../README.md)

## 2. File Inventory & Responsibilities

| File | Lines | Exports | Responsibilities |
| :--- | ---: | :--- | :--- |
| `campaignStatus.js` | 147 | `getCampaignStatusMeta`, `getRecipientDeliveryMeta`, `buildCampaignSnapshotMap`, `shouldRefreshEmailsOnCampaignUpdate` | Maps campaign and per-recipient delivery states to labels and Tailwind pill classes (rendering unattempted recipients on `failed`/`cancelled` campaigns as `Not Sent` / `Not Sent (Cancelled)` rather than `Pending`), and detects active-to-completed or increased-`sent` transitions for single-shot Sent-folder synchronization. |
| `dateTime.js` | 383 | `normalizeTimezoneId`, `isValidTimezoneId`, `detectUserTimezone`, `getAvailableTimezones`, `getDefaultScheduleInputs`, `getTodayDateInputInTimezone`, `resolveScheduledDateTime`, `formatCampaignSchedule` | Normalizes legacy timezone aliases, rejects path-traversal zone strings, resolves local wall-clock dates/times to offset-explicit ISO-8601 timestamps via two-pass DST offset convergence (rejecting spring-forward gaps and past times), and formats stored UTC timestamps back into a campaign's saved timezone. |
| `emailHelpers.js` | 69 | `matchesEmailIdentifier`, `filterEmailsByFolderAndQuery` | Matches email objects safely across integer campaign IDs, `sent_<ms>` compose IDs, and hexadecimal Gmail IDs, and filters local emails by folder (`inbox`, `starred`, `sent`, `drafts`) and search query. |
| `recipientHelpers.js` | 141 | `getUniqueRecipientEmails`, `mergeUploadedRecipients`, `buildStructuredRecipients` | Case-insensitively deduplicates newline-delimited recipient lists, merges uploaded CSV/Excel rows with manual textarea lines via non-destructive metadata backfilling, and builds structured recipient objects for `POST /api/campaigns`. |

## 3. Dependency Boundaries

- `dateTime.js` imports only `../constants/timezones.js` and uses standard `Intl.DateTimeFormat`.
- `campaignStatus.js`, `emailHelpers.js`, and `recipientHelpers.js` have zero imports.
- Utilities must never import React, `services/api.js`, hooks, components, or pages, and must never invoke browser globals (`window`, `document`, `alert`).

## 4. Relevant Tests

Run from the repository root (see [tests/frontend/README.md](../../tests/frontend/README.md)):

```bash
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
```

## 5. Extending Safely

- Keep all helpers pure and pass reference timestamps explicitly (`nowMs = Date.now()`) on time-dependent functions so unit tests remain deterministic across dates and machine timezones.
