# Frontend Shared Components (`frontend/components/`)

## 1. Directory Purpose

Holds reusable, domain-grouped UI subcomponents shared by multiple pages or extracted from page layouts so pages remain focused and never import back from the root application shell.

## 2. Current Transitional Contents (Subphase B Prerequisite Extraction)

Only the two shared components directly required by extracted pages in `frontend/pages/` have been moved so far (broader shared component extraction—sidebar, compose modal, badges, stats grids—is scheduled for **Subphase C**):

| File | Used By | Responsibilities |
| :--- | :--- | :--- |
| `campaigns/CampaignNoticeBanner.jsx` | `CampaignsPage`, `CampaignDetailPage` | Renders dismissible `error`, `info`, and `success` feedback banners with matching icons and Tailwind alert styles. |
| `emails/EmailListView.jsx` | `InboxPage` | Renders the mailbox toolbar (bulk checkbox, refresh trigger, `1-N of N` count, pagination controls) and clickable email rows with unread styling and star toggles. |

## 3. Dependencies

- Both components are pure presentational React components depending only on `react` and `lucide-react` (zero direct API calls or imports from `frontend/pages/` or `frontend.jsx`).

## 4. Relevant Tests

- `node tests/frontend/test_scheduled_campaigns_fe.mjs`
- `node tests/frontend/test_pages_rendering.mjs`

## 5. Extending Safely

- Keep components in `frontend/components/` purely prop-driven so they can be rendered deterministically in SSR/unit tests without mocking global application state.
