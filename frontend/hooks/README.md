# Frontend Hooks (`frontend/hooks/`)

## 1. Directory Purpose

`frontend/hooks/` owns MAIL-CO's React state, asynchronous API orchestration, lifecycle safety, and concurrency controls across five domain hooks (`useResume`, `useEmails`, `useGmail`, `useCompose`, `useCampaigns`) plus one shared ref-synchronization utility (`useLatest`).

Keeping domain state inside independent hooks leaves the root application coordinator (`frontend.jsx` during Subphases A–D; `frontend/App.jsx` in Subphase E) responsible strictly for top-level `currentPage` navigation, initial mount bootstrapping, and prop wiring between hooks, shared components, and page views.

## 2. State Ownership & Dependencies

No domain hook ever imports another domain hook or receives `setCurrentPage`. Cross-domain side effects (such as reloading Sent/Inbox emails after Gmail sync, one-off compose send, or campaign delivery, or navigating back to `'campaigns'` after creating a campaign) flow exclusively through coordinator-injected callbacks read via `useLatest`.

| Hook File | Owned State & Refs | Direct Dependencies | Injected Coordinator Inputs |
| :--- | :--- | :--- | :--- |
| `useLatest.js` | `ref` (`{ current: T }`) | `react` (`useEffect`, `useLayoutEffect`, `useRef`) | `value` (any latest prop, callback, or snapshot) |
| `useResume.js` | `resume`, `resumeLoading`, `isMountedRef` | `react`, `../services/api.js`, `./useLatest.js` | None |
| `useEmails.js` | `activeFolder`, `selectedEmail`, `emails`, `searchQuery`, `isMountedRef` + derived `folderCounts`, `folders`, `filteredEmails` | `react`, `../constants/navigation.js`, `../services/api.js`, `../utils/emailHelpers.js`, `./useLatest.js` | None |
| `useGmail.js` | `gmailConnected`, `gmailEmail`, `syncing`, `isMountedRef` | `react`, `../services/api.js`, `./useLatest.js` | `{ refreshEmails, navigateToUrl }` |
| `useCompose.js` | `isComposeOpen`, `composeMinimized`, `composeTo`, `composeSubject`, `composeBody`, `composeAttachments`, `sending`, `fileInputRef`, `isMountedRef` | `react`, `../services/api.js`, `./useLatest.js` | `{ refreshEmails }` |
| `useCampaigns.js` | `campaigns`, `selectedCampaign`, `campaignsLoading`, `campaignAction`, `campaignNotice`, `isMountedRef`, `lifecycleGenRef`, `actionLockRef`, `prevCampaignSnapRef`, `suppressNextAutoEmailSyncRef`, `campaignRefreshControllerRef` + derived `hasLiveScheduledOrSending`, `activeSelectedCampaign` | `react`, `../services/api.js`, `../services/campaignRefresh.js`, `../utils/campaignStatus.js`, `../utils/dateTime.js`, `./useLatest.js` | `{ refreshEmails, isPollingEnabled, onCampaignCreated }` |

## 3. Public Interfaces

### `useLatest(value)`
- **Input**: `value: T`
- **Returns**: `{ current: T }` — a referentially stable ref updated after each commit via `useLayoutEffect` (falling back to `useEffect` in non-DOM SSR environments), avoiding render-phase ref mutation.

### `useResume()`
- **Inputs**: None.
- **Returns**:
  - `resume`: `{ name: string, size: string, uploadedAt: string | null } | null`
  - `resumeLoading`: `boolean`
  - `loadResume()`: `GET /api/resume` (`404` clears `resume` cleanly).
  - `handleResumeUpload(event)`: Validates `.pdf` extension + allowed PDF MIME types client-side, posts `FormData` to `POST /api/resume/upload`, updates `resume`, and resets `event.target.value`.
  - `handleResumeRemove()`: Sends `DELETE /api/resume/:filename` using the latest `resume.name` and clears `resume`.

### `useEmails()`
- **Inputs**: None.
- **Returns**:
  - State & derived collections: `activeFolder`, `selectedEmail`, `emails`, `searchQuery`, `setSearchQuery`, `filteredEmails`, `folderCounts`, `folders`.
  - `loadEmails()`: Referentially stable canonical `GET /api/emails?folder=all` loader passed as `refreshEmails` to `useGmail`, `useCompose`, and `useCampaigns`.
  - `toggleStar(emailId, event?)`: Calls `POST /api/emails/:id/star` and updates both `emails` and `selectedEmail`.
  - `toggleRead(emailId, explicitRead?)`: Optimistically updates `read` on `emails` and `selectedEmail`, calls `POST /api/emails/:id/read`, and rolls back to `previousRead` on API failure.
  - Narrow UI/navigation helpers: `handleEmailClick(email)`, `clearSelectedEmail()`, `selectFolder(folderId)`, `resetToInbox()`.

### `useGmail({ refreshEmails, navigateToUrl } = {})`
- **Inputs**: Optional `refreshEmails` callback and `navigateToUrl` redirect helper (defaults to `window.location.href = url`).
- **Returns**: `gmailConnected`, `gmailEmail`, `syncing`, `checkGmailStatus()`, `connectGmail()`, `syncEmails()`.

### `useCompose({ refreshEmails } = {})`
- **Inputs**: Optional `refreshEmails` callback.
- **Returns**:
  - State & setters: `isComposeOpen`, `composeMinimized`, `composeTo`, `setComposeTo`, `composeSubject`, `setComposeSubject`, `composeBody`, `setComposeBody`, `composeAttachments`, `sending`, `fileInputRef`.
  - Actions: `openCompose()`, `closeCompose()`, `toggleComposeMinimized()`, `handleAttachmentClick()`, `handleFileChange(event)`, `removeAttachment(index)`, `handleSendEmail()`.

### `useCampaigns({ refreshEmails, isPollingEnabled = false, onCampaignCreated } = {})`
- **Inputs**:
  - `refreshEmails`: Optional callback invoked when campaign sending delivers new emails.
  - `isPollingEnabled`: Boolean flag (`currentPage === 'campaigns'`) enabling passive 5-second status polling when live `'scheduled'` or `'sending'` campaigns exist.
  - `onCampaignCreated`: Optional callback invoked after `POST /api/campaigns` succeeds while the active lifecycle remains mounted.
- **Returns**:
  - State & derived flags: `campaigns`, `selectedCampaign`, `activeSelectedCampaign`, `setSelectedCampaign`, `campaignsLoading`, `campaignAction` (`{ id, type }`), `campaignNotice` (`{ type, message } | null`), `setCampaignNotice`, `hasLiveScheduledOrSending`.
  - Refresh controls: `invalidateCampaignRefresh()`, `loadCampaigns({ silent, force, suppressEmailSync })`.
  - Mutation handlers: `handleCreateCampaign(campaignData)`, `handleSendCampaign(campaignId)`, `handleCancelCampaign(campaign)`, `handleDeleteCampaign(campaign)`.
  - Narrow UI helpers: `dismissCampaignNotice()`, `clearSelectedCampaign()`, `selectCampaign(campaign)`.

## 4. Lifecycle & Concurrency Behavior

- **StrictMode & Lifecycle Generation Tracking (`useCampaigns`)**:
  - Every mount/remount increments `lifecycleGenRef.current`, and every cleanup sets `isMountedRef.current = false`, bumps `lifecycleGenRef.current` again, and clears any stale `actionLockRef.current`.
  - Each mutation captures `opGen = lifecycleGenRef.current` before its first `await`. Post-`await` updates to `campaigns`, `selectedCampaign`, `campaignNotice`, `campaignAction`, `onCampaignCreated`, and `refreshEmails` run only when `isMountedRef.current && lifecycleGenRef.current === opGen`.
  - **Send Now split-unmount rule**: Once the user accepts the `Send Now` `confirm()` prompt, if the hook unmounts after `POST /api/campaigns` resolves, `useCampaigns` still dispatches `POST /api/campaigns/:id/send` so the confirmed immediate send is not stranded as an unsent draft, while skipping all UI state updates, navigation callbacks, and email reloads.
- **Synchronous Token-Owned Action Lock (`useCampaigns`)**:
  - One `actionLockRef` (`{ token: Symbol, id, type } | null`) guards `handleCreateCampaign`, `handleSendCampaign`, `handleCancelCampaign` (via `executeCancelCampaignAction`), and `handleDeleteCampaign`.
  - Checked before validation/`confirm()` and acquired synchronously before the first `await`, blocking same-tick programmatic double-submits and cross-mutation races while keeping `campaignAction` React state synchronized for disabled/loading buttons.
  - Released in `finally` only if `actionLockRef.current?.token === lockToken`, ensuring an older unmounted or replayed generation can never unlock a newer active mutation.
  - Passive `loadCampaigns` refreshes never inspect or acquire `actionLockRef`.
- **Single-Flight Polling & Duplicate Email Sync Prevention (`useCampaigns`)**:
  - `campaignRefreshControllerRef` is created once per hook instance. Mutations call `invalidateCampaignRefresh()` so in-flight passive polls from an earlier epoch cannot overwrite post-mutation state, and `force: true` coalesces follow-up GETs into a single request.
  - Passive 5-second `setInterval` runs strictly when `isPollingEnabled && hasLiveScheduledOrSending`, calls `loadCampaigns({ silent: true })`, never triggers `/send`, and cleans up via `clearInterval`.
  - Explicit send flows pass `suppressEmailSync: true` to `loadCampaigns` before calling `await refreshEmails()` so `shouldRefreshEmailsOnCampaignUpdate` does not trigger a duplicate `/api/emails?folder=all` fetch.

## 5. Relevant Tests

Run the mounted jsdom hook suites from the repository root:

```bash
npm run test:hooks
# Or target individual checkpoint files directly:
npx vitest run tests/frontend/hooks_checkpoint1.test.jsx --environment jsdom
npx vitest run tests/frontend/hooks_checkpoint2.test.jsx --environment jsdom
```

And run the companion static/SSR/contract suites:

```bash
node tests/frontend/test_api_service.mjs
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_pages_rendering.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
```
