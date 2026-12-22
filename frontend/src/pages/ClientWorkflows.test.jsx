import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import api from '../services/api';
import ManualMpesaPayment from '../components/ManualMpesaPayment';
import Reports from './Reports';
import Shift from './Shift';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() }, apiError: (_, fallback) => fallback }));
let view;
afterEach(() => {
  act(() => view?.unmount());
  vi.resetAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it('restores an auto-selected own shift and clears it when reassigned', async () => {
  const storage = new Map();
  vi.stubGlobal('localStorage', {
    getItem: (key) => storage.get(key),
    setItem: (key, value) => storage.set(key, value),
    removeItem: (key) => storage.delete(key),
  });
  const till = { id: 't1', branch: 'b1', name: 'Main', is_active: true };
  api.get.mockResolvedValueOnce({ data: [{ ...till, open_session: { id: 's1', opened_by: 'sam' } }] })
    .mockResolvedValueOnce({ data: [{ ...till, open_session: { id: 's2', opened_by: 'alex' } }] });
  await act(async () => { view = create(<Shift user={{ username: 'sam' }} />); });
  expect(storage.get('pos.cashSession')).toBe('s1');
  expect(storage.get('pos.till')).toBe('t1');
  await act(async () => view.root.findAllByType('button').find((node) => node.children.join('').includes('Refresh')).props.onClick());
  expect(storage.has('pos.cashSession')).toBe(false);
  expect(storage.has('pos.till')).toBe(false);
});

it('keeps purchasing totals visible when the returns report fails', async () => {
  api.get.mockImplementation(async (url) => {
    if (url === '/analytics/returns/') throw new Error('Unavailable');
    return { data: url === '/analytics/purchasing/' ? { order_count: 42 } : [] };
  });
  await act(async () => { view = create(<Reports />); });
  expect(view.root.findByProps({ role: 'alert' }).children.join('')).toContain('Report unavailable');
  expect(view.root.findAllByType('dd').some((node) => node.children.includes('42'))).toBe(true);
});

it.each([{}, { sale: 'other' }, { amount: '90.00' }, { manual_shortcode: '9999' }, { provider_reference: 'DIFFERENT' }])(
  'requires matching merchant details before confirming %j', async (override) => {
    vi.stubEnv('VITE_LOCAL_TILL', 'true');
    vi.stubGlobal('navigator', { onLine: false });
    const onConfirmed = vi.fn();
    api.get.mockResolvedValue({ data: { results: [{ id: 'a', shortcode: '1234' }] } });
    api.post.mockResolvedValue({ data: {
      status: 'COMPLETED', manual_confirmation: true, sale: 's', manual_shortcode: '1234',
      amount: '100.00', provider_reference: 'TEST1234AB', ...override,
    } });
    await act(async () => {
      view = create(<ManualMpesaPayment branch="b" saleId="s" total={100} onConfirmed={onConfirmed} />);
    });
    const input = (label, value) => act(() => view.root.findByProps({ 'aria-label': label }).props.onChange({ target: { value } }));
    input('M-Pesa transaction code', 'TEST1234AB');
    input('Merchant amount received', '100');
    act(() => view.root.findByProps({ type: 'checkbox' }).props.onChange({ target: { checked: true } }));
    await act(async () => view.root.findByType('form').props.onSubmit({ preventDefault() {} }));
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(onConfirmed).toHaveBeenCalledTimes(Object.keys(override).length ? 0 : 1);
  },
);

it('submits the card portion separately from counted notes and coins at close', async () => {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() });
  const till = { id: 't1', branch: 'b1', name: 'Restaurant', is_active: true };
  api.get.mockResolvedValueOnce({ data: [{ ...till, open_session: { id: 's1', opened_by: 'sam' } }] })
    .mockResolvedValueOnce({ data: [till] });
  api.post.mockResolvedValueOnce({ data: {
    id: 's1', card_total: '250.00', counted_cash: '750.00', expected_cash: '750.00',
    cash_variance: '0.00', closed_at: '2026-12-19T12:00:00Z', till_name: 'Restaurant',
  } });
  await act(async () => { view = create(<Shift user={{ username: 'sam' }} />); });
  act(() => {
    view.root.findByProps({ 'aria-label': 'Card payments entered as cash (KES)' })
      .props.onChange({ target: { value: '250.00' } });
    view.root.findByProps({ placeholder: 'e.g. 12500.00' })
      .props.onChange({ target: { value: '750.00' } });
  });
  expect(view.root.findByProps({ type: 'checkbox' }).props.required).toBe(true);
  await act(async () => view.root.findByType('form').props.onSubmit({ preventDefault() {} }));
  expect(api.post).toHaveBeenCalledWith('/cash-sessions/s1/close/', {
    card_total: '250.00', counted_cash: '750.00', notes: '',
  });
  expect(JSON.stringify(view.toJSON())).toContain('Print closing receipt');
});
