import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import api from '../services/api';
import ManualMpesaPayment from '../components/ManualMpesaPayment';
import ManualMpesaReview from '../components/ManualMpesaReview';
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

const payment = (overrides = {}) => ({
  status: 'COMPLETED', manual_confirmation: true, sale: 's', method: 'MPESA', source: 'MANUAL',
  amount: '100.00', provider_reference: '', ...overrides,
});

it('prefills the amount and completes with Enter without a shortcode, reference or checkbox', async () => {
  vi.stubEnv('VITE_LOCAL_TILL', 'true');
  vi.stubGlobal('navigator', { onLine: false });
  const onConfirmed = vi.fn();
  let resolve;
  api.post.mockImplementation(() => new Promise((done) => { resolve = done; }));
  await act(async () => { view = create(<ManualMpesaPayment branch="b" saleId="s" total={100} onConfirmed={onConfirmed} />); });
  expect(view.root.findByProps({ 'aria-label': 'Amount received (KES)' }).props.value).toBe('100.00');
  expect(view.root.findByProps({ 'aria-label': 'M-Pesa transaction reference' }).props.required).toBeUndefined();
  expect(view.root.findAllByProps({ type: 'checkbox' })).toHaveLength(0);
  expect(view.root.findAllByType('select')).toHaveLength(0);
  expect(api.get).not.toHaveBeenCalled();
  const form = view.root.findByType('form');
  const enter = { key: 'Enter', target: { tagName: 'INPUT' }, preventDefault() {} };
  act(() => { form.props.onKeyDown(enter); form.props.onKeyDown(enter); });
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/payments/manual-confirm/', { sale: 's', amount: '100.00' });
  await act(async () => { resolve({ data: payment() }); });
  expect(onConfirmed).toHaveBeenCalledTimes(1);
  expect(JSON.stringify(view.toJSON())).toContain('Manual M-Pesa payment recorded.');
});

it.each([{}, { sale: 'other' }, { amount: '90.00' }, { provider_reference: 'DIFFERENT' }])(
  'checks supplied references and returned payment identity before confirming %j', async (override) => {
    const onConfirmed = vi.fn();
    api.post.mockResolvedValue({ data: payment({ provider_reference: 'TEST1234AB', ...override }) });
    await act(async () => { view = create(<ManualMpesaPayment branch="b" saleId="s" total={100} onConfirmed={onConfirmed} />); });
    act(() => view.root.findByProps({ 'aria-label': 'M-Pesa transaction reference' }).props.onChange({ target: { value: 'test1234ab' } }));
    await act(async () => view.root.findByType('form').props.onSubmit({ preventDefault() {} }));
    expect(api.post).toHaveBeenCalledWith('/payments/manual-confirm/', { sale: 's', amount: '100.00', receipt: 'TEST1234AB' });
    expect(onConfirmed).toHaveBeenCalledTimes(Object.keys(override).length ? 0 : 1);
  },
);

it('blocks insufficient and excessive amounts and permits only an affordable split portion', async () => {
  await act(async () => { view = create(<ManualMpesaPayment branch="b" saleId="s" total={100} />); });
  const amount = () => view.root.findByProps({ 'aria-label': 'Amount received (KES)' });
  const form = () => view.root.findByType('form');
  const complete = () => view.root.findByType('button');
  for (const value of ['99.99', '100.01']) {
    act(() => amount().props.onChange({ target: { value } }));
    expect(complete().props.disabled).toBe(true);
    await act(async () => form().props.onSubmit({ preventDefault() {} }));
    expect(view.root.findByProps({ role: 'alert' }).children.join('')).toContain('outstanding balance');
  }
  expect(api.post).not.toHaveBeenCalled();
  await act(async () => view.update(<ManualMpesaPayment branch="b" saleId="split" total={100} split />));
  act(() => amount().props.onChange({ target: { value: '25.50' } }));
  expect(complete().props.disabled).toBe(false);
  api.post.mockResolvedValue({ data: payment({ sale: 'split', amount: '25.50' }) });
  await act(async () => form().props.onSubmit({ preventDefault() {} }));
  expect(api.post).toHaveBeenCalledWith('/payments/manual-confirm/', { sale: 'split', amount: '25.50' });
});

it('lets a supervisor review a reference-free manual payment with a separate statement confirmation', async () => {
  const row = { id: 'p1', sale_number: 'SALE-1', branch_name: 'Westlands', amount: '100.00',
    received_by_name: 'cashier', created_at: '2026-12-26T08:00:00Z', provider_reference: '', manual_shortcode: null };
  api.get.mockResolvedValueOnce({ data: { results: [row] } }).mockResolvedValue({ data: { results: [] } });
  api.post.mockResolvedValue({ data: {} });
  await act(async () => { view = create(<ManualMpesaReview />); });
  expect(JSON.stringify(view.toJSON())).toContain('No merchant account');
  expect(JSON.stringify(view.toJSON())).toContain('No reference');
  await act(async () => view.root.findAllByType('button').find((button) => button.children.includes('Match')).props.onClick());
  const fields = view.root.findAllByType('input');
  expect(fields[0].props.required).toBe(false);
  expect(fields[1].props.required).toBe(true);
  expect(fields[2].props.type).toBe('checkbox');
  const submit = view.root.findAllByType('button').find((button) => button.children.includes('Record statement review'));
  expect(submit.props.disabled).toBe(true);
  act(() => fields[1].props.onChange({ target: { value: '100.00' } }));
  act(() => view.root.findByProps({ type: 'checkbox' }).props.onChange({ target: { checked: true } }));
  await act(async () => view.root.findByType('form').props.onSubmit({ preventDefault() {} }));
  expect(api.post).toHaveBeenCalledWith('/payments/p1/manual-reconcile/', { amount: '100.00', confirmed: true });
  expect(JSON.stringify(view.toJSON())).toContain('No pending reviews');
});

it('submits the card portion separately from counted notes and coins at close', async () => {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() });
  const till = { id: 't1', branch: 'b1', name: 'Restaurant', is_active: true };
  api.get.mockResolvedValueOnce({ data: [{ ...till, open_session: { id: 's1', opened_by: 'sam', mpesa_total: '350.00' } }] })
    .mockResolvedValueOnce({ data: [till] });
  api.post.mockResolvedValueOnce({ data: {
    id: 's1', card_total: '250.00', mpesa_total: '350.00', counted_cash: '750.00', expected_cash: '750.00',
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
    card_total: '250.00', counted_cash: '750.00', excludes_float: true, notes: '',
  });
  expect(JSON.stringify(view.toJSON())).toContain('Print closing receipt');
  expect(JSON.stringify(view.toJSON())).toContain('M-Pesa received (not drawer cash)');
  expect(JSON.stringify(view.toJSON())).toContain('350.00');
});
