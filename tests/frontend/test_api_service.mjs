// ============================================================
// TEST SUITE: Frontend API Service Regression Tests
// ============================================================
// Migrated from scratch test_phase2_step1.mjs and extended for
// Phase A CSRF session-token caching & 403 rotation retry.
//
// Run from repository root:
//   node tests/frontend/test_api_service.mjs
// ============================================================

import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..', '..');
const FRONTEND_DIR = path.join(REPO_ROOT, 'frontend');
const APP_JSX_PATH = path.join(FRONTEND_DIR, 'App.jsx');
const MAIN_JSX_PATH = path.join(FRONTEND_DIR, 'main.jsx');
const API_SERVICE_PATH = path.join(FRONTEND_DIR, 'services', 'api.js');

function collectFrontendJsFiles(dir) {
  const results = [];
  if (!fs.existsSync(dir)) return results;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...collectFrontendJsFiles(full));
    } else if (/\.(js|jsx)$/.test(entry.name)) {
      results.push(full);
    }
  }
  return results;
}

assert.ok(fs.existsSync(APP_JSX_PATH), 'Expected permanent coordinator at frontend/App.jsx');
assert.ok(fs.existsSync(MAIN_JSX_PATH), 'Expected permanent Vite entry at frontend/main.jsx');
assert.equal(
  fs.existsSync(path.join(REPO_ROOT, 'frontend.jsx')),
  false,
  'Legacy root frontend.jsx must be removed after Subphase E migration'
);
assert.equal(
  fs.existsSync(path.join(REPO_ROOT, 'main.jsx')),
  false,
  'Legacy root main.jsx must be removed after Subphase E migration'
);

const allFrontendFiles = collectFrontendJsFiles(FRONTEND_DIR);

// 1. Static architecture hygiene: zero hardcoded localhost:5001 URLs & exactly 1 fetch() across all frontend source
let totalFetchCalls = 0;
for (const filePath of allFrontendFiles) {
  const content = fs.readFileSync(filePath, 'utf8');
  const urlMatches = content.match(/https?:\/\/localhost:5001/g) || [];
  assert.equal(
    urlMatches.length,
    0,
    `Hardcoded http://localhost:5001 URL found in ${path.relative(REPO_ROOT, filePath)}`
  );
  totalFetchCalls += (content.match(/\bfetch\s*\(/g) || []).length;
}
assert.equal(totalFetchCalls, 1, `Expected exactly 1 fetch() across frontend, found ${totalFetchCalls}`);

const apiServiceSrc = fs.readFileSync(API_SERVICE_PATH, 'utf8');
assert.equal(
  (apiServiceSrc.match(/\bfetch\s*\(/g) || []).length,
  1,
  'The single fetch() call must reside inside frontend/services/api.js'
);

// 2. Verify all extracted page/view components live in dedicated modules outside MailCo()
const appCoordinatorSrc = fs.readFileSync(APP_JSX_PATH, 'utf8');
const mailCoIndex = appCoordinatorSrc.indexOf('export default function MailCo()');
assert.notEqual(mailCoIndex, -1, 'Expected MailCo default export in frontend/App.jsx');
const mailCoBody = appCoordinatorSrc.slice(mailCoIndex);

const expectedExtractedModules = [
  ['ProfilePage', path.join(FRONTEND_DIR, 'pages', 'ProfilePage.jsx')],
  ['CampaignCreationPage', path.join(FRONTEND_DIR, 'pages', 'CampaignCreationPage.jsx')],
  ['CampaignsPage', path.join(FRONTEND_DIR, 'pages', 'CampaignsPage.jsx')],
  ['CampaignDetailView', path.join(FRONTEND_DIR, 'pages', 'CampaignDetailPage.jsx')],
  ['TemplatePage', path.join(FRONTEND_DIR, 'pages', 'TemplatePage.jsx')],
  ['AnalyticsPage', path.join(FRONTEND_DIR, 'pages', 'AnalyticsPage.jsx')],
  ['EmailViewPage', path.join(FRONTEND_DIR, 'pages', 'EmailViewPage.jsx')],
  ['InboxPage', path.join(FRONTEND_DIR, 'pages', 'InboxPage.jsx')],
  ['StatusBadge', path.join(FRONTEND_DIR, 'components', 'common', 'StatusBadge.jsx')],
  ['Sidebar', path.join(FRONTEND_DIR, 'components', 'layout', 'Sidebar.jsx')],
  ['CampaignNoticeBanner', path.join(FRONTEND_DIR, 'components', 'campaigns', 'CampaignNoticeBanner.jsx')],
  ['CampaignStatsGrid', path.join(FRONTEND_DIR, 'components', 'campaigns', 'CampaignStatsGrid.jsx')],
  ['CampaignCard', path.join(FRONTEND_DIR, 'components', 'campaigns', 'CampaignCard.jsx')],
  ['InboxToolbar', path.join(FRONTEND_DIR, 'components', 'emails', 'InboxToolbar.jsx')],
  ['EmailListView', path.join(FRONTEND_DIR, 'components', 'emails', 'EmailListView.jsx')],
  ['ComposeModal', path.join(FRONTEND_DIR, 'components', 'emails', 'ComposeModal.jsx')],
];

for (const [comp, modulePath] of expectedExtractedModules) {
  assert.ok(fs.existsSync(modulePath), `Missing extracted component module: ${modulePath}`);
  const modSrc = fs.readFileSync(modulePath, 'utf8');
  assert.ok(
    modSrc.includes(`export function ${comp}`),
    `Expected exported function ${comp} in ${path.relative(REPO_ROOT, modulePath)}`
  );
  assert.ok(
    !mailCoBody.includes(`function ${comp}`),
    `Component ${comp} must never be declared inside MailCo() or duplicated in frontend/App.jsx`
  );
}
console.log('PASS [1. Static Hygiene]: Single centralized fetch() in services/api.js, zero hardcoded URLs, extracted components isolated outside MailCo()');

// 3. Bundle real frontend/services/api.js via esbuild into os.tmpdir() and test runtime behavior
const esbuildPath = path.join(REPO_ROOT, 'node_modules', 'esbuild', 'lib', 'main.js');
const esbuild = await import(pathToFileURL(esbuildPath).href);
const tmpBundle = path.join(os.tmpdir(), `mailco_api_test_${process.pid}_${Date.now()}.mjs`);

let apiModule;
try {
  await esbuild.build({
    entryPoints: [API_SERVICE_PATH],
    outfile: tmpBundle,
    bundle: true,
    format: 'esm',
    platform: 'node',
    define: {
      'import.meta.env.VITE_API_BASE_URL': '"/api"',
    },
  });
  apiModule = await import(pathToFileURL(tmpBundle).href);
} finally {
  fs.rmSync(tmpBundle, { force: true });
}
assert.equal(fs.existsSync(tmpBundle), false, 'Temporary api.js test bundle must be cleaned up');

const { apiRequest, CSRF_HEADER } = apiModule;

// Scenario A: State-changing POST acquires & caches CSRF token once, serializes JSON, sets Content-Type
let sessionFetchCalls = 0;
const capturedRequests = [];
globalThis.fetch = async (url, opts = {}) => {
  if (url === '/api/session') {
    sessionFetchCalls += 1;
    return {
      ok: true,
      status: 200,
      statusText: 'OK',
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({ token: 'csrf-tok-1' }),
    };
  }
  capturedRequests.push({ url, opts });
  return {
    ok: true,
    status: 200,
    statusText: 'OK',
    headers: { get: () => 'application/json' },
    text: async () =>
      JSON.stringify({
        status: 'ok',
        url,
        contentType: opts.headers['Content-Type'],
        csrf: opts.headers[CSRF_HEADER],
      }),
  };
};

const resA = await apiRequest('/campaigns', { method: 'POST', body: { name: 'Test' } });
assert.equal(resA.url, '/api/campaigns');
assert.equal(resA.contentType, 'application/json');
assert.equal(resA.csrf, 'csrf-tok-1');
assert.equal(sessionFetchCalls, 1, 'CSRF token must be fetched on first mutation');

// Scenario B: FormData preserves browser multipart boundary AND reuses cached CSRF token
const fd = new FormData();
fd.append('file', new Blob(['test']), 'a.pdf');
const resB = await apiRequest('/resume/upload', { method: 'POST', body: fd });
assert.equal(resB.contentType, undefined, 'FormData must not override Content-Type');
assert.equal(resB.csrf, 'csrf-tok-1');
assert.equal(sessionFetchCalls, 1, 'Second mutation must reuse cached CSRF token without refetching /session');
console.log('PASS [2. JSON, FormData & Token Cache]: JSON serialized, FormData boundary preserved, CSRF token cached');

// Scenario C: 403 on state-changing request refreshes rotated token and retries exactly once
let rotatedToken = 'csrf-tok-2';
let postAttempts = 0;
globalThis.fetch = async (url, opts = {}) => {
  if (url === '/api/session') {
    sessionFetchCalls += 1;
    return {
      ok: true,
      status: 200,
      statusText: 'OK',
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({ token: rotatedToken }),
    };
  }
  postAttempts += 1;
  if (opts.headers[CSRF_HEADER] !== rotatedToken) {
    return {
      ok: false,
      status: 403,
      statusText: 'Forbidden',
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({ error: 'Missing or invalid CSRF token' }),
    };
  }
  return {
    ok: true,
    status: 200,
    statusText: 'OK',
    headers: { get: () => 'application/json' },
    text: async () => JSON.stringify({ recovered: true, usedToken: opts.headers[CSRF_HEADER] }),
  };
};
const resRetry = await apiRequest('/template', { method: 'POST', body: { content: 'Subject: Hi\n\nBody' } });
assert.equal(resRetry.recovered, true);
assert.equal(resRetry.usedToken, 'csrf-tok-2');
assert.equal(postAttempts, 2, 'Expected 1 initial 403 attempt + 1 retry with refreshed token');
console.log('PASS [3. CSRF Rotation Recovery]: 403 refreshes /api/session and retries once');

// Scenario D: 200 Non-JSON plain text response
globalThis.fetch = async () => ({
  ok: true,
  status: 200,
  statusText: 'OK',
  headers: { get: () => 'text/plain' },
  text: async () => 'Plain OK',
});
const resPlain = await apiRequest('/health');
assert.equal(resPlain, 'Plain OK');

// Scenario E: 400 JSON error extracts server message cleanly
globalThis.fetch = async () => ({
  ok: false,
  status: 400,
  statusText: 'Bad Request',
  headers: { get: () => 'application/json' },
  text: async () => JSON.stringify({ error: 'Invalid PDF file content' }),
});
await assert.rejects(
  () => apiRequest('/resume/upload', { method: 'POST' }),
  (err) => err.status === 400 && err.message === 'Invalid PDF file content'
);

// Scenario F: 502 HTML gateway/proxy error does not throw JSON SyntaxError or dump raw HTML
globalThis.fetch = async () => ({
  ok: false,
  status: 502,
  statusText: 'Bad Gateway',
  headers: { get: () => 'text/html' },
  text: async () => '<html><body>502 Bad Gateway</body></html>',
});
await assert.rejects(
  () => apiRequest('/campaigns'),
  (err) => err.status === 502 && err.message === 'Request failed (502 Bad Gateway)'
);
console.log('PASS [4. Response & Error Parsing]: Plain text 200, JSON 400, and HTML 502 handled safely');

// Scenario G: 429 Too Many Requests surfaces Retry-After wait time and NEVER auto-retries or refreshes CSRF
let rateLimitFetchCalls = 0;
let rateLimitSessionCalls = 0;
globalThis.fetch = async (url) => {
  if (url === '/api/session') {
    rateLimitSessionCalls += 1;
    return {
      ok: true,
      status: 200,
      statusText: 'OK',
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({ token: 'csrf-should-not-refresh' }),
    };
  }
  rateLimitFetchCalls += 1;
  return {
    ok: false,
    status: 429,
    statusText: 'Too Many Requests',
    headers: {
      get: (name) => {
        const lower = String(name || '').toLowerCase();
        if (lower === 'content-type') return 'application/json';
        if (lower === 'retry-after') return '17';
        return null;
      },
    },
    text: async () => JSON.stringify({ error: 'Too many requests.' }),
  };
};
await assert.rejects(
  () => apiRequest('/template', { method: 'POST', body: { content: 'Subject: Hi\n\nBody' } }),
  (err) =>
    err.status === 429 &&
    err.retryAfterSeconds === 17 &&
    /17\s*(s|sec|seconds)/i.test(err.message)
);
assert.equal(rateLimitFetchCalls, 1, '429 response must never be auto-retried');
assert.equal(rateLimitSessionCalls, 0, '429 response must not trigger 403 CSRF token rotation');
console.log('PASS [5. 429 Rate Limit Handling]: Retry-After surfaced cleanly with zero auto-retries');

console.log('\nALL FRONTEND API SERVICE REGRESSION TESTS PASSED!');
