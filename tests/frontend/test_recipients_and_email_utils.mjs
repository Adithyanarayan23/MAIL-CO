// ============================================================
// TEST SUITE: Recipient & Email Utility Regression Tests
// ============================================================
// Migrated from scratch test_phase2_step2_fe.mjs and extended
// to directly test extracted recipientHelpers.js & emailHelpers.js.
//
// Run from repository root:
//   node tests/frontend/test_recipients_and_email_utils.mjs
// ============================================================

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  buildStructuredRecipients,
  getUniqueRecipientEmails,
  mergeUploadedRecipients,
} from '../../frontend/utils/recipientHelpers.js';
import {
  filterEmailsByFolderAndQuery,
  matchesEmailIdentifier,
} from '../../frontend/utils/emailHelpers.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..', '..');
const creationPageSrc = fs.readFileSync(
  path.join(REPO_ROOT, 'frontend', 'pages', 'CampaignCreationPage.jsx'),
  'utf8'
);
const appSrc = fs.readFileSync(path.join(REPO_ROOT, 'frontend', 'App.jsx'), 'utf8');

// 1. Verify recipientRecords state is preserved in CampaignCreationPage and legacy flattening map is absent
assert.ok(
  creationPageSrc.includes('const [recipientRecords, setRecipientRecords] = useState({});'),
  'recipientRecords state missing in CampaignCreationPage.jsx'
);
assert.ok(
  !creationPageSrc.includes('const recipientList = data.recipients.map(r =>') &&
    !appSrc.includes('const recipientList = data.recipients.map(r =>'),
  'Legacy flattening map must not reappear in CampaignCreationPage.jsx or frontend/App.jsx'
);

// 2. Manual + CSV recipient merge, case-insensitive deduplication, and non-destructive metadata backfilling
let recipients = 'manual1@foo.com\nSARAH.JONES@stripe.com\nmanual1@foo.com';
let recipientRecords = {};

const uploadedData = [
  {
    email: 'sarah.jones@stripe.com',
    name: 'Sarah Jones',
    company: 'Stripe',
    position: 'Backend Intern',
    industry: 'Fintech',
    location: 'SF',
  },
  {
    email: 'alex@openai.com',
    name: 'Alex Rivera',
    company: 'OpenAI',
    position: 'SWE Intern',
    industry: 'AI',
    location: 'SF',
  },
];

const merged = mergeUploadedRecipients(recipients, recipientRecords, uploadedData);
recipientRecords = merged.nextRecords;
recipients = merged.mergedText;

const mergedLines = getUniqueRecipientEmails(recipients);
assert.equal(mergedLines.length, 3, `Expected 3 merged unique emails, got ${mergedLines.length}`);

// Add another manual email line and assemble structured payload
recipients += '\nnewmanual@bar.io';
const uniqueEmails = getUniqueRecipientEmails(recipients);
const structuredRecipients = buildStructuredRecipients(uniqueEmails, recipientRecords);

assert.equal(structuredRecipients.length, 4, 'Expected 4 submitted recipients');
const sarah = structuredRecipients.find((r) => r.email === 'sarah.jones@stripe.com');
assert.ok(sarah, 'Expected canonical sarah.jones@stripe.com entry');
assert.equal(sarah.company, 'Stripe');
assert.equal(sarah.name, 'Sarah Jones');
assert.equal(sarah.position, 'Backend Intern');
assert.equal(sarah.industry, 'Fintech');
assert.equal(sarah.location, 'SF');

const manual = structuredRecipients.find((r) => r.email === 'newmanual@bar.io');
assert.ok(manual && manual.company === '' && manual.name === '');
console.log('PASS [1. Recipient Helpers]: Deduplication, metadata backfilling, and structured payload verified');

// 3. Email ID matching across integer campaign IDs and Gmail string IDs + folder/query filtering
const sampleEmails = [
  {
    id: 1764234000001,
    subject: 'Internship Application – Backend Intern',
    sender: 'Adithya Narayan',
    email: 'sarah@stripe.com',
    body: 'Hello Sarah at Stripe',
    folder: 'sent',
    starred: false,
  },
  {
    id: 'gmail_hex_19a',
    gmail_id: 'gmail_hex_19a',
    subject: 'Re: Internship Application',
    sender: 'Sarah Jones',
    email: 'sarah@stripe.com',
    body: 'Let us schedule an interview!',
    folder: 'inbox',
    starred: true,
  },
];

assert.equal(matchesEmailIdentifier(sampleEmails[0], '1764234000001'), true);
assert.equal(matchesEmailIdentifier(sampleEmails[0], 1764234000001), true);
assert.equal(matchesEmailIdentifier(sampleEmails[1], 'gmail_hex_19a'), true);
assert.equal(matchesEmailIdentifier(sampleEmails[1], 'other'), false);

assert.equal(filterEmailsByFolderAndQuery(sampleEmails, 'starred', '').length, 1);
assert.equal(filterEmailsByFolderAndQuery(sampleEmails, 'sent', 'stripe').length, 1);
assert.equal(filterEmailsByFolderAndQuery(sampleEmails, 'inbox', 'interview').length, 1);
assert.equal(filterEmailsByFolderAndQuery(sampleEmails, 'inbox', 'nonexistent').length, 0);
console.log('PASS [2. Email Helpers]: Mixed int/string ID matching and folder/search filtering verified');

console.log('\nALL RECIPIENT & EMAIL UTILITY REGRESSION TESTS PASSED!');
