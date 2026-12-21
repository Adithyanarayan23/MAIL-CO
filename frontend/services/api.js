// ============================================================
// MODULE: API Service
// ============================================================
// PURPOSE:
// Centralizes HTTP communication between the React frontend
// and the local Flask backend (/api/*).
//
// RESPONSIBILITIES:
// - Resolve API_BASE_URL from Vite environment configuration
// - Acquire, cache, and refresh the per-process CSRF session token
// - Serialize JSON request payloads while preserving FormData/Blob
// - Parse JSON and plain-text responses safely (including HTML 502s)
// - Attach structured status metadata to thrown Error instances
// ============================================================

// SECTION 01: Configuration and Constants

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '');

export const CSRF_HEADER = 'X-MailCo-Token';
export const STATE_CHANGING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

// SECTION 02: Module State

// Singleton promise caching the backend's startup CSRF token so concurrent
// mutations share a single /api/session bootstrap request.
let sessionTokenPromise = null;

// SECTION 03: Session Token Management

/**
 * Fetch (once) and cache the backend's per-process CSRF token from GET /api/session.
 *
 * Why failures resolve to null and clear sessionTokenPromise:
 *   If the backend is temporarily unreachable or a test mock only stubs the target
 *   endpoint, clearing the cached promise lets future calls retry while allowing
 *   the target request to proceed and surface the authoritative server/network error.
 *
 * @param {boolean} [forceRefresh=false] - Discard any cached token promise before fetching.
 * @returns {Promise<string|null>} Resolved CSRF token string, or null if unavailable.
 */
export function ensureSessionToken(forceRefresh = false) {
  if (forceRefresh) sessionTokenPromise = null;
  if (!sessionTokenPromise) {
    sessionTokenPromise = apiRequest('/session', { method: 'GET', _skipCsrf: true })
      .then((data) => (data && typeof data === 'object' ? data.token || null : null))
      .catch(() => null)
      .then((token) => {
        if (!token) sessionTokenPromise = null;
        return token;
      });
  }
  return sessionTokenPromise;
}

// SECTION 04: API Request Handling

/**
 * Execute an HTTP request against the Flask API via a single centralized HTTP transport.
 *
 * Security & retry invariants:
 * - State-changing methods (POST, PUT, PATCH, DELETE) automatically attach X-MailCo-Token.
 * - Because restarting Flask rotates SESSION_CSRF_TOKEN in memory, an HTTP 403 on a
 *   state-changing request refreshes the cached token and retries at most once (_csrfRetried).
 * - Non-JSON gateway errors (e.g., Vite proxy 502 HTML pages) never dump raw HTML into UI
 *   error messages or throw JSON.parse SyntaxErrors.
 *
 * @param {string} endpoint - Relative API path (e.g., '/campaigns' or 'campaigns').
 * @param {RequestInit & {_skipCsrf?: boolean, _csrfRetried?: boolean}} [options={}] - Fetch options.
 * @returns {Promise<any>} Parsed JSON payload, plain text string, or null for empty bodies.
 * @throws {Error & {status?: number, statusText?: string, data?: any}} On non-2xx responses.
 */
export async function apiRequest(endpoint, options = {}) {
  const normalizedPath = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
  const url = `${API_BASE_URL}${normalizedPath}`;
  const { _skipCsrf, _csrfRetried, ...fetchOptions } = options;
  options = fetchOptions;
  const method = (options.method || 'GET').toUpperCase();
  const needsCsrf = !_skipCsrf && STATE_CHANGING_METHODS.has(method);

  const headers = { ...(options.headers || {}) };
  if (needsCsrf) {
    const token = await ensureSessionToken(Boolean(_csrfRetried));
    if (token) headers[CSRF_HEADER] = token;
  }
  let body = options.body;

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
    ...options,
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

  // Backend restarts rotate the token: refresh it and retry the request once.
  if (response.status === 403 && needsCsrf && !_csrfRetried) {
    return apiRequest(endpoint, { ...options, _csrfRetried: true });
  }

  if (!response.ok) {
    let retryAfterSeconds = null;
    if (response.status === 429) {
      const headerVal = response.headers && typeof response.headers.get === 'function'
        ? response.headers.get('retry-after') || response.headers.get('Retry-After')
        : null;
      const parsedHeader = headerVal !== null && headerVal !== '' ? Number.parseInt(headerVal, 10) : Number.NaN;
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
