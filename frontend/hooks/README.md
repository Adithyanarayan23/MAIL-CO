# Frontend Hooks (`frontend/hooks/`)

## 1. Directory Purpose

`frontend/hooks/` owns MAIL-CO's React state, asynchronous API orchestration, lifecycle safety, and concurrency controls across five domain hooks (`useResume`, `useEmails`, `useGmail`, `useCompose`, `useCampaigns`) plus one shared ref-synchronization utility (`useLatest`).

Keeping domain state inside independent hooks leaves the root application coordinator (`frontend/App.jsx`) responsible strictly for top-level `currentPage` navigation, initial mount bootstrapping, and prop wiring between hooks, shared components, and page views.

- **Full State, Lifecycle & Concurrency Reference**: [docs/FRONTEND_ARCHITECTURE.md §03](../../docs/FRONTEND_ARCHITECTURE.md#03-state-management--custom-hooks) & [§07](../../docs/FRONTEND_ARCHITECTURE.md#07-concurrency--lifecycle-protection)
- **Frontend Test Guide**: [tests/frontend/README.md](../../tests/frontend/README.md)
- **Parent Index**: [frontend/README.md](../README.md)

## 2. File Inventory, State Ownership & Dependencies

No domain hook ever imports another domain hook or receives `setCurrentPage`. Cross-domain side effects (such as reloading Sent/Inbox emails after Gmail sync, one-off compose send, or campaign delivery, or navigating back to `'campaigns'` after creating a campaign) flow exclusively through coordinator-injected callbacks read via `useLatest`.

| Hook File | Lines | Owned State & Refs | Direct Dependencies | Injected Coordinator Inputs |
| :--- | ---: | :--- | :--- | :--- |
| `useLatest.js` | 30 | `ref` (`{ current: T }`) | `react` (`useEffect`, `useLayoutEffect`, `useRef`) | `value` (any latest prop, callback, or snapshot) |
| `useResume.js` | 290 | `resume`, `resumeLoading`, `isMountedRef`, `lifecycleGenRef`, `mutationLockRef`, `readEpochRef`, `activeReadRef` | `react`, `../services/api.js`, `./useLatest.js` | None |
| `useEmails.js` | 450 | `activeFolder`, `selectedEmail`, `emails`, `searchQuery`, `isMountedRef`, `lifecycleGenRef`, `activeLoadRef`, `pendingReadOpsRef`, `pendingStarOpsRef` + derived `folderCounts`, `folders`, `filteredEmails` | `react`, `../constants/navigation.js`, `../services/api.js`, `../utils/emailHelpers.js`, `./useLatest.js` | None |
| `useGmail.js` | 396 | `gmailConnected`, `gmailEmail`, `syncing`, `isMountedRef`, `lifecycleGenRef`, `connectLockRef`, `syncLockRef`, `popupWindowRef`, `popupPollTimerRef` | `react`, `../services/api.js`, `./useLatest.js` | `{ refreshEmails, navigateToUrl, openPopup, popupPollMs }` |
| `useCompose.js` | 256 | `isComposeOpen`, `composeMinimized`, `composeTo`, `composeSubject`, `composeBody`, `composeAttachments`, `sending`, `fileInputRef`, `isMountedRef`, `lifecycleGenRef`, `sendLockRef`, `draftRevisionRef`, `draftSnapshotRef` | `react`, `../services/api.js`, `./useLatest.js` | `{ refreshEmails }` |
| `useCampaigns.js` | 616 | `campaigns`, `selectedCampaign`, `campaignsLoading`, `campaignAction`, `campaignNotice`, `isMountedRef`, `lifecycleGenRef`, `actionLockRef`, `prevCampaignSnapRef`, `suppressNextAutoEmailSyncRef`, `campaignRefreshControllerRef` + derived `hasLiveScheduledOrSending`, `activeSelectedCampaign` | `react`, `../services/api.js`, `../services/campaignRefresh.js`, `../utils/campaignStatus.js`, `../utils/dateTime.js`, `./useLatest.js` | `{ refreshEmails, isPollingEnabled, onCampaignCreated }` |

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

### `useGmail({ refreshEmails, navigateToUrl, openPopup, popupPollMs } = {})`
- **Inputs**: Optional `refreshEmails` callback, `navigateToUrl` full-window redirect fallback (defaults to `window.location.href = url`), optional `openPopup` popup launcher, and `popupPollMs` closure poll interval (`500ms` default).
- **OAuth Message Security**: Registers a `window` `message` listener (cleaned up on unmount) that accepts `gmail_connected` and `gmail_oauth_error` events **only** from exact expected callback origins (`resolveExpectedOAuthCallbackOrigins()`, never wildcards) and, when a popup window was opened, requires `event.source === popupWindowRef.current`; also monitors `popup.closed` to re-check `/api/gmail/status` on manual popup closure.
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
  - Every mount/remount increments `lifecycleGenRef.current` and resets stale `campaignsLoading` state; every cleanup sets `isMountedRef.current = false`, increments `lifecycleGenRef.current` again, resets `suppressNextAutoEmailSyncRef.current = false`, and calls `campaignRefreshControllerRef.current.resetLifecycle()` so obsolete in-flight/queued `GET /api/campaigns` work is detached without blocking refreshes in the next lifecycle.
  - Each mutation captures `opGen = lifecycleGenRef.current` before its first `await`. Post-`await` updates to `campaigns`, `selectedCampaign`, `campaignNotice`, `invalidateCampaignRefresh()`, `onCampaignCreated`, and explicit `refreshEmails` run only when `isMountedRef.current && lifecycleGenRef.current === opGen`.
  - **Obsolete mutation reconciliation**: If an obsolete mutation completes while the hook is mounted in a newer lifecycle, it skips result application, notices, navigation, and epoch invalidation (preserving any active refresh in the newer lifecycle) and requests one forced silent refresh (`loadCampaigns({ silent: true, force: true })`) so UI state matches the server.
  - **Send Now split-unmount rule**: Once the user accepts the `Send Now` `confirm()` prompt, if the hook unmounts or replays after `POST /api/campaigns` resolves, `useCampaigns` still dispatches `POST /api/campaigns/:id/send` so the confirmed immediate send is not stranded as an unsent draft, skipping obsolete UI updates, navigation, and direct email reloads.
- **Synchronous Token-Owned Action Lock (`useCampaigns`)**:
  - One `actionLockRef` (`{ token: Symbol, id, type } | null`) guards `handleCreateCampaign`, `handleSendCampaign`, `handleCancelCampaign` (via `executeCancelCampaignAction`), and `handleDeleteCampaign`.
  - Checked before validation/`confirm()` (and re-checked after `confirm()`) and acquired synchronously before the first `await`, blocking same-tick programmatic double-submits and cross-mutation races while keeping `campaignAction` React state synchronized for disabled/loading buttons.
  - Cleanup intentionally does **not** clear an in-flight operation's `actionLockRef`: while its request is in flight across a lifecycle replay, the lock stays held and `campaignAction` stays busy.
  - Both lock release and `campaignAction` reset in `finally` depend on **token ownership** (`actionLockRef.current?.token === lockToken`) rather than lifecycle generation: if still mounted, the owning operation releases the lock and clears `campaignAction` even if its generation is obsolete, while an older non-owning operation can never overwrite, release, or clear a newer operation's lock.
  - Passive `loadCampaigns` refreshes never inspect or acquire `actionLockRef`.
- **Single-Flight Polling & Duplicate Email Sync Prevention (`useCampaigns`)**:
  - `campaignRefreshControllerRef` is created once per hook instance. Active-generation mutations call `invalidateCampaignRefresh()` so in-flight passive polls from an earlier epoch cannot overwrite post-mutation state, and `force: true` coalesces follow-up GETs into a single request.
  - Passive 5-second `setInterval` runs strictly when `isPollingEnabled && hasLiveScheduledOrSending`, calls `loadCampaigns({ silent: true })`, never triggers `/send`, and cleans up via `clearInterval`.
  - Explicit send flows pass `suppressEmailSync: true` to `loadCampaigns` before calling `await refreshEmails()` so `shouldRefreshEmailsOnCampaignUpdate` does not trigger a duplicate `/api/emails?folder=all` fetch.

- **Sibling Domain Hook Parity (`useCompose`, `useResume`, `useGmail`, `useEmails` — Step 1.4)**:
  - **`useCompose`**: Maintains a synchronous `draftSnapshotRef` + `draftRevisionRef` alongside token-owned `sendLockRef` and `lifecycleGenRef`. Same-tick input edits are reflected immediately in `handleSendEmail()`; duplicate sends are blocked; newer draft edits typed while sending survive modal completion; failed sends preserve draft/attachments without auto-retrying; and unmounted sends never alert or call `refreshEmails`.
  - **`useResume`**: Serializes upload and delete operations through token-owned `mutationLockRef` (`resumeLoading = true` for both), increments `readEpochRef` so older `GET /api/resume` calls cannot clobber newer mutations, aborts obsolete reads on cleanup, and reconciles obsolete-generation completions via one bounded `loadResume({ force: true })` pass.
  - **`useGmail`**: Protects OAuth initiation (`connectLockRef`, released across callback success, denial, failure, popup close, and blocked-popup fallback) and manual sync (`syncLockRef`) against duplicate calls; validates `isActiveGeneration(opGen)` before opening popups or redirecting; preserves exact `event.origin` + `event.source` validation and `429` no-retry rules; and reconciles obsolete sync completions via read-only status + mailbox refreshes.
  - **`useEmails`**: Coordinates `loadEmails()` via a single-flight runner with **one coalesced trailing refresh** (`<= 2` passes) and `AbortController` cleanup; uses per-email, per-field ownership maps (`pendingReadOpsRef`, `pendingStarOpsRef`) so duplicate same-field clicks on the same email are blocked while `read` + `star` on the same email and actions on different emails run independently with field-level rollback isolation, `selectedEmail` canonical synchronization, and automatic Map pruning.

## 5. Relevant Tests

Run the mounted jsdom hook and coordinator suites from the repository root:

```bash
npm run test:hooks   # 44 mounted hook & page lifecycle/concurrency tests (checkpoint1 + checkpoint2 + step1_4)
npm run test:app     # 5 mounted coordinator integration tests
# Or target individual files directly:
npx vitest run tests/frontend/hooks_checkpoint1.test.jsx --environment jsdom
npx vitest run tests/frontend/hooks_checkpoint2.test.jsx --environment jsdom
npx vitest run tests/frontend/step1_4_lifecycle_concurrency.test.jsx --environment jsdom
```

And run the companion static/SSR/contract suites:

```bash
node tests/frontend/test_api_service.mjs
node tests/frontend/test_recipients_and_email_utils.mjs
node tests/frontend/test_pages_rendering.mjs
node tests/frontend/test_scheduled_campaigns_fe.mjs
```

## 6. Extending Safely

- Never import another domain hook (`useResume`, `useEmails`, `useGmail`, `useCompose`, `useCampaigns`) or accept `setCurrentPage`; pass cross-domain callbacks/flags from `frontend/App.jsx` and read callbacks through `useLatest`.
- Guard post-`await` UI updates with lifecycle generation tracking (`lifecycleGenRef` + `isMountedRef`) and protect mutations with a synchronous token-owned `useRef` lock before the first `await`.

## 7. Deferred Limitations (Recorded for Phase 2 & Repository-Wide Audit)

- **Same-tab `Stop Sending` during synchronous send**: Because `POST /api/campaigns/:id/send` currently executes synchronously over a single HTTP request and holds `actionLockRef` (`type: 'sending'`) until the response returns, `Stop Sending` (`handleCancelCampaign`) is blocked in the initiating tab while that request is in flight. To be addressed when campaign sending moves to Phase 2 background execution.
- **Frontend lock vs. backend idempotency**: Token-owned frontend `useRef` locks prevent same-tab double-submits and overlapping UI mutations; they do **not** guarantee backend idempotency or exactly-once SMTP delivery across network retries, browser tabs, or processes.
- **`useCampaigns.js` responsibility density**: `useCampaigns.js` currently combines campaign state, refresh-controller wiring, passive polling, and four mutation flows in a single ~616-line module; evaluating a cleaner internal split for readability is deferred to Phase 2 background sending.
