import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import Orders from './Orders';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn() }, apiError: () => 'Request failed' }));
vi.mock('../App', () => ({ can: (user, code) => user.permissions.includes(code) }));
vi.mock('../components/SaleReceipt', () => ({ default: ({ saleId }) => <div data-receipt={saleId} /> }));
const sale = { id: 'sale1', sale_number: 'SALE-1', status: 'COMPLETED', payment_status: 'PAID', payment_method: 'CASH', created_at: '2026-11-28T10:00:00Z', total_amount: '100', items: [], payments: [] };
let view;
afterEach(() => { act(() => view?.unmount()); vi.clearAllMocks(); });

it.each([false, true])('history retains details/reprinting and gates return requests: %s', async (returnsAllowed) => {
  const permissions = ['sales.view', ...(returnsAllowed ? ['returns.request'] : [])];
  api.get.mockImplementation(async (url) => ({ data: url === '/sales/' ? { results: [sale], count: 1 } : sale }));
  await act(async () => { view = create(<Orders user={{ permissions }} />); });
  await act(async () => view.root.findByProps({ 'aria-label': 'View sale' }).props.onClick());
  const texts = view.root.findAllByType('button').map((button) => button.children.filter((child) => typeof child === 'string').join(''));
  expect(texts.some((text) => text.includes('Return items'))).toBe(returnsAllowed);
  expect(texts.some((text) => text.includes('Void sale'))).toBe(false);
  act(() => view.root.findByProps({ 'aria-label': 'Print receipt' }).props.onClick());
  expect(view.root.findByProps({ 'data-receipt': 'sale1' })).toBeTruthy();
  expect(api.get).toHaveBeenCalledWith('/sales/sale1/');
});

it('does not display an unsettled M-Pesa sale as paid', async () => {
  const pendingSale = { ...sale, payment_method: 'MPESA', payment_status: 'PENDING' };
  api.get.mockImplementation(async () => ({ data: { results: [pendingSale], count: 1 } }));
  await act(async () => { view = create(<Orders user={{ permissions: ['sales.view'] }} />); });
  const labels = view.root.findAllByType('span').map((node) => node.children.join(''));
  expect(labels).toContain('PENDING');
  expect(labels).not.toContain('PAID');
});
