/**
 * Mobile barcode scanner API.
 *
 * Two trust zones, mirroring the backend:
 *  - Terminal calls (pairing, session list, pending events, acks) go through
 *    the normal cashier `api` client, JWT and all.
 *  - Phone calls use plain fetch with the dedicated scanner-session token in
 *    `X-ZenPOS-Scanner-Token`. They deliberately do NOT use the cashier
 *    client: a phone has no cashier login, and the cashier client's 401
 *    handler would try to refresh/end a session that does not exist here.
 */
import api, { API_BASE_URL } from './api';

const SCANNER_TOKEN_KEY = 'zenpos.scannerToken.v1';

/* ------------------------------------------------------------------ *
 * Stored scanner token (phone side only)
 * ------------------------------------------------------------------ */

function memoryStore() {
  let value = null;
  return {
    get: () => value,
    set: (next) => { value = next; },
    clear: () => { value = null; },
  };
}

const fallbackStore = memoryStore();

function tokenStore() {
  try {
    if (typeof window !== 'undefined' && window.sessionStorage) return window.sessionStorage;
  } catch { /* private mode can throw on access */ }
  return null;
}

export function readScannerToken() {
  try {
    return tokenStore()?.getItem(SCANNER_TOKEN_KEY) || fallbackStore.get();
  } catch {
    return fallbackStore.get();
  }
}

export function saveScannerToken(token) {
  fallbackStore.set(token || null);
  try {
    const store = tokenStore();
    if (token) store?.setItem(SCANNER_TOKEN_KEY, token);
    else store?.removeItem(SCANNER_TOKEN_KEY);
  } catch { /* the in-memory copy still serves this page load */ }
}

export function clearScannerToken() {
  saveScannerToken(null);
}

/* ------------------------------------------------------------------ *
 * Phone calls (scanner token, no cashier session)
 * ------------------------------------------------------------------ */

export class ScannerApiError extends Error {
  constructor(message, { status = 0, detail = '' } = {}) {
    super(message);
    this.name = 'ScannerApiError';
    this.status = status;
    this.detail = detail;
  }
}

async function scannerFetch(path, { method = 'GET', token, body } = {}) {
  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers: {
        Accept: 'application/json',
        ...(body ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { 'X-ZenPOS-Scanner-Token': token } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ScannerApiError('Could not reach ZenPOS. Check the connection and try again.', { status: 0 });
  }
  let data = null;
  try {
    data = await response.json();
  } catch { /* non-JSON error body: the status still speaks */ }
  if (!response.ok) {
    throw new ScannerApiError(
      typeof data?.detail === 'string' ? data.detail : `ZenPOS replied ${response.status}.`,
      { status: response.status, detail: typeof data?.detail === 'string' ? data.detail : '' },
    );
  }
  return data;
}

/** Exchange a single-use pairing token for a scanner session. */
export const claimScannerPairing = (pairingToken, deviceLabel = '') =>
  scannerFetch('/scanner/pairings/claim/', {
    method: 'POST',
    body: { pairing_token: pairingToken, device_label: deviceLabel },
  });

export const getScannerSession = (token) => scannerFetch('/scanner/session/', { token });

export const heartbeatScannerSession = (token) =>
  scannerFetch('/scanner/session/heartbeat/', { method: 'POST', token, body: {} });

export const disconnectScannerSession = (token) =>
  scannerFetch('/scanner/session/disconnect/', { method: 'POST', token, body: {} });

export const submitScanEvent = (token, { clientEventId, barcode, barcodeFormat }) =>
  scannerFetch('/scanner/events/', {
    method: 'POST',
    token,
    body: {
      client_event_id: clientEventId,
      barcode,
      barcode_format: barcodeFormat || '',
    },
  });

export const getScanEvent = (token, eventId) =>
  scannerFetch(`/scanner/events/${eventId}/`, { token });

const delay = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

/**
 * Poll one event until the terminal acks it, it expires, or the wait runs
 * out. Resolves with the latest event payload; a timeout resolves with the
 * last PENDING payload (the caller then tells the cashier plainly that no
 * answer arrived and the scan must be taken again — it is never replayed).
 * A 401 from the server (session revoked) rejects so the page can stop.
 */
export async function pollScanAck(token, eventId, { timeoutMs = 15000, signal } = {}) {
  const deadline = Date.now() + timeoutMs;
  let latest = null;
  let wait = 500;
  for (;;) {
    if (signal?.aborted) throw new ScannerApiError('Scan wait cancelled.', { status: 0 });
    try {
      latest = await getScanEvent(token, eventId);
    } catch (error) {
      if (error.status === 401 || error.status === 403) throw error;
      if (Date.now() >= deadline) return latest;
      await delay(wait);
      continue;
    }
    if (latest.status !== 'PENDING') return latest;
    if (Date.now() >= deadline) return latest;
    await delay(wait);
    wait = Math.min(wait + 250, 1500);
  }
}

/** Send one scan and wait for the terminal's answer, in one call. */
export async function scanAndWait(token, scan, options) {
  const submitted = await submitScanEvent(token, scan);
  const settled = await pollScanAck(token, submitted.id, options);
  return { submitted, settled };
}

/* ------------------------------------------------------------------ *
 * Terminal calls (cashier JWT via the shared api client)
 * ------------------------------------------------------------------ */

export const createScannerPairing = (payload) => api.post('/scanner/pairings/', payload);

export const createInventoryScannerPairing = (payload) =>
  api.post('/scanner/inventory/pairings/', payload);

export const revokeScannerPairing = (pairingId) =>
  api.post(`/scanner/pairings/${pairingId}/revoke/`, {});

export const listScannerSessions = (params) => api.get('/scanner/sessions/', { params });

export const revokeScannerSession = (sessionId) => api.delete(`/scanner/sessions/${sessionId}/`);

export const fetchPendingScans = (params) =>
  api.get('/scanner/events/pending/', { params });

export const fetchInventoryPendingScans = (params) =>
  api.get('/scanner/inventory/events/pending/', { params });

export const ackScanEvent = (eventId, payload) =>
  api.post(`/scanner/events/${eventId}/ack/`, payload);

/** Unwrap list-or-paginated responses from the terminal endpoints. */
export function rowsOf(data) {
  if (Array.isArray(data)) return data;
  if (Array.isArray(data?.results)) return data.results;
  return [];
}
