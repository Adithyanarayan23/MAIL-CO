// ============================================================
// MODULE: Campaign Refresh and Cancellation Service
// ============================================================
// PURPOSE:
// Coordinates concurrency-safe campaign list refreshes and
// backend-confirmed campaign cancellation workflows.
//
// RESPONSIBILITIES:
// - Prevent overlapping GET /api/campaigns requests during polling
// - Discard stale in-flight poll responses after local mutations
// - Coalesce forced post-mutation refreshes into a single follow-up GET
// - Execute scheduled cancellation and cooperative send stopping safely
// ============================================================

// SECTION 01: Campaign Refresh Controller

/**
 * Create an epoch-guarded, single-flight refresh controller for campaign polling and mutations.
 *
 * Why both epoch invalidation and a queuedRequest slot are needed:
 * - A background 5-second poll GET may already be in flight when a user creates, cancels,
 *   or deletes a campaign. Incrementing `epoch` via `invalidate()` ensures that the older
 *   GET response is discarded instead of overwriting newer UI state.
 * - Setting `queuedRequest` when `force: true` arrives mid-flight guarantees that a fresh
 *   post-mutation GET runs immediately after the in-flight request settles, while coalescing
 *   multiple rapid forced refreshes into one network call.
 *
 * @param {object} config
 * @param {() => Promise<Array<object>>} config.fetchCampaigns - Async fetcher returning campaigns.
 * @param {(campaigns: Array<object>) => void} config.onApply - Callback applying fresh campaigns.
 * @param {(loading: boolean) => void} [config.onLoadingChange] - Toggles non-silent loading UI.
 * @param {(error: Error) => void} [config.onError] - Error reporter when mounted.
 * @param {() => boolean} [config.isMounted] - Lifecycle guard preventing post-unmount updates.
 * @returns {{ refresh: (opts?: {silent?: boolean, force?: boolean}) => Promise<void>, invalidate: () => number, resetLifecycle: () => number, isInFlight: () => boolean }}
 */
export function createCampaignRefreshController({
  fetchCampaigns,
  onApply,
  onLoadingChange = () => {},
  onError = () => {},
  isMounted = () => true,
}) {
  let epoch = 0;
  let runnerId = 0;
  let activeRunnerPromise = null;
  let queuedRequest = null;

  const invalidate = () => {
    epoch += 1;
    return epoch;
  };

  // Invalidate and detach any in-flight or queued refresh work belonging to an
  // ending component lifecycle without blocking refreshes in a subsequent mount.
  const resetLifecycle = () => {
    epoch += 1;
    runnerId += 1;
    activeRunnerPromise = null;
    queuedRequest = null;
    return epoch;
  };

  const runLoop = async (initialSilent, myRunnerId) => {
    let currentSilent = initialSilent;
    let loadingActive = false;
    const isActiveRunner = () => isMounted() && myRunnerId === runnerId;

    try {
      while (isActiveRunner()) {
        if (!currentSilent && !loadingActive) {
          loadingActive = true;
          onLoadingChange(true);
        }

        const requestEpoch = epoch;
        try {
          const data = await fetchCampaigns();
          if (!isActiveRunner()) {
            break;
          }
          if (requestEpoch === epoch && Array.isArray(data)) {
            onApply(data);
          }
        } catch (err) {
          if (isActiveRunner()) {
            onError(err);
          }
        }

        if (!queuedRequest || !isActiveRunner()) {
          break;
        }

        const nextReq = queuedRequest;
        queuedRequest = null;
        // Escalate to visible loading if a non-silent refresh was queued behind a silent poll.
        if (currentSilent && !nextReq.silent && !loadingActive) {
          loadingActive = true;
          onLoadingChange(true);
        }
        currentSilent = nextReq.silent;
      }
    } finally {
      if (myRunnerId === runnerId) {
        activeRunnerPromise = null;
        queuedRequest = null;
        if (loadingActive && isMounted()) {
          onLoadingChange(false);
        }
      }
    }
  };

  const refresh = ({ silent = false, force = false } = {}) => {
    if (!isMounted()) {
      return Promise.resolve();
    }

    if (activeRunnerPromise) {
      if (force) {
        queuedRequest = {
          silent: queuedRequest ? Boolean(queuedRequest.silent && silent) : Boolean(silent),
        };
      }
      return activeRunnerPromise;
    }

    runnerId += 1;
    const myRunnerId = runnerId;
    activeRunnerPromise = runLoop(Boolean(silent), myRunnerId);
    return activeRunnerPromise;
  };

  return {
    refresh,
    invalidate,
    resetLifecycle,
    isInFlight: () => activeRunnerPromise !== null,
  };
}

// SECTION 02: Campaign Cancellation Action

/**
 * Execute user-confirmed cancellation for a 'scheduled' or actively 'sending' campaign.
 *
 * Non-optimistic state guarantee:
 *   UI state is never marked 'cancelled' before the backend responds. For actively sending
 *   campaigns, the backend sets `cancelRequested: true` while keeping `status: 'sending'`
 *   until the send worker exits cleanly between recipients.
 *
 * @param {object} params
 * @param {object} params.campaign - Target campaign object ({ id, name, status }).
 * @param {string|null} params.currentActionType - Active global action lock, if any.
 * @param {(message: string) => boolean} params.confirmFn - Confirmation dialog callback.
 * @param {(endpoint: string, options?: object) => Promise<any>} params.requestFn - API caller.
 * @param {() => void} params.invalidateRefresh - Epoch invalidator for in-flight campaign GETs.
 * @param {(updatedCampaign: object) => void} params.applyCampaignUpdate - Immediate state updater.
 * @param {(action: {id: any, type: string|null}) => void} params.setAction - Action lock setter.
 * @param {(notice: {type: string, message: string}|null) => void} params.setNotice - Banner setter.
 * @param {(opts?: {silent?: boolean, force?: boolean}) => Promise<void>} params.refreshCampaigns
 * @returns {Promise<{executed: boolean, declined?: boolean, result?: any, error?: Error}>}
 */
export async function executeCancelCampaignAction({
  campaign,
  currentActionType,
  confirmFn,
  requestFn,
  invalidateRefresh,
  applyCampaignUpdate,
  setAction,
  setNotice,
  refreshCampaigns,
}) {
  if (!campaign || campaign.id === undefined || currentActionType) {
    return { executed: false };
  }

  const isSending = campaign.status === 'sending';
  const confirmPrompt = isSending
    ? `"${campaign.name}" is currently sending. Request cancellation? Already-sent emails cannot be recalled, and sending will stop before the next recipient.`
    : `Are you sure you want to cancel the scheduled campaign "${campaign.name}"? No emails will be sent.`;

  if (!confirmFn(confirmPrompt)) {
    return { executed: false, declined: true };
  }

  setAction({ id: campaign.id, type: 'cancelling' });
  setNotice(null);

  try {
    const result = await requestFn(`/campaigns/${campaign.id}/cancel`, {
      method: 'POST',
    });

    invalidateRefresh();

    if (result && result.campaign) {
      applyCampaignUpdate(result.campaign);
    }

    if (result && result.cancelRequested) {
      setNotice({
        type: 'info',
        message:
          result.message ||
          'Cancellation requested; campaign will stop before sending the next recipient.',
      });
    } else {
      setNotice({
        type: 'success',
        message: `Campaign "${campaign.name}" has been cancelled.`,
      });
    }

    await refreshCampaigns({ silent: true, force: true });
    return { executed: true, result };
  } catch (error) {
    invalidateRefresh();
    let errMsg = (error && error.message) || 'Failed to cancel campaign.';
    if (error && error.status === 404) {
      errMsg = error.message || 'Campaign not found (it may have already been deleted).';
    } else if (error && error.status === 409) {
      errMsg = error.message || 'Campaign can no longer be cancelled because its status changed.';
    }
    setNotice({ type: 'error', message: errMsg });
    await refreshCampaigns({ silent: true, force: true });
    return { executed: true, error };
  } finally {
    setAction({ id: null, type: null });
  }
}
