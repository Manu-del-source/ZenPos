import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import api from '../services/api';
import { printClosingSlip } from '../services/receiptPrinting';
import TillControl from './TillControl';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() }, apiError: (_, fallback) => fallback, logout: vi.fn() }));
vi.mock('../lib/tillReceipt', () => ({ tillText: row => row.status, printTill: vi.fn() }));
vi.mock('../services/receiptPrinting', () => ({ printerScope: () => 'store', printClosingSlip: vi.fn() }));
let view;
const me = { username: 'ian' };
const till = { id: 't', branch: 'b', is_active: true, fixed_float: '5000.00' };
const submit = () => act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
afterEach(() => {
  act(() => view?.unmount());
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

it('opens the available till without asking for an opening amount', async () => {
  vi.stubGlobal('localStorage', { setItem: vi.fn() });
  api.get.mockResolvedValue({ data: [till] });
  api.post.mockResolvedValue({ data: { id: 's' } });
  const select = vi.fn();
  await act(async () => { view = create(<TillControl branch="b" me={me} select={select} />); });
  expect(JSON.stringify(view.toJSON())).not.toMatch(/float|5000/i);
  await submit();
  expect(api.post).toHaveBeenCalledWith('/cash-sessions/open/', { till: 't' });
  expect(select).toHaveBeenCalledWith(expect.objectContaining({ open_session: { id: 's', opened_by: 'ian' } }));
});

it('submits the handover once and prints the server result', async () => {
  vi.stubGlobal('localStorage', { removeItem: vi.fn() });
  const current = { ...till, open_session: { id: 's', opening_cash: '5000.00' } };
  api.post.mockResolvedValue({ data: { till_report: { status: 'SHORT' } } });
  printClosingSlip.mockResolvedValue(true);
  await act(async () => { view = create(<TillControl current={current} me={me} branch="b" />); });
  act(() => view.root.findAllByProps({ type: 'number' })[0].props.onChange({ target: { value: '29800' } }));
  expect(JSON.stringify(view.toJSON())).not.toMatch(/float|5000/i);
  await submit();
  expect(api.post).toHaveBeenCalledWith('/cash-sessions/s/close/', {
    counted_cash: '29800', excludes_float: true, card_total: '0.00', held_here: 0,
  });
  expect(printClosingSlip).toHaveBeenCalledWith('store', 'SHORT');
  expect(view.root.findAllByType('form')).toHaveLength(0);
});
