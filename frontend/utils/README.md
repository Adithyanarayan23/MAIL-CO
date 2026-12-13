# Frontend Utilities (`frontend/utils/`)

## 1. Purpose

Contains pure, deterministic, framework-agnostic helper functions for timezone/DST scheduling calculations, campaign and recipient status presentation, mailbox search/folder filtering, and spreadsheet/manual recipient merging.

## 2. Files and Responsibilities

| File | Exports | Responsibilities |
| :--- | :--- | :--- |
| `dateTime.js` | `normalizeTimezoneId`, `isValidTimezoneId`, `detectUserTimezone`, `getAvailableTimezones`, `getDefaultScheduleInputs`, `getTodayDateInputInTimezone`, `resolveScheduledDateTime`, `formatCampaignSchedule` | Validates IANA timezones, converts local wall-clock date/time inputs to offset-explicit ISO-8601 timestamps using two-pass DST resolution (rejecting spring-forward DST gaps and past times), and formats stored UTC timestamps back into a campaign's timezone. Internal helpers `pad2` and `getWallPartsInTimezone` remain private to the module. |
| `campaignStatus.js` | `getCampaignStatusMeta`, `getRecipientDeliveryMeta`, `buildCampaignSnapshotMap`, `shouldRefreshEmailsOnCampaignUpdate` | Maps campaign and per-recipient statuses to labels and Tailwind badge classes (ensuring unsent recipients on `failed`/`cancelled` campaigns render as `Not Sent` rather than `Pending`), and detects active-to-completed / new-sent transitions so Sent emails refresh once without per-poll spam. |
| `emailHelpers.js` | `matchesEmailIdentifier`, `filterEmailsByFolderAndQuery` | Matches email records safely across integer campaign IDs and hexadecimal Gmail IDs, and filters local emails by folder (`inbox`, `starred`, `sent`, `drafts`) and search query. |
| `recipientHelpers.js` | `getUniqueRecipientEmails`, `mergeUploadedRecipients`, `buildStructuredRecipients` | Case-insensitively deduplicates newline-delimited recipient lists, merges uploaded CSV/Excel metadata with manual entries via non-destructive backfilling, and builds structured recipient objects for `POST /api/campaigns`. |

## 3. Dependencies & Usage

- `dateTime.js` imports `LEGACY_TIMEZONE_ALIASES` and `PREFERRED_TIMEZONES` from `../constants/timezones.js` and uses standard `Intl.DateTimeFormat`.
- `campaignStatus.js`, `emailHelpers.js`, and `recipientHelpers.js` have zero imports.
- Consumed by `CampaignCreationPage`, `CampaignsPage`, `CampaignDetailView`, `CampaignCard`, and domain hooks (`useEmails`, `useCampaigns`).

## 4. Relevant Tests

- `node tests/frontend/test_recipients_and_email_utils.mjs`
- `node tests/frontend/test_scheduled_campaigns_fe.mjs`

## 5. How to Extend Safely

- Keep every function in `frontend/utils/` free of network calls, React hooks, and browser-only globals (`window`, `document`, `alert`) so functions stay predictable and fast to test under Node.js.
- Preserve explicit reference-timestamp parameters (`nowMs = Date.now()`) on time-sensitive helpers so unit tests remain deterministic across dates and timezones.
