// ============================================================
// MODULE: API Service
// ============================================================
// PURPOSE:
// Centralizes HTTP communication between the React frontend
// and the local Flask backend (/api/*).
//
// RESPONSIBILITIES:
// - Resolve API_BASE_URL from Vite environment configuration
// - Acquire, cache, and coalesce refreshes of the per-process CSRF token
// - Serialize JSON request payloads while preserving FormData/Blob
// - Parse JSON and plain-text responses safely (including HTML 502s)
// - Classify AbortController cancellations cleanly without false retries
// - Attach structured status & Retry-After metadata to thrown Error instances
// ============================================================

// SECTION 01: Configuration and Constants

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '');

export const CSRF_HEADER = 'X-MailCo-Token';
export const STATE_CHANGING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

// SECTION 02: Module State & Abort Classification

// Monotonically increasing CSRF token state:
// - `cachedCsrfToken` & `cachedCsrfGeneration` track the latest resolved token.
// - `inflightSessionPromise` coalesces concurrent `/api/session` bootstrap or
//   403 rotation refreshes so N concurrent mutations share ONE network fetch.
let cachedCsrfToken = null;
let cachedCsrfGeneration = 0;
let inflightSessionPromise = null;

/**
 * Return true when `error` represents an `AbortController.abort()` cancellation.
 *
 * Callers use this helper to ignore aborted read (`GET`) requests silently rather
 * than logging or displaying spurious UI errors during unmount or StrictMode replay.
 *
 * @param {unknown} error
 * @returns {boolean}
 */
export function isAbortError(error) {
  if (!error || typeof error !== 'object') {
    return false;
  }
  return error.name === 'AbortError' || error.code === 'ABORT_ERR';
}

function createAbortError() {
  if (typeof DOMException === 'function') {
    return new DOMException('The operation was aborted.', 'AbortError');
  }
  const fallback = new Error('The operation was aborted.');
  fallback.name = 'AbortError';
  return fallback;
}

/**
 * Determine whether an HTTP 403 response indicates a missing/rotated CSRF token
 * (eligible for a single token-refresh retry) as opposed to an unrelated authorization
 * failure such as `Untrusted request origin` or `Untrusted Host header`.
 *
 * @param {any} data - Parsed response body.
 * @returns {boolean}
 */
function isCsrfRejectionPayload(data) {
  if (!data) {
    return true;
  }
  const rawMessage =
    typeof data === 'object'
      ? String(data.error || data.message || '')
      : typeof data === 'string'
        ? data
        : '';
  if (!rawMessage.trim()) {
    return true;
  }
  return /\bcsrf\b|\bx-mailco-token\b|\bsession token\b/i.test(rawMessage);
}

// SECTION 03: Session Token Management

/**
 * Internal implementation tracking `{ token, generation }` with single-flight coalescing.
 *
 * Why `knownStaleGeneration` is compared against `cachedCsrfGeneration`:
 *   If Mutation A and Mutation B both sent `generation = 1`, and Mutation A's 403
 *   already refreshed the cache to `generation = 2` before Mutation B's delayed 403
 *   arrives, Mutation B sees `cachedCsrfGeneration > knownStaleGeneration` and reuses
 *   the already-rotated token immediately without issuing a redundant `/api/session` GET.
 *
 * Note: The shared `/api/session` request intentionally omits any caller `AbortSignal`
 * so one component unmounting mid-flight can never cancel a sibling caller's bootstrap.
 *
 * @param {{ forceRefresh?: boolean, knownStaleGeneration?: number|null }} [opts={}]
 * @returns {Promise<{ token: string|null, generation: number }>}
 */
function resolveSessionTokenEntry({ forceRefresh = false, knownStaleGeneration = null } = {}) {
  if (!forceRefresh && cachedCsrfToken) {
    return Promise.resolve({ token: cachedCsrfToken, generation: cachedCsrfGeneration });
  }

  if (
    forceRefresh &&
    knownStaleGeneration !== null &&
    cachedCsrfToken &&
    cachedCsrfGeneration > knownStaleGeneration
  ) {
    return Promise.resolve({ token: cachedCsrfToken, generation: cachedCsrfGeneration });
  }

  if (inflightSessionPromise) {
    return inflightSessionPromise;
  }

  if (forceRefresh) {
    cachedCsrfToken = null;
  }

  inflightSessionPromise = apiRequest('/session', { method: 'GET', _skipCsrf: true })
    .then((data) => (data && typeof data === 'object' ? data.token || null : null))
    .catch(() => null)
    .then((token) => {
      inflightSessionPromise = null;
      if (token) {
        cachedCsrfToken = token;
        cachedCsrfGeneration += 1;
        return { token, generation: cachedCsrfGeneration };
      }
      cachedCsrfToken = null;
      return { token: null, generation: cachedCsrfGeneration };
    });

  return inflightSessionPromise;
}

/**
 * Fetch (once) and cache the backend's per-process CSRF token from GET /api/session.
 *
 * @param {boolean} [forceRefresh=false] - Refresh the cached token, coalescing concurrent refreshes.
 * @returns {Promise<string|null>} Resolved CSRF token string, or null if unavailable.
 */
export function ensureSessionToken(forceRefresh = false) {
  return resolveSessionTokenEntry({
    forceRefresh: Boolean(forceRefresh),
    knownStaleGeneration: forceRefresh ? cachedCsrfGeneration : null,
  }).then((entry) => entry.token);
}

// SECTION 04: API Request Handling

/**
 * Execute an HTTP request against the Flask API via a single centralized HTTP transport.
 *
 * Security & retry invariants:
 * - State-changing methods (POST, PUT, PATCH, DELETE) automatically attach X-MailCo-Token.
 * - Because restarting Flask rotates SESSION_CSRF_TOKEN in memory, a CSRF HTTP 403 on a
 *   state-changing request refreshes/reuses the rotated token and retries at most once
 *   (`_csrfRetried`), provided the request's `AbortSignal` has not been aborted.
 * - Ambiguous network errors and HTTP 429 rate-limit responses are NEVER auto-retried.
 * - Non-JSON gateway errors (e.g., Vite proxy 502 HTML pages) never dump raw HTML into UI
 *   error messages or throw JSON.parse SyntaxErrors.
 *
 * @param {string} endpoint - Relative API path (e.g., '/campaigns' or 'campaigns').
 * @param {RequestInit & {_skipCsrf?: boolean, _csrfRetried?: boolean, _staleTokenGen?: number|null}} [options={}]
 * @returns {Promise<any>} Parsed JSON payload, plain text string, or null for empty bodies.
 * @throws {Error & {status?: number, statusText?: string, data?: any, retryAfterSeconds?: number}}
 */
export async function apiRequest(endpoint, options = {}) {
  const normalizedPath = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
  const url = `${API_BASE_URL}${normalizedPath}`;
  const { _skipCsrf, _csrfRetried, _staleTokenGen = null, ...fetchOptions } = options;
  const signal = fetchOptions.signal;

  if (signal && signal.aborted) {
    throw signal.reason instanceof Error ? signal.reason : createAbortError();
  }

  const method = (fetchOptions.method || 'GET').toUpperCase();
  const needsCsrf = !_skipCsrf && STATE_CHANGING_METHODS.has(method);

  const headers = { ...(fetchOptions.headers || {}) };
  let usedTokenGeneration = null;
  if (needsCsrf) {
    const tokenEntry = await resolveSessionTokenEntry({
      forceRefresh: Boolean(_csrfRetried),
      knownStaleGeneration: _csrfRetried ? _staleTokenGen : null,
    });
    usedTokenGeneration = tokenEntry.generation;
    if (tokenEntry.token) {
      headers[CSRF_HEADER] = tokenEntry.token;
    }
    if (signal && signal.aborted) {
      throw signal.reason instanceof Error ? signal.reason : createAbortError();
    }
  }

  let body = fetchOptions.body;

  // Auto-serialize plain object bodies as JSON while leaving FormData, Blob,
  // and URLSearchParams untouched so the browser sets multipart boundaries.
  if (
    body &&
    typeof body === 'object' &&
    !(body instanceof FormData) &&
    !(body instanceof Blob) &&
    !(body instanceof URLSearchParams)
  ) {
    if (!headers['Content-Type'] && !headers['content-type']) {
      headers['Content-Type'] = 'application/json';
    }
    body = JSON.stringify(body);
  }

  const response = await fetch(url, {
    ...fetchOptions,
    headers,
    body,
  });

  const contentType = response.headers.get('content-type') || '';
  const rawText = await response.text();
  let data = null;

  if (rawText) {
    if (contentType.includes('application/json')) {
      try {
        data = JSON.parse(rawText);
      } catch {
        data = null;
      }
    } else {
      try {
        data = JSON.parse(rawText);
      } catch {
        data = rawText;
      }
    }
  }

  // Backend restarts rotate SESSION_CSRF_TOKEN: refresh/reuse rotated token and retry at most once
  // ONLY for CSRF rejections and ONLY when the caller's signal has not been aborted.
  if (
    response.status === 403 &&
    needsCsrf &&
    !_csrfRetried &&
    isCsrfRejectionPayload(data)
  ) {
    if (signal && signal.aborted) {
      throw signal.reason instanceof Error ? signal.reason : createAbortError();
    }
    return apiRequest(endpoint, {
      ...fetchOptions,
      _csrfRetried: true,
      _staleTokenGen: usedTokenGeneration,
    });
  }

  if (!response.ok) {
    let retryAfterSeconds = null;
    if (response.status === 429) {
      const headerVal =
        response.headers && typeof response.headers.get === 'function'
          ? response.headers.get('retry-after') || response.headers.get('Retry-After')
          : null;
      const parsedHeader =
        headerVal !== null && headerVal !== '' ? Number.parseInt(headerVal, 10) : Number.NaN;
      const bodyRetry =
        data && typeof data === 'object' && Number.isFinite(Number(data.retryAfterSeconds))
          ? Math.max(1, Math.ceil(Number(data.retryAfterSeconds)))
          : null;
      if (Number.isFinite(parsedHeader) && parsedHeader > 0) {
        retryAfterSeconds = parsedHeader;
      } else if (bodyRetry !== null) {
        retryAfterSeconds = bodyRetry;
      }
    }

    let serverMessage =
      (data && typeof data === 'object' && (data.error || data.message)) ||
      (typeof data === 'string' && !data.trim().startsWith('<') ? data.trim() : '') ||
      `Request failed (${response.status}${response.statusText ? ` ${response.statusText}` : ''})`;

    if (
      response.status === 429 &&
      retryAfterSeconds !== null &&
      !new RegExp(`\\b${retryAfterSeconds}\\s*(?:s|sec|second|seconds)\\b`, 'i').test(serverMessage)
    ) {
      const unit = retryAfterSeconds === 1 ? 'second' : 'seconds';
      const base = serverMessage.replace(/[.!\s]+$/, '');
      serverMessage = `${base}. Please wait ${retryAfterSeconds} ${unit} before trying again.`;
    }

    const error = new Error(serverMessage);
    error.status = response.status;
    error.statusText = response.statusText;
    error.data = data;
    if (retryAfterSeconds !== null) {
      error.retryAfterSeconds = retryAfterSeconds;
    }
    throw error;
  }

  return data;
}
