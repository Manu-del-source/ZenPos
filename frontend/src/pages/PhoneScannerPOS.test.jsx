import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import api from '../services/api';
import POS from './POS';
import { usePOSStore } from '../store/posStore';

vi.mock('qz-tray', () => ({ default: {
  websocket: { isActive: () => true },
  printers: { find: vi.fn() },
  configs: { create: vi.fn((name) => name) },
  print: vi.fn(),
} }));

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
  apiError: (_e, fallback) => fallback,
}));
vi.mock('../hooks/useOfflineSync', () => ({
  default: () => ({ online: true, queued: [], conflicts: [], history: [], enqueue: vi.fn(), retryConflict: vi.fn() }),
}));
vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }));
vi.mock('../components/SaleReceipt', () => ({ default: ({ saleId }) => <div data-receipt={saleId}>Saved receipt</div> }));
vi.mock('qrcode', () => ({ default: { toDataURL: vi.fn(async () => 'data:qr') } }));

const product = { id: 'p1', name: 'Milk', price: '100.00', is_active: true, track_inventory: true, stock_level: 5 };
let view;
let pendingEvents;
const nodeText = (node) => (typeof node === 'string' ? node : (node.children || []).map(nodeText).join(''));
const button = (text) => view.root.findAllByType('button').find((node) => nodeText(node).includes(text));
const scanInput = () => view.root.findByProps({ 'aria-label': 'Scan product barcode' });

async function scan(code) {
  act(() => scanInput().props.onChange({ target: { value: code } }));
  await act(async () => scanInput().props.onKeyDown({ key: 'Enter', preventDefault() {} }));
}

async function flush(times = 4) {
  for (let index = 0; index < times; index += 1) {
    // eslint-disable-next-line no-await-in-loop
    await act(async () => {});
  }
}

beforeEach(async () => {
  vi.clearAllMocks();
  vi.useFakeTimers();
  pendingEvents = [];
  const local = { 'pos.till': 'till-1', 'pos.till.branch': 'branch-1', 'pos.cashSession': 'session-1' };
  const storage = {
    getItem: (key) => local[key] ?? null,
    setItem: vi.fn((key, value) => { local[key] = value; }),
    removeItem: vi.fn((key) => { delete local[key]; }),
  };
  vi.stubGlobal('localStorage', storage);
  vi.stubGlobal('sessionStorage', storage);
  vi.stubGlobal('window', { addEventListener: vi.fn(), removeEventListener: vi.fn(), location: { origin: '' } });
  vi.stubGlobal('document', { getElementById: () => null });
  vi.stubGlobal('navigator', { onLine: true });
  vi.stubGlobal('HTMLElement', class {});
  usePOSStore.getState().clearCart();
  api.post.mockResolvedValue({ data: {} });
  api.get.mockImplementation(async (url, config) => {
    if (url === '/auth/me/') {
      return { data: { username: 'cashier', default_branch: 'branch-1', branch_ids: ['branch-1'], permissions: ['sales.create'] } };
    }
    if (url === '/tills/till-1/') {
      return { data: { id: 'till-1', name: 'Till 1', branch: 'branch-1', is_active: true, open_session: { id: 'session-1', opened_by: 'cashier' } } };
    }
    if (url === '/business-units/') return { data: { results: [{ id: 'retail-1', name: 'Supermarket', is_active: true }] } };
    if (url === '/scanner/sessions/') {
      return { data: [{ id: 'scan-1', status: 'ACTIVE', device_label: 'Pixel phone', till_name: 'Till 1' }] };
    }
    if (url === '/scanner/events/pending/') return { data: pendingEvents };
    if (url === '/products/search/') {
      if (config?.params?.barcode === 'unknown-1') {
        const error = new Error('not found');
        error.response = { status: 404 };
        throw error;
      }
      return { data: product };
    }
    return { data: { results: [] } };
  });
  await act(async () => { view = create(<POS />); });
  await flush();
});

afterEach(() => {
  act(() => view?.unmount());
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const acks = () => api.post.mock.calls
  .filter(([url]) => String(url).startsWith('/scanner/events/'))
  .map(([url, payload]) => ({ url, payload }));

describe('POS phone scanner integration', () => {
  it('shows a compact connect button beside the barcode input', () => {
    expect(button('Phone scanner')).toBeTruthy();
    expect(view.root.findByProps({ 'aria-label': 'Phone connected' })).toBeTruthy();
  });

  it('adds a phone scan through the existing lookup and cart, then acks ADDED', async () => {
    pendingEvents = [{ id: 'ev-1', barcode: '111111' }];
    await act(async () => { vi.advanceTimersByTime(2000); });
    await flush();
    expect(usePOSStore.getState().cart).toHaveLength(1);
    expect(usePOSStore.getState().cart[0].quantity).toBe(1);
    expect(acks()).toEqual([
      { url: '/scanner/events/ev-1/ack/', payload: { outcome: 'ADDED', product: 'p1' } },
    ]);
  });

  it('does not add the same delivered event twice when it is polled again', async () => {
    pendingEvents = [{ id: 'ev-1', barcode: '111111' }];
    await act(async () => { vi.advanceTimersByTime(2000); });
    await flush();
    await act(async () => { vi.advanceTimersByTime(2000); });
    await flush();
    expect(usePOSStore.getState().cart[0].quantity).toBe(1);
    expect(acks()).toHaveLength(1);
  });

  it('increases quantity for an intentional repeat scan (new event id)', async () => {
    pendingEvents = [{ id: 'ev-1', barcode: '111111' }];
    await act(async () => { vi.advanceTimersByTime(2000); });
    await flush();
    pendingEvents = [{ id: 'ev-2', barcode: '111111' }];
    await act(async () => { vi.advanceTimersByTime(2000); });
    await flush();
    expect(usePOSStore.getState().cart[0].quantity).toBe(2);
    expect(acks()).toHaveLength(2);
  });

  it('acks NOT_FOUND for an unknown barcode without touching the cart', async () => {
    pendingEvents = [{ id: 'ev-9', barcode: 'unknown-1' }];
    await act(async () => { vi.advanceTimersByTime(2000); });
    await flush();
    expect(usePOSStore.getState().cart).toHaveLength(0);
    expect(acks()).toEqual([
      { url: '/scanner/events/ev-9/ack/', payload: { outcome: 'NOT_FOUND', reason: 'unknown_barcode' } },
    ]);
  });

  it('rejects phone scans as checkout_locked while payment is open', async () => {
    await scan('111111');
    expect(usePOSStore.getState().cart[0].quantity).toBe(1);
    act(() => button('Checkout').props.onClick());
    await flush();
    pendingEvents = [{ id: 'ev-locked', barcode: '111111' }];
    await act(async () => { vi.advanceTimersByTime(2000); });
    await flush();
    expect(usePOSStore.getState().cart[0].quantity).toBe(1);
    expect(acks()).toEqual([
      { url: '/scanner/events/ev-locked/ack/', payload: { outcome: 'REJECTED', reason: 'checkout_locked' } },
    ]);
  });

  it('keeps the USB scanner working alongside the phone', async () => {
    await scan('001');
    expect(usePOSStore.getState().cart[0].quantity).toBe(1);
    pendingEvents = [{ id: 'ev-1', barcode: '111111' }];
    await act(async () => { vi.advanceTimersByTime(2000); });
    await flush();
    expect(usePOSStore.getState().cart[0].quantity).toBe(2);
  });
});
