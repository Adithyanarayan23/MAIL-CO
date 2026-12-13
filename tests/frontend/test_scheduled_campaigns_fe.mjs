// ============================================================
// TEST SUITE: Scheduled Campaigns Frontend & Contract Tests
// ============================================================
// Migrated from scratch test_scheduled_step3_fe.mjs using
// portable repository-relative paths, os.tmpdir() temporary
// bundles, Phase A CSRF headers, and Phase B backend.config
// isolation (mocked SMTP, zero real credentials or emails).
//
// Run from repository root:
//   node tests/frontend/test_scheduled_campaigns_fe.mjs
// ============================================================

import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..', '..');
const FRONTEND_DIR = path.join(REPO_ROOT, 'frontend');
const USE_CAMPAIGNS_PATH = path.join(FRONTEND_DIR, 'hooks', 'useCampaigns.js');

function collectFrontendFiles(dir) {
  const out = [];
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...collectFrontendFiles(full));
    else if (/\.(js|jsx)$/.test(entry.name)) out.push(full);
  }
  return out;
}

// ============================================================================
// 1. Static Architecture & UI Hygiene Checks
// ============================================================================
const allSources = collectFrontendFiles(FRONTEND_DIR).map((p) => fs.readFileSync(p, 'utf8'));
const combinedSrc = allSources.join('\n');
const campaignHookSrc = fs.readFileSync(USE_CAMPAIGNS_PATH, 'utf8');

assert.equal(
  (combinedSrc.match(/\bfetch\s*\(/g) || []).length,
  1,
  'Expected single centralized fetch() across entire frontend'
);
assert.ok(!combinedSrc.includes('execute_campaign_send'), 'Browser must never execute campaigns directly');

const intervalIdx = campaignHookSrc.indexOf('setInterval(');
assert.notEqual(intervalIdx, -1, 'Expected passive polling setInterval');
const intervalSnippet = campaignHookSrc.slice(intervalIdx, intervalIdx + 200);
assert.ok(
  intervalSnippet.includes('loadCampaigns({ silent: true })'),
  'setInterval must only silently refresh campaign state'
);
assert.ok(!intervalSnippet.includes('/send'), 'Browser timer must never trigger campaign sending!');

const sendHandlerStart = campaignHookSrc.indexOf('const handleSendCampaign = useCallback(');
const cancelHandlerStart = campaignHookSrc.indexOf('const handleCancelCampaign = useCallback(');
assert.notEqual(sendHandlerStart, -1, 'Expected handleSendCampaign in useCampaigns.js');
assert.notEqual(cancelHandlerStart, -1, 'Expected handleCancelCampaign in useCampaigns.js');
const sendHandlerBody = campaignHookSrc.slice(sendHandlerStart, cancelHandlerStart);
assert.ok(sendHandlerBody.includes('confirm('), 'handleSendCampaign should still confirm before sending');
assert.ok(
  !sendHandlerBody.includes('alert('),
  'handleSendCampaign should not fire duplicate blocking alert() alongside CampaignNoticeBanner'
);
console.log('PASS [1. Static Hygiene]: Single apiRequest fetch, passive-only poll timer, and no duplicate Send Now alert');

// ============================================================================
// 2. Transpile canonical frontend/* modules into os.tmpdir()
// ============================================================================
const esbuildPath = path.join(REPO_ROOT, 'node_modules', 'esbuild', 'lib', 'main.js');
const reactUrl = pathToFileURL(path.join(REPO_ROOT, 'node_modules', 'react', 'index.js')).href;
const reactDomServerUrl = pathToFileURL(
  path.join(REPO_ROOT, 'node_modules', 'react-dom', 'server.node.js')
).href;

const esbuild = await import(pathToFileURL(esbuildPath).href);
const React = (await import(reactUrl)).default;
const ReactDOMServer = (await import(reactDomServerUrl)).default;

const canonicalEntry = path.join(
  os.tmpdir(),
  `.tmp_mailco_step3_entry_${process.pid}_${Date.now()}.jsx`
);
const compiledOut = path.join(os.tmpdir(), `.tmp_mailco_step3_bundle_${process.pid}_${Date.now()}.mjs`);
fs.writeFileSync(
  canonicalEntry,
  [
    `export { normalizeTimezoneId, isValidTimezoneId, resolveScheduledDateTime, formatCampaignSchedule } from ${JSON.stringify(path.join(FRONTEND_DIR, 'utils', 'dateTime.js'))};`,
    `export { getCampaignStatusMeta, getRecipientDeliveryMeta, buildCampaignSnapshotMap, shouldRefreshEmailsOnCampaignUpdate } from ${JSON.stringify(path.join(FRONTEND_DIR, 'utils', 'campaignStatus.js'))};`,
    `export { createCampaignRefreshController, executeCancelCampaignAction } from ${JSON.stringify(path.join(FRONTEND_DIR, 'services', 'campaignRefresh.js'))};`,
    `export { CampaignCreationPage } from ${JSON.stringify(path.join(FRONTEND_DIR, 'pages', 'CampaignCreationPage.jsx'))};`,
    `export { CampaignsPage } from ${JSON.stringify(path.join(FRONTEND_DIR, 'pages', 'CampaignsPage.jsx'))};`,
    `export { CampaignDetailView } from ${JSON.stringify(path.join(FRONTEND_DIR, 'pages', 'CampaignDetailPage.jsx'))};`,
  ].join('\n'),
  'utf8'
);

let feModule;
try {
  await esbuild.build({
    entryPoints: [canonicalEntry],
    outfile: compiledOut,
    bundle: true,
    format: 'esm',
    platform: 'node',
    nodePaths: [path.join(REPO_ROOT, 'node_modules')],
    define: {
      'import.meta.env.VITE_API_BASE_URL': '"/api"',
    },
    plugins: [
      {
        name: 'pin-workspace-react-singleton',
        setup(build) {
          build.onResolve({ filter: /^react$/ }, () => ({ path: reactUrl, external: true }));
          build.onResolve({ filter: /^react-dom$/ }, () => ({
            path: pathToFileURL(path.join(REPO_ROOT, 'node_modules', 'react-dom', 'index.js')).href,
            external: true,
          }));
        },
      },
    ],
  });

  feModule = await import(pathToFileURL(compiledOut).href);
} finally {
  fs.rmSync(canonicalEntry, { force: true });
  fs.rmSync(compiledOut, { force: true });
}
assert.equal(fs.existsSync(canonicalEntry), false, 'Temporary canonical entry must be cleaned up');
assert.equal(fs.existsSync(compiledOut), false, 'Temporary bundle must be cleaned up');

const {
  normalizeTimezoneId,
  isValidTimezoneId,
  resolveScheduledDateTime,
  formatCampaignSchedule,
  getCampaignStatusMeta,
  getRecipientDeliveryMeta,
  buildCampaignSnapshotMap,
  shouldRefreshEmailsOnCampaignUpdate,
  createCampaignRefreshController,
  executeCancelCampaignAction,
  CampaignCreationPage,
  CampaignsPage,
  CampaignDetailView,
} = feModule;

assert.equal(typeof getCampaignStatusMeta, 'function', 'Expected canonical getCampaignStatusMeta export');

// ============================================================================
// 3. Date/Time, Timezone & DST Validation + API Payload Correctness
// ============================================================================
const fixedNowMs = Date.UTC(2026, 10, 28, 12, 0, 0); // 2026-11-28T12:00:00Z

const validKolkata = resolveScheduledDateTime('2026-12-01', '09:30', 'Asia/Kolkata', fixedNowMs);
assert.equal(validKolkata.valid, true);
assert.equal(validKolkata.scheduledAt, '2026-12-01T09:30:00+05:30');
assert.equal(validKolkata.scheduledTimezone, 'Asia/Kolkata');
assert.equal(validKolkata.utcIso, '2026-12-01T04:00:00Z');

assert.equal(normalizeTimezoneId('Asia/Calcutta'), 'Asia/Kolkata');
const validCalcutta = resolveScheduledDateTime('2026-12-01', '09:30', 'Asia/Calcutta', fixedNowMs);
assert.equal(validCalcutta.valid, true);
assert.equal(validCalcutta.scheduledTimezone, 'Asia/Kolkata');
assert.equal(validCalcutta.scheduledAt, '2026-12-01T09:30:00+05:30');

const validUtc = resolveScheduledDateTime('2026-12-01', '14:15', 'UTC', fixedNowMs);
assert.equal(validUtc.valid, true);
assert.equal(validUtc.scheduledAt, '2026-12-01T14:15:00Z');

const validNyWinter = resolveScheduledDateTime('2026-12-15', '10:00', 'America/New_York', fixedNowMs);
assert.equal(validNyWinter.valid, true);
assert.equal(validNyWinter.scheduledAt, '2026-12-15T10:00:00-05:00');

const validNySummer = resolveScheduledDateTime('2027-07-15', '10:00', 'America/New_York', fixedNowMs);
assert.equal(validNySummer.valid, true);
assert.equal(validNySummer.scheduledAt, '2027-07-15T10:00:00-04:00');

// DST fall-back repeated hour resolves deterministically to first occurrence (-04:00)
const dstFallback = resolveScheduledDateTime('2027-11-07', '01:30', 'America/New_York', fixedNowMs);
assert.equal(dstFallback.valid, true);
assert.equal(dstFallback.scheduledAt, '2027-11-07T01:30:00-04:00');
assert.equal(dstFallback.utcIso, '2027-11-07T05:30:00Z');

// DST spring-forward gap rejected
const dstGapRes = resolveScheduledDateTime('2027-03-14', '02:30', 'America/New_York', fixedNowMs);
assert.equal(dstGapRes.valid, false);
assert.match(dstGapRes.error, /daylight-saving/i);

// Past, exact-now, invalid calendar date, and invalid timezone rejected
assert.equal(resolveScheduledDateTime('2026-11-28', '11:59', 'UTC', fixedNowMs).valid, false);
assert.equal(resolveScheduledDateTime('2026-11-28', '12:00', 'UTC', fixedNowMs).valid, false);
assert.equal(resolveScheduledDateTime('2027-02-31', '10:00', 'UTC', fixedNowMs).valid, false);
assert.equal(isValidTimezoneId('Mars/Olympus'), false);
assert.equal(isValidTimezoneId('../etc/passwd'), false);
assert.equal(resolveScheduledDateTime('2027-05-01', '10:00', 'Mars/Olympus', fixedNowMs).valid, false);
console.log('PASS [2. Timezone & DST Validation]: Offset formatting, DST gap/fall-back, past/invalid dates, and IANA checks verified');

// ============================================================================
// 4. CampaignCreationPage SSR Rendering: Draft, Send Now, Schedule Mode, Validation & Loading States
// ============================================================================
const creationDraftHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(CampaignCreationPage, {
    onCreateCampaign: async () => {},
    onCancel: () => {},
    resume: { name: 'Candidate_Resume.pdf', size: '120 KB' },
    isSubmitting: false,
  })
);
assert.ok(creationDraftHtml.includes('Save as Draft'));
assert.ok(creationDraftHtml.includes('Send Now'));
assert.ok(creationDraftHtml.includes('Schedule for Later'));
assert.ok(creationDraftHtml.includes('>Create Draft</button>'));

const creationScheduleValidHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(CampaignCreationPage, {
    onCreateCampaign: async () => {},
    onCancel: () => {},
    resume: { name: 'Candidate_Resume.pdf', size: '120 KB' },
    isSubmitting: false,
    initialDeliveryMode: 'schedule',
    initialScheduleDate: '2028-12-01',
    initialScheduleTime: '09:30',
    initialScheduledTimezone: 'Asia/Kolkata',
  })
);
for (const expectedScheduleUi of [
  'Scheduled Date',
  'type="date"',
  'value="2028-12-01"',
  'Scheduled Time',
  'type="time"',
  'value="09:30"',
  'Timezone',
  'Review Before Scheduling',
  'Asia/Kolkata',
  '2028-12-01T04:00:00Z',
  '>Schedule Campaign</button>',
]) {
  assert.ok(
    creationScheduleValidHtml.includes(expectedScheduleUi),
    `Schedule mode missing UI element: ${expectedScheduleUi}`
  );
}

const creationSchedulePastHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(CampaignCreationPage, {
    onCreateCampaign: async () => {},
    onCancel: () => {},
    resume: null,
    isSubmitting: false,
    initialDeliveryMode: 'schedule',
    initialScheduleDate: '2020-01-01',
    initialScheduleTime: '09:30',
    initialScheduledTimezone: 'UTC',
  })
);
assert.ok(creationSchedulePastHtml.includes('Scheduled date and time must be in the future.'));
assert.ok(!creationSchedulePastHtml.includes('Review Before Scheduling'));
assert.match(creationSchedulePastHtml, /<button[^>]*disabled=""[^>]*>Schedule Campaign<\/button>/);

const creationScheduleSubmittingHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(CampaignCreationPage, {
    onCreateCampaign: async () => {},
    onCancel: () => {},
    resume: null,
    isSubmitting: true,
    initialDeliveryMode: 'schedule',
    initialScheduleDate: '2028-12-01',
    initialScheduleTime: '09:30',
    initialScheduledTimezone: 'UTC',
  })
);
assert.match(creationScheduleSubmittingHtml, /<button[^>]*disabled=""[^>]*>Scheduling\.\.\.<\/button>/);
assert.match(creationScheduleSubmittingHtml, /<button[^>]*disabled=""[^>]*>Cancel<\/button>/);
console.log('PASS [3. Creation Schedule UI & Loading]: Schedule inputs, Review card, past-date error banner, and Scheduling... loading state verified');

// ============================================================================
// 5. CampaignsPage Dashboard Rendering + Cross-Card Global Loading Consistency
// ============================================================================
const sampleCampaigns = [
  {
    id: 101,
    name: 'Draft Outreach',
    status: 'draft',
    attachResume: false,
    createdAt: '2026-11-28T10:00:00Z',
    recipients: [{ email: 'a@draft.io' }],
    stats: { total: 1, sent: 0, failed: 0, opened: 0, replied: 0 },
  },
  {
    id: 102,
    name: 'Bangalore Scheduled Outreach',
    status: 'scheduled',
    sendMode: 'scheduled',
    scheduledAt: '2026-12-01T04:00:00Z',
    scheduledTimezone: 'Asia/Kolkata',
    attachResume: true,
    createdAt: '2026-11-28T10:05:00Z',
    recipients: [
      { email: 'sarah@stripe.com', name: 'Sarah Jones', company: 'Stripe', position: 'SWE Intern' },
      { email: 'alex@vercel.com', name: 'Alex', company: 'Vercel', position: 'Frontend Intern' },
    ],
    stats: { total: 2, sent: 0, failed: 0, opened: 0, replied: 0 },
  },
  {
    id: 103,
    name: 'Active Sending Campaign',
    status: 'sending',
    cancelRequested: false,
    createdAt: '2026-11-28T10:10:00Z',
    recipients: [{ email: 'r1@send.io' }, { email: 'r2@send.io' }],
    stats: { total: 2, sent: 1, failed: 0, opened: 0, replied: 0 },
  },
  {
    id: 104,
    name: 'Stopping Sending Campaign',
    status: 'sending',
    cancelRequested: true,
    createdAt: '2026-11-28T10:12:00Z',
    recipients: [{ email: 'r1@stop.io' }, { email: 'r2@stop.io' }],
    stats: { total: 2, sent: 1, failed: 0, opened: 0, replied: 0 },
  },
  {
    id: 105,
    name: 'Completed Outreach',
    status: 'completed',
    partialFailure: false,
    attachResume: true,
    createdAt: '2026-11-28T09:00:00Z',
    recipients: [{ email: 'ok@done.io' }],
    stats: { total: 1, sent: 1, failed: 0, opened: 1, replied: 0 },
  },
  {
    id: 106,
    name: 'Misfired Failed Campaign',
    status: 'failed',
    lastError:
      'Scheduled campaign misfired: overdue by 5000s, which exceeds SCHEDULE_MISFIRE_GRACE_SECONDS (3600s).',
    createdAt: '2026-11-28T08:00:00Z',
    recipients: [{ email: 'fail@miss.io' }],
    stats: { total: 1, sent: 0, failed: 0, opened: 0, replied: 0 },
  },
  {
    id: 107,
    name: 'Cancelled Scheduled Campaign',
    status: 'cancelled',
    cancelledAt: '2026-11-28T11:00:00Z',
    scheduledAt: '2026-12-05T04:00:00Z',
    scheduledTimezone: 'Asia/Kolkata',
    createdAt: '2026-11-28T08:30:00Z',
    recipients: [{ email: 'c@can.io' }],
    stats: { total: 1, sent: 0, failed: 0, opened: 0, replied: 0 },
  },
];

const dashboardIdleHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(CampaignsPage, {
    campaigns: sampleCampaigns,
    campaignsLoading: false,
    resume: { name: 'Resume.pdf', size: '100 KB' },
    campaignNotice: null,
    onDismissNotice: () => {},
    actionCampaignId: null,
    actionType: null,
    onRefresh: () => {},
    onNewCampaign: () => {},
    onSelectCampaign: () => {},
    onSendCampaign: () => {},
    onCancelCampaign: () => {},
  })
);
for (const expectedText of [
  'Draft',
  'Scheduled',
  'Sending',
  'Sending (Stopping...)',
  'Completed',
  'Failed',
  'Cancelled',
  'Bangalore Scheduled Outreach',
  'Dec 1, 2026',
  '9:30 AM',
  'Asia/Kolkata',
  '2 recipients',
  'Send Campaign',
  'Cancel Schedule',
  'Stop Sending',
  'Scheduled campaign misfired',
]) {
  assert.ok(dashboardIdleHtml.includes(expectedText), `Dashboard missing: ${expectedText}`);
}

const dashboardBusyHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(CampaignsPage, {
    campaigns: sampleCampaigns.slice(0, 3),
    campaignsLoading: false,
    resume: null,
    campaignNotice: null,
    onDismissNotice: () => {},
    actionCampaignId: 102,
    actionType: 'cancelling',
    onRefresh: () => {},
    onNewCampaign: () => {},
    onSelectCampaign: () => {},
    onSendCampaign: () => {},
    onCancelCampaign: () => {},
  })
);
assert.match(dashboardBusyHtml, /<button[^>]*disabled=""[^>]*>Cancelling\.\.\.<\/button>/);
assert.match(dashboardBusyHtml, /<button[^>]*disabled=""[^>]*>Send Campaign<\/button>/);
assert.match(dashboardBusyHtml, /<button[^>]*disabled=""[^>]*>Stop Sending<\/button>/);
console.log('PASS [4. Dashboard & Global Loading]: All 6 statuses + global cross-card disabled state verified');

// ============================================================================
// 6. CampaignDetailView & Recipient Statuses (Failed -> "Not Sent", never "Pending")
// ============================================================================
assert.equal(getRecipientDeliveryMeta({ status: 'sent' }, 'failed').label, 'Sent');
assert.equal(getRecipientDeliveryMeta({ status: 'failed' }, 'failed').label, 'Failed');
assert.equal(getRecipientDeliveryMeta(undefined, 'failed').label, 'Not Sent');
assert.equal(getRecipientDeliveryMeta(undefined, 'cancelled').label, 'Not Sent (Cancelled)');
assert.equal(getRecipientDeliveryMeta(undefined, 'scheduled').label, 'Pending');
assert.equal(getRecipientDeliveryMeta(undefined, 'sending').label, 'Pending');
assert.equal(getRecipientDeliveryMeta(undefined, 'draft').label, 'Pending');

const detailFailedHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(CampaignDetailView, {
    campaign: {
      id: 301,
      name: 'Interrupted Then Failed Campaign',
      status: 'failed',
      lastError: 'Campaign execution was interrupted before completion.',
      recipients: [
        { email: 'sent1@corp.com', name: 'Sent One' },
        { email: 'fail2@corp.com', name: 'Fail Two' },
        { email: 'unsent3@corp.com', name: 'Unsent Three' },
      ],
      emails: [
        { recipient: 'sent1@corp.com', status: 'sent' },
        { recipient: 'fail2@corp.com', status: 'failed', error: 'SMTP 550' },
      ],
      stats: { total: 3, sent: 1, failed: 1, opened: 0, replied: 0 },
    },
    resume: null,
    campaignNotice: null,
    onDismissNotice: () => {},
    actionCampaignId: 301,
    actionType: 'deleting',
    onBack: () => {},
    onRefresh: () => {},
    onSendCampaign: () => {},
    onCancelCampaign: () => {},
    onDeleteCampaign: () => {},
  })
);
assert.ok(detailFailedHtml.includes('>Sent</span>'));
assert.ok(detailFailedHtml.includes('>Failed</span>'));
assert.ok(detailFailedHtml.includes('>Not Sent</span>'));
assert.ok(
  !detailFailedHtml.includes('>Pending</span>'),
  'Failed campaign must NEVER render Pending for unsent recipients!'
);
assert.ok(detailFailedHtml.includes('Deleting...'));
console.log('PASS [5. Failed Recipient Status]: Failed campaigns display Sent / Failed / Not Sent (never Pending)');

// ============================================================================
// 7. Campaign Refresh Race Regression (Real createCampaignRefreshController)
// ============================================================================
{
  let fetchCallCount = 0;
  const resolvers = [];
  const appliedSnapshots = [];
  const loadingEvents = [];
  let mounted = true;

  const controller = createCampaignRefreshController({
    fetchCampaigns: () => {
      fetchCallCount += 1;
      const callNum = fetchCallCount;
      return new Promise((resolve) => {
        resolvers.push({ callNum, resolve });
      });
    },
    onApply: (data) => appliedSnapshots.push(data),
    onLoadingChange: (flag) => loadingEvents.push(flag),
    isMounted: () => mounted,
  });

  const poll1 = controller.refresh({ silent: true, force: false });
  const poll2 = controller.refresh({ silent: true, force: false });
  assert.equal(fetchCallCount, 1, 'Overlapping passive poll must not trigger duplicate GET');
  assert.equal(controller.isInFlight(), true);

  controller.invalidate();
  const postMutationRefresh1 = controller.refresh({ silent: true, force: true });
  const postMutationRefresh2 = controller.refresh({ silent: true, force: true });
  assert.equal(fetchCallCount, 1, 'Queued refresh must wait for in-flight GET #1 before firing GET #2');

  resolvers[0].resolve([{ id: 102, status: 'scheduled' }]);
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(appliedSnapshots.length, 0, 'Stale Poll #1 response must NEVER overwrite post-mutation state!');
  assert.equal(fetchCallCount, 2, 'Controller must automatically fire exactly 1 queued post-mutation GET #2');

  resolvers[1].resolve([{ id: 102, status: 'cancelled' }]);
  await Promise.all([poll1, poll2, postMutationRefresh1, postMutationRefresh2]);

  assert.equal(appliedSnapshots.length, 1);
  assert.deepEqual(appliedSnapshots[0], [{ id: 102, status: 'cancelled' }]);
  assert.equal(controller.isInFlight(), false);
  assert.deepEqual(loadingEvents, [], 'Silent refreshes must not toggle full-page loading spinner');

  const unmountRun = controller.refresh({ silent: false, force: true });
  assert.equal(fetchCallCount, 3);
  mounted = false;
  resolvers[2].resolve([{ id: 999, status: 'draft' }]);
  await unmountRun;
  assert.equal(appliedSnapshots.length, 1, 'Unmounted controller must not apply state updates');
}
console.log('PASS [6. Refresh Race Regression]: Stale poll discarded, queued forced refresh coalesced & applied, unmount guarded');

// ============================================================================
// 8. Sent Folder Auto-Refresh Transition Detector (Real shouldRefreshEmailsOnCampaignUpdate)
// ============================================================================
{
  const initialCampaigns = [
    { id: 10, status: 'scheduled', stats: { sent: 0 } },
    { id: 11, status: 'completed', stats: { sent: 3 } },
  ];
  assert.equal(shouldRefreshEmailsOnCampaignUpdate(null, initialCampaigns), false);
  let snap = buildCampaignSnapshotMap(initialCampaigns);

  assert.equal(shouldRefreshEmailsOnCampaignUpdate(snap, initialCampaigns), false);

  const sendingZero = [
    { id: 10, status: 'sending', stats: { sent: 0 } },
    { id: 11, status: 'completed', stats: { sent: 3 } },
  ];
  assert.equal(shouldRefreshEmailsOnCampaignUpdate(snap, sendingZero), false);
  snap = buildCampaignSnapshotMap(sendingZero);

  const completedNow = [
    { id: 10, status: 'completed', stats: { sent: 2 } },
    { id: 11, status: 'completed', stats: { sent: 3 } },
  ];
  assert.equal(shouldRefreshEmailsOnCampaignUpdate(snap, completedNow), true);
  snap = buildCampaignSnapshotMap(completedNow);

  assert.equal(shouldRefreshEmailsOnCampaignUpdate(snap, completedNow), false);

  const snap2 = buildCampaignSnapshotMap([{ id: 20, status: 'scheduled', stats: { sent: 0 } }]);
  assert.equal(
    shouldRefreshEmailsOnCampaignUpdate(snap2, [{ id: 20, status: 'failed', stats: { sent: 0 } }]),
    false
  );

  const snap3 = buildCampaignSnapshotMap([{ id: 30, status: 'sending', stats: { sent: 0 } }]);
  assert.equal(
    shouldRefreshEmailsOnCampaignUpdate(snap3, [{ id: 30, status: 'cancelled', stats: { sent: 1 } }]),
    true
  );
}
console.log('PASS [7. Sent Folder Sync Trigger]: Triggers once on scheduled completion/delivery without per-poll spam');

// ============================================================================
// 9. Real Production Cancellation Action (executeCancelCampaignAction)
// ============================================================================
{
  let campaignsState = [
    { id: 701, name: 'Q4 Scheduled', status: 'scheduled', stats: { total: 2, sent: 0, failed: 0 } },
  ];
  let actionState = { id: null, type: null };
  let noticeState = null;
  let invalidations = 0;
  let forcedRefreshes = 0;
  let networkCalls = 0;

  const baseDeps = {
    invalidateRefresh: () => {
      invalidations += 1;
    },
    applyCampaignUpdate: (updated) => {
      campaignsState = campaignsState.map((c) => (c.id === updated.id ? updated : c));
    },
    setAction: (act) => {
      actionState = act;
    },
    setNotice: (n) => {
      noticeState = n;
    },
    refreshCampaigns: async (opts) => {
      if (opts?.force) forcedRefreshes += 1;
    },
  };

  const resDeclined = await executeCancelCampaignAction({
    ...baseDeps,
    campaign: campaignsState[0],
    currentActionType: null,
    confirmFn: () => false,
    requestFn: async () => {
      networkCalls += 1;
    },
  });
  assert.equal(resDeclined.declined, true);
  assert.equal(networkCalls, 0);
  assert.equal(campaignsState[0].status, 'scheduled');

  let observedActionDuringAwait = null;
  let observedStatusDuringAwait = null;
  await executeCancelCampaignAction({
    ...baseDeps,
    campaign: campaignsState[0],
    currentActionType: null,
    confirmFn: () => true,
    requestFn: async (endpoint, opts) => {
      networkCalls += 1;
      assert.equal(endpoint, '/campaigns/701/cancel');
      assert.equal(opts.method, 'POST');
      observedActionDuringAwait = { ...actionState };
      observedStatusDuringAwait = campaignsState[0].status;
      return {
        success: true,
        status: 'cancelled',
        cancelRequested: false,
        campaign: { ...campaignsState[0], status: 'cancelled', cancelledAt: '2026-12-01T00:00:00Z' },
      };
    },
  });
  assert.deepEqual(observedActionDuringAwait, { id: 701, type: 'cancelling' });
  assert.equal(observedStatusDuringAwait, 'scheduled', 'Must never show cancelled before backend responds');
  assert.equal(campaignsState[0].status, 'cancelled');
  assert.equal(noticeState.type, 'success');
  assert.deepEqual(actionState, { id: null, type: null });
  assert.equal(invalidations, 1);
  assert.equal(forcedRefreshes, 1);

  campaignsState = [{ id: 702, name: 'Live Send', status: 'sending', cancelRequested: false }];
  await executeCancelCampaignAction({
    ...baseDeps,
    campaign: campaignsState[0],
    currentActionType: null,
    confirmFn: () => true,
    requestFn: async () => ({
      success: true,
      status: 'sending',
      cancelRequested: true,
      message: 'Cancellation requested; campaign will stop before sending the next recipient.',
      campaign: { id: 702, name: 'Live Send', status: 'sending', cancelRequested: true },
    }),
  });
  assert.equal(campaignsState[0].status, 'sending');
  assert.equal(campaignsState[0].cancelRequested, true);
  assert.equal(noticeState.type, 'info');
  assert.match(noticeState.message, /stop before sending the next recipient/i);

  campaignsState = [{ id: 703, name: 'Just Finished', status: 'scheduled' }];
  await executeCancelCampaignAction({
    ...baseDeps,
    campaign: campaignsState[0],
    currentActionType: null,
    confirmFn: () => true,
    requestFn: async () => {
      const err = new Error('Campaign is already completed and cannot be cancelled');
      err.status = 409;
      throw err;
    },
  });
  assert.equal(campaignsState[0].status, 'scheduled', 'Must not mark cancelled on 409');
  assert.equal(noticeState.type, 'error');
  assert.match(noticeState.message, /already completed/i);

  await executeCancelCampaignAction({
    ...baseDeps,
    campaign: { id: 704, name: 'Deleted Elsewhere', status: 'scheduled' },
    currentActionType: null,
    confirmFn: () => true,
    requestFn: async () => {
      const err = new Error('Campaign not found');
      err.status = 404;
      throw err;
    },
  });
  assert.equal(noticeState.type, 'error');
  assert.match(noticeState.message, /not found/i);
  assert.deepEqual(actionState, { id: null, type: null });
}
console.log('PASS [8. Real executeCancelCampaignAction]: Declined confirm, loading state, cooperative stop, 404, and 409 verified');

// ============================================================================
// 10. End-to-End Frontend Payload -> Real Flask Backend Contract Round-Trip
//     (Isolated in tempfile, CSRF-authenticated, SMTP mocked, scheduler disabled)
// ============================================================================
const frontendGeneratedSchedule = resolveScheduledDateTime(
  '2027-12-01',
  '09:30',
  'Asia/Kolkata',
  Date.now()
);
assert.equal(frontendGeneratedSchedule.valid, true);

const pyBridgeScript = `
import json, os, sys, tempfile
from unittest.mock import patch

os.environ["DISABLE_SCHEDULER"] = "1"
repo_root = ${JSON.stringify(REPO_ROOT)}
sys.path.insert(0, repo_root)

import app as mailco_app
from backend import config as backend_config
from backend.campaigns import sender as campaign_sender

client = mailco_app.app.test_client()
client.environ_base["HTTP_HOST"] = "localhost:5001"
fe_sched = json.loads(${JSON.stringify(JSON.stringify(frontendGeneratedSchedule))})

with tempfile.TemporaryDirectory() as tmpdir:
    temp_campaigns = os.path.join(tmpdir, "campaigns.json")
    temp_emails = os.path.join(tmpdir, "emails.json")
    temp_template = os.path.join(tmpdir, "email_template.txt")
    with open(temp_template, "w", encoding="utf-8") as tf:
        tf.write("Subject: Hello {{ name }}\\n\\nBody for {{ company }}")

    with patch.object(backend_config, "CAMPAIGNS_FILE", temp_campaigns), \\
         patch.object(backend_config, "EMAILS_FILE", temp_emails), \\
         patch.object(backend_config, "EMAIL_TEMPLATE_FILE", temp_template), \\
         patch.object(backend_config, "SENDER_EMAIL", "sender@gmail.com"), \\
         patch.object(backend_config, "APP_PASSWORD", "abcd efgh ijkl mnop"), \\
         patch.object(backend_config, "TESTING", True), \\
         patch("time.sleep", return_value=None):

        sess = client.get("/api/session", headers={"Origin": "http://localhost:3000"})
        assert sess.status_code == 200, sess.get_json()
        headers = {
            "Origin": "http://localhost:3000",
            "X-MailCo-Token": sess.get_json()["token"],
        }

        r_sched = client.post("/api/campaigns", headers=headers, json={
            "name": "FE Scheduled Campaign",
            "recipients": [{"email": "hr@stripe.com", "name": "Sarah", "company": "Stripe", "position": "Intern", "industry": "", "location": ""}],
            "attachResume": False,
            "scheduledAt": fe_sched["scheduledAt"],
            "scheduledTimezone": fe_sched["scheduledTimezone"],
        })
        assert r_sched.status_code == 201, r_sched.get_json()
        sched_data = r_sched.get_json()
        assert sched_data["status"] == "scheduled"
        assert sched_data["scheduledAt"] == "2027-12-01T04:00:00Z"
        assert sched_data["scheduledTimezone"] == "Asia/Kolkata"

        r_can = client.post(f"/api/campaigns/{sched_data['id']}/cancel", headers=headers)
        assert r_can.status_code == 200
        can_data = r_can.get_json()
        assert can_data["status"] == "cancelled"

        assert client.post(f"/api/campaigns/{sched_data['id']}/cancel", headers=headers).status_code == 409
        assert client.post("/api/campaigns/999999999/cancel", headers=headers).status_code == 404

        r_draft = client.post("/api/campaigns", headers=headers, json={
            "name": "FE Draft Campaign",
            "recipients": [{"email": "dev@vercel.com", "name": "Dev", "company": "Vercel", "position": "", "industry": "", "location": ""}],
            "attachResume": False,
        })
        assert r_draft.status_code == 201 and r_draft.get_json()["status"] == "draft"
        draft_id = r_draft.get_json()["id"]

        with patch.object(campaign_sender, "send_email_smtp", return_value=None):
            r_send = client.post(f"/api/campaigns/{draft_id}/send", headers=headers)
            assert r_send.status_code == 200 and r_send.get_json()["campaign"]["status"] == "completed"

        r_emails = client.get("/api/emails?folder=all")
        assert r_emails.status_code == 200
        sent_items = [e for e in r_emails.get_json() if e.get("folder") == "sent"]
        assert len(sent_items) == 1 and sent_items[0]["email"] == "dev@vercel.com"

        print(json.dumps({"scheduledCreated": sched_data}))
`;

const pyOut = execFileSync('python', ['-B', '-c', pyBridgeScript], {
  cwd: REPO_ROOT,
  encoding: 'utf8',
}).trim();
const bridgeJson = JSON.parse(pyOut);

const roundTripFormatted = formatCampaignSchedule(
  bridgeJson.scheduledCreated.scheduledAt,
  bridgeJson.scheduledCreated.scheduledTimezone
);
assert.equal(roundTripFormatted.dateLabel, 'Dec 1, 2027');
assert.equal(roundTripFormatted.timeLabel, '9:30 AM');
assert.equal(roundTripFormatted.timezoneLabel, 'Asia/Kolkata');
console.log('PASS [9. FE <-> Flask Round-Trip]: Schedule payload, cancel 200/404/409, Send Now, and local /emails?folder=all verified');

console.log('\nALL SCHEDULED CAMPAIGNS FRONTEND & INTEGRATION TESTS PASSED!');
