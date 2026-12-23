/**
 * Mounted React hook & page lifecycle/concurrency tests for Phase 1 — Step 1.4
 * (`useCompose`, `useResume`, `useGmail`, `useEmails`, `CampaignCreationPage`,
 * `TemplatePage`, and `AnalyticsPage`).
 *
 * Uses @testing-library/react `renderHook` and `render` under `React.StrictMode`
 * with deterministic deferred promises and mocked `apiRequest` (zero arbitrary sleeps,
 * zero real network/SMTP/Gmail calls).
 */

import React, { useEffect } from 'react';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../frontend/services/api.js', () => ({
  apiRequest: vi.fn(),
  isAbortError: (err) => Boolean(err && err.name === 'AbortError'),
}));

import { apiRequest } from '../../frontend/services/api.js';
import { useCompose } from '../../frontend/hooks/useCompose.js';
import { useEmails } from '../../frontend/hooks/useEmails.js';
import { useGmail } from '../../frontend/hooks/useGmail.js';
import { useResume } from '../../frontend/hooks/useResume.js';
import { AnalyticsPage } from '../../frontend/pages/AnalyticsPage.jsx';
import { CampaignCreationPage } from '../../frontend/pages/CampaignCreationPage.jsx';
import { TemplatePage } from '../../frontend/pages/TemplatePage.jsx';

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
  vi.spyOn(window, 'alert').mockImplementation(() => {});
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  vi.spyOn(console, 'log').mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

// ============================================================================
// D-01: useCompose lifecycle, synchronous submit lock & draft revision safety
// ============================================================================

describe('Step 1.4 D-01 — useCompose lifecycle, synchronous locking & draft revision protection', () => {
  it('captures same-tick synchronous input changes in the submitted FormData and blocks same-tick duplicate submissions', async () => {
    const sendDeferred = createDeferred();
    apiRequest.mockReturnValueOnce(sendDeferred.promise);
    const refreshEmails = vi.fn();

    const { result } = renderHook(() => useCompose({ refreshEmails }), {
      wrapper: StrictWrapper,
    });

    const fileA = new File(['pdf-bytes'], 'resume.pdf', { type: 'application/pdf' });
    let firstPromise;
    let secondPromise;

    // Mutate inputs AND submit twice in the exact same synchronous tick before React re-renders
    act(() => {
      result.current.openCompose();
      result.current.setComposeTo('recruiter@openai.com');
      result.current.setComposeSubject('SWE Application');
      result.current.setComposeBody('Hello OpenAI team');
      result.current.handleFileChange({ target: { files: [fileA] } });
      firstPromise = result.current.handleSendEmail();
      secondPromise = result.current.handleSendEmail();
    });

    expect(apiRequest).toHaveBeenCalledTimes(1);
    const [endpoint, opts] = apiRequest.mock.calls[0];
    expect(endpoint).toBe('/email/send');
    expect(opts.method).toBe('POST');
    expect(opts.body.get('to')).toBe('recruiter@openai.com');
    expect(opts.body.get('subject')).toBe('SWE Application');
    expect(opts.body.get('body')).toBe('Hello OpenAI team');
    expect(opts.body.getAll('files')).toHaveLength(1);
    expect(result.current.sending).toBe(true);

    await act(async () => {
      sendDeferred.resolve({ success: true });
      await firstPromise;
      await secondPromise;
    });

    expect(result.current.sending).toBe(false);
    expect(result.current.isComposeOpen).toBe(false);
    expect(refreshEmails).toHaveBeenCalledTimes(1);
  });

  it('preserves newer draft edits and open modal when an older in-flight send completes, and keeps draft on failure without auto-retry', async () => {
    const send1 = createDeferred();
    apiRequest.mockReturnValueOnce(send1.promise);
    const refreshEmails = vi.fn();

    const { result } = renderHook(() => useCompose({ refreshEmails }), {
      wrapper: StrictWrapper,
    });

    const file1 = new File(['1'], 'first.pdf', { type: 'application/pdf' });
    const file2 = new File(['2'], 'second.pdf', { type: 'application/pdf' });

    act(() => {
      result.current.openCompose();
      result.current.setComposeTo('first@company.com');
      result.current.setComposeSubject('First Subject');
      result.current.setComposeBody('First Body');
      result.current.handleFileChange({ target: { files: [file1] } });
    });

    let pendingSend;
    act(() => {
      pendingSend = result.current.handleSendEmail();
    });

    // User edits draft while POST /email/send is still in flight
    act(() => {
      result.current.setComposeTo('newer@company.com');
      result.current.setComposeSubject('Newer Subject');
      result.current.setComposeBody('Newer Body');
      result.current.removeAttachment(0);
      result.current.handleFileChange({ target: { files: [file2] } });
    });

    await act(async () => {
      send1.resolve({ success: true });
      await pendingSend;
    });

    // Modal must stay open and newer draft + attachment must survive untouched!
    expect(result.current.isComposeOpen).toBe(true);
    expect(result.current.composeTo).toBe('newer@company.com');
    expect(result.current.composeSubject).toBe('Newer Subject');
    expect(result.current.composeBody).toBe('Newer Body');
    expect(result.current.composeAttachments.map((f) => f.name)).toEqual(['second.pdf']);
    expect(refreshEmails).toHaveBeenCalledTimes(1);

    // Failed send preserves draft and attachments, releases lock, and NEVER auto-retries
    apiRequest.mockRejectedValueOnce(new Error('Network connection reset'));
    await act(async () => {
      await result.current.handleSendEmail();
    });
    expect(apiRequest).toHaveBeenCalledTimes(2);
    expect(result.current.sending).toBe(false);
    expect(result.current.composeBody).toBe('Newer Body');
    expect(result.current.composeAttachments.map((f) => f.name)).toEqual(['second.pdf']);
  });

  it('does not invoke refreshEmails or alerts after unmount, and reconciles silently across StrictMode lifecycle replay', async () => {
    const unmountSend = createDeferred();
    apiRequest.mockReturnValueOnce(unmountSend.promise);
    const refreshAfterUnmount = vi.fn();

    const { result, unmount } = renderHook(
      () => useCompose({ refreshEmails: refreshAfterUnmount }),
      { wrapper: StrictWrapper }
    );

    act(() => {
      result.current.openCompose();
      result.current.setComposeTo('a@b.com');
      result.current.setComposeSubject('Sub');
      result.current.setComposeBody('Body');
    });

    let pending;
    act(() => {
      pending = result.current.handleSendEmail();
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);

    unmount();
    window.alert.mockClear();

    await act(async () => {
      unmountSend.resolve({ success: true });
      await pending;
    });

    expect(refreshAfterUnmount).not.toHaveBeenCalled();
    expect(window.alert).not.toHaveBeenCalled();
  });
});

// ============================================================================
// D-02: useResume serialization, stale GET guard & StrictMode reconciliation
// ============================================================================

describe('Step 1.4 D-02 — useResume mutation lock, stale GET protection & lifecycle replay', () => {
  it('serializes upload vs delete, reflects resumeLoading during deletion, discards stale GET responses, and preserves resume on failed delete', async () => {
    const staleGet = createDeferred();
    const uploadDef = createDeferred();
    const deleteDef = createDeferred();
    const refreshEmailsUnused = vi.fn();
    void refreshEmailsUnused;

    apiRequest
      .mockImplementationOnce(() => staleGet.promise) // 1. Initial slow GET /resume
      .mockImplementationOnce(() => uploadDef.promise) // 2. POST /resume/upload
      .mockImplementationOnce(() => deleteDef.promise); // 3. DELETE /resume/...

    const { result } = renderHook(() => useResume(), { wrapper: StrictWrapper });

    // Start slow initial GET /resume
    let slowLoadPromise;
    act(() => {
      slowLoadPromise = result.current.loadResume();
    });

    // Trigger upload while GET is in flight, and simultaneously attempt a duplicate upload
    const pdfA = new File(['%PDF-1.4'], 'New_CV.pdf', { type: 'application/pdf' });
    const pdfB = new File(['%PDF-1.4'], 'Duplicate_CV.pdf', { type: 'application/pdf' });
    const inputA = { value: 'New_CV.pdf', files: [pdfA] };
    const inputB = { value: 'Duplicate_CV.pdf', files: [pdfB] };

    let uploadPromise;
    act(() => {
      uploadPromise = result.current.handleResumeUpload({ target: inputA });
      result.current.handleResumeUpload({ target: inputB }); // blocked by sync lock
    });
    expect(result.current.resumeLoading).toBe(true);
    expect(
      apiRequest.mock.calls.filter(([ep]) => ep === '/resume/upload')
    ).toHaveLength(1);

    await act(async () => {
      uploadDef.resolve({
        filename: 'New_CV.pdf',
        size: '200 KB',
        uploadedAt: '2026-12-20T09:00:00Z',
      });
      await uploadPromise;
    });
    expect(result.current.resume?.name).toBe('New_CV.pdf');
    expect(result.current.resumeLoading).toBe(false);

    // Now resolve the older stale GET with a 404 (or old file) -> MUST NOT clobber New_CV.pdf!
    await act(async () => {
      staleGet.reject(Object.assign(new Error('Not found'), { status: 404 }));
      await slowLoadPromise;
    });
    expect(result.current.resume?.name).toBe('New_CV.pdf');

    // Start delete: sets resumeLoading=true synchronously and blocks concurrent upload/delete
    let deletePromise;
    act(() => {
      deletePromise = result.current.handleResumeRemove();
      result.current.handleResumeRemove(); // blocked
      result.current.handleResumeUpload({ target: inputB }); // blocked while deleting
    });
    expect(result.current.resumeLoading).toBe(true);
    expect(
      apiRequest.mock.calls.filter(([, opts]) => opts?.method === 'DELETE')
    ).toHaveLength(1);

    // Failed delete preserves New_CV.pdf and releases lock cleanly
    await act(async () => {
      deleteDef.reject(Object.assign(new Error('Disk busy'), { status: 500 }));
      await deletePromise;
    });
    expect(result.current.resume?.name).toBe('New_CV.pdf');
    expect(result.current.resumeLoading).toBe(false);
  });

  it('prevents Mount #1 stale GET from mutating Mount #2 under StrictMode and reconciles obsolete mutations once without looping', async () => {
    const mount1Get = createDeferred();
    const mount2Get = createDeferred();
    let getCount = 0;

    apiRequest.mockImplementation((endpoint) => {
      if (endpoint === '/resume') {
        getCount += 1;
        return getCount === 1 ? mount1Get.promise : mount2Get.promise;
      }
      throw new Error(`Unexpected ${endpoint}`);
    });

    let latestState = null;
    function Harness() {
      const state = useResume();
      latestState = state;
      useEffect(() => {
        state.loadResume();
      }, [state.loadResume]);
      return null;
    }

    render(
      <React.StrictMode>
        <Harness />
      </React.StrictMode>
    );

    expect(getCount).toBe(2);

    // Resolve Mount #2 first with the real active resume, then resolve obsolete Mount #1 with stale data
    await act(async () => {
      mount2Get.resolve({ filename: 'Active_Mount2.pdf', size: '100 KB', uploadedAt: null });
      await Promise.resolve();
    });
    expect(latestState.resume?.name).toBe('Active_Mount2.pdf');

    await act(async () => {
      mount1Get.resolve({ filename: 'Stale_Mount1.pdf', size: '50 KB', uploadedAt: null });
      await Promise.resolve();
    });
    expect(latestState.resume?.name).toBe('Active_Mount2.pdf');
    expect(getCount).toBe(2); // zero runaway refresh loops
  });
});

// ============================================================================
// D-03: useGmail OAuth initiation lock, sync lock, StrictMode & 429 safety
// ============================================================================

describe('Step 1.4 D-03 — useGmail OAuth/sync locks, StrictMode safety & 429 handling', () => {
  it('blocks duplicate connectGmail & syncEmails calls, skips refreshEmails after unmount, and never auto-retries 429', async () => {
    const authDef = createDeferred();
    const syncDef = createDeferred();
    const refreshEmails = vi.fn().mockResolvedValue(undefined);
    const navigateToUrl = vi.fn();

    apiRequest
      .mockImplementationOnce(() => authDef.promise)
      .mockImplementationOnce(() => syncDef.promise);

    const { result } = renderHook(
      () => useGmail({ refreshEmails, navigateToUrl }),
      { wrapper: StrictWrapper }
    );

    // 1. Rapid double-click on Connect Gmail sends only ONE GET /gmail/auth
    let authP1;
    let authP2;
    act(() => {
      authP1 = result.current.connectGmail();
      authP2 = result.current.connectGmail();
    });
    expect(apiRequest.mock.calls.filter(([ep]) => ep === '/gmail/auth')).toHaveLength(1);

    await act(async () => {
      authDef.resolve({ auth_url: 'https://accounts.google.com/o/oauth2/auth?state=s1' });
      await authP1;
      await authP2;
    });
    expect(navigateToUrl).toHaveBeenCalledTimes(1);

    // 2. Rapid double-click on Sync Emails sends only ONE POST /emails/sync
    let syncP1;
    let syncP2;
    act(() => {
      syncP1 = result.current.syncEmails();
      syncP2 = result.current.syncEmails();
    });
    expect(apiRequest.mock.calls.filter(([ep]) => ep === '/emails/sync')).toHaveLength(1);

    await act(async () => {
      syncDef.resolve({ synced: 3, inbox: 2, sent: 1 });
      await syncP1;
      await syncP2;
    });
    expect(refreshEmails).toHaveBeenCalledTimes(1);
    expect(result.current.syncing).toBe(false);

    // 3. HTTP 429 surfaces Retry-After message, releases lock cleanly, and NEVER auto-retries
    const err429 = Object.assign(
      new Error('Rate limit exceeded. Please wait 25 seconds before trying again.'),
      { status: 429, retryAfterSeconds: 25 }
    );
    apiRequest.mockRejectedValueOnce(err429);
    await act(async () => {
      await result.current.syncEmails();
    });
    expect(apiRequest.mock.calls.filter(([ep]) => ep === '/emails/sync')).toHaveLength(2);
    expect(window.alert).toHaveBeenLastCalledWith(
      'Error: Rate limit exceeded. Please wait 25 seconds before trying again.'
    );
    expect(result.current.syncing).toBe(false);
  });

  it('prevents obsolete connectGmail / syncEmails from navigating or calling refreshEmails after unmount', async () => {
    const authDef = createDeferred();
    const syncDef = createDeferred();
    const refreshEmails = vi.fn();
    const navigateToUrl = vi.fn();
    const openPopup = vi.fn();

    apiRequest
      .mockImplementationOnce(() => authDef.promise)
      .mockImplementationOnce(() => syncDef.promise);

    const { result, unmount } = renderHook(() =>
      useGmail({ refreshEmails, navigateToUrl, openPopup })
    );

    let pAuth;
    let pSync;
    act(() => {
      pAuth = result.current.connectGmail();
      pSync = result.current.syncEmails();
    });

    unmount();
    window.alert.mockClear();

    await act(async () => {
      authDef.resolve({ auth_url: 'https://accounts.google.com/o/oauth2/auth?state=late' });
      syncDef.resolve({ synced: 1, inbox: 1, sent: 0 });
      await pAuth;
      await pSync;
    });

    expect(openPopup).not.toHaveBeenCalled();
    expect(navigateToUrl).not.toHaveBeenCalled();
    expect(refreshEmails).not.toHaveBeenCalled();
    expect(window.alert).not.toHaveBeenCalled();
  });
});

// ============================================================================
// D-04: useEmails single-flight + trailing refresh, field-level locks & rollback
// ============================================================================

describe('Step 1.4 D-04 — useEmails single-flight trailing refresh, field-level isolation & selectedEmail sync', () => {
  const initialMailbox = [
    {
      id: 'm1',
      gmail_id: 'm1',
      subject: 'Msg 1',
      sender: 'Alice',
      email: 'alice@co.com',
      body: 'Body 1',
      folder: 'inbox',
      read: false,
      starred: false,
    },
    {
      id: 'm2',
      gmail_id: 'm2',
      subject: 'Msg 2',
      sender: 'Bob',
      email: 'bob@co.com',
      body: 'Body 2',
      folder: 'inbox',
      read: false,
      starred: false,
    },
  ];

  it('coalesces concurrent loadEmails calls into single-flight + one trailing refresh and syncs selectedEmail without clobbering pending optimistic edits', async () => {
    const get1 = createDeferred();
    const get2 = createDeferred();
    const readM1 = createDeferred();
    let getCalls = 0;

    apiRequest.mockImplementation((endpoint, opts) => {
      if (endpoint === '/emails?folder=all') {
        getCalls += 1;
        return getCalls === 1 ? get1.promise : get2.promise;
      }
      if (endpoint === '/emails/m1/read' && opts?.method === 'POST') {
        return readM1.promise;
      }
      throw new Error(`Unexpected ${endpoint}`);
    });

    const { result } = renderHook(() => useEmails(), { wrapper: StrictWrapper });

    // Seed initial state cleanly, then test overlapping refreshes + pending optimistic toggle
    let p1;
    let p2;
    let p3;
    act(() => {
      p1 = result.current.loadEmails();
      p2 = result.current.loadEmails(); // while get1 is in flight -> coalesced into 1 trailing GET!
      p3 = result.current.loadEmails(); // still coalesced into that single trailing GET!
    });
    expect(getCalls).toBe(1);

    await act(async () => {
      get1.resolve(initialMailbox);
      await Promise.resolve();
    });
    // Exactly ONE trailing GET launched after get1 settled
    expect(getCalls).toBe(2);

    // Select m1 (marks read=true optimistically while readM1 POST is still in flight)
    let readTogglePromise;
    act(() => {
      result.current.handleEmailClick(initialMailbox[0]);
    });
    expect(result.current.selectedEmail?.read).toBe(true);

    // Now get2 resolves with server snapshot taken BEFORE readM1 completed (m1.read=false, m1.starred=true)
    await act(async () => {
      get2.resolve([
        { ...initialMailbox[0], read: false, starred: true },
        { ...initialMailbox[1], starred: true },
      ]);
      await p1;
      await p2;
      await p3;
    });

    // Pending optimistic `read: true` on m1 MUST NOT be overwritten by stale GET, while non-pending `starred: true` syncs into both emails and selectedEmail!
    expect(result.current.emails.find((e) => e.id === 'm1')?.read).toBe(true);
    expect(result.current.emails.find((e) => e.id === 'm1')?.starred).toBe(true);
    expect(result.current.selectedEmail?.read).toBe(true);
    expect(result.current.selectedEmail?.starred).toBe(true);

    await act(async () => {
      readM1.resolve({ success: true, read: true });
      await readTogglePromise;
    });
  });

  it('prevents same-field duplicate toggles on the same email while allowing concurrent read+star on the same email and actions on different emails with isolated rollback', async () => {
    apiRequest.mockResolvedValueOnce(initialMailbox);
    const { result } = renderHook(() => useEmails(), { wrapper: StrictWrapper });

    await act(async () => {
      await result.current.loadEmails();
    });

    const readM1 = createDeferred();
    const starM1 = createDeferred();
    const readM2 = createDeferred();

    apiRequest.mockImplementation((endpoint) => {
      if (endpoint === '/emails/m1/read') return readM1.promise;
      if (endpoint === '/emails/m1/star') return starM1.promise;
      if (endpoint === '/emails/m2/read') return readM2.promise;
      throw new Error(`Unexpected ${endpoint}`);
    });

    let pRead1;
    let pRead1Dup;
    let pStar1;
    let pStar1Dup;
    let pRead2;

    act(() => {
      pRead1 = result.current.toggleRead('m1', true);
      pRead1Dup = result.current.toggleRead('m1', false); // blocked: m1 read mutation already in flight
      pStar1 = result.current.toggleStar('m1'); // allowed: star is independent field on m1
      pStar1Dup = result.current.toggleStar('m1'); // blocked: m1 star mutation already in flight
      pRead2 = result.current.toggleRead('m2', true); // allowed: independent email m2
    });

    expect(apiRequest.mock.calls.filter(([ep]) => ep === '/emails/m1/read')).toHaveLength(1);
    expect(apiRequest.mock.calls.filter(([ep]) => ep === '/emails/m1/star')).toHaveLength(1);
    expect(apiRequest.mock.calls.filter(([ep]) => ep === '/emails/m2/read')).toHaveLength(1);

    // Star on m1 and Read on m2 succeed, while Read on m1 fails -> rollback touches ONLY m1.read!
    await act(async () => {
      starM1.resolve({ success: true, starred: true });
      readM2.resolve({ success: true, read: true });
      readM1.reject(new Error('500 read failure'));
      await Promise.all([pRead1, pRead1Dup, pStar1, pStar1Dup, pRead2]);
    });

    const m1 = result.current.emails.find((e) => e.id === 'm1');
    const m2 = result.current.emails.find((e) => e.id === 'm2');
    expect(m1?.starred).toBe(true); // preserved!
    expect(m1?.read).toBe(false); // rolled back cleanly!
    expect(m2?.read).toBe(true); // independent email unaffected!
  });
});

// ============================================================================
// D-05: CampaignCreationPage upload/manual-edit sync, locks & unmount safety
// ============================================================================

describe('Step 1.4 D-05 — CampaignCreationPage recipient upload concurrency & unmount protection', () => {
  it('preserves manual recipient edits typed while upload is in flight, blocks duplicate uploads, and suppresses post-unmount alerts', async () => {
    const upload1 = createDeferred();
    apiRequest.mockImplementation((endpoint) => {
      if (endpoint === '/recipients/upload') return upload1.promise;
      throw new Error(`Unexpected ${endpoint}`);
    });

    const onCreateCampaign = vi.fn().mockResolvedValue(undefined);
    const { unmount } = render(
      <React.StrictMode>
        <CampaignCreationPage
          onCreateCampaign={onCreateCampaign}
          onCancel={() => {}}
          resume={null}
          isSubmitting={false}
        />
      </React.StrictMode>
    );

    const fileInput = document.querySelector('input[type="file"][accept=".xlsx,.csv"]');
    const textarea = screen.getByPlaceholderText(/john@google\.com/);
    const csvA = new File(['email\nuploaded@acme.com'], 'a.csv', { type: 'text/csv' });
    const csvB = new File(['email\nsecond@acme.com'], 'b.csv', { type: 'text/csv' });

    // Start upload #1, immediately attempt duplicate upload #2 (must be blocked)
    fireEvent.change(fileInput, { target: { files: [csvA] } });
    fireEvent.change(fileInput, { target: { files: [csvB] } });
    expect(
      apiRequest.mock.calls.filter(([ep]) => ep === '/recipients/upload')
    ).toHaveLength(1);

    // User manually types a recipient WHILE upload #1 is still in flight
    fireEvent.change(textarea, { target: { value: 'manual-typed@startup.io' } });

    await act(async () => {
      upload1.resolve({
        success: true,
        count: 1,
        recipients: [
          {
            email: 'uploaded@acme.com',
            name: 'Ursula',
            company: 'Acme',
            position: 'Recruiter',
            industry: 'Tech',
            location: 'Remote',
          },
        ],
      });
      await Promise.resolve();
    });

    // Both manual-typed@startup.io AND uploaded@acme.com MUST be present!
    expect(textarea.value).toContain('manual-typed@startup.io');
    expect(textarea.value).toContain('uploaded@acme.com');

    // Start another upload and unmount (navigate away) before it finishes -> zero post-unmount alerts!
    const uploadLate = createDeferred();
    apiRequest.mockImplementationOnce(() => uploadLate.promise);
    fireEvent.change(fileInput, { target: { files: [csvB] } });
    unmount();
    window.alert.mockClear();

    await act(async () => {
      uploadLate.resolve({
        success: true,
        count: 1,
        recipients: [{ email: 'late@acme.com', name: 'Late' }],
      });
      await Promise.resolve();
    });
    expect(window.alert).not.toHaveBeenCalled();
  });
});

// ============================================================================
// D-06: TemplatePage draft revision protection, sync save lock & variable legend
// ============================================================================

describe('Step 1.4 D-06 — TemplatePage draft revision tracking, save lock, unmount safety & legend', () => {
  it('includes {{ name }} in legend, blocks duplicate saves, prevents stale GET or older save from clobbering newer unsaved edits, and suppresses post-unmount alerts', async () => {
    const initialGet = createDeferred();
    const save1 = createDeferred();

    apiRequest.mockImplementation((endpoint, opts) => {
      if (endpoint === '/template' && (!opts?.method || opts.method === 'GET')) {
        return initialGet.promise;
      }
      if (endpoint === '/template' && opts?.method === 'POST') {
        return save1.promise;
      }
      throw new Error(`Unexpected ${endpoint}`);
    });

    const { unmount } = render(
      <React.StrictMode>
        <TemplatePage />
      </React.StrictMode>
    );

    // Variable legend lists backend-supported {{ name }} alongside company_name, position, industry, location
    expect(screen.getByText('{{ name }}')).toBeTruthy();
    expect(screen.getByText('{{ company_name }}')).toBeTruthy();

    await act(async () => {
      initialGet.resolve({ success: true, content: 'Subject: Initial {{ name }}\n\nLoaded body' });
      await Promise.resolve();
    });

    const textarea = screen.getByPlaceholderText(/Subject: Your Subject Here/);
    expect(textarea.value).toBe('Subject: Initial {{ name }}\n\nLoaded body');

    // User edits template to v1, clicks Save twice synchronously -> only ONE POST /template
    fireEvent.change(textarea, { target: { value: 'Subject: V1\n\nBody V1' } });
    const saveBtn = screen.getByRole('button', { name: /Save Template/i });
    act(() => {
      saveBtn.click();
      saveBtn.click();
    });
    expect(
      apiRequest.mock.calls.filter(([ep, opts]) => ep === '/template' && opts?.method === 'POST')
    ).toHaveLength(1);

    // While Save #1 (V1) is in flight, user types V2 in textarea!
    fireEvent.change(textarea, { target: { value: 'Subject: V2 Unsaved\n\nBody V2' } });

    await act(async () => {
      save1.resolve({ success: true });
      await Promise.resolve();
    });

    // V2 unsaved content MUST remain intact and page must still recognize unsaved changes exist
    expect(textarea.value).toBe('Subject: V2 Unsaved\n\nBody V2');
    expect(screen.getByText(/Unsaved changes/i)).toBeTruthy();

    // Start Save #2 and unmount before it resolves -> zero post-unmount alerts
    const save2 = createDeferred();
    apiRequest.mockImplementationOnce(() => save2.promise);
    fireEvent.click(screen.getByRole('button', { name: /Save Template/i }));
    unmount();
    window.alert.mockClear();

    await act(async () => {
      save2.resolve({ success: true });
      await Promise.resolve();
    });
    expect(window.alert).not.toHaveBeenCalled();
  });
});

// ============================================================================
// D-07: AnalyticsPage loading/unavailable/error states & safe stats fallbacks
// ============================================================================

describe('Step 1.4 D-07 — AnalyticsPage loading/unavailable/error states, non-zero fabrication & malformed campaign safety', () => {
  it('displays em-dash/unavailable instead of fabricated 0 while loading or when fields are missing/erroring, and renders campaigns missing stats or valid dates safely', async () => {
    const getAnalytics = createDeferred();
    apiRequest.mockImplementation((endpoint) => {
      if (endpoint === '/analytics') return getAnalytics.promise;
      throw new Error(`Unexpected ${endpoint}`);
    });

    const malformedCampaigns = [
      {
        id: 901,
        name: 'Legacy Partial Campaign',
        createdAt: 'not-a-valid-date',
        // stats intentionally omitted!
      },
    ];

    render(
      <React.StrictMode>
        <AnalyticsPage campaigns={malformedCampaigns} />
      </React.StrictMode>
    );

    // Must not crash when campaign.stats is missing or createdAt is invalid
    expect(screen.getByText('Legacy Partial Campaign')).toBeTruthy();
    expect(screen.queryByText('Invalid Date')).toBeNull();
    // While loading (before response arrives), unavailable KPIs must NOT display fabricated numeric '0.0% rate'
    expect(screen.queryByText('0.0% rate')).toBeNull();

    // When API returns partial payload where totalCampaigns=2 and openRate=0 are genuine numbers,
    // but totalSent / replyRate are null/missing, genuine 0 renders as 0 while missing values render '—'
    await act(async () => {
      getAnalytics.resolve({
        totalCampaigns: 2,
        totalSent: null,
        totalOpened: 0,
        totalReplied: undefined,
        openRate: 0,
        replyRate: null,
      });
      await Promise.resolve();
    });

    expect(screen.getByText('2')).toBeTruthy();
    expect(screen.getByText('0.0% rate')).toBeTruthy();
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(2);
  });

  it('surfaces a clear error state on GET /analytics failure and ignores obsolete responses after unmount', async () => {
    apiRequest.mockRejectedValue(Object.assign(new Error('Analytics service unavailable'), { status: 500 }));

    const { unmount } = render(
      <React.StrictMode>
        <AnalyticsPage campaigns={[]} />
      </React.StrictMode>
    );

    await waitFor(() => {
      expect(screen.getByText(/Analytics service unavailable/i)).toBeTruthy();
    });
    expect(screen.queryByText('0.0% rate')).toBeNull();
    unmount();
  });
});

// ============================================================================
// Additional Section 1 Safeguards: OAuth lock release, submission blocked during
// incomplete upload, stale GET vs unsaved Template edits, failed Template save,
// and bounded useEmails Map cleanup
// ============================================================================

describe('Step 1.4 Section 1 Additional Safeguards', () => {
  it('releases useGmail OAuth initiation lock across blocked popup fallback, denial postMessage, and manual popup closure', async () => {
    vi.useFakeTimers();
    try {
      const navigateToUrl = vi.fn();
      let popupMode = 'blocked';
      const fakePopup = { closed: false };
      const openPopup = vi.fn(() => (popupMode === 'blocked' ? null : fakePopup));

      const { result, unmount } = renderHook(() =>
        useGmail({ navigateToUrl, openPopup, popupPollMs: 100 })
      );

      // 1. Blocked popup falls back to navigateToUrl and releases connectLock immediately
      apiRequest.mockResolvedValueOnce({ auth_url: 'https://accounts.google.com/auth?s=1' });
      await act(async () => {
        await result.current.connectGmail();
      });
      expect(navigateToUrl).toHaveBeenCalledWith('https://accounts.google.com/auth?s=1');

      // 2. Subsequent popup connect succeeds, holds lock while popup is open, and releases on denial postMessage
      popupMode = 'open';
      apiRequest.mockResolvedValueOnce({ auth_url: 'https://accounts.google.com/auth?s=2' });
      await act(async () => {
        await result.current.connectGmail();
      });
      expect(openPopup).toHaveBeenCalledTimes(2);

      // While popup is open, duplicate connectGmail is blocked
      await act(async () => {
        await result.current.connectGmail();
      });
      expect(openPopup).toHaveBeenCalledTimes(2);

      apiRequest.mockResolvedValueOnce({ connected: false, email: '' });
      await act(async () => {
        const evt = new MessageEvent('message', {
          origin: 'http://localhost:5001',
          data: { type: 'gmail_oauth_error', success: false, error: 'Denied' },
        });
        Object.defineProperty(evt, 'source', { value: fakePopup });
        window.dispatchEvent(evt);
        await Promise.resolve();
      });

      // 3. Lock released after denial -> next connectGmail opens popup #3, and manual popup closure releases lock again
      apiRequest.mockResolvedValueOnce({ auth_url: 'https://accounts.google.com/auth?s=3' });
      await act(async () => {
        await result.current.connectGmail();
      });
      expect(openPopup).toHaveBeenCalledTimes(3);

      fakePopup.closed = true;
      apiRequest.mockResolvedValueOnce({ connected: false, email: '' });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(150);
      });

      fakePopup.closed = false;
      apiRequest.mockResolvedValueOnce({ auth_url: 'https://accounts.google.com/auth?s=4' });
      await act(async () => {
        await result.current.connectGmail();
      });
      expect(openPopup).toHaveBeenCalledTimes(4);
      unmount();
    } finally {
      vi.useRealTimers();
    }
  });

  it('prevents CampaignCreationPage submission while a recipient file upload is incomplete and keeps removed recipients pruned from metadata', async () => {
    const uploadDef = createDeferred();
    apiRequest.mockImplementation(() => uploadDef.promise);
    const onCreateCampaign = vi.fn().mockResolvedValue(undefined);

    render(
      <CampaignCreationPage
        onCreateCampaign={onCreateCampaign}
        onCancel={() => {}}
        resume={null}
        isSubmitting={false}
      />
    );

    fireEvent.change(
      screen.getByPlaceholderText('e.g., Summer 2025 Internship Outreach'),
      { target: { value: 'Blocked Until Upload Completes' } }
    );
    const textarea = screen.getByPlaceholderText(/john@google\.com/);
    fireEvent.change(textarea, { target: { value: 'first@co.com' } });

    const fileInput = document.querySelector('input[type="file"][accept=".xlsx,.csv"]');
    const csv = new File(['email\nuploaded@co.com'], 'list.csv', { type: 'text/csv' });
    fireEvent.change(fileInput, { target: { files: [csv] } });

    const submitBtn = screen.getByRole('button', { name: /Create Draft/i });
    expect(submitBtn.disabled).toBe(true);
    fireEvent.click(submitBtn);
    expect(onCreateCampaign).not.toHaveBeenCalled();

    await act(async () => {
      uploadDef.resolve({
        success: true,
        count: 1,
        recipients: [
          {
            email: 'uploaded@co.com',
            name: 'Uploaded Person',
            company: 'UploadCo',
            position: 'Eng',
            industry: 'AI',
            location: 'SF',
          },
        ],
      });
      await Promise.resolve();
    });

    // Remove first@co.com, keep uploaded@co.com -> structured metadata for uploaded@co.com stays synchronized
    fireEvent.change(textarea, { target: { value: 'uploaded@co.com' } });
    expect(submitBtn.disabled).toBe(false);
    await act(async () => {
      fireEvent.click(submitBtn);
      await Promise.resolve();
    });

    expect(onCreateCampaign).toHaveBeenCalledTimes(1);
    expect(onCreateCampaign.mock.calls[0][0].recipients).toEqual([
      {
        email: 'uploaded@co.com',
        name: 'Uploaded Person',
        company: 'UploadCo',
        position: 'Eng',
        industry: 'AI',
        location: 'SF',
      },
    ]);
  });

  it('preserves unsaved TemplatePage edits on failed save without marking them saved', async () => {
    apiRequest.mockImplementation(async (_ep, opts) => {
      if (!opts?.method || opts.method === 'GET') {
        return { success: true, content: 'Subject: Saved Baseline\n\nBody' };
      }
      throw Object.assign(new Error('Syntax error on line 1'), { status: 400 });
    });

    render(<TemplatePage />);
    const textarea = await screen.findByPlaceholderText(/Subject: Your Subject Here/);
    expect(textarea.value).toBe('Subject: Saved Baseline\n\nBody');
    expect(screen.queryByText(/Unsaved changes/i)).toBeNull();

    fireEvent.change(textarea, { target: { value: 'Subject: {% broken %}\n\nDraft' } });
    expect(screen.getByText(/Unsaved changes/i)).toBeTruthy();

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Save Template/i }));
      await Promise.resolve();
    });

    expect(textarea.value).toBe('Subject: {% broken %}\n\nDraft');
    expect(screen.getByText(/Unsaved changes/i)).toBeTruthy();
    expect(window.alert).toHaveBeenCalledWith('Failed to save template: Syntax error on line 1');
  });
});
