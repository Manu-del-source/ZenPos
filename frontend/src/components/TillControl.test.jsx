import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import api, { logout } from '../services/api';
import { printClosingSlip, resolveReceiptPrinter } from '../services/receiptPrinting';
import TillControl from './TillControl';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() }, apiError: (_, fallback) => fallback, logout: vi.fn() }));
vi.mock('../lib/tillReceipt', () => ({ tillText: row => row.status, printTill: vi.fn() }));
vi.mock('../services/receiptPrinting', () => ({ printerScope: () => 'store', resolveReceiptPrinter: vi.fn(), printClosingSlip: vi.fn() }));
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
  api.get.mockResolvedValue({ data: { unsettled: 1 } });
  resolveReceiptPrinter.mockResolvedValue({ autoPrint: true, printer: 'Thermal' });
  printClosingSlip.mockResolvedValue(true);
  await act(async () => { view = create(<TillControl current={current} me={me} branch="b" />); });
  act(() => view.root.findAllByProps({ type: 'number' })[0].props.onChange({ target: { value: '29800' } }));
  expect(JSON.stringify(view.toJSON())).not.toMatch(/float|5000/i);
  await submit();
  expect(api.post).not.toHaveBeenCalled();
  expect(view.root.findByProps({ role: 'alert' }).children.join('')).toContain('1 unsettled sale');
  await submit();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/cash-sessions/s/close/', {
    counted_cash: '29800', excludes_float: true, card_total: '0.00', held_here: 0,
  });
  expect(printClosingSlip).toHaveBeenCalledWith('store', 'SHORT');
  expect(logout).toHaveBeenCalledTimes(1);
  expect(view.root.findAllByType('pre')).toHaveLength(0);
  expect(JSON.stringify(view.toJSON())).not.toContain('SHORT');
  expect(view.root.findAllByType('form')).toHaveLength(0);
});

it.each(['unconfigured', 'disconnected'])('keeps the till closed when printing is %s', async mode => {
  vi.stubGlobal('localStorage', { removeItem: vi.fn() });
  const current = { ...till, open_session: { id: 's' } };
  api.get.mockResolvedValue({ data: { unsettled: 0 } });
  api.post.mockResolvedValue({ data: { till_report: { status: 'BALANCED' } } });
  resolveReceiptPrinter.mockResolvedValue({ autoPrint: true, printer: mode === 'unconfigured' ? '' : 'Thermal' });
  if (mode === 'unconfigured') printClosingSlip.mockResolvedValue(false);
  else printClosingSlip.mockRejectedValue(new Error('Printer offline'));
  await act(async () => { view = create(<TillControl current={current} me={me} branch="b" />); });
  act(() => view.root.findAllByProps({ type: 'number' })[0].props.onChange({ target: { value: '0' } }));
  await submit();
  await submit();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(view.root.findByProps({ role: 'status' }).children.join('')).toContain('Report saved');
  expect(view.root.findAllByType('form')).toHaveLength(0);
  expect(JSON.stringify(view.toJSON())).not.toContain('BALANCED');
  expect(logout).not.toHaveBeenCalled();
});

it('starts selling without prior till registration for a floating cashier', async () => {
  vi.stubGlobal('localStorage', { setItem: vi.fn() });
  api.get.mockResolvedValue({ data: [] });
  const row = { ...till, open_session: { id: 's', opened_by: 'ian' } };
  api.post.mockResolvedValue({ data: row });
  const select = vi.fn();
  const cashier = { ...me, permissions: ['cash.open'], cashier_station: { branch: 'b', till: null } };
  await act(async () => { view = create(<TillControl branch="b" me={cashier} select={select} />); });
  expect(JSON.stringify(view.toJSON())).toContain('Start selling');
  await submit();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/tills/start/', { branch: 'b' });
  expect(select).toHaveBeenCalledWith(row);
});

it('never replaces a fixed till when it is unavailable', async () => {
  api.get.mockResolvedValue({ data: [] });
  const cashier = { ...me, permissions: ['cash.open'], cashier_station: { branch: 'b', till: 'fixed' } };
  await act(async () => { view = create(<TillControl branch="b" me={cashier} />); });
  await submit();
  expect(api.post).not.toHaveBeenCalled();
});
