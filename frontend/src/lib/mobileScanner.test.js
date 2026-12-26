import { describe, expect, it } from 'vitest';
import {
  cameraSecureContext,
  createScanGuard,
  describeCameraError,
  newClientEventId,
  parsePairingInput,
  validateBarcode,
} from './mobileScanner';

describe('validateBarcode', () => {
  it('preserves leading zeros exactly as scanned', () => {
    expect(validateBarcode('0012345678905', 'EAN_13')).toEqual({
      ok: true, barcode: '0012345678905', format: 'EAN_13',
    });
    expect(validateBarcode('  000111  ', '')).toEqual({ ok: true, barcode: '000111', format: '' });
  });

  it.each([
    ['1234567890128', 'EAN_13'],
    ['12345670', 'EAN_8'],
    ['012345678905', 'UPC_A'],
    ['0123456', 'UPC_E'],
    ['00123456789012', 'ITF'],
    ['ABC-123-x', 'CODE_128'],
    ['CODE-39-X', 'CODE_39'],
  ])('accepts a valid %s (%s)', (barcode, format) => {
    expect(validateBarcode(barcode, format).ok).toBe(true);
  });

  it.each([
    ['123456789012', 'EAN_13'],
    ['12345', 'EAN_8'],
    ['12345678901A', 'UPC_A'],
    ['123456789', 'UPC_E'],
    ['123', 'ITF'],
    ['', 'CODE_128'],
    ['123\n456', ''],
    ['123456', 'QR_CODE'],
    ['x'.repeat(65), ''],
  ])('rejects %j (%s)', (barcode, format) => {
    const result = validateBarcode(barcode, format);
    expect(result.ok).toBe(false);
    expect(result.error).toBeTruthy();
  });

  it('normalizes dashed and lower-case format names', () => {
    expect(validateBarcode('1234567890128', 'ean-13').format).toBe('EAN_13');
  });
});

describe('parsePairingInput', () => {
  it('reads the token out of a pairing link', () => {
    expect(parsePairingInput('https://pos.example.com/scanner?pair=zp_pair_abc-123_X'))
      .toBe('zp_pair_abc-123_X');
    expect(parsePairingInput('http://100.64.1.2:5173/scanner?token=zp_pair_xyz'))
      .toBe('zp_pair_xyz');
  });

  it('accepts a bare pasted token', () => {
    expect(parsePairingInput('zp_pair_manual-code_1')).toBe('zp_pair_manual-code_1');
  });

  it('rejects empty and unrelated input', () => {
    expect(parsePairingInput('')).toBeNull();
    expect(parsePairingInput('hello world')).toBeNull();
    expect(parsePairingInput(null)).toBeNull();
  });
});

describe('createScanGuard', () => {
  it('accepts the first sighting and suppresses the same code held in frame', () => {
    const guard = createScanGuard();
    expect(guard.consider('111', 1000).accepted).toBe(true);
    expect(guard.consider('111', 1100)).toMatchObject({ accepted: false, reason: 'still_in_frame' });
    expect(guard.consider('111', 5000).accepted).toBe(false);
  });

  it('accepts a different barcode immediately', () => {
    const guard = createScanGuard();
    guard.consider('111', 0);
    expect(guard.consider('222', 100).accepted).toBe(true);
  });

  it('re-arms after the code leaves the frame, so the same item can be scanned again', () => {
    const guard = createScanGuard({ absentMs: 900 });
    guard.consider('111', 1000);
    expect(guard.tick(1500)).toBe(false);
    expect(guard.tick(2000)).toBe(true);
    expect(guard.consider('111', 2100).accepted).toBe(true);
  });

  it('rearm() allows an immediate deliberate repeat', () => {
    const guard = createScanGuard();
    guard.consider('111', 0);
    guard.rearm();
    expect(guard.consider('111', 50).accepted).toBe(true);
  });

  it('manual entry is always accepted, even for the locked code', () => {
    const guard = createScanGuard();
    guard.consider('111', 0);
    expect(guard.acceptManual('111')).toMatchObject({ accepted: true, reason: 'manual' });
  });
});

describe('describeCameraError', () => {
  it('explains a refused permission in actionable words', () => {
    const message = describeCameraError({ name: 'NotAllowedError' });
    expect(message).toMatch(/permission was refused/i);
    expect(message).toMatch(/browser settings/i);
  });

  it('explains a missing camera', () => {
    expect(describeCameraError({ name: 'NotFoundError' })).toMatch(/no camera/i);
  });

  it('falls back to a safe generic message', () => {
    expect(describeCameraError(new Error('boom'))).toMatch(/could not be started/i);
    expect(describeCameraError(null)).toMatch(/could not be started/i);
  });
});

describe('cameraSecureContext', () => {
  it('accepts HTTPS and loopback, rejects plain-HTTP LAN hosts', () => {
    expect(cameraSecureContext({ isSecureContext: true, hostname: 'pos.example.com' })).toBe(true);
    expect(cameraSecureContext({ isSecureContext: false, hostname: '192.168.1.20' })).toBe(false);
    expect(cameraSecureContext({ isSecureContext: false, hostname: 'localhost' })).toBe(true);
  });
});

describe('newClientEventId', () => {
  it('produces distinct ids', () => {
    const ids = new Set(Array.from({ length: 50 }, () => newClientEventId()));
    expect(ids.size).toBe(50);
  });
});
