# Frontend Constants (`frontend/constants/`)

## 1. Purpose

Stores static, read-only configuration tables shared across the MAIL-CO frontend so hooks, components, and utilities never hardcode sidebar navigation items or timezone catalogs inline.

- **Architecture Reference**: [docs/FRONTEND_ARCHITECTURE.md §08](../../docs/FRONTEND_ARCHITECTURE.md#08-utilities--constants-reference)
- **Parent Index**: [frontend/README.md](../README.md)

## 2. File Inventory & Responsibilities

| File | Lines | Exports | Responsibilities |
| :--- | ---: | :--- | :--- |
| `navigation.js` | 42 | `MENU_ITEMS`, `MAIL_FOLDER_DEFINITIONS` | Declares top-level sidebar navigation entries (`id`, `name`, `icon`, `page`) and static mailbox folder definitions (`id`, `name`, `icon`). |
| `timezones.js` | 44 | `LEGACY_TIMEZONE_ALIASES`, `PREFERRED_TIMEZONES` | Maps deprecated browser IANA timezone names (`Asia/Calcutta` → `Asia/Kolkata`) and lists 13 priority IANA zones surfaced first in timezone selectors. |

## 3. Dependency Boundaries

- `navigation.js` imports icon components from `lucide-react` and is consumed by `frontend/App.jsx` (`MENU_ITEMS`) and `frontend/hooks/useEmails.js` (`MAIL_FOLDER_DEFINITIONS`). Dynamic folder counts and click callbacks remain in hook/coordinator state.
- `timezones.js` has zero imports and is consumed exclusively by `frontend/utils/dateTime.js`.
- Modules in `frontend/constants/` must never import from `services/`, `utils/`, `hooks/`, `components/`, `pages/`, or `App.jsx`.

## 4. Relevant Tests

Run from the repository root (see [tests/frontend/README.md](../../tests/frontend/README.md)):

```bash
node tests/frontend/test_scheduled_campaigns_fe.mjs
npm run test:hooks
npm run test:app
```

## 5. Extending Safely

- To add a new top-level page, append an entry to `MENU_ITEMS` in `navigation.js` and add its `renderPage()` branch in `frontend/App.jsx`.
- To add a legacy timezone alias, verify the target canonical identifier is accepted by Python's `zoneinfo.ZoneInfo` on the backend.
