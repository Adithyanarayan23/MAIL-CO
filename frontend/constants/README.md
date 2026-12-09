# Frontend Constants (`frontend/constants/`)

## 1. Purpose

Stores static, read-only configuration tables shared across the MAIL-CO frontend so components and utilities do not hardcode navigation metadata or timezone catalogs inline.

## 2. Files and Responsibilities

| File | Exports | Responsibilities |
| :--- | :--- | :--- |
| `navigation.js` | `MENU_ITEMS`, `MAIL_FOLDER_DEFINITIONS` | Declares top-level sidebar navigation entries (`id`, `name`, `icon`, `page`) and mailbox folder definitions (`id`, `name`, `icon`). |
| `timezones.js` | `LEGACY_TIMEZONE_ALIASES`, `PREFERRED_TIMEZONES` | Maps deprecated browser IANA timezone names (e.g., `Asia/Calcutta` → `Asia/Kolkata`) and lists priority IANA zones shown first in timezone dropdowns. |

## 3. Dependencies & Usage

- `navigation.js` imports icon components from `lucide-react` and is consumed by the root `MailCo` shell (and later `Sidebar.jsx`). Dynamic folder badge counts and click handlers are intentionally computed at render time from live email state rather than stored here.
- `timezones.js` has zero external dependencies and is consumed by `frontend/utils/dateTime.js`.

## 4. Relevant Tests

- `node tests/frontend/test_scheduled_campaigns_fe.mjs` (verifies `Asia/Calcutta` → `Asia/Kolkata` alias normalization and preferred timezone ordering).

## 5. How to Extend Safely

- When adding a new top-level page, append an entry to `MENU_ITEMS` in `navigation.js` and register the corresponding view branch in the application page router.
- When adding a legacy timezone alias, ensure the target canonical identifier is accepted by Python's `zoneinfo.ZoneInfo` on the backend.
