/**
 * Mounted React hook tests for Subphase D — Checkpoint 1
 * (`useLatest`, `useResume`, `useEmails`, `useGmail`, `useCompose`).
 *
 * Uses @testing-library/react `renderHook` inside a real jsdom environment
 * (including React.StrictMode double-mount verification) with api.js mocked
 * so zero real network, SMTP, or Gmail calls occur.
 */

import fs from 'node:fs';
import path from 'node:path';
import React from 'react';
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../frontend/services/api.js', () => ({
  apiRequest: vi.fn(),
}));

import { apiRequest } from '../../frontend/services/api.js';
import { useCompose } from '../../frontend/hooks/useCompose.js';
import { useEmails } from '../../frontend/hooks/useEmails.js';
import { useGmail } from '../../frontend/hooks/useGmail.js';
import { useLatest } from '../../frontend/hooks/useLatest.js';
import { useResume } from '../../frontend/hooks/useResume.js';

const StrictWrapper = ({ children }) => <React.StrictMode>{children}</React.StrictMode>;

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(window, 'alert').mockImplementation(() => {});
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.spyOn(console, 'log').mockImplementation(() => {});
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Hook architecture boundaries', () => {
  it('ensures no domain hook imports another domain hook', () => {
    const hooksDir = path.resolve(process.cwd(), 'frontend', 'hooks');
    const domainHooks = ['useResume.js', 'useEmails.js', 'useGmail.js', 'useCompose.js'];
    for (const file of domainHooks) {
      const src = fs.readFileSync(path.join(hooksDir, file), 'utf8');
      for (const other of domainHooks) {
        const base = other.replace('.js', '');
        expect(src).not.toMatch(new RegExp(`from\\s+['"]\\./${base}(\\.js)?['"]`));
      }
    }
  });
});

describe('useLatest', () => {
  it('keeps a stable ref object synchronized with the latest committed value', () => {
    const { result, rerender } = renderHook(({ fn }) => useLatest(fn), {
      initialProps: { fn: () => 'first' },
      wrapper: StrictWrapper,
    });
    const firstRef = result.current;
    expect(firstRef.current()).toBe('first');

    rerender({ fn: () => 'second' });
    expect(result.current).toBe(firstRef);
    expect(result.current.current()).toBe('second');
  });
});

describe('useResume', () => {
  it('keeps loadResume referentially stable, handles 404/upload/remove, and survives StrictMode', async () => {
    const { result, rerender } = renderHook(() => useResume(), { wrapper: StrictWrapper });
    const initialLoader = result.current.loadResume;

    // 404 on initial load sets resume to null cleanly
    apiRequest.mockRejectedValueOnce(Object.assign(new Error('Not found'), { status: 404 }));
    await act(async () => {
      await result.current.loadResume();
    });
    expect(result.current.resume).toBeNull();

    // Non-PDF file is rejected client-side without calling apiRequest
    const badInput = { value: 'notes.txt', files: [new File(['hi'], 'notes.txt', { type: 'text/plain' })] };
    await act(async () => {
      await result.current.handleResumeUpload({ target: badInput });
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(badInput.value).toBe('');
    expect(window.alert).toHaveBeenCalledWith('Invalid file type. Please upload a PDF file (.pdf).');

    // Valid PDF upload updates resume metadata and resets input value
    apiRequest.mockResolvedValueOnce({
      filename: 'Candidate_CV.pdf',
      size: '128 KB',
      uploadedAt: '2026-12-01T10:00:00Z',
    });
    const pdfFile = new File(['%PDF-1.4'], 'Candidate_CV.pdf', { type: 'application/pdf' });
    const pdfInput = { value: 'C:\\fakepath\\Candidate_CV.pdf', files: [pdfFile] };
    await act(async () => {
      await result.current.handleResumeUpload({ target: pdfInput });
    });
    expect(result.current.resume).toEqual({
      name: 'Candidate_CV.pdf',
      size: '128 KB',
      uploadedAt: '2026-12-01T10:00:00Z',
    });
    expect(result.current.resumeLoading).toBe(false);
    expect(pdfInput.value).toBe('');

    rerender();
    expect(result.current.loadResume).toBe(initialLoader);

    // Removal calls DELETE /resume/Candidate_CV.pdf and clears state
    apiRequest.mockResolvedValueOnce({ success: true });
    await act(async () => {
      await result.current.handleResumeRemove();
    });
    expect(apiRequest).toHaveBeenLastCalledWith('/resume/Candidate_CV.pdf', { method: 'DELETE' });
    expect(result.current.resume).toBeNull();
  });

  it('ignores late responses resolving after unmount', async () => {
    let resolveLoad;
    apiRequest.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveLoad = resolve;
      })
    );
    const { result, unmount } = renderHook(() => useResume());
    let pending;
    act(() => {
      pending = result.current.loadResume();
    });
    unmount();
    await act(async () => {
      resolveLoad({ filename: 'Late.pdf', size: '10 KB', uploadedAt: null });
      await pending;
    });
    expect(result.current.resume).toBeNull();
  });
});

describe('useEmails', () => {
  const sampleEmails = [
    {
      id: 101,
      subject: 'SWE Outreach',
      sender: 'Sender',
      email: 'hr@stripe.com',
      body: 'Hello Stripe',
      folder: 'sent',
      read: true,
      starred: false,
    },
    {
      id: 'gmail_202',
      gmail_id: 'gmail_202',
      subject: 'Re: SWE Outreach',
      sender: 'Sarah',
      email: 'sarah@stripe.com',
      body: 'Interview invite',
      folder: 'inbox',
      read: false,
      starred: true,
    },
  ];

  it('loads emails, computes folder counts & filters, handles optimistic read rollback, and exposes narrow actions', async () => {
    apiRequest.mockResolvedValueOnce(sampleEmails);
    const { result, rerender } = renderHook(() => useEmails(), { wrapper: StrictWrapper });
    const initialLoadEmails = result.current.loadEmails;

    await act(async () => {
      await result.current.loadEmails();
    });
    expect(result.current.folderCounts).toEqual({ inbox: 1, starred: 1, sent: 1, drafts: 0 });
    expect(result.current.filteredEmails).toHaveLength(1);
    expect(result.current.filteredEmails[0].id).toBe('gmail_202');

    rerender();
    expect(result.current.loadEmails).toBe(initialLoadEmails);

    // Clicking an unread email selects it as read and fires POST /emails/gmail_202/read
    apiRequest.mockResolvedValueOnce({ success: true, read: true });
    await act(async () => {
      result.current.handleEmailClick(sampleEmails[1]);
    });
    expect(result.current.selectedEmail?.read).toBe(true);
    expect(apiRequest).toHaveBeenLastCalledWith('/emails/gmail_202/read', {
      method: 'POST',
      body: { read: true },
    });

    // Optimistic toggleRead rolls back to previousRead when API rejects
    apiRequest.mockRejectedValueOnce(new Error('Server 500'));
    await act(async () => {
      await result.current.toggleRead('gmail_202', false);
    });
    expect(result.current.selectedEmail?.read).toBe(true);
    expect(result.current.emails.find((e) => e.id === 'gmail_202')?.read).toBe(true);

    // Narrow navigation actions: selectFolder clears selectedEmail; resetToInbox returns to inbox
    act(() => {
      result.current.selectFolder('sent');
    });
    expect(result.current.activeFolder).toBe('sent');
    expect(result.current.selectedEmail).toBeNull();
    expect(result.current.filteredEmails[0].id).toBe(101);

    act(() => {
      result.current.resetToInbox();
    });
    expect(result.current.activeFolder).toBe('inbox');
  });
});

describe('useGmail', () => {
  it('checks status, redirects on connectGmail, and invokes latest refreshEmails on syncEmails', async () => {
    const refresh1 = vi.fn();
    const refresh2 = vi.fn();
    const navigateToUrl = vi.fn();

    const { result, rerender } = renderHook(
      ({ refreshEmails }) => useGmail({ refreshEmails, navigateToUrl }),
      {
        initialProps: { refreshEmails: refresh1 },
        wrapper: StrictWrapper,
      }
    );
    const stableCheck = result.current.checkGmailStatus;

    apiRequest.mockResolvedValueOnce({ connected: true, email: 'user@gmail.com' });
    await act(async () => {
      await result.current.checkGmailStatus();
    });
    expect(result.current.gmailConnected).toBe(true);
    expect(result.current.gmailEmail).toBe('user@gmail.com');

    // Update refreshEmails prop and confirm syncEmails invokes the latest callback via useLatest
    rerender({ refreshEmails: refresh2 });
    expect(result.current.checkGmailStatus).toBe(stableCheck);

    apiRequest.mockResolvedValueOnce({ synced: 4, inbox: 3, sent: 1 });
    await act(async () => {
      await result.current.syncEmails();
    });
    expect(refresh1).not.toHaveBeenCalled();
    expect(refresh2).toHaveBeenCalledTimes(1);
    expect(result.current.syncing).toBe(false);

    // connectGmail navigates to returned OAuth URL
    apiRequest.mockResolvedValueOnce({ auth_url: 'https://accounts.google.com/o/oauth2/auth?state=xyz' });
    await act(async () => {
      await result.current.connectGmail();
    });
    expect(navigateToUrl).toHaveBeenCalledWith('https://accounts.google.com/o/oauth2/auth?state=xyz');
  });
});

describe('useCompose', () => {
  it('manages open/minimize/attachments, validates required fields, sends FormData, and refreshes emails', async () => {
    const refreshEmails = vi.fn();
    const { result } = renderHook(() => useCompose({ refreshEmails }), {
      wrapper: StrictWrapper,
    });

    act(() => {
      result.current.openCompose();
      result.current.toggleComposeMinimized();
    });
    expect(result.current.isComposeOpen).toBe(true);
    expect(result.current.composeMinimized).toBe(true);

    // Validation blocks incomplete submission
    await act(async () => {
      await result.current.handleSendEmail();
    });
    expect(apiRequest).not.toHaveBeenCalled();
    expect(window.alert).toHaveBeenCalledWith('Please fill in all fields');

    const fileA = new File(['a'], 'a.pdf', { type: 'application/pdf' });
    const fileB = new File(['b'], 'b.txt', { type: 'text/plain' });
    act(() => {
      result.current.setComposeTo('cto@company.com');
      result.current.setComposeSubject('Hello');
      result.current.setComposeBody('Outreach message');
      result.current.handleFileChange({ target: { files: [fileA, fileB] } });
    });
    expect(result.current.composeAttachments).toHaveLength(2);

    act(() => {
      result.current.removeAttachment(0);
    });
    expect(result.current.composeAttachments).toEqual([fileB]);

    apiRequest.mockResolvedValueOnce({ success: true });
    await act(async () => {
      await result.current.handleSendEmail();
    });

    expect(apiRequest).toHaveBeenCalledTimes(1);
    const [endpoint, reqOpts] = apiRequest.mock.calls[0];
    expect(endpoint).toBe('/email/send');
    expect(reqOpts.method).toBe('POST');
    expect(reqOpts.body).toBeInstanceOf(FormData);
    expect(reqOpts.body.get('to')).toBe('cto@company.com');
    expect(reqOpts.body.get('subject')).toBe('Hello');
    expect(reqOpts.body.get('body')).toBe('Outreach message');
    expect(reqOpts.body.getAll('files')).toEqual([fileB]);

    expect(result.current.isComposeOpen).toBe(false);
    expect(result.current.composeTo).toBe('');
    expect(result.current.composeAttachments).toEqual([]);
    expect(result.current.sending).toBe(false);
    expect(refreshEmails).toHaveBeenCalledTimes(1);
  });
});
