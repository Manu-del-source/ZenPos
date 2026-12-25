import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import PhoneScannerModal from './PhoneScannerModal';
import {
  createScannerPairing,
  listScannerSessions,
  revokeScannerSession,
} from '../services/scannerApi';

vi.mock('../services/scannerApi', () => ({
  createScannerPairing: vi.fn(),
  listScannerSessions: vi.fn(),
  revokeScannerSession: vi.fn(),
  rowsOf: (data) => (Array.isArray(data) ? data : data?.results || []),
}));
vi.mock('./RegisterActions', () => ({
  RegisterDialog: ({ title, children, close }) => (
    <div>
      <h2>{title}</h2>
      <button type="button" onClick={close}>Close dialog</button>
      {children}
    </div>
  ),
}));
vi.mock('../services/api', () => ({ apiError: (_e, fallback) => fallback }));
vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }));
vi.mock('qrcode', () => ({ default: { toDataURL: vi.fn(async () => 'data:qr-code') } }));

const nodeText = (node) => (typeof node === 'string' ? node : (node.children || []).map(nodeText).join(''));
const button = (root, text) => root.findAllByType('button').find((node) => nodeText(node).includes(text));

let view;
const baseProps = {
  open: true,
  onClose: vi.fn(),
  branchId: 'branch-1',
  tillId: 'till-1',
  cashSessionId: 'session-1',
  onSessionChange: vi.fn(),
};

beforeEach(async () => {
  vi.clearAllMocks();
  vi.useFakeTimers();
  vi.stubGlobal('window', { location: { origin: 'https://pos.example.com' } });
  listScannerSessions.mockResolvedValue({ data: [] });
  createScannerPairing.mockResolvedValue({
    data: {
      id: 'pairing-1',
      pairing_token: 'zp_pair_test-token',
      pairing_path: '/scanner?pair=zp_pair_test-token',
      expires_at: new Date(Date.now() + 5 * 60 * 1000).toISOString(),
    },
  });
  revokeScannerSession.mockResolvedValue({ data: {} });
});

afterEach(() => {
  act(() => view?.unmount());
  view = null;
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('PhoneScannerModal', () => {
  it('renders the pairing QR, link and manual code for an open shift', async () => {
    await act(async () => { view = create(<PhoneScannerModal {...baseProps} />); });
    expect(createScannerPairing).toHaveBeenCalledWith({
      branch: 'branch-1', till: 'till-1', cash_session: 'session-1',
    });
    const text = nodeText(view.root);
    expect(text).toContain('Phone barcode scanner');
    const inputs = view.root.findAllByType('input');
    expect(inputs.map((input) => input.props.value)).toContain('zp_pair_test-token');
    expect(inputs.map((input) => input.props.value))
      .toContain('https://pos.example.com/scanner?pair=zp_pair_test-token');
    const images = view.root.findAllByType('img');
    expect(images).toHaveLength(1);
    expect(images[0].props.src).toBe('data:qr-code');
  });

  it('flips to the connected phone as soon as it claims the code', async () => {
    await act(async () => { view = create(<PhoneScannerModal {...baseProps} />); });
    listScannerSessions.mockResolvedValue({
      data: [{ id: 'scan-1', status: 'ACTIVE', device_label: 'Pixel phone', till_name: 'Till 1' }],
    });
    await act(async () => { vi.advanceTimersByTime(3000); });
    const text = nodeText(view.root);
    expect(text).toContain('Pixel phone');
    expect(text).toContain('Till 1');
    expect(baseProps.onSessionChange).toHaveBeenCalledWith(
      expect.objectContaining({ device_label: 'Pixel phone' }),
    );
    expect(button(view.root, 'Disconnect phone')).toBeTruthy();
  });

  it('disconnect revokes the session and offers a fresh code', async () => {
    listScannerSessions.mockResolvedValue({
      data: [{ id: 'scan-1', status: 'ACTIVE', device_label: 'Pixel phone', till_name: 'Till 1' }],
    });
    await act(async () => { view = create(<PhoneScannerModal {...baseProps} />); });
    await act(async () => { await button(view.root, 'Disconnect phone').props.onClick(); });
    expect(revokeScannerSession).toHaveBeenCalledWith('scan-1');
    expect(createScannerPairing).toHaveBeenCalled();
  });

  it('without an open shift it explains itself and mints nothing', async () => {
    await act(async () => {
      view = create(<PhoneScannerModal {...baseProps} tillId={null} cashSessionId={null} />);
    });
    expect(nodeText(view.root)).toContain('Open your shift at a till first');
    expect(createScannerPairing).not.toHaveBeenCalled();
  });
});
