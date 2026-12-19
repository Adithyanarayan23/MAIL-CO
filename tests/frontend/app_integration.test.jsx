/**
 * Mounted application coordinator integration tests for Subphase E (`frontend/App.jsx`).
 *
 * Verifies end-to-end React coordinator wiring under `React.StrictMode` inside jsdom
 * with `apiRequest` mocked (zero live Gmail, OAuth, or SMTP requests):
 * - Initial mount bootstrap sequence (`/resume`, `/campaigns`, `/gmail/status`, `/emails?folder=all`)
 * - Sidebar top-level page switching and Inbox folder navigation/reset
 * - Campaign dashboard -> CampaignDetailView drill-down & Back navigation
 * - CampaignCreationPage Cancel & Create Draft -> cross-domain `onCampaignCreated` navigation
 * - Floating ComposeModal open/close/send & Gmail Sync -> cross-domain `refreshEmails` reloads
 * - Page-gated 5-second passive campaign polling (no duplicate StrictMode intervals) and unmount cleanup
 */

import React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../frontend/services/api.js', () => ({
  apiRequest: vi.fn(),
}));

import MailCo from '../../frontend/App.jsx';
import { apiRequest } from '../../frontend/services/api.js';

const sampleEmails = [
  {
    id: 'gmail_101',
    gmail_id: 'gmail_101',
    sender: 'Sarah Jones',
    email: 'sarah@stripe.com',
    subject: 'Re: SWE Intern Outreach',
    preview: 'Thanks for reaching out',
    body: 'Thanks for reaching out! Let us chat.',
    time: 'Dec 1, 2026',
    folder: 'inbox',
    read: false,
    starred: true,
  },
  {
    id: 201,
    sender: 'Adithya Narayan',
    email: 'hr@vercel.com',
    subject: 'Frontend Intern Application',
    preview: 'Excited to apply',
    body: 'Hello Vercel team',
    time: 'Nov 30, 2026',
    folder: 'sent',
    read: true,
    starred: false,
  },
];

const sampleCampaigns = [
  {
    id: 501,
    name: 'Winter SWE Outreach',
    status: 'draft',
    attachResume: true,
    createdAt: '2026-12-01T10:00:00Z',
    recipients: [{ email: 'recruiter@stripe.com', name: 'Sarah', company: 'Stripe' }],
    emails: [],
    stats: { total: 1, sent: 0, failed: 0, opened: 0, replied: 0 },
  },
  {
    id: 502,
    name: 'Scheduled Q1 Batch',
    status: 'scheduled',
    sendMode: 'scheduled',
    scheduledAt: '2027-01-15T04:00:00Z',
    scheduledTimezone: 'Asia/Kolkata',
    attachResume: false,
    createdAt: '2026-12-02T10:00:00Z',
    recipients: [{ email: 'talent@linear.app', name: 'Alex', company: 'Linear' }],
    emails: [],
    stats: { total: 1, sent: 0, failed: 0, opened: 0, replied: 0 },
  },
];

function installDefaultApiRouter(overrides = {}) {
  apiRequest.mockImplementation(async (endpoint, options = {}) => {
    const method = (options.method || 'GET').toUpperCase();
    const key = `${method} ${endpoint}`;
    if (overrides[key]) {
      return overrides[key](endpoint, options);
    }
    if (method === 'GET' && endpoint === '/resume') {
      return {
        filename: 'Candidate_Resume.pdf',
        size: '132 KB',
        uploadedAt: '2026-12-01T08:00:00Z',
      };
    }
    if (method === 'GET' && endpoint === '/campaigns') {
      return sampleCampaigns;
    }
    if (method === 'GET' && endpoint === '/gmail/status') {
      return { connected: true, email: 'candidate@gmail.com' };
    }
    if (method === 'GET' && endpoint === '/emails?folder=all') {
      return sampleEmails;
    }
    if (method === 'GET' && endpoint === '/template') {
      return { content: 'Subject: Hello {{ company_name }}\n\nBody text' };
    }
    if (method === 'GET' && endpoint === '/analytics') {
      return {
        totalCampaigns: 2,
        emailsSent: 1,
        openRate: 0,
        replyRate: 0,
      };
    }
    throw new Error(`Unexpected unmocked apiRequest: ${key}`);
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(window, 'alert').mockImplementation(() => {});
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.spyOn(console, 'log').mockImplementation(() => {});
  installDefaultApiRouter();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('MailCo Application Coordinator (frontend/App.jsx)', () => {
  it('bootstraps resume, campaigns, Gmail status, and emails under StrictMode and navigates across Sidebar pages & folders', async () => {
    render(
      <React.StrictMode>
        <MailCo />
      </React.StrictMode>
    );

    await waitFor(() => {
      expect(screen.getByText('Connected: candidate@gmail.com')).toBeTruthy();
      expect(screen.getByText('Re: SWE Intern Outreach')).toBeTruthy();
    });

    const calledEndpoints = apiRequest.mock.calls.map(([ep]) => ep);
    expect(calledEndpoints).toContain('/resume');
    expect(calledEndpoints).toContain('/campaigns');
    expect(calledEndpoints).toContain('/gmail/status');
    expect(calledEndpoints).toContain('/emails?folder=all');

    // Switch Inbox -> Sent folder -> displays Sent email; then navigate to Profile, Template, Analytics, and back to Inbox
    fireEvent.click(screen.getByText('Sent'));
    expect(screen.getByText('Frontend Intern Application')).toBeTruthy();
    expect(screen.queryByText('Re: SWE Intern Outreach')).toBeNull();

    fireEvent.click(screen.getByText('Profile & Resume'));
    expect(await screen.findByText('Candidate_Resume.pdf')).toBeTruthy();

    fireEvent.click(screen.getByText('Edit Template'));
    expect(await screen.findByText('Save Template')).toBeTruthy();

    fireEvent.click(screen.getByText('Analytics'));
    expect(await screen.findByText('Total Campaigns')).toBeTruthy();
    expect(screen.getByText('Winter SWE Outreach')).toBeTruthy();

    // Clicking Inbox resets folder from 'sent' back to 'inbox'
    fireEvent.click(screen.getByText('Inbox'));
    expect(await screen.findByText('Re: SWE Intern Outreach')).toBeTruthy();
  });

  it('navigates between Campaigns dashboard, CampaignDetailView, and CampaignCreationPage (Cancel & Create Draft callback)', async () => {
    let campaignsDb = [...sampleCampaigns];
    installDefaultApiRouter({
      'GET /campaigns': async () => campaignsDb,
      'POST /campaigns': async (_ep, opts) => {
        const created = {
          id: 503,
          name: opts.body.name,
          status: 'draft',
          attachResume: Boolean(opts.body.attachResume),
          createdAt: '2026-12-10T12:00:00Z',
          recipients: opts.body.recipients,
          emails: [],
          stats: {
            total: opts.body.recipients.length,
            sent: 0,
            failed: 0,
            opened: 0,
            replied: 0,
          },
        };
        campaignsDb = [...campaignsDb, created];
        return created;
      },
    });

    render(
      <React.StrictMode>
        <MailCo />
      </React.StrictMode>
    );

    await screen.findByText('Re: SWE Intern Outreach');

    // Navigate to Campaigns dashboard
    fireEvent.click(screen.getByText('Campaigns'));
    expect(await screen.findByText('Winter SWE Outreach')).toBeTruthy();
    expect(screen.getByText('Scheduled Q1 Batch')).toBeTruthy();

    // Drill down into CampaignDetailView and navigate back
    fireEvent.click(screen.getByText('Winter SWE Outreach'));
    const backBtn = await screen.findByTitle('Back to Campaigns');
    expect(screen.getByText('Sarah <recruiter@stripe.com>')).toBeTruthy();

    fireEvent.click(backBtn);
    expect(await screen.findByText('New Campaign')).toBeTruthy();

    // Open CampaignCreationPage and click Cancel -> returns to CampaignsPage
    fireEvent.click(screen.getByText('New Campaign'));
    expect(await screen.findByText('Create New Campaign')).toBeTruthy();
    fireEvent.click(screen.getByText('Cancel'));
    expect(await screen.findByText('New Campaign')).toBeTruthy();

    // Open CampaignCreationPage again and submit a new Draft -> cross-domain onCampaignCreated returns to CampaignsPage
    fireEvent.click(screen.getByText('New Campaign'));
    fireEvent.change(
      await screen.findByPlaceholderText('e.g., Summer 2025 Internship Outreach'),
      { target: { value: 'Spring AI Outreach' } }
    );
    fireEvent.change(screen.getByPlaceholderText(/john@google\.com/), {
      target: { value: 'founder@anthropic.com' },
    });

    fireEvent.click(screen.getByText('Create Draft'));

    expect(
      await screen.findByText('Draft campaign "Spring AI Outreach" created.')
    ).toBeTruthy();
    expect(screen.getByText('Spring AI Outreach')).toBeTruthy();
  });

  it('opens, minimizes, closes, and submits ComposeModal and wires cross-domain refreshEmails on compose send & Gmail sync', async () => {
    let emailsFetchCount = 0;
    installDefaultApiRouter({
      'GET /emails?folder=all': async () => {
        emailsFetchCount += 1;
        return sampleEmails;
      },
      'POST /email/send': async () => ({ success: true }),
      'POST /emails/sync': async () => ({ synced: 2, inbox: 1, sent: 1 }),
    });

    render(
      <React.StrictMode>
        <MailCo />
      </React.StrictMode>
    );

    await screen.findByText('Connected: candidate@gmail.com');
    const baselineEmailLoads = emailsFetchCount;

    // 1. Open ComposeModal from Sidebar, toggle close, then reopen and send
    fireEvent.click(screen.getByText('Compose'));
    expect(screen.getByText('New Message')).toBeTruthy();

    // Minimize hides form inputs; clicking minimize again restores them
    const headerButtons = screen
      .getByText('New Message')
      .parentElement.querySelectorAll('button');
    fireEvent.click(headerButtons[0]);
    expect(screen.queryByPlaceholderText('Recipients')).toBeNull();
    fireEvent.click(headerButtons[0]);
    expect(screen.getByPlaceholderText('Recipients')).toBeTruthy();

    // Close modal via header close button
    fireEvent.click(headerButtons[1]);
    expect(screen.queryByText('New Message')).toBeNull();

    // Reopen, populate fields, and send -> closes modal and triggers refreshEmails
    fireEvent.click(screen.getByText('Compose'));
    fireEvent.change(screen.getByPlaceholderText('Recipients'), {
      target: { value: 'eng@company.com' },
    });
    fireEvent.change(screen.getByPlaceholderText('Subject'), {
      target: { value: 'Quick Question' },
    });
    fireEvent.change(screen.getByPlaceholderText('Compose email'), {
      target: { value: 'Hello from MAIL-CO!' },
    });

    fireEvent.click(screen.getByText('Send'));

    await waitFor(() => {
      expect(screen.queryByText('New Message')).toBeNull();
    });
    expect(emailsFetchCount).toBe(baselineEmailLoads + 1);

    // 2. Gmail Sync button triggers POST /emails/sync and reloads mailbox via refreshEmails
    fireEvent.click(screen.getByText('Sync Emails'));
    await waitFor(() => {
      expect(emailsFetchCount).toBe(baselineEmailLoads + 2);
    });
  });

  it('activates a single 5-second passive polling interval only on Campaigns page and cleans up on page change & unmount', async () => {
    vi.useFakeTimers();

    const { unmount } = render(
      <React.StrictMode>
        <MailCo />
      </React.StrictMode>
    );

    // Flush initial mount promises
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    const countCampaignGets = () =>
      apiRequest.mock.calls.filter(([ep, opts]) => !opts?.method && ep === '/campaigns')
        .length;

    const afterBootstrap = countCampaignGets();

    // While on default Inbox page, advancing 15 seconds triggers zero background campaign polls
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(countCampaignGets()).toBe(afterBootstrap);

    // Navigate to Campaigns page (triggers 1 immediate silent refresh + starts 1 passive 5s interval)
    await act(async () => {
      fireEvent.click(screen.getByText('Campaigns'));
      await Promise.resolve();
    });
    const afterEnterCampaigns = countCampaignGets();
    expect(afterEnterCampaigns).toBe(afterBootstrap + 1);

    // Advance 5s -> StrictMode must have exactly ONE active interval (+1 GET, never +2)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(countCampaignGets()).toBe(afterEnterCampaigns + 1);

    // Navigate away to Template page -> interval cleans up immediately
    await act(async () => {
      fireEvent.click(screen.getByText('Edit Template'));
      await Promise.resolve();
    });
    const afterLeaveCampaigns = countCampaignGets();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(countCampaignGets()).toBe(afterLeaveCampaigns);

    // Re-enter Campaigns page, then unmount -> interval cleans up on unmount
    await act(async () => {
      fireEvent.click(screen.getByText('Campaigns'));
      await Promise.resolve();
    });
    const beforeUnmount = countCampaignGets();
    unmount();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(countCampaignGets()).toBe(beforeUnmount);
  });

  it('enforces client-side recipient upload UX pre-checks (.xls, > 5 MB) and surfaces server 413/400 and > 2,000 recipient warnings', async () => {
    render(
      <React.StrictMode>
        <MailCo />
      </React.StrictMode>
    );

    await screen.findByText('Re: SWE Intern Outreach');
    fireEvent.click(screen.getByText('Campaigns'));
    fireEvent.click(await screen.findByText('New Campaign'));
    await screen.findByText('Create New Campaign');

    const fileInput = document.querySelector('input[type="file"][accept=".xlsx,.csv"]');
    expect(fileInput).toBeTruthy();

    const uploadCallsBefore = apiRequest.mock.calls.filter(
      ([ep]) => ep === '/recipients/upload'
    ).length;

    // 1. Legacy .xls rejected client-side without calling backend
    const xlsFile = new File(['binary'], 'legacy.xls', { type: 'application/vnd.ms-excel' });
    fireEvent.change(fileInput, { target: { files: [xlsFile] } });
    expect(await screen.findByText(/Legacy \.xls files are not supported/i)).toBeTruthy();

    // 2. > 5 MB file rejected client-side without calling backend
    const bigFile = new File(['email\na@b.com'], 'huge.csv', { type: 'text/csv' });
    Object.defineProperty(bigFile, 'size', { value: 5 * 1024 * 1024 + 1 });
    fireEvent.change(fileInput, { target: { files: [bigFile] } });
    expect(await screen.findByText(/exceeds the 5 MB upload limit/i)).toBeTruthy();
    expect(
      apiRequest.mock.calls.filter(([ep]) => ep === '/recipients/upload').length
    ).toBe(uploadCallsBefore);

    // 3. Server 413 error message surfaced cleanly in form banner
    installDefaultApiRouter({
      'POST /recipients/upload': async () => {
        const err = new Error('Recipient upload exceeds maximum allowed file size of 5 MB.');
        err.status = 413;
        throw err;
      },
    });
    const okCsv = new File(['email\na@b.com'], 'contacts.csv', { type: 'text/csv' });
    fireEvent.change(fileInput, { target: { files: [okCsv] } });
    expect(
      await screen.findByText('Recipient upload exceeds maximum allowed file size of 5 MB.')
    ).toBeTruthy();

    // 4. Server > 2,000 valid recipients warning surfaced in form banner
    installDefaultApiRouter({
      'POST /recipients/upload': async () => ({
        success: true,
        recipients: [{ email: 'a@b.com', name: 'Alice', company: 'Acme' }],
        count: 2500,
        exceedsCampaignLimit: true,
        warning:
          'Parsed 2500 data rows. Note: a campaign can contain at most 2000 recipients.',
      }),
    });
    fireEvent.change(fileInput, { target: { files: [okCsv] } });
    expect(
      await screen.findByText(/a campaign can contain at most 2000 recipients/i)
    ).toBeTruthy();
  });
});
