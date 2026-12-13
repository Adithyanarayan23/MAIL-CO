/**
 * Mounted React hook tests for Subphase D — Checkpoint 2 (`useCampaigns`).
 *
 * Uses @testing-library/react `renderHook` inside a real jsdom environment
 * (including React.StrictMode double-mount verification), deferred promises,
 * fake timers, and mocked `apiRequest` so zero real network, SMTP, or Gmail
 * requests ever execute.
 *
 * Covers:
 * - Cross-hook isolation & zero `setCurrentPage` coupling across all 5 domain hooks
 * - Initialization, non-silent vs silent loading, and selected-campaign sync
 * - Passive 5-second polling start, cleanup, StrictMode single-interval safety,
 *   and strict read-only guarantee (never triggers `/send`)
 * - Epoch-guarded refresh races & single-slot forced refresh coalescing
 * - Create (Draft, Send Now, Scheduled), declined confirm, partial failure,
 *   error recovery, and duplicate Sent-folder refresh suppression
 * - Standalone Send, Cancel (immediate + cooperative `cancelRequested` + 404/409),
 *   and Delete flows
 * - Sent-folder `refreshEmails` auto-sync via `useLatest`
 * - Fix 1: Lifecycle generation tracking across unmount, Send Now split unmount,
 *   obsolete navigation suppression, and StrictMode replay
 * - Fix 2: Synchronous `actionLockRef` double-submit protection across create,
 *   send, cancel, and delete + clean release after decline/validation/error
 */

import fs from 'node:fs';
import path from 'node:path';
import React, { useEffect } from 'react';
import { act, render, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../frontend/services/api.js', () => ({
  apiRequest: vi.fn(),
}));

import { apiRequest } from '../../frontend/services/api.js';
import { useCampaigns } from '../../frontend/hooks/useCampaigns.js';

const StrictWrapper = ({ children }) => <React.StrictMode>{children}</React.StrictMode>;

function createDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.spyOn(window, 'alert').mockImplementation(() => {});
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('Subphase D complete hook boundary invariants', () => {
  it('ensures none of the 5 domain hooks import one another and useCampaigns never mentions setCurrentPage', () => {
    const hooksDir = path.resolve(process.cwd(), 'frontend', 'hooks');
    const domainHooks = [
      'useResume.js',
      'useEmails.js',
      'useGmail.js',
      'useCompose.js',
      'useCampaigns.js',
    ];
    for (const file of domainHooks) {
      const src = fs.readFileSync(path.join(hooksDir, file), 'utf8');
      for (const other of domainHooks) {
        const base = other.replace('.js', '');
        expect(src).not.toMatch(new RegExp(`from\\s+['"]\\./${base}(\\.js)?['"]`));
      }
    }

    const campaignsSrc = fs.readFileSync(path.join(hooksDir, 'useCampaigns.js'), 'utf8');
    expect(campaignsSrc).not.toContain('setCurrentPage');
    expect(campaignsSrc).not.toContain('useEmails');
  });
});

describe('useCampaigns — initialization, loading, selection sync & polling', () => {
  it('initializes default state, toggles campaignsLoading only on non-silent loads, and syncs selectedCampaign', async () => {
    const firstLoad = createDeferred();
    apiRequest.mockReturnValueOnce(firstLoad.promise);

    const { result, rerender } = renderHook(() => useCampaigns(), {
      wrapper: StrictWrapper,
    });

    expect(result.current.campaigns).toEqual([]);
    expect(result.current.selectedCampaign).toBeNull();
    expect(result.current.activeSelectedCampaign).toBeNull();
    expect(result.current.campaignsLoading).toBe(false);
    expect(result.current.campaignAction).toEqual({ id: null, type: null });
    expect(result.current.campaignNotice).toBeNull();
    expect(result.current.hasLiveScheduledOrSending).toBe(false);

    const stableLoadCampaigns = result.current.loadCampaigns;
    const stableCreate = result.current.handleCreateCampaign;

    let loadPromise;
    act(() => {
      loadPromise = result.current.loadCampaigns();
    });
    expect(result.current.campaignsLoading).toBe(true);

    await act(async () => {
      firstLoad.resolve([
        { id: 1, name: 'Draft A', status: 'draft', stats: { sent: 0 } },
        { id: 2, name: 'Sched B', status: 'scheduled', stats: { sent: 0 } },
      ]);
      await loadPromise;
    });

    expect(result.current.campaignsLoading).toBe(false);
    expect(result.current.campaigns).toHaveLength(2);
    expect(result.current.hasLiveScheduledOrSending).toBe(true);

    // Select campaign #2 and verify silent refresh updates selectedCampaign without spinner
    act(() => {
      result.current.selectCampaign(result.current.campaigns[1]);
    });
    expect(result.current.activeSelectedCampaign?.status).toBe('scheduled');

    const silentLoad = createDeferred();
    apiRequest.mockReturnValueOnce(silentLoad.promise);
    let silentPromise;
    act(() => {
      silentPromise = result.current.loadCampaigns({ silent: true });
    });
    expect(result.current.campaignsLoading).toBe(false);

    await act(async () => {
      silentLoad.resolve([
        { id: 1, name: 'Draft A', status: 'draft', stats: { sent: 0 } },
        { id: 2, name: 'Sched B', status: 'sending', stats: { sent: 1 } },
      ]);
      await silentPromise;
    });
    expect(result.current.selectedCampaign?.status).toBe('sending');
    expect(result.current.activeSelectedCampaign?.stats.sent).toBe(1);

    // If a subsequent refresh omits the selected campaign (e.g. removed externally), selection clears
    apiRequest.mockResolvedValueOnce([{ id: 1, name: 'Draft A', status: 'draft', stats: { sent: 0 } }]);
    await act(async () => {
      await result.current.loadCampaigns({ silent: true });
    });
    expect(result.current.selectedCampaign).toBeNull();

    rerender();
    expect(result.current.loadCampaigns).toBe(stableLoadCampaigns);
    expect(result.current.handleCreateCampaign).toBe(stableCreate);
  });

  it('starts a single 5-second passive poll in StrictMode only when enabled & active, never calls /send, and cleans up', async () => {
    vi.useFakeTimers();

    apiRequest.mockResolvedValue([
      { id: 10, name: 'Active Scheduled', status: 'scheduled', stats: { sent: 0 } },
    ]);

    const { result, rerender, unmount } = renderHook(
      ({ isPollingEnabled }) => useCampaigns({ isPollingEnabled }),
      {
        initialProps: { isPollingEnabled: false },
        wrapper: StrictWrapper,
      }
    );

    await act(async () => {
      await result.current.loadCampaigns();
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);

    // Polling disabled (e.g. user is on Inbox page): advancing 15s fires zero GETs
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);

    // Enable polling (user switches to Campaigns page): StrictMode must maintain exactly ONE interval
    rerender({ isPollingEnabled: true });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(apiRequest).toHaveBeenCalledTimes(2);
    expect(apiRequest).toHaveBeenLastCalledWith('/campaigns');

    // Next poll transitions campaign to terminal 'completed' -> hasLiveScheduledOrSending becomes false -> interval stops
    apiRequest.mockResolvedValueOnce([
      { id: 10, name: 'Active Scheduled', status: 'completed', stats: { sent: 2 } },
    ]);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(apiRequest).toHaveBeenCalledTimes(3);
    expect(result.current.hasLiveScheduledOrSending).toBe(false);

    // Advancing another 20s fires zero additional polls because no live scheduled/sending campaign remains
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20000);
    });
    expect(apiRequest).toHaveBeenCalledTimes(3);

    // Re-introduce a 'sending' campaign and verify unmount clears interval cleanly
    apiRequest.mockResolvedValue([
      { id: 11, name: 'Sending Now', status: 'sending', stats: { sent: 0 } },
    ]);
    await act(async () => {
      await result.current.loadCampaigns({ silent: true });
    });
    expect(result.current.hasLiveScheduledOrSending).toBe(true);
    const countBeforeUnmount = apiRequest.mock.calls.length;

    unmount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20000);
    });
    expect(apiRequest).toHaveBeenCalledTimes(countBeforeUnmount);

    // Confirm zero /send calls were ever triggered by polling
    for (const [endpoint] of apiRequest.mock.calls) {
      expect(endpoint).not.toContain('/send');
    }
  });

  it('discards stale in-flight poll responses after mutation invalidation and coalesces forced refreshes', async () => {
    const stalePoll = createDeferred();
    const postDeleteGet = createDeferred();

    apiRequest
      .mockReturnValueOnce(stalePoll.promise) // 1. in-flight passive poll
      .mockResolvedValueOnce({ success: true }) // 2. DELETE /campaigns/50
      .mockReturnValueOnce(postDeleteGet.promise); // 3. coalesced forced GET

    const { result } = renderHook(() => useCampaigns());

    // Start a background silent poll that stalls in flight
    let pollPromise;
    act(() => {
      pollPromise = result.current.loadCampaigns({ silent: true });
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);

    // User deletes campaign #50 while poll #1 is still in flight (passive refresh must NOT block delete)
    let deletePromise;
    act(() => {
      deletePromise = result.current.handleDeleteCampaign({ id: 50, name: 'Old Campaign' });
    });

    // Wait for DELETE to resolve and queue its forced refresh behind poll #1
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(apiRequest).toHaveBeenCalledTimes(2);
    expect(apiRequest).toHaveBeenNthCalledWith(2, '/campaigns/50', { method: 'DELETE' });

    // Stale poll #1 resolves with outdated list still containing campaign #50 -> MUST be discarded
    await act(async () => {
      stalePoll.resolve([{ id: 50, name: 'Old Campaign', status: 'draft' }]);
      await Promise.resolve();
    });
    expect(result.current.campaigns).toEqual([]);
    expect(apiRequest).toHaveBeenCalledTimes(3);

    // Fresh post-mutation GET #2 resolves with empty list -> applied cleanly
    await act(async () => {
      postDeleteGet.resolve([]);
      await Promise.all([pollPromise, deletePromise]);
    });
    expect(result.current.campaigns).toEqual([]);
    expect(result.current.campaignNotice).toEqual({
      type: 'success',
      message: 'Campaign "Old Campaign" deleted.',
    });
  });
});

describe('useCampaigns — create, Send Now, scheduled create, send, cancel, delete & Sent sync', () => {
  it('creates draft and scheduled campaigns, invokes onCampaignCreated, and formats schedule notice', async () => {
    const onCampaignCreated = vi.fn();
    const refreshEmails = vi.fn();

    const { result } = renderHook(() =>
      useCampaigns({ refreshEmails, onCampaignCreated })
    );

    // 1. Draft creation
    apiRequest
      .mockResolvedValueOnce({ id: 201, name: 'Winter Draft', status: 'draft' })
      .mockResolvedValueOnce([{ id: 201, name: 'Winter Draft', status: 'draft', stats: { sent: 0 } }]);

    await act(async () => {
      await result.current.handleCreateCampaign({
        name: 'Winter Draft',
        recipients: [{ email: 'a@b.com' }],
        attachResume: false,
      });
    });

    expect(window.confirm).not.toHaveBeenCalled();
    expect(onCampaignCreated).toHaveBeenCalledTimes(1);
    expect(result.current.campaignNotice).toEqual({
      type: 'success',
      message: 'Draft campaign "Winter Draft" created.',
    });
    expect(refreshEmails).not.toHaveBeenCalled();

    // 2. Scheduled creation
    apiRequest
      .mockResolvedValueOnce({
        id: 202,
        name: 'IST Morning',
        status: 'scheduled',
        scheduledAt: '2027-12-01T04:00:00Z',
        scheduledTimezone: 'Asia/Kolkata',
      })
      .mockResolvedValueOnce([
        { id: 201, name: 'Winter Draft', status: 'draft', stats: { sent: 0 } },
        {
          id: 202,
          name: 'IST Morning',
          status: 'scheduled',
          scheduledAt: '2027-12-01T04:00:00Z',
          scheduledTimezone: 'Asia/Kolkata',
          stats: { sent: 0 },
        },
      ]);

    await act(async () => {
      await result.current.handleCreateCampaign({
        name: 'IST Morning',
        recipients: [{ email: 'hr@stripe.com' }],
        attachResume: true,
        scheduledAt: '2027-12-01T09:30:00+05:30',
        scheduledTimezone: 'Asia/Kolkata',
      });
    });

    expect(onCampaignCreated).toHaveBeenCalledTimes(2);
    expect(result.current.campaignNotice?.type).toBe('success');
    expect(result.current.campaignNotice?.message).toContain('IST Morning');
    expect(result.current.campaignNotice?.message).toContain('Dec 1, 2027');
    expect(result.current.campaignNotice?.message).toContain('9:30 AM');
    expect(result.current.campaignNotice?.message).toContain('Asia/Kolkata');
  });

  it('handles Send Now creation (declined confirm, partial failure, send error) without duplicate email refreshes', async () => {
    const callOrder = [];
    const onCampaignCreated = vi.fn(() => callOrder.push('navigate:campaigns'));
    const refreshEmails = vi.fn(async () => {
      callOrder.push('refreshEmails');
    });

    const { result } = renderHook(() =>
      useCampaigns({ refreshEmails, onCampaignCreated })
    );

    // Seed initial snapshot so prevCampaignSnapRef is a Map (ensuring auto-sync WOULD trigger if not suppressed)
    apiRequest.mockResolvedValueOnce([]);
    await act(async () => {
      await result.current.loadCampaigns();
    });

    // 1. Declined confirm -> zero requests
    window.confirm.mockReturnValueOnce(false);
    await act(async () => {
      await result.current.handleCreateCampaign({
        name: 'Immediate Blast',
        recipients: [{ email: '1@a.com' }, { email: '2@a.com' }],
        attachResume: false,
        sendImmediately: true,
      });
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(onCampaignCreated).not.toHaveBeenCalled();

    // 2. Confirmed Send Now with partialFailure: true -> exact order + single refreshEmails call
    window.confirm.mockReturnValueOnce(true);
    apiRequest.mockImplementationOnce(async (endpoint) => {
      callOrder.push(`POST ${endpoint}`);
      return { id: 301, name: 'Immediate Blast', status: 'draft' };
    });
    apiRequest.mockImplementationOnce(async (endpoint) => {
      callOrder.push(`POST ${endpoint}`);
      return { sent: 1, failed: 1, partialFailure: true };
    });
    apiRequest.mockImplementationOnce(async (endpoint) => {
      callOrder.push(`GET ${endpoint}`);
      return [
        {
          id: 301,
          name: 'Immediate Blast',
          status: 'completed',
          partialFailure: true,
          stats: { sent: 1, failed: 1 },
        },
      ];
    });

    await act(async () => {
      await result.current.handleCreateCampaign({
        name: 'Immediate Blast',
        recipients: [{ email: '1@a.com' }, { email: '2@a.com' }],
        attachResume: false,
        sendImmediately: true,
      });
    });

    expect(callOrder).toEqual([
      'POST /campaigns',
      'navigate:campaigns',
      'POST /campaigns/301/send',
      'GET /campaigns',
      'refreshEmails',
    ]);
    expect(refreshEmails).toHaveBeenCalledTimes(1);
    expect(result.current.campaignNotice).toEqual({
      type: 'info',
      message: 'Campaign "Immediate Blast" sent: 1 sent, 1 failed.',
    });
    expect(result.current.campaignAction).toEqual({ id: null, type: null });

    // 3. Send Now where create succeeds (201) but /send fails (500) -> reports draft-created error & still syncs
    apiRequest
      .mockResolvedValueOnce({ id: 302, name: 'SMTP Down', status: 'draft' })
      .mockRejectedValueOnce(Object.assign(new Error('SMTP auth failed'), { status: 500 }))
      .mockResolvedValueOnce([{ id: 302, name: 'SMTP Down', status: 'failed', stats: { sent: 0 } }]);

    await act(async () => {
      await result.current.handleCreateCampaign({
        name: 'SMTP Down',
        recipients: [{ email: 'x@y.com' }],
        attachResume: false,
        sendImmediately: true,
      });
    });

    expect(result.current.campaignNotice).toEqual({
      type: 'error',
      message: 'Campaign created as draft, but sending failed: SMTP auth failed',
    });
    expect(refreshEmails).toHaveBeenCalledTimes(2);
  });

  it('handles standalone handleSendCampaign, cancellation (immediate, cooperative stop, 409), and deletion', async () => {
    const refreshEmails = vi.fn();
    const { result } = renderHook(() => useCampaigns({ refreshEmails }));

    // Seed campaigns
    apiRequest.mockResolvedValueOnce([
      { id: 401, name: 'Draft Send', status: 'draft', stats: { sent: 0 } },
      { id: 402, name: 'Sched Cancel', status: 'scheduled', stats: { sent: 0 } },
      { id: 403, name: 'Live Stop', status: 'sending', cancelRequested: false, stats: { sent: 1 } },
    ]);
    await act(async () => {
      await result.current.loadCampaigns();
    });

    // 1. Standalone handleSendCampaign (success)
    apiRequest
      .mockResolvedValueOnce({ sent: 2, failed: 0, partialFailure: false })
      .mockResolvedValueOnce([
        { id: 401, name: 'Draft Send', status: 'completed', stats: { sent: 2 } },
        { id: 402, name: 'Sched Cancel', status: 'scheduled', stats: { sent: 0 } },
        { id: 403, name: 'Live Stop', status: 'sending', cancelRequested: false, stats: { sent: 1 } },
      ]);
    await act(async () => {
      await result.current.handleSendCampaign(401);
    });
    expect(result.current.campaignNotice).toEqual({
      type: 'success',
      message: 'Campaign sent! 2 emails sent, 0 failed.',
    });
    expect(refreshEmails).toHaveBeenCalledTimes(1);

    // 2. Standalone handleSendCampaign error recovery
    apiRequest
      .mockRejectedValueOnce(Object.assign(new Error('Credentials missing'), { status: 400 }))
      .mockResolvedValueOnce(result.current.campaigns);
    await act(async () => {
      await result.current.handleSendCampaign(401);
    });
    expect(result.current.campaignNotice).toEqual({
      type: 'error',
      message: 'Error: Credentials missing',
    });

    // 3. Scheduled cancellation -> immediate 'cancelled'
    apiRequest
      .mockResolvedValueOnce({
        success: true,
        status: 'cancelled',
        cancelRequested: false,
        campaign: { id: 402, name: 'Sched Cancel', status: 'cancelled', stats: { sent: 0 } },
      })
      .mockResolvedValueOnce([
        { id: 401, name: 'Draft Send', status: 'completed', stats: { sent: 2 } },
        { id: 402, name: 'Sched Cancel', status: 'cancelled', stats: { sent: 0 } },
        { id: 403, name: 'Live Stop', status: 'sending', cancelRequested: false, stats: { sent: 1 } },
      ]);
    await act(async () => {
      await result.current.handleCancelCampaign({
        id: 402,
        name: 'Sched Cancel',
        status: 'scheduled',
      });
    });
    expect(result.current.campaignNotice).toEqual({
      type: 'success',
      message: 'Campaign "Sched Cancel" has been cancelled.',
    });

    // 4. Cooperative stopping of actively sending campaign -> keeps status: 'sending' + cancelRequested: true
    act(() => {
      result.current.selectCampaign(result.current.campaigns[2]);
    });
    apiRequest
      .mockResolvedValueOnce({
        success: true,
        status: 'sending',
        cancelRequested: true,
        message: 'Cancellation requested; campaign will stop before sending the next recipient.',
        campaign: { id: 403, name: 'Live Stop', status: 'sending', cancelRequested: true, stats: { sent: 1 } },
      })
      .mockResolvedValueOnce([
        { id: 401, name: 'Draft Send', status: 'completed', stats: { sent: 2 } },
        { id: 402, name: 'Sched Cancel', status: 'cancelled', stats: { sent: 0 } },
        { id: 403, name: 'Live Stop', status: 'sending', cancelRequested: true, stats: { sent: 1 } },
      ]);
    await act(async () => {
      await result.current.handleCancelCampaign({
        id: 403,
        name: 'Live Stop',
        status: 'sending',
      });
    });
    expect(result.current.selectedCampaign?.status).toBe('sending');
    expect(result.current.selectedCampaign?.cancelRequested).toBe(true);
    expect(result.current.campaignNotice?.type).toBe('info');

    // 5. Delete selected campaign -> clears selectedCampaign; delete error -> sets error notice and recovers
    act(() => {
      result.current.selectCampaign({ id: 402, name: 'Sched Cancel', status: 'cancelled' });
    });
    apiRequest
      .mockResolvedValueOnce({ success: true })
      .mockResolvedValueOnce([{ id: 401, name: 'Draft Send', status: 'completed', stats: { sent: 2 } }]);
    await act(async () => {
      await result.current.handleDeleteCampaign({ id: 402, name: 'Sched Cancel' });
    });
    expect(result.current.selectedCampaign).toBeNull();
    expect(result.current.campaignNotice).toEqual({
      type: 'success',
      message: 'Campaign "Sched Cancel" deleted.',
    });

    apiRequest
      .mockRejectedValueOnce(Object.assign(new Error('Cannot delete active campaign'), { status: 409 }))
      .mockResolvedValueOnce([{ id: 401, name: 'Draft Send', status: 'completed', stats: { sent: 2 } }]);
    await act(async () => {
      await result.current.handleDeleteCampaign({ id: 401, name: 'Draft Send' });
    });
    expect(result.current.campaignNotice).toEqual({
      type: 'error',
      message: 'Cannot delete active campaign',
    });
    expect(result.current.campaignAction).toEqual({ id: null, type: null });
  });

  it('triggers latest refreshEmails callback via useLatest when background scheduled campaign delivers emails', async () => {
    const refreshV1 = vi.fn();
    const refreshV2 = vi.fn();

    const { result, rerender } = renderHook(
      ({ refreshEmails }) => useCampaigns({ refreshEmails }),
      { initialProps: { refreshEmails: refreshV1 } }
    );

    // Initial mount load: scheduled campaign with 0 sent -> does NOT call refreshEmails
    apiRequest.mockResolvedValueOnce([
      { id: 90, name: 'Background Scheduled', status: 'scheduled', stats: { sent: 0 } },
    ]);
    await act(async () => {
      await result.current.loadCampaigns();
    });
    expect(refreshV1).not.toHaveBeenCalled();

    // Swap refreshEmails callback to verify useLatest tracking
    rerender({ refreshEmails: refreshV2 });

    // Background scheduler completes campaign #90 -> triggers refreshV2 once
    apiRequest.mockResolvedValueOnce([
      { id: 90, name: 'Background Scheduled', status: 'completed', stats: { sent: 3 } },
    ]);
    await act(async () => {
      await result.current.loadCampaigns({ silent: true });
    });
    expect(refreshV1).not.toHaveBeenCalled();
    expect(refreshV2).toHaveBeenCalledTimes(1);

    // Next poll with unchanged completed state does NOT spam refreshV2 again
    apiRequest.mockResolvedValueOnce([
      { id: 90, name: 'Background Scheduled', status: 'completed', stats: { sent: 3 } },
    ]);
    await act(async () => {
      await result.current.loadCampaigns({ silent: true });
    });
    expect(refreshV2).toHaveBeenCalledTimes(1);
  });
});

describe('Fix 2 — Synchronous campaign action lock regressions', () => {
  it('two same-tick handleCreateCampaign calls produce exactly one POST /campaigns', async () => {
    const createDeferredReq = createDeferred();
    apiRequest
      .mockReturnValueOnce(createDeferredReq.promise)
      .mockResolvedValueOnce([{ id: 1, name: 'One Only', status: 'draft', stats: { sent: 0 } }]);

    const { result } = renderHook(() => useCampaigns());

    let p1;
    let p2;
    act(() => {
      // Both invoked synchronously in the exact same JS turn before any React re-render
      p1 = result.current.handleCreateCampaign({
        name: 'One Only',
        recipients: [{ email: 'a@b.com' }],
        attachResume: false,
      });
      p2 = result.current.handleCreateCampaign({
        name: 'Duplicate Second',
        recipients: [{ email: 'a@b.com' }],
        attachResume: false,
      });
    });

    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(apiRequest).toHaveBeenCalledWith('/campaigns', {
      method: 'POST',
      body: { name: 'One Only', recipients: [{ email: 'a@b.com' }], attachResume: false },
    });
    expect(result.current.campaignAction).toEqual({ id: 'new', type: 'creating' });

    await act(async () => {
      createDeferredReq.resolve({ id: 1, name: 'One Only', status: 'draft' });
      await Promise.all([p1, p2]);
    });
    expect(result.current.campaignAction).toEqual({ id: null, type: null });
  });

  it('repeated same-tick Send Now / handleSendCampaign calls produce one send request and block conflicting cancel/delete', async () => {
    const sendDeferred = createDeferred();
    apiRequest
      .mockReturnValueOnce(sendDeferred.promise)
      .mockResolvedValueOnce([{ id: 77, name: 'Blast', status: 'completed', stats: { sent: 1 } }]);

    const { result } = renderHook(() => useCampaigns());

    let s1;
    let s2;
    let cancelRes;
    let delPromise;
    act(() => {
      s1 = result.current.handleSendCampaign(77);
      s2 = result.current.handleSendCampaign(77);
      cancelRes = result.current.handleCancelCampaign({
        id: 88,
        name: 'Other Scheduled',
        status: 'scheduled',
      });
      delPromise = result.current.handleDeleteCampaign({ id: 99, name: 'Old Draft' });
    });

    // Only the first confirm() and POST /campaigns/77/send ran; second send, cancel, and delete were blocked synchronously
    expect(window.confirm).toHaveBeenCalledTimes(1);
    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(apiRequest).toHaveBeenCalledWith('/campaigns/77/send', { method: 'POST' });
    expect(await cancelRes).toEqual({ executed: false });

    await act(async () => {
      sendDeferred.resolve({ sent: 1, failed: 0, partialFailure: false });
      await Promise.all([s1, s2, delPromise]);
    });
    expect(result.current.campaignAction).toEqual({ id: null, type: null });
  });

  it('handleCancelCampaign acquires the shared lock synchronously and blocks concurrent create/send/delete without deadlocking', async () => {
    const cancelDeferred = createDeferred();
    apiRequest
      .mockReturnValueOnce(cancelDeferred.promise)
      .mockResolvedValueOnce([{ id: 88, name: 'Sched', status: 'cancelled', stats: { sent: 0 } }]);

    const { result } = renderHook(() => useCampaigns());

    let cancelP1;
    let cancelP2;
    let createWhileCancelling;
    act(() => {
      cancelP1 = result.current.handleCancelCampaign({
        id: 88,
        name: 'Sched',
        status: 'scheduled',
      });
      cancelP2 = result.current.handleCancelCampaign({
        id: 88,
        name: 'Sched',
        status: 'scheduled',
      });
      createWhileCancelling = result.current.handleCreateCampaign({
        name: 'Blocked Draft',
        recipients: [{ email: 'a@b.com' }],
        attachResume: false,
      });
    });

    expect(result.current.campaignAction).toEqual({ id: 88, type: 'cancelling' });
    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(apiRequest).toHaveBeenCalledWith('/campaigns/88/cancel', { method: 'POST' });
    expect(await cancelP2).toEqual({ executed: false });

    await act(async () => {
      cancelDeferred.resolve({
        success: true,
        status: 'cancelled',
        cancelRequested: false,
        campaign: { id: 88, name: 'Sched', status: 'cancelled' },
      });
      await Promise.all([cancelP1, createWhileCancelling]);
    });

    expect(result.current.campaignAction).toEqual({ id: null, type: null });
  });

  it('releases or never holds the lock after validation failure, declined confirmation, or API failure so subsequent actions succeed', async () => {
    const { result } = renderHook(() => useCampaigns());

    // 1. Validation/invalid input guards
    await act(async () => {
      await result.current.handleCreateCampaign(null);
      await result.current.handleSendCampaign(null);
      const invalidCancel = await result.current.handleCancelCampaign(null);
      expect(invalidCancel).toEqual({ executed: false });
      await result.current.handleDeleteCampaign({});
    });
    expect(apiRequest).not.toHaveBeenCalled();

    // 2. Declined confirmations on Send Now, Send, Cancel, and Delete
    window.confirm.mockReturnValue(false);
    await act(async () => {
      await result.current.handleCreateCampaign({
        name: 'Declined Send Now',
        recipients: [{ email: 'a@b.com' }],
        sendImmediately: true,
      });
      await result.current.handleSendCampaign(10);
      const declinedCancel = await result.current.handleCancelCampaign({
        id: 10,
        name: 'Sched',
        status: 'scheduled',
      });
      expect(declinedCancel).toEqual({ executed: false, declined: true });
      await result.current.handleDeleteCampaign({ id: 10, name: 'Sched' });
    });
    expect(apiRequest).not.toHaveBeenCalled();
    expect(result.current.campaignAction).toEqual({ id: null, type: null });

    // 3. Create API failure throws to caller AND releases lock
    window.confirm.mockReturnValue(true);
    apiRequest.mockRejectedValueOnce(Object.assign(new Error('Validation 400'), { status: 400 }));
    await act(async () => {
      await expect(
        result.current.handleCreateCampaign({
          name: 'Bad Campaign',
          recipients: [],
          attachResume: false,
        })
      ).rejects.toThrow('Validation 400');
    });
    expect(result.current.campaignAction).toEqual({ id: null, type: null });

    // 4. Subsequent legitimate action succeeds cleanly
    apiRequest
      .mockResolvedValueOnce({ id: 555, name: 'Recovered Draft', status: 'draft' })
      .mockResolvedValueOnce([{ id: 555, name: 'Recovered Draft', status: 'draft', stats: { sent: 0 } }]);

    await act(async () => {
      await result.current.handleCreateCampaign({
        name: 'Recovered Draft',
        recipients: [{ email: 'ok@domain.com' }],
        attachResume: false,
      });
    });
    expect(result.current.campaigns).toHaveLength(1);
    expect(result.current.campaigns[0].id).toBe(555);
  });
});

describe('Fix 1 — Post-unmount & StrictMode lifecycle generation protection', () => {
  it('suppresses post-unmount UI updates, navigation callbacks, and email refreshes during create, send, cancel, and delete', async () => {
    // A. Unmount during create
    const createDef = createDeferred();
    const onCreated = vi.fn();
    apiRequest.mockReturnValueOnce(createDef.promise);
    const hCreate = renderHook(() => useCampaigns({ onCampaignCreated: onCreated }));
    let pCreate;
    act(() => {
      pCreate = hCreate.result.current.handleCreateCampaign({
        name: 'Unmounted Draft',
        recipients: [{ email: 'a@b.com' }],
        attachResume: false,
      });
    });
    hCreate.unmount();
    await act(async () => {
      createDef.resolve({ id: 1, name: 'Unmounted Draft', status: 'draft' });
      await pCreate;
    });
    expect(onCreated).not.toHaveBeenCalled();
    expect(apiRequest).toHaveBeenCalledTimes(1); // No post-unmount GET /campaigns fired

    // B. Unmount during send
    vi.clearAllMocks();
    const sendDef = createDeferred();
    const refreshEmails = vi.fn();
    apiRequest.mockReturnValueOnce(sendDef.promise);
    const hSend = renderHook(() => useCampaigns({ refreshEmails }));
    let pSend;
    act(() => {
      pSend = hSend.result.current.handleSendCampaign(12);
    });
    hSend.unmount();
    await act(async () => {
      sendDef.resolve({ sent: 1, failed: 0, partialFailure: false });
      await pSend;
    });
    expect(refreshEmails).not.toHaveBeenCalled();
    expect(apiRequest).toHaveBeenCalledTimes(1);

    // C. Unmount during cancel
    vi.clearAllMocks();
    const cancelDef = createDeferred();
    apiRequest.mockReturnValueOnce(cancelDef.promise);
    const hCancel = renderHook(() => useCampaigns());
    let pCancel;
    act(() => {
      pCancel = hCancel.result.current.handleCancelCampaign({
        id: 13,
        name: 'Unmounted Cancel',
        status: 'scheduled',
      });
    });
    hCancel.unmount();
    await act(async () => {
      cancelDef.resolve({
        success: true,
        status: 'cancelled',
        cancelRequested: false,
        campaign: { id: 13, name: 'Unmounted Cancel', status: 'cancelled' },
      });
      await pCancel;
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);

    // D. Unmount during delete
    vi.clearAllMocks();
    const deleteDef = createDeferred();
    apiRequest.mockReturnValueOnce(deleteDef.promise);
    const hDelete = renderHook(() => useCampaigns());
    let pDelete;
    act(() => {
      pDelete = hDelete.result.current.handleDeleteCampaign({
        id: 14,
        name: 'Unmounted Delete',
      });
    });
    hDelete.unmount();
    await act(async () => {
      deleteDef.resolve({ success: true });
      await pDelete;
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);
  });

  it('Send Now unmounted between POST /campaigns and POST /campaigns/:id/send still dispatches the send request while skipping UI/navigation/email reload', async () => {
    const createDef = createDeferred();
    const sendDef = createDeferred();
    const onCampaignCreated = vi.fn();
    const refreshEmails = vi.fn();

    apiRequest
      .mockReturnValueOnce(createDef.promise)
      .mockReturnValueOnce(sendDef.promise);

    const { result, unmount } = renderHook(() =>
      useCampaigns({ refreshEmails, onCampaignCreated })
    );

    let sendNowPromise;
    act(() => {
      sendNowPromise = result.current.handleCreateCampaign({
        name: 'Confirmed Before Unmount',
        recipients: [{ email: 'cto@company.com' }],
        attachResume: false,
        sendImmediately: true,
      });
    });

    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(apiRequest).toHaveBeenNthCalledWith(1, '/campaigns', {
      method: 'POST',
      body: {
        name: 'Confirmed Before Unmount',
        recipients: [{ email: 'cto@company.com' }],
        attachResume: false,
      },
    });

    // Unmount BEFORE POST /campaigns resolves
    unmount();

    // Resolve POST /campaigns -> must STILL issue POST /campaigns/601/send, without calling onCampaignCreated
    await act(async () => {
      createDef.resolve({ id: 601, name: 'Confirmed Before Unmount', status: 'draft' });
      await Promise.resolve();
    });

    expect(onCampaignCreated).not.toHaveBeenCalled();
    expect(apiRequest).toHaveBeenCalledTimes(2);
    expect(apiRequest).toHaveBeenNthCalledWith(2, '/campaigns/601/send', { method: 'POST' });

    // Resolve POST /campaigns/601/send -> must NOT call GET /campaigns or refreshEmails
    await act(async () => {
      sendDef.resolve({ sent: 1, failed: 0, partialFailure: false });
      await sendNowPromise;
    });

    expect(apiRequest).toHaveBeenCalledTimes(2);
    expect(refreshEmails).not.toHaveBeenCalled();
  });

  it('lifecycle replay with an active mutation keeps lock held while in flight, resets campaignAction via token ownership when obsolete op finishes, and allows subsequent actions', async () => {
    const gen1Create = createDeferred();
    const gen1SilentReconcileGet = createDeferred();
    const gen2Send = createDeferred();
    const onCampaignCreated = vi.fn();
    const snapshots = [];
    let mountEffectRuns = 0;

    apiRequest
      .mockReturnValueOnce(gen1Create.promise) // 1. POST /campaigns from StrictMode mount #1
      .mockReturnValueOnce(gen1SilentReconcileGet.promise) // 2. Forced silent GET /campaigns after obsolete op settles
      .mockReturnValueOnce(gen2Send.promise) // 3. POST /campaigns/700/send after lock releases
      .mockResolvedValueOnce([
        { id: 111, name: 'Obsolete Gen1 Draft', status: 'draft', stats: { sent: 0 } },
        { id: 700, name: 'Remounted Campaign', status: 'completed', stats: { sent: 1 } },
      ]);

    function StrictHarness() {
      const hook = useCampaigns({ onCampaignCreated });
      snapshots.push(hook);

      useEffect(() => {
        mountEffectRuns += 1;
        if (mountEffectRuns === 1) {
          hook.handleCreateCampaign({
            name: 'Obsolete Gen1 Draft',
            recipients: [{ email: 'old@gen1.io' }],
            attachResume: false,
          });
        }
      }, []);

      return null;
    }

    render(
      <React.StrictMode>
        <StrictHarness />
      </React.StrictMode>
    );

    expect(mountEffectRuns).toBe(2);
    const afterReplay = snapshots[snapshots.length - 1];

    // While gen1Create is still in flight across StrictMode replay, the lock stays held and UI stays busy
    expect(afterReplay.campaignAction).toEqual({ id: 'new', type: 'creating' });

    // Conflicting mutation during in-flight gen1Create must be blocked synchronously
    act(() => {
      afterReplay.handleSendCampaign(700);
    });
    expect(window.confirm).not.toHaveBeenCalled();
    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(snapshots[snapshots.length - 1].campaignAction).toEqual({
      id: 'new',
      type: 'creating',
    });

    // Resolve obsolete gen1Create -> must NOT navigate or set notice, MUST fire 1 silent GET, and MUST release lock & clear campaignAction
    await act(async () => {
      gen1Create.resolve({ id: 111, name: 'Obsolete Gen1 Draft', status: 'draft' });
      await Promise.resolve();
    });
    expect(onCampaignCreated).not.toHaveBeenCalled();
    expect(apiRequest).toHaveBeenCalledTimes(2);
    expect(apiRequest).toHaveBeenNthCalledWith(2, '/campaigns');
    expect(snapshots[snapshots.length - 1].campaignsLoading).toBe(false);

    await act(async () => {
      gen1SilentReconcileGet.resolve([
        { id: 111, name: 'Obsolete Gen1 Draft', status: 'draft', stats: { sent: 0 } },
        { id: 700, name: 'Remounted Campaign', status: 'draft', stats: { sent: 0 } },
      ]);
      await Promise.resolve();
      await Promise.resolve();
    });

    const afterGen1Release = snapshots[snapshots.length - 1];
    expect(afterGen1Release.campaignNotice).toBeNull();
    expect(afterGen1Release.campaignAction).toEqual({ id: null, type: null });
    expect(afterGen1Release.campaigns).toHaveLength(2);

    // Now a subsequent legitimate mutation in generation #2 succeeds cleanly
    let activeSendPromise;
    act(() => {
      activeSendPromise = afterGen1Release.handleSendCampaign(700);
    });
    expect(snapshots[snapshots.length - 1].campaignAction).toEqual({
      id: 700,
      type: 'sending',
    });

    await act(async () => {
      gen2Send.resolve({ sent: 1, failed: 0, partialFailure: false });
      await activeSendPromise;
    });

    const finalHook = snapshots[snapshots.length - 1];
    expect(finalHook.campaignAction).toEqual({ id: null, type: null });
    expect(finalHook.campaignNotice).toEqual({
      type: 'success',
      message: 'Campaign sent! 1 emails sent, 0 failed.',
    });
  });

  it('discards obsolete GET resolving into an idle StrictMode remount without mutating campaigns or triggering Sent email sync', async () => {
    const obsoleteGen1Get = createDeferred();
    const refreshEmails = vi.fn();
    const snapshots = [];
    let mountRuns = 0;

    apiRequest.mockReturnValueOnce(obsoleteGen1Get.promise);

    function StrictIdleRemountHarness() {
      const hook = useCampaigns({ refreshEmails });
      snapshots.push(hook);

      useEffect(() => {
        mountRuns += 1;
        if (mountRuns === 1) {
          hook.loadCampaigns({ silent: true });
        }
      }, []);

      return null;
    }

    render(
      <React.StrictMode>
        <StrictIdleRemountHarness />
      </React.StrictMode>
    );

    expect(mountRuns).toBe(2);
    expect(apiRequest).toHaveBeenCalledTimes(1);

    // Obsolete GET from Mount #1 resolves while Mount #2 is mounted and idle
    await act(async () => {
      obsoleteGen1Get.resolve([
        { id: 1, name: 'Obsolete Gen1 Payload', status: 'completed', stats: { sent: 3 } },
      ]);
      await Promise.resolve();
    });

    const afterObsoleteResolve = snapshots[snapshots.length - 1];
    expect(afterObsoleteResolve.campaigns).toEqual([]);
    expect(refreshEmails).not.toHaveBeenCalled();

    // Subsequent legitimate refresh in Mount #2 succeeds cleanly
    apiRequest.mockResolvedValueOnce([
      { id: 2, name: 'Legitimate Mount2 Payload', status: 'draft', stats: { sent: 0 } },
    ]);
    await act(async () => {
      await afterObsoleteResolve.loadCampaigns({ silent: false });
    });
    expect(snapshots[snapshots.length - 1].campaigns).toEqual([
      { id: 2, name: 'Legitimate Mount2 Payload', status: 'draft', stats: { sent: 0 } },
    ]);
  });

  it('invalidates obsolete GET on StrictMode replay, resets campaignsLoading, and runs legitimate refresh after cleanup without blocking', async () => {
    const obsoleteGen1Get = createDeferred();
    const validGen2Get = createDeferred();
    const refreshEmails = vi.fn();
    const snapshots = [];
    let mountRuns = 0;

    apiRequest
      .mockReturnValueOnce(obsoleteGen1Get.promise) // 1. Non-silent GET started in Mount #1
      .mockReturnValueOnce(validGen2Get.promise); // 2. Non-silent GET started in Mount #2

    function StrictRefreshHarness() {
      const hook = useCampaigns({ refreshEmails });
      snapshots.push(hook);

      useEffect(() => {
        mountRuns += 1;
        if (mountRuns === 1) {
          // Non-silent load with suppressEmailSync in Mount #1 that becomes obsolete on StrictMode cleanup
          hook.loadCampaigns({ silent: false, suppressEmailSync: true });
        }
      }, []);

      return null;
    }

    render(
      <React.StrictMode>
        <StrictRefreshHarness />
      </React.StrictMode>
    );

    expect(mountRuns).toBe(2);
    expect(apiRequest).toHaveBeenCalledTimes(1);

    // Loading state from obsolete Mount #1 must be reset after lifecycle invalidation
    const idleMount2Hook = snapshots[snapshots.length - 1];
    expect(idleMount2Hook.campaignsLoading).toBe(false);

    // Legitimate refresh in Mount #2 must NOT be blocked by still-pending obsoleteGen1Get
    let gen2RefreshPromise;
    act(() => {
      gen2RefreshPromise = idleMount2Hook.loadCampaigns({ silent: false });
    });
    expect(apiRequest).toHaveBeenCalledTimes(2);
    expect(snapshots[snapshots.length - 1].campaignsLoading).toBe(true);

    // Obsolete GET #1 resolves while GET #2 is in flight -> must NOT apply data or prematurely clear campaignsLoading
    await act(async () => {
      obsoleteGen1Get.resolve([
        { id: 1, name: 'Stale Obsolete Campaign', status: 'completed', stats: { sent: 4 } },
      ]);
      await Promise.resolve();
    });
    expect(snapshots[snapshots.length - 1].campaigns).toEqual([]);
    expect(snapshots[snapshots.length - 1].campaignsLoading).toBe(true);
    expect(refreshEmails).not.toHaveBeenCalled();

    // Legitimate GET #2 resolves -> applies fresh data and clears campaignsLoading
    await act(async () => {
      validGen2Get.resolve([
        { id: 2, name: 'Fresh Mount2 Campaign', status: 'scheduled', stats: { sent: 0 } },
      ]);
      await gen2RefreshPromise;
    });
    const finalHook = snapshots[snapshots.length - 1];
    expect(finalHook.campaigns).toEqual([
      { id: 2, name: 'Fresh Mount2 Campaign', status: 'scheduled', stats: { sent: 0 } },
    ]);
    expect(finalHook.campaignsLoading).toBe(false);

    // Verify suppressEmailSync from obsolete Mount #1 did not leak into Mount #2
    apiRequest.mockResolvedValueOnce([
      { id: 2, name: 'Fresh Mount2 Campaign', status: 'completed', stats: { sent: 2 } },
    ]);
    await act(async () => {
      await finalHook.loadCampaigns({ silent: true });
    });
    expect(refreshEmails).toHaveBeenCalledTimes(1);
  });

  it('obsolete mutation completing while a newer refresh is active does NOT invalidate the active refresh and queues one silent follow-up refresh', async () => {
    const obsoleteDelete = createDeferred();
    const activeNewerGet = createDeferred();
    const followUpSilentGet = createDeferred();
    const snapshots = [];
    let mountRuns = 0;

    apiRequest
      .mockReturnValueOnce(obsoleteDelete.promise) // 1. Obsolete DELETE from Mount #1
      .mockReturnValueOnce(activeNewerGet.promise) // 2. Active non-silent GET from Mount #2
      .mockReturnValueOnce(followUpSilentGet.promise); // 3. Queued forced silent GET

    function StrictRaceHarness() {
      const hook = useCampaigns();
      snapshots.push(hook);

      useEffect(() => {
        mountRuns += 1;
        if (mountRuns === 1) {
          hook.handleDeleteCampaign({ id: 50, name: 'Gen1 Deleted' });
        } else {
          hook.loadCampaigns({ silent: false });
        }
      }, []);

      return null;
    }

    render(
      <React.StrictMode>
        <StrictRaceHarness />
      </React.StrictMode>
    );

    expect(mountRuns).toBe(2);
    expect(apiRequest).toHaveBeenCalledTimes(2);
    expect(apiRequest).toHaveBeenNthCalledWith(1, '/campaigns/50', { method: 'DELETE' });
    expect(apiRequest).toHaveBeenNthCalledWith(2, '/campaigns');
    expect(snapshots[snapshots.length - 1].campaignsLoading).toBe(true);

    // Obsolete DELETE completes while Mount #2's GET #1 is still in flight
    await act(async () => {
      obsoleteDelete.resolve({ success: true });
      await Promise.resolve();
    });
    expect(snapshots[snapshots.length - 1].campaignNotice).toBeNull();
    // Queued behind activeNewerGet (single-flight), so still 2 network calls so far
    expect(apiRequest).toHaveBeenCalledTimes(2);

    // Active GET #1 resolves -> MUST NOT be invalidated by the obsolete DELETE!
    await act(async () => {
      activeNewerGet.resolve([
        { id: 50, name: 'Gen1 Deleted', status: 'draft', stats: { sent: 0 } },
        { id: 51, name: 'Remaining Campaign', status: 'draft', stats: { sent: 0 } },
      ]);
      await Promise.resolve();
    });
    expect(snapshots[snapshots.length - 1].campaigns).toHaveLength(2);
    // And controller immediately dispatches the 1 queued silent refresh to reconcile server state
    expect(apiRequest).toHaveBeenCalledTimes(3);

    await act(async () => {
      followUpSilentGet.resolve([
        { id: 51, name: 'Remaining Campaign', status: 'draft', stats: { sent: 0 } },
      ]);
      await Promise.resolve();
      await Promise.resolve();
    });

    const finalHook = snapshots[snapshots.length - 1];
    expect(finalHook.campaigns).toEqual([
      { id: 51, name: 'Remaining Campaign', status: 'draft', stats: { sent: 0 } },
    ]);
    expect(finalHook.campaignsLoading).toBe(false);
    expect(finalHook.campaignAction).toEqual({ id: null, type: null });
    expect(finalHook.campaignNotice).toBeNull();
  });

  it('obsolete Send Now completing after StrictMode replay still finishes sending, triggers one silent refresh, and resets campaignAction', async () => {
    const createDef = createDeferred();
    const sendDef = createDeferred();
    const reconcileGetDef = createDeferred();
    const onCampaignCreated = vi.fn();
    const refreshEmails = vi.fn();
    const snapshots = [];
    let mountRuns = 0;

    apiRequest
      .mockReturnValueOnce(createDef.promise) // 1. POST /campaigns
      .mockReturnValueOnce(sendDef.promise) // 2. POST /campaigns/808/send
      .mockReturnValueOnce(reconcileGetDef.promise); // 3. Single silent GET /campaigns

    function StrictSendNowHarness() {
      const hook = useCampaigns({ onCampaignCreated, refreshEmails });
      snapshots.push(hook);

      useEffect(() => {
        mountRuns += 1;
        if (mountRuns === 1) {
          hook.handleCreateCampaign({
            name: 'Replay Send Now',
            recipients: [{ email: 'ceo@acme.io' }],
            attachResume: false,
            sendImmediately: true,
          });
        }
      }, []);

      return null;
    }

    render(
      <React.StrictMode>
        <StrictSendNowHarness />
      </React.StrictMode>
    );

    expect(mountRuns).toBe(2);
    expect(snapshots[snapshots.length - 1].campaignAction).toEqual({
      id: 'new',
      type: 'creating',
    });

    // Resolve POST /campaigns -> transitions lock to 'sending' and dispatches POST /campaigns/808/send
    await act(async () => {
      createDef.resolve({ id: 808, name: 'Replay Send Now', status: 'draft' });
      await Promise.resolve();
    });
    expect(onCampaignCreated).not.toHaveBeenCalled();
    expect(apiRequest).toHaveBeenCalledTimes(2);
    expect(apiRequest).toHaveBeenNthCalledWith(2, '/campaigns/808/send', { method: 'POST' });
    expect(snapshots[snapshots.length - 1].campaignAction).toEqual({
      id: 808,
      type: 'sending',
    });

    // Resolve POST /campaigns/808/send -> triggers exactly 1 silent GET /campaigns (no notice, no direct refreshEmails)
    await act(async () => {
      sendDef.resolve({ sent: 1, failed: 0, partialFailure: false });
      await Promise.resolve();
    });
    expect(apiRequest).toHaveBeenCalledTimes(3);
    expect(apiRequest).toHaveBeenNthCalledWith(3, '/campaigns');
    expect(snapshots[snapshots.length - 1].campaignsLoading).toBe(false);

    await act(async () => {
      reconcileGetDef.resolve([
        { id: 808, name: 'Replay Send Now', status: 'completed', stats: { sent: 1 } },
      ]);
      await Promise.resolve();
      await Promise.resolve();
    });

    const finalHook = snapshots[snapshots.length - 1];
    expect(finalHook.campaigns).toEqual([
      { id: 808, name: 'Replay Send Now', status: 'completed', stats: { sent: 1 } },
    ]);
    expect(finalHook.campaignAction).toEqual({ id: null, type: null });
    expect(finalHook.campaignNotice).toBeNull();
    expect(refreshEmails).not.toHaveBeenCalled();
  });

  it('old operation resuming after a newer operation acquires the lock cannot release or clear the newer lock', async () => {
    const newerCreateDef = createDeferred();
    apiRequest
      .mockReturnValueOnce(newerCreateDef.promise)
      .mockResolvedValueOnce([{ id: 901, name: 'Newer Draft', status: 'draft', stats: { sent: 0 } }]);

    const { result } = renderHook(() => useCampaigns());

    let newerCreatePromise;
    window.confirm.mockImplementationOnce(() => {
      // Simulate a newer operation acquiring the synchronous lock before the older confirm() returns
      newerCreatePromise = result.current.handleCreateCampaign({
        name: 'Newer Draft',
        recipients: [{ email: 'new@lock.io' }],
        attachResume: false,
      });
      return true;
    });

    let olderDeletePromise;
    await act(async () => {
      olderDeletePromise = result.current.handleDeleteCampaign({
        id: 44,
        name: 'Older Delete',
      });
      await olderDeletePromise;
    });

    // Older operation must NOT have executed DELETE and must NOT have released or cleared Newer Draft's lock
    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(apiRequest).toHaveBeenCalledWith('/campaigns', {
      method: 'POST',
      body: {
        name: 'Newer Draft',
        recipients: [{ email: 'new@lock.io' }],
        attachResume: false,
      },
    });
    expect(result.current.campaignAction).toEqual({ id: 'new', type: 'creating' });

    // Confirm the lock is genuinely still held by blocking a third conflicting call
    await act(async () => {
      await result.current.handleSendCampaign(901);
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);

    // Resolving Newer Draft releases its own lock cleanly
    await act(async () => {
      newerCreateDef.resolve({ id: 901, name: 'Newer Draft', status: 'draft' });
      await newerCreatePromise;
    });
    expect(result.current.campaignAction).toEqual({ id: null, type: null });
  });
});
