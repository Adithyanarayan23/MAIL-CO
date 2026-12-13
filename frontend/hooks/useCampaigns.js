// ============================================================
// MODULE: Campaign State, Refresh, and Mutation Hook
// ============================================================
// PURPOSE:
// Owns MAIL-CO campaign list state, active selection, passive
// 5-second status polling, epoch-guarded refresh coordination,
// Sent-folder sync detection, and create/send/cancel/delete
// mutation handlers.
//
// RESPONSIBILITIES:
// - Coordinate single-flight GET /api/campaigns polling and forced
//   refreshes via createCampaignRefreshController
// - Enforce synchronous double-submit protection across all four
//   campaign mutations using a token-owned ref lock
// - Guard all post-await state updates, notices, navigation
//   callbacks, and email reloads with monotonic lifecycle
//   generation tracking (StrictMode- and unmount-safe)
// ============================================================

// SECTION 01: Imports

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { apiRequest } from '../services/api.js';
import {
  createCampaignRefreshController,
  executeCancelCampaignAction,
} from '../services/campaignRefresh.js';
import {
  buildCampaignSnapshotMap,
  shouldRefreshEmailsOnCampaignUpdate,
} from '../utils/campaignStatus.js';
import { formatCampaignSchedule } from '../utils/dateTime.js';
import { useLatest } from './useLatest.js';

// SECTION 02: Hook State, Lifecycle Generation & Lock Primitives

/**
 * Custom hook owning campaign list state, passive polling, refresh coordination,
 * and concurrency-safe create/send/cancel/delete mutation handlers.
 *
 * Cross-hook isolation & navigation boundary:
 * - Never imports any sibling domain hook; reads `refreshEmails` and
 *   `onCampaignCreated` through `useLatest` so controller/handler identities
 *   stay stable across coordinator re-renders.
 * - Keeps routing external: passive polling is gated by boolean
 *   `isPollingEnabled` and post-create navigation is delegated via
 *   `onCampaignCreated`.
 *
 * @param {object} [options={}]
 * @param {(() => Promise<void>)|undefined} [options.refreshEmails] - Reloads local mailbox when Sent emails change.
 * @param {boolean} [options.isPollingEnabled=false] - Enables passive 5-second status polling while viewing campaigns.
 * @param {(() => void)|undefined} [options.onCampaignCreated] - Invoked after POST /api/campaigns succeeds while mounted.
 * @returns {{
 *   campaigns: Array<object>,
 *   selectedCampaign: object|null,
 *   activeSelectedCampaign: object|null,
 *   setSelectedCampaign: import('react').Dispatch<import('react').SetStateAction<object|null>>,
 *   campaignsLoading: boolean,
 *   campaignAction: {id: any, type: string|null},
 *   campaignNotice: {type: string, message: string}|null,
 *   setCampaignNotice: import('react').Dispatch<import('react').SetStateAction<{type: string, message: string}|null>>,
 *   hasLiveScheduledOrSending: boolean,
 *   invalidateCampaignRefresh: () => void,
 *   loadCampaigns: (opts?: {silent?: boolean, force?: boolean, suppressEmailSync?: boolean}) => Promise<void>,
 *   handleCreateCampaign: (campaignData: object) => Promise<void>,
 *   handleSendCampaign: (campaignId: string|number) => Promise<void>,
 *   handleCancelCampaign: (campaign: object) => Promise<{executed: boolean, declined?: boolean, result?: any, error?: Error}>,
 *   handleDeleteCampaign: (campaign: object) => Promise<void>,
 *   dismissCampaignNotice: () => void,
 *   clearSelectedCampaign: () => void,
 *   selectCampaign: (campaign: object|null) => void,
 * }}
 */
export function useCampaigns({
  refreshEmails,
  isPollingEnabled = false,
  onCampaignCreated,
} = {}) {
  const [campaigns, setCampaigns] = useState([]);
  const [selectedCampaign, setSelectedCampaign] = useState(null);
  const [campaignsLoading, setCampaignsLoading] = useState(false);
  const [campaignAction, setCampaignAction] = useState({ id: null, type: null });
  const [campaignNotice, setCampaignNotice] = useState(null);

  const isMountedRef = useRef(true);
  // Monotonic lifecycle generation incremented on every mount/remount (including StrictMode replay)
  // and invalidated on unmount so operations started in an obsolete lifecycle can never mutate
  // newer state or release a newer lifecycle's action lock.
  const lifecycleGenRef = useRef(0);
  // Synchronous single-flight mutation lock (`{ token: symbol, type: string, id: any } | null`).
  const actionLockRef = useRef(null);

  const prevCampaignSnapRef = useRef(null);
  const suppressNextAutoEmailSyncRef = useRef(false);
  const campaignRefreshControllerRef = useRef(null);

  const refreshEmailsRef = useLatest(refreshEmails);
  const onCampaignCreatedRef = useLatest(onCampaignCreated);

  const isActiveGeneration = useCallback(
    (gen) => isMountedRef.current && lifecycleGenRef.current === gen,
    []
  );

  /**
   * Synchronously synchronize `actionLockRef` and `campaignAction` UI state based strictly
   * on `token` ownership (independent of `lifecycleGenRef`).
   * - While an owning operation's request is in flight across a StrictMode replay, the lock
   *   stays held and `campaignAction` stays busy.
   * - When the owning operation finishes, it releases `actionLockRef` and (if mounted) resets
   *   `campaignAction` even if its lifecycle generation is obsolete.
   * - A non-owning operation can never overwrite, release, or clear another token's lock.
   */
  const syncLockedAction = useCallback((token, nextAction) => {
    if (!nextAction || !nextAction.type) {
      if (actionLockRef.current && actionLockRef.current.token === token) {
        actionLockRef.current = null;
        if (isMountedRef.current) {
          setCampaignAction({ id: null, type: null });
        }
      }
      return;
    }

    if (actionLockRef.current && actionLockRef.current.token !== token) {
      return;
    }

    actionLockRef.current = {
      token,
      id: nextAction.id,
      type: nextAction.type,
    };
    if (isMountedRef.current) {
      setCampaignAction({ id: nextAction.id, type: nextAction.type });
    }
  }, []);

  // SECTION 03: Refresh Controller, Lifecycle & Passive Polling

  if (!campaignRefreshControllerRef.current) {
    campaignRefreshControllerRef.current = createCampaignRefreshController({
      fetchCampaigns: () => apiRequest('/campaigns'),
      onApply: (data) => {
        if (!isMountedRef.current) {
          return;
        }
        const shouldSyncSent =
          !suppressNextAutoEmailSyncRef.current &&
          shouldRefreshEmailsOnCampaignUpdate(prevCampaignSnapRef.current, data);
        suppressNextAutoEmailSyncRef.current = false;
        prevCampaignSnapRef.current = buildCampaignSnapshotMap(data);

        setCampaigns(data);
        setSelectedCampaign((prev) => {
          if (!prev) return null;
          const updated = data.find((c) => c.id === prev.id);
          return updated || null;
        });

        if (shouldSyncSent && refreshEmailsRef.current) {
          refreshEmailsRef.current();
        }
      },
      onLoadingChange: (isLoading) => {
        if (isMountedRef.current) {
          setCampaignsLoading(isLoading);
        }
      },
      onError: (error) => {
        console.error('Error loading campaigns:', error);
        // Don't show alert for network errors - backend might not be running
        if (error && error.message && error.message.includes('Failed to fetch')) {
          console.warn(
            'Backend server might not be running. Make sure Flask server is running on port 5001'
          );
        }
      },
      isMounted: () => isMountedRef.current,
    });
  }

  useEffect(() => {
    lifecycleGenRef.current += 1;
    isMountedRef.current = true;
    setCampaignsLoading(false);
    return () => {
      isMountedRef.current = false;
      // Bump generation on cleanup so any async operation started during this mount
      // becomes immediately obsolete even if React StrictMode remounts synchronously.
      lifecycleGenRef.current += 1;
      suppressNextAutoEmailSyncRef.current = false;
      campaignRefreshControllerRef.current?.resetLifecycle();
      // actionLockRef is intentionally kept until the owning in-flight operation settles.
    };
  }, []);

  const invalidateCampaignRefresh = useCallback(() => {
    campaignRefreshControllerRef.current?.invalidate();
  }, []);

  const loadCampaigns = useCallback(
    async ({ silent = false, force = false, suppressEmailSync = false } = {}) => {
      if (!isMountedRef.current) {
        return undefined;
      }
      if (suppressEmailSync) {
        suppressNextAutoEmailSyncRef.current = true;
      }
      return campaignRefreshControllerRef.current.refresh({ silent, force });
    },
    []
  );

  const hasLiveScheduledOrSending = useMemo(
    () =>
      campaigns.some((c) => c && (c.status === 'scheduled' || c.status === 'sending')),
    [campaigns]
  );

  const activeSelectedCampaign = useMemo(() => {
    if (!selectedCampaign) {
      return null;
    }
    return campaigns.find((c) => c.id === selectedCampaign.id) || selectedCampaign;
  }, [campaigns, selectedCampaign]);

  // Passive read-only status refresh when viewing active scheduled/sending campaigns (never triggers sending)
  useEffect(() => {
    if (!isPollingEnabled || !hasLiveScheduledOrSending) {
      return undefined;
    }
    const intervalId = setInterval(() => {
      loadCampaigns({ silent: true });
    }, 5000);
    return () => clearInterval(intervalId);
  }, [isPollingEnabled, hasLiveScheduledOrSending, loadCampaigns]);

  // SECTION 04: Campaign Mutation & UI Helpers

  // Reconcile server state once silently if an obsolete mutation completes while a newer
  // lifecycle is mounted, without invalidating any active refresh in the newer lifecycle.
  const reconcileObsoleteMutation = useCallback(async () => {
    if (isMountedRef.current) {
      await loadCampaigns({ silent: true, force: true });
    }
  }, [loadCampaigns]);

  // Campaign creation (Draft, Immediate Send Now, or Scheduled)
  const handleCreateCampaign = useCallback(
    async (campaignData) => {
      if (!campaignData || actionLockRef.current) {
        return;
      }

      const sendImmediately = Boolean(campaignData.sendImmediately);
      const isScheduled = Boolean(campaignData.scheduledAt);

      if (sendImmediately) {
        const recipientCount = Array.isArray(campaignData.recipients)
          ? campaignData.recipients.length
          : 0;
        if (
          !confirm(
            `Are you sure you want to send "${campaignData.name}" immediately to ${recipientCount} recipient(s)?`
          )
        ) {
          return;
        }
        // Re-check after modal confirm() in case an external event mutated lock state.
        if (actionLockRef.current) {
          return;
        }
      }

      const opGen = lifecycleGenRef.current;
      const lockToken = Symbol('create-campaign');
      syncLockedAction(lockToken, { id: 'new', type: 'creating' });
      if (isActiveGeneration(opGen)) {
        setCampaignNotice(null);
      }

      try {
        const requestBody = {
          name: campaignData.name,
          recipients: campaignData.recipients,
          attachResume: campaignData.attachResume,
        };
        if (isScheduled) {
          requestBody.scheduledAt = campaignData.scheduledAt;
          requestBody.scheduledTimezone = campaignData.scheduledTimezone;
        }

        const created = await apiRequest('/campaigns', {
          method: 'POST',
          body: requestBody,
        });

        if (isActiveGeneration(opGen)) {
          invalidateCampaignRefresh();
          setSelectedCampaign(null);
          if (onCampaignCreatedRef.current) {
            onCampaignCreatedRef.current();
          }
        }

        if (sendImmediately && created && created.id !== undefined) {
          // Transition lock & loading state to 'sending' while keeping ownership under lockToken.
          syncLockedAction(lockToken, { id: created.id, type: 'sending' });
          try {
            // Even if the component unmounted between POST /campaigns and POST /campaigns/:id/send,
            // the user already confirmed Send Now, so we still dispatch the send request and skip
            // only UI state updates, navigation, and post-send email refresh.
            const sendResult = await apiRequest(`/campaigns/${created.id}/send`, {
              method: 'POST',
            });
            if (isActiveGeneration(opGen)) {
              invalidateCampaignRefresh();
              setCampaignNotice({
                type: sendResult.partialFailure ? 'info' : 'success',
                message: `Campaign "${created.name}" sent: ${sendResult.sent} sent, ${sendResult.failed} failed.`,
              });
            }
          } catch (sendError) {
            console.error('Error sending newly created campaign:', sendError);
            if (isActiveGeneration(opGen)) {
              invalidateCampaignRefresh();
              setCampaignNotice({
                type: 'error',
                message: sendError.status
                  ? `Campaign created as draft, but sending failed: ${sendError.message}`
                  : 'Campaign created, but failed to send emails.',
              });
            }
          } finally {
            if (isActiveGeneration(opGen)) {
              await loadCampaigns({ force: true, suppressEmailSync: true });
              if (isActiveGeneration(opGen) && refreshEmailsRef.current) {
                await refreshEmailsRef.current();
              }
            } else {
              await reconcileObsoleteMutation();
            }
          }
          return;
        }

        if (isActiveGeneration(opGen)) {
          if (isScheduled && created) {
            const info = formatCampaignSchedule(
              created.scheduledAt,
              created.scheduledTimezone
            );
            setCampaignNotice({
              type: 'success',
              message: info
                ? `Campaign "${created.name}" scheduled for ${info.dateLabel} at ${info.timeLabel} (${info.timezoneLabel}).`
                : `Campaign "${created.name}" scheduled successfully.`,
            });
          } else if (created) {
            setCampaignNotice({
              type: 'success',
              message: `Draft campaign "${created.name}" created.`,
            });
          }

          await loadCampaigns({ force: true });
        } else {
          await reconcileObsoleteMutation();
        }
      } catch (error) {
        console.error('Error creating campaign:', error);
        if (!isActiveGeneration(opGen)) {
          await reconcileObsoleteMutation();
        }
        throw error;
      } finally {
        syncLockedAction(lockToken, { id: null, type: null });
      }
    },
    [
      invalidateCampaignRefresh,
      isActiveGeneration,
      loadCampaigns,
      onCampaignCreatedRef,
      reconcileObsoleteMutation,
      refreshEmailsRef,
      syncLockedAction,
    ]
  );

  const handleSendCampaign = useCallback(
    async (campaignId) => {
      if (campaignId === undefined || campaignId === null || actionLockRef.current) {
        return;
      }
      if (
        !confirm(
          'Are you sure you want to send this campaign? This will send emails to all recipients.'
        )
      ) {
        return;
      }
      if (actionLockRef.current) {
        return;
      }

      const opGen = lifecycleGenRef.current;
      const lockToken = Symbol('send-campaign');
      syncLockedAction(lockToken, { id: campaignId, type: 'sending' });
      if (isActiveGeneration(opGen)) {
        setCampaignNotice(null);
      }

      try {
        const result = await apiRequest(`/campaigns/${campaignId}/send`, {
          method: 'POST',
        });

        if (isActiveGeneration(opGen)) {
          invalidateCampaignRefresh();
          setCampaignNotice({
            type: result.partialFailure ? 'info' : 'success',
            message: `Campaign sent! ${result.sent} emails sent, ${result.failed} failed.`,
          });
          await loadCampaigns({ force: true, suppressEmailSync: true });
          if (isActiveGeneration(opGen) && refreshEmailsRef.current) {
            await refreshEmailsRef.current();
          }
        } else {
          await reconcileObsoleteMutation();
        }
      } catch (error) {
        console.error('Error sending campaign:', error);
        if (isActiveGeneration(opGen)) {
          invalidateCampaignRefresh();
          const errText = error.status
            ? `Error: ${error.message}`
            : 'Failed to send campaign';
          setCampaignNotice({ type: 'error', message: errText });
          await loadCampaigns({ silent: true, force: true });
        } else {
          await reconcileObsoleteMutation();
        }
      } finally {
        syncLockedAction(lockToken, { id: null, type: null });
      }
    },
    [
      invalidateCampaignRefresh,
      isActiveGeneration,
      loadCampaigns,
      reconcileObsoleteMutation,
      refreshEmailsRef,
      syncLockedAction,
    ]
  );

  const handleCancelCampaign = useCallback(
    async (campaign) => {
      const opGen = lifecycleGenRef.current;
      const lockToken = Symbol('cancel-campaign');
      // Pass current synchronous lock status into executeCancelCampaignAction so it performs
      // validation + confirm() before acquiring the shared lock via setAction({ id, type: 'cancelling' }),
      // avoiding double acquisition or deadlocks while sharing the exact same actionLockRef.
      return executeCancelCampaignAction({
        campaign,
        currentActionType: actionLockRef.current ? actionLockRef.current.type : null,
        confirmFn: (msg) => {
          const accepted = confirm(msg);
          // Guard against a concurrent lock acquired while confirm() was open.
          if (accepted && actionLockRef.current) {
            return false;
          }
          return accepted;
        },
        requestFn: apiRequest,
        invalidateRefresh: () => {
          if (isActiveGeneration(opGen)) {
            invalidateCampaignRefresh();
          }
        },
        applyCampaignUpdate: (updatedCampaign) => {
          if (!isActiveGeneration(opGen)) {
            return;
          }
          setCampaigns((prev) =>
            prev.map((c) => (c.id === updatedCampaign.id ? updatedCampaign : c))
          );
          setSelectedCampaign((prev) =>
            prev && prev.id === updatedCampaign.id ? updatedCampaign : prev
          );
        },
        setAction: (nextAction) => {
          syncLockedAction(lockToken, nextAction);
        },
        setNotice: (nextNotice) => {
          if (isActiveGeneration(opGen)) {
            setCampaignNotice(nextNotice);
          }
        },
        refreshCampaigns: (opts) => {
          if (isActiveGeneration(opGen)) {
            return loadCampaigns(opts);
          }
          return reconcileObsoleteMutation();
        },
      });
    },
    [
      invalidateCampaignRefresh,
      isActiveGeneration,
      loadCampaigns,
      reconcileObsoleteMutation,
      syncLockedAction,
    ]
  );

  const handleDeleteCampaign = useCallback(
    async (campaign) => {
      if (!campaign || campaign.id === undefined || actionLockRef.current) {
        return;
      }
      if (!confirm(`Delete campaign "${campaign.name}"? This action cannot be undone.`)) {
        return;
      }
      if (actionLockRef.current) {
        return;
      }

      const opGen = lifecycleGenRef.current;
      const lockToken = Symbol('delete-campaign');
      syncLockedAction(lockToken, { id: campaign.id, type: 'deleting' });
      if (isActiveGeneration(opGen)) {
        setCampaignNotice(null);
      }

      try {
        await apiRequest(`/campaigns/${campaign.id}`, {
          method: 'DELETE',
        });
        if (isActiveGeneration(opGen)) {
          invalidateCampaignRefresh();
          setSelectedCampaign((prev) =>
            prev && prev.id === campaign.id ? null : prev
          );
          setCampaignNotice({
            type: 'success',
            message: `Campaign "${campaign.name}" deleted.`,
          });
          await loadCampaigns({ silent: true, force: true });
        } else {
          await reconcileObsoleteMutation();
        }
      } catch (error) {
        console.error('Error deleting campaign:', error);
        if (isActiveGeneration(opGen)) {
          invalidateCampaignRefresh();
          setCampaignNotice({
            type: 'error',
            message: error.message || 'Failed to delete campaign.',
          });
          await loadCampaigns({ silent: true, force: true });
        } else {
          await reconcileObsoleteMutation();
        }
      } finally {
        syncLockedAction(lockToken, { id: null, type: null });
      }
    },
    [
      invalidateCampaignRefresh,
      isActiveGeneration,
      loadCampaigns,
      reconcileObsoleteMutation,
      syncLockedAction,
    ]
  );

  const dismissCampaignNotice = useCallback(() => {
    setCampaignNotice(null);
  }, []);

  const clearSelectedCampaign = useCallback(() => {
    setSelectedCampaign(null);
  }, []);

  const selectCampaign = useCallback((campaign) => {
    setCampaignNotice(null);
    setSelectedCampaign(campaign);
  }, []);

  return {
    campaigns,
    selectedCampaign,
    activeSelectedCampaign,
    setSelectedCampaign,
    campaignsLoading,
    campaignAction,
    campaignNotice,
    setCampaignNotice,
    hasLiveScheduledOrSending,
    invalidateCampaignRefresh,
    loadCampaigns,
    handleCreateCampaign,
    handleSendCampaign,
    handleCancelCampaign,
    handleDeleteCampaign,
    dismissCampaignNotice,
    clearSelectedCampaign,
    selectCampaign,
  };
}

export default useCampaigns;
