import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import InventoryScannerPanel from './InventoryScannerPanel';
import {
  createInventoryScannerPairing,
  fetchInventoryPendingScans,
  listScannerSessions,
  revokeScannerPairing,
  revokeScannerSession,
} from '../services/scannerApi';

vi.mock('qrcode', () => ({ default: { toDataURL: vi.fn(async () => 'data:image/png;base64,qr') } }));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));
vi.mock('../services/api', () => ({ apiError: (_error, fallback) => fallback, default: {} }));
vi.mock('../services/scannerApi', () => ({
  createInventoryScannerPairing: vi.fn(),
  fetchInventoryPendingScans: vi.fn(),
  listScannerSessions: vi.fn(),
  revokeScannerPairing: vi.fn(async () => ({})),
  revokeScannerSession: vi.fn(async () => ({})),
  rowsOf: (data) => Array.isArray(data) ? data : data?.results || [],
}));

const session = {
  id: 'session-1', status: 'ACTIVE', device_label: 'Inventory phone', branch: 'branch-1',
  branch_name: 'Westlands', employee: 'employee-1', mode: 'STOCK_LOOKUP', operation: 'lookup-1',
  last_seen_at: '2026-12-25T10:00:00Z',
};
const event = {
  id: 'event-1', barcode: '4006381333931', barcode_format: 'EAN_13', status: 'PENDING',
  mode: 'STOCK_LOOKUP', operation: 'lookup-1', created_at: '2026-12-25T10:00:00Z',
};
const employee = { id: 'employee-1', name: 'Store Keeper', status: 'ACTIVE', branch: 'branch-1', branch_name: 'Westlands' };
const textOf = (node) => typeof node === 'string' ? node : (node.children || []).map(textOf).join('');
let view;

const props = (overrides = {}) => ({
  branchId: 'branch-1', employee, mode: 'STOCK_LOOKUP', operation: 'lookup-1',
  onModeChange: vi.fn(), onOperationChange: vi.fn(), onLoadEvent: vi.fn(), onAcknowledge: vi.fn(),
  ...overrides,
});

async function render(overrides = {}) {
  await act(async () => {
    view = create(<InventoryScannerPanel {...props(overrides)} />);
    await Promise.resolve();
    await Promise.resolve();
  });
  await act(async () => { await Promise.resolve(); });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('window', { location: { origin: 'https://pos.example.com' } });
  listScannerSessions.mockResolvedValue({ data: [session] });
  fetchInventoryPendingScans.mockResolvedValue({ data: [event] });
});

afterEach(() => {
  act(() => view?.unmount());
  view = null;
  vi.unstubAllGlobals();
});

describe('InventoryScannerPanel', () => {
  it('polls the exact binding without an effect loop or automatic acknowledgement', async () => {
    const onAcknowledge = vi.fn();
    await render({ onAcknowledge });
    expect(listScannerSessions).toHaveBeenCalledWith({
      branch: 'branch-1', employee: 'employee-1', mode: 'STOCK_LOOKUP', operation: 'lookup-1',
    });
    expect(fetchInventoryPendingScans).toHaveBeenCalledWith({
      branch: 'branch-1', employee: 'employee-1', mode: 'STOCK_LOOKUP', operation: 'lookup-1',
    });
    expect(textOf(view.root)).toContain('CONNECTED');
    expect(textOf(view.root)).toContain('4006381333931');
    expect(onAcknowledge).not.toHaveBeenCalled();

    listScannerSessions.mockClear();
    fetchInventoryPendingScans.mockClear();
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(listScannerSessions).not.toHaveBeenCalled();
    expect(fetchInventoryPendingScans).not.toHaveBeenCalled();
  });

  it('loads and dismisses scans only through explicit operator actions', async () => {
    const onLoadEvent = vi.fn();
    const onAcknowledge = vi.fn(async () => ({}));
    await render({ onLoadEvent, onAcknowledge });
    const buttons = view.root.findAllByType('button');
    const load = buttons.find((node) => textOf(node).includes('Load scan'));
    await act(async () => { load.props.onClick(); });
    expect(onLoadEvent).toHaveBeenCalledWith(event);
    expect(onAcknowledge).not.toHaveBeenCalled();

    const dismiss = view.root.findAllByType('button').find((node) => textOf(node).includes('Dismiss'));
    await act(async () => { await dismiss.props.onClick(); });
    expect(onAcknowledge).toHaveBeenCalledWith(event, 'REJECTED', null, 'dismissed');
  });

  it('preserves the last visible queue across a transient polling failure', async () => {
    await render();
    expect(textOf(view.root)).toContain('4006381333931');
    fetchInventoryPendingScans.mockRejectedValue(new Error('offline'));
    await act(async () => {
      view.update(<InventoryScannerPanel {...props({ refreshToken: 1 })} />);
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(textOf(view.root)).toContain('CONNECTED');
    expect(textOf(view.root)).toContain('4006381333931');
  });

  it('revokes the old active phone when the operation binding changes', async () => {
    await render();
    listScannerSessions.mockResolvedValue({ data: [] });
    fetchInventoryPendingScans.mockResolvedValue({ data: [] });
    await act(async () => {
      view.update(<InventoryScannerPanel {...props({ operation: 'lookup-2' })} />);
      await Promise.resolve();
    });
    expect(revokeScannerSession).toHaveBeenCalledWith('session-1');
  });

  it('revokes a pending pairing when leaving', async () => {
    listScannerSessions.mockResolvedValue({ data: [] });
    createInventoryScannerPairing.mockResolvedValue({
      data: {
        id: 'pairing-1', pairing_token: 'zp_pair_test', pairing_path: '/scanner?pair=zp_pair_test',
        expires_at: new Date(Date.now() + 5 * 60 * 1000).toISOString(),
      },
    });
    await render();
    const pair = view.root.findAllByType('button').find((node) => textOf(node).includes('Pair phone'));
    await act(async () => { await pair.props.onClick(); await Promise.resolve(); });
    expect(textOf(view.root)).toContain('Waiting for the phone…');

    act(() => view.unmount());
    view = null;
    expect(revokeScannerPairing).toHaveBeenCalledWith('pairing-1');
  });

  it('revokes the active phone when the workspace unmounts', async () => {
    await render();
    act(() => view.unmount());
    view = null;
    expect(revokeScannerSession).toHaveBeenCalledWith('session-1');
  });
});
