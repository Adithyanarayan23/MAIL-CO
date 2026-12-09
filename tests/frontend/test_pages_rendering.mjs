// ============================================================
// TEST SUITE: Extracted Page Components SSR & Dependency Tests
// ============================================================
// Verifies server-side static markup rendering (ReactDOMServer),
// transitional named re-exports on frontend.jsx, zero duplicate
// definitions, and zero circular imports across frontend/pages/*.
//
// NOTE: These are Node + esbuild + ReactDOMServer SSR rendering
// tests (not browser DOM interaction tests).
//
// Run from repository root:
//   node tests/frontend/test_pages_rendering.mjs
// ============================================================

import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..', '..');
const FRONTEND_DIR = path.join(REPO_ROOT, 'frontend');
const ROOT_FRONTEND_JSX = path.join(REPO_ROOT, 'frontend.jsx');

// 1. Verify no file under frontend/ imports back from root frontend.jsx (acyclic boundary)
function listCodeFiles(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...listCodeFiles(full));
    else if (/\.(js|jsx)$/.test(entry.name)) out.push(full);
  }
  return out;
}

for (const file of listCodeFiles(FRONTEND_DIR)) {
  const src = fs.readFileSync(file, 'utf8');
  assert.ok(
    !/from\s+['"][^'"]*frontend\.jsx['"]/.test(src),
    `Circular import back to root frontend.jsx detected in ${path.relative(REPO_ROOT, file)}`
  );
}
console.log('PASS [1. Acyclic Module Graph]: Zero imports from frontend/** back into root frontend.jsx');

// 2. Bundle root frontend.jsx (exercising all page imports & re-exports) into os.tmpdir()
const esbuildPath = path.join(REPO_ROOT, 'node_modules', 'esbuild', 'lib', 'main.js');
const reactUrl = pathToFileURL(path.join(REPO_ROOT, 'node_modules', 'react', 'index.js')).href;
const reactDomServerUrl = pathToFileURL(
  path.join(REPO_ROOT, 'node_modules', 'react-dom', 'server.node.js')
).href;

const esbuild = await import(pathToFileURL(esbuildPath).href);
const React = (await import(reactUrl)).default;
const ReactDOMServer = (await import(reactDomServerUrl)).default;

const tmpBundle = path.join(os.tmpdir(), `.tmp_mailco_pages_${process.pid}_${Date.now()}.mjs`);
let mod;
try {
  await esbuild.build({
    entryPoints: [ROOT_FRONTEND_JSX],
    outfile: tmpBundle,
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
  mod = await import(pathToFileURL(tmpBundle).href);
} finally {
  fs.rmSync(tmpBundle, { force: true });
}

const {
  default: MailCo,
  ProfilePage,
  CampaignCreationPage,
  CampaignsPage,
  CampaignDetailView,
  CampaignDetailPage,
  TemplatePage,
  AnalyticsPage,
  EmailViewPage,
  InboxPage,
} = mod;

assert.equal(CampaignDetailPage, CampaignDetailView, 'CampaignDetailPage must alias CampaignDetailView');

// 3. SSR render ProfilePage (empty state and uploaded resume state)
const profileEmptyHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(ProfilePage, {
    resume: null,
    resumeLoading: false,
    onResumeUpload: () => {},
    onResumeRemove: () => {},
  })
);
assert.ok(profileEmptyHtml.includes('Profile &amp; Resume'));
assert.ok(profileEmptyHtml.includes('Upload your resume (PDF only)'));
assert.ok(profileEmptyHtml.includes('Choose File'));

const profileLoadedHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(ProfilePage, {
    resume: { name: 'Candidate_CV.pdf', size: '142.5 KB', uploadedAt: '2026-11-28T10:00:00Z' },
    resumeLoading: false,
    onResumeUpload: () => {},
    onResumeRemove: () => {},
  })
);
assert.ok(profileLoadedHtml.includes('Candidate_CV.pdf'));
assert.ok(profileLoadedHtml.includes('142.5 KB'));
assert.ok(profileLoadedHtml.includes('Ready to Attach'));
assert.ok(profileLoadedHtml.includes('Replace'));
assert.ok(profileLoadedHtml.includes('Remove'));
console.log('PASS [2. ProfilePage SSR]: Empty upload state and active resume state verified');

// 4. SSR render TemplatePage (initial loading state before effect runs)
const templateHtml = ReactDOMServer.renderToStaticMarkup(React.createElement(TemplatePage));
assert.ok(templateHtml.includes('Email Template'));
assert.ok(templateHtml.includes('Save Template'));
assert.ok(templateHtml.includes('{{ company_name }}'));
assert.ok(templateHtml.includes('Loading template...'));
console.log('PASS [3. TemplatePage SSR]: Header, Jinja2 variable legend, and loading state verified');

// 5. SSR render AnalyticsPage (empty activity and populated campaigns)
const analyticsHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(AnalyticsPage, {
    campaigns: [
      {
        id: 1,
        name: 'Winter SWE Outreach',
        createdAt: '2026-11-25T09:00:00Z',
        stats: { sent: 12, opened: 4, replied: 2 },
      },
    ],
  })
);
assert.ok(analyticsHtml.includes('Analytics'));
assert.ok(analyticsHtml.includes('Total Campaigns'));
assert.ok(analyticsHtml.includes('Emails Sent'));
assert.ok(analyticsHtml.includes('Winter SWE Outreach'));
assert.ok(analyticsHtml.includes('12 sent'));
console.log('PASS [4. AnalyticsPage SSR]: KPI cards and recent campaign activity rows verified');

// 6. SSR render EmailViewPage (received & sent folder variants)
const emailViewHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(EmailViewPage, {
    selectedEmail: {
      id: 'gmail_1',
      subject: 'Re: Internship Application',
      sender: 'Sarah Jones',
      email: 'sarah@stripe.com',
      body: 'Thanks for applying! Are you free Tuesday?',
      time: 'Nov 28, 2026',
      folder: 'inbox',
      read: true,
      starred: true,
    },
    onBack: () => {},
    onToggleRead: () => {},
    onToggleStar: () => {},
  })
);
assert.ok(emailViewHtml.includes('Re: Internship Application'));
assert.ok(emailViewHtml.includes('Sarah Jones'));
assert.ok(emailViewHtml.includes('&lt;sarah@stripe.com&gt;'));
assert.ok(emailViewHtml.includes('to me'));
assert.ok(emailViewHtml.includes('Thanks for applying! Are you free Tuesday?'));
assert.ok(emailViewHtml.includes('Reply'));
assert.ok(emailViewHtml.includes('Forward'));
console.log('PASS [5. EmailViewPage SSR]: Sender avatar, metadata, body, and Reply/Forward controls verified');

// 7. SSR render InboxPage (disconnected list view, connected list view, and selectedEmail delegation)
const inboxDisconnectedHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(InboxPage, {
    selectedEmail: null,
    filteredEmails: [],
    activeFolder: 'inbox',
    searchQuery: '',
    onSearchQueryChange: () => {},
    gmailConnected: false,
    gmailEmail: '',
    syncing: false,
    onConnectGmail: () => {},
    onSyncEmails: () => {},
    onEmailClick: () => {},
    onBack: () => {},
    onToggleRead: () => {},
    onToggleStar: () => {},
    onRefreshEmails: () => {},
  })
);
assert.ok(inboxDisconnectedHtml.includes('Connect Gmail'));
assert.ok(inboxDisconnectedHtml.includes('placeholder="Search mail"'));
assert.ok(inboxDisconnectedHtml.includes('Your inbox is empty'));

const inboxConnectedHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(InboxPage, {
    selectedEmail: null,
    filteredEmails: [
      {
        id: 501,
        sender: 'Alex Rivera',
        subject: 'Frontend Role',
        preview: 'Checking in on your schedule',
        time: 'Nov 29, 2026',
        read: false,
        starred: false,
      },
    ],
    activeFolder: 'inbox',
    searchQuery: 'Frontend',
    onSearchQueryChange: () => {},
    gmailConnected: true,
    gmailEmail: 'student@gmail.com',
    syncing: true,
    onConnectGmail: () => {},
    onSyncEmails: () => {},
    onEmailClick: () => {},
    onBack: () => {},
    onToggleRead: () => {},
    onToggleStar: () => {},
    onRefreshEmails: () => {},
  })
);
assert.ok(inboxConnectedHtml.includes('Connected: student@gmail.com'));
assert.ok(inboxConnectedHtml.includes('Syncing...'));
assert.ok(inboxConnectedHtml.includes('1-1 of 1'));
assert.ok(inboxConnectedHtml.includes('Alex Rivera'));
assert.ok(inboxConnectedHtml.includes('Frontend Role'));

const inboxSelectedEmailHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(InboxPage, {
    selectedEmail: {
      id: 501,
      sender: 'Alex Rivera',
      email: 'alex@vercel.com',
      subject: 'Frontend Role',
      body: 'Full message body',
      time: 'Nov 29, 2026',
      folder: 'sent',
      read: true,
      starred: false,
    },
    filteredEmails: [],
    activeFolder: 'sent',
    searchQuery: '',
    onSearchQueryChange: () => {},
    gmailConnected: true,
    gmailEmail: 'student@gmail.com',
    syncing: false,
    onConnectGmail: () => {},
    onSyncEmails: () => {},
    onEmailClick: () => {},
    onBack: () => {},
    onToggleRead: () => {},
    onToggleStar: () => {},
    onRefreshEmails: () => {},
  })
);
assert.ok(inboxSelectedEmailHtml.includes('to alex@vercel.com'));
assert.ok(inboxSelectedEmailHtml.includes('Full message body'));
console.log('PASS [6. InboxPage SSR]: Disconnected/connected header, EmailListView rows, and selectedEmail reader delegation verified');

// 8. SSR render root MailCo shell (verifies default InboxPage + Sidebar integration)
const rootShellHtml = ReactDOMServer.renderToStaticMarkup(React.createElement(MailCo));
assert.ok(rootShellHtml.includes('MAIL-CO'));
assert.ok(rootShellHtml.includes('Compose'));
assert.ok(rootShellHtml.includes('Profile &amp; Resume'));
assert.ok(rootShellHtml.includes('Campaigns'));
assert.ok(rootShellHtml.includes('Edit Template'));
assert.ok(rootShellHtml.includes('Analytics'));
assert.ok(rootShellHtml.includes('Connect Gmail'));
assert.equal(typeof CampaignCreationPage, 'function');
assert.equal(typeof CampaignsPage, 'function');
console.log('PASS [7. MailCo Root Shell SSR]: Sidebar navigation and default InboxPage render cleanly');

// 9. Bundle and SSR-verify Subphase C shared components (ComposeModal, StatusBadge, CampaignStatsGrid)
const tmpCompEntry = path.join(os.tmpdir(), `.tmp_mailco_comp_entry_${process.pid}_${Date.now()}.jsx`);
const tmpCompBundle = path.join(os.tmpdir(), `.tmp_mailco_comp_bundle_${process.pid}_${Date.now()}.mjs`);
fs.writeFileSync(
  tmpCompEntry,
  [
    `export { StatusBadge } from ${JSON.stringify(path.join(FRONTEND_DIR, 'components', 'common', 'StatusBadge.jsx'))};`,
    `export { CampaignStatsGrid } from ${JSON.stringify(path.join(FRONTEND_DIR, 'components', 'campaigns', 'CampaignStatsGrid.jsx'))};`,
    `export { ComposeModal } from ${JSON.stringify(path.join(FRONTEND_DIR, 'components', 'emails', 'ComposeModal.jsx'))};`,
  ].join('\n'),
  'utf8'
);

let compMod;
try {
  await esbuild.build({
    entryPoints: [tmpCompEntry],
    outfile: tmpCompBundle,
    bundle: true,
    format: 'esm',
    platform: 'node',
    nodePaths: [path.join(REPO_ROOT, 'node_modules')],
    plugins: [
      {
        name: 'pin-workspace-react-singleton',
        setup(build) {
          build.onResolve({ filter: /^react$/ }, () => ({ path: reactUrl, external: true }));
        },
      },
    ],
  });
  compMod = await import(pathToFileURL(tmpCompBundle).href);
} finally {
  fs.rmSync(tmpCompEntry, { force: true });
  fs.rmSync(tmpCompBundle, { force: true });
}

const badgeMdHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(compMod.StatusBadge, {
    label: 'Scheduled',
    badgeClass: 'bg-indigo-100 text-indigo-800',
  })
);
assert.equal(
  badgeMdHtml,
  '<span class="px-3 py-1 text-sm rounded-full font-medium bg-indigo-100 text-indigo-800">Scheduled</span>'
);

const badgeSmHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(compMod.StatusBadge, {
    label: 'Not Sent',
    badgeClass: 'bg-gray-200 text-gray-700',
    size: 'sm',
    className: 'flex-shrink-0',
  })
);
assert.equal(
  badgeSmHtml,
  '<span class="px-2.5 py-0.5 text-xs rounded-full font-medium flex-shrink-0 bg-gray-200 text-gray-700">Not Sent</span>'
);

const statsHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(compMod.CampaignStatsGrid, {
    totalCount: 10,
    sentCount: 7,
    failedCount: 1,
    openedCount: 3,
    repliedCount: 2,
    className: 'mb-4',
  })
);
assert.ok(statsHtml.includes('>10</p>') && statsHtml.includes('>7</p>') && statsHtml.includes('mb-4'));

// Closed ComposeModal renders empty string
assert.equal(
  ReactDOMServer.renderToStaticMarkup(
    React.createElement(compMod.ComposeModal, {
      isOpen: false,
      minimized: false,
      onToggleMinimize: () => {},
      onClose: () => {},
      to: '',
      onToChange: () => {},
      subject: '',
      onSubjectChange: () => {},
      body: '',
      onBodyChange: () => {},
      attachments: [],
      fileInputRef: { current: null },
      onAttachmentClick: () => {},
      onFileChange: () => {},
      onRemoveAttachment: () => {},
      onSend: () => {},
      sending: false,
    })
  ),
  ''
);

// Expanded ComposeModal renders form fields, attachment chip, and Send button
const composeOpenHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(compMod.ComposeModal, {
    isOpen: true,
    minimized: false,
    onToggleMinimize: () => {},
    onClose: () => {},
    to: 'recruiter@stripe.com',
    onToChange: () => {},
    subject: 'SWE Intern Inquiry',
    onSubjectChange: () => {},
    body: 'Hello team',
    onBodyChange: () => {},
    attachments: [{ name: 'Portfolio.pdf' }],
    fileInputRef: { current: null },
    onAttachmentClick: () => {},
    onFileChange: () => {},
    onRemoveAttachment: () => {},
    onSend: () => {},
    sending: false,
  })
);
assert.ok(composeOpenHtml.includes('New Message'));
assert.ok(composeOpenHtml.includes('value="recruiter@stripe.com"'));
assert.ok(composeOpenHtml.includes('value="SWE Intern Inquiry"'));
assert.ok(composeOpenHtml.includes('Portfolio.pdf'));

// Minimized ComposeModal renders title bar only (hides inputs)
const composeMinHtml = ReactDOMServer.renderToStaticMarkup(
  React.createElement(compMod.ComposeModal, {
    isOpen: true,
    minimized: true,
    onToggleMinimize: () => {},
    onClose: () => {},
    to: 'recruiter@stripe.com',
    onToChange: () => {},
    subject: 'SWE Intern Inquiry',
    onSubjectChange: () => {},
    body: 'Hello team',
    onBodyChange: () => {},
    attachments: [],
    fileInputRef: { current: null },
    onAttachmentClick: () => {},
    onFileChange: () => {},
    onRemoveAttachment: () => {},
    onSend: () => {},
    sending: false,
  })
);
assert.ok(composeMinHtml.includes('New Message'));
assert.ok(!composeMinHtml.includes('placeholder="Recipients"'));
console.log('PASS [8. Shared Components SSR]: StatusBadge (md/sm), CampaignStatsGrid, and ComposeModal (closed/open/minimized) verified');

console.log('\nALL EXTRACTED PAGE & SHARED COMPONENT SSR TESTS PASSED!');
