/**
 * Pure logic for the mobile barcode scanner: barcode validation (leading
 * zeros are significant and preserved end to end), pairing-link parsing,
 * and the guard that stops one held-up barcode being sent repeatedly while
 * still allowing a deliberate re-scan of the same item.
 *
 * Kept DOM- and network-free so it is tested in plain node, like the
 * offline queue modules beside it.
 */

export const SUPPORTED_FORMATS = ['EAN_13', 'EAN_8', 'UPC_A', 'UPC_E', 'CODE_128', 'CODE_39', 'ITF'];

export const normalizeFormat = (format) =>
  String(format || '').trim().toUpperCase().replace(/-/g, '_');

const FORMAT_PATTERNS = {
  EAN_13: /^\d{13}$/,
  EAN_8: /^\d{8}$/,
  UPC_A: /^\d{12}$/,
  UPC_E: /^\d{6,8}$/,
  ITF: /^\d{4,14}$/,
  CODE_128: /^[\x21-\x7e]{1,64}$/,
  CODE_39: /^[A-Za-z0-9\-.$/+% ]{1,64}$/,
};

/**
 * Validate a barcode about to be sent. Returns
 * `{ ok: true, barcode, format }` with the barcode exactly as read
 * (surrounding whitespace trimmed, leading zeros kept), or
 * `{ ok: false, error }` with a message safe to show the cashier.
 * A blank format means manual entry of an internal code.
 */
export function validateBarcode(value, format = '') {
  const barcode = String(value ?? '').trim();
  const normalized = normalizeFormat(format);
  if (!barcode) return { ok: false, error: 'Enter or scan a barcode first.' };
  if (barcode.length > 64) return { ok: false, error: 'That barcode is too long.' };
  // eslint-disable-next-line no-control-regex
  if (/[\x00-\x1f\x7f]/.test(barcode) || !/^[\x20-\x7e]+$/.test(barcode)) {
    return { ok: false, error: 'That barcode has unsupported characters.' };
  }
  if (normalized) {
    const pattern = FORMAT_PATTERNS[normalized];
    if (!pattern) return { ok: false, error: 'That barcode format is not supported.' };
    if (!pattern.test(barcode)) {
      return { ok: false, error: `That is not a valid ${normalized.replace(/_/g, '-')} barcode.` };
    }
  }
  return { ok: true, barcode, format: normalized };
}

/**
 * Extract a pairing token from what the phone was given: the QR link
 * (`/scanner?pair=zp_pair_…`), a bare token pasted from the till, or either
 * embedded in surrounding text. Returns null when nothing token-shaped is
 * present — the caller then shows the manual-entry form.
 */
export function parsePairingInput(input) {
  const text = String(input || '').trim();
  if (!text) return null;
  const fromQuery = text.match(/[?&](?:pair|token)=([A-Za-z0-9_\-.~+/=]+)/);
  if (fromQuery) {
    try {
      return decodeURIComponent(fromQuery[1]);
    } catch {
      return fromQuery[1];
    }
  }
  const bare = text.match(/zp_pair_[A-Za-z0-9_\-]+/);
  return bare ? bare[0] : null;
}

export function newClientEventId() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID();
  return `evt-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

/**
 * Accidental-rescan guard for a continuously decoding camera.
 *
 * After a barcode is accepted it stays "locked": the same code decoding
 * again and again while it sits in front of the camera is suppressed.
 * The lock clears when
 *   - the code leaves the frame (`tick` sees no decode for `absentMs`), so
 *     presenting the same item again scans it again — this is how a second
 *     unit of the same product is rung up; or
 *   - the operator taps "scan again" (`rearm`), e.g. two identical items
 *     already in hand; or
 *   - a *different* barcode decodes.
 * Manual entry bypasses the guard entirely (see `acceptManual`) — typing a
 * code is always deliberate.
 */
export function createScanGuard({ absentMs = 900 } = {}) {
  let lockedBarcode = null;
  let lastSeenAt = null;
  return {
    consider(rawBarcode, now = Date.now()) {
      const barcode = String(rawBarcode ?? '').trim();
      if (!barcode) return { accepted: false, barcode, reason: 'empty' };
      if (lockedBarcode === barcode) {
        lastSeenAt = now;
        return { accepted: false, barcode, reason: 'still_in_frame' };
      }
      lockedBarcode = barcode;
      lastSeenAt = now;
      return { accepted: true, barcode, reason: 'new' };
    },
    /** Called on a timer with the current time; re-arms after absence. */
    tick(now = Date.now()) {
      if (lockedBarcode !== null && lastSeenAt !== null && now - lastSeenAt >= absentMs) {
        lockedBarcode = null;
        lastSeenAt = null;
        return true;
      }
      return false;
    },
    rearm() {
      lockedBarcode = null;
      lastSeenAt = null;
    },
    acceptManual(rawBarcode) {
      const barcode = String(rawBarcode ?? '').trim();
      lockedBarcode = barcode || null;
      lastSeenAt = Date.now();
      return { accepted: Boolean(barcode), barcode, reason: 'manual' };
    },
    get lockedBarcode() {
      return lockedBarcode;
    },
  };
}

/** Human message for a camera failure, keyed by DOMException name. */
export function describeCameraError(error) {
  const name = error?.name || '';
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
    return 'Camera permission was refused. Allow camera access for this site in your browser settings, then tap Start camera again.';
  }
  if (name === 'NotFoundError' || name === 'OverconstrainedError' || name === 'DevicesNotFoundError') {
    return 'No camera was found on this phone.';
  }
  if (name === 'NotReadableError' || name === 'TrackStartError') {
    return 'The camera is busy in another app. Close it there, then tap Start camera again.';
  }
  if (name === 'SecurityError') {
    return 'Camera access needs a secure connection. Open this page over HTTPS (or through Tailscale HTTPS) and try again.';
  }
  if (name === 'AbortError') return 'Camera start was interrupted. Tap Start camera again.';
  return 'The camera could not be started. Check the permission prompt and tap Start camera again.';
}

/** The page may only use the camera in a secure context (HTTPS, or
 * localhost on the device itself). Plain-HTTP LAN addresses cannot. */
export function cameraSecureContext(locationLike) {
  if (!locationLike) return typeof window !== 'undefined' ? window.isSecureContext === true : false;
  if (locationLike.isSecureContext === true) return true;
  const host = String(locationLike.hostname || '');
  return host === 'localhost' || host === '127.0.0.1' || host === '::1';
}
