import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import api from '../services/api';
import RestaurantOrders from './RestaurantOrders';
import KitchenDisplay from './KitchenDisplay';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn() },
  apiError: (_error, fallback) => fallback,
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

const branch = { id: 'branch-1', name: 'Nairobi', is_active: true };
const unit = { id: 'unit-1', branch: branch.id, name: 'Restaurant', unit_type: 'RESTAURANT', is_active: true };
const menuItem = { id: 'product-1', name: 'Tea', sku: 'TEA', price: '50.00' };
const user = { id: 'staff-1', default_branch: branch.id, organization: 'org', business_type: 'HYBRID' };
const paginated = (rows) => ({ data: { count: rows.length, results: rows } });
let view;

beforeEach(() => {
  vi.useFakeTimers();
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/menu/') return paginated([menuItem]);
    return paginated([]);
  });
});

afterEach(() => {
  if (view) act(() => view.unmount());
  view = undefined;
  vi.useRealTimers();
  vi.resetAllMocks();
});

it('waiter retries the exact order reference after an uncertain submission', async () => {
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.create'] };
  api.post.mockRejectedValueOnce(new Error('Network Error')).mockResolvedValueOnce({ data: { order_number: 'R-1' } });
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  await act(async () => { await vi.advanceTimersByTimeAsync(250); });
  await act(async () => {
    view.root.findByProps({ 'aria-label': 'Table reference' }).props.onChange({ target: { value: 'T1' } });
    view.root.findByProps({ 'aria-label': 'Add Tea' }).props.onClick();
  });
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledTimes(1);
  const first = api.post.mock.calls[0][1];
  expect(first).toMatchObject({
    branch: branch.id, business_unit: unit.id, table_reference: 'T1',
    items: [{ product: menuItem.id, quantity: 1, notes: '' }],
  });
  expect(first.client_reference).toBeTruthy();
  expect(view.root.findByProps({ 'aria-label': 'Table reference' }).props.disabled).toBe(true);
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post.mock.calls[1][1]).toEqual(first);
  expect(view.root.findByProps({ 'aria-label': 'Table reference' }).props.disabled).toBe(false);
});

it('kitchen staff receive preparation tickets and mark them ready without prices', async () => {
  const cook = { ...user, permissions: ['restaurant.kitchen.view', 'restaurant.kitchen.ready'] };
  let status = 'SENT';
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/kitchen/') return paginated([{
      id: 'ticket-1', order_number: 'R-001', table_reference: 'T1', status,
      items: [{ id: 1, product_name: 'Tea', quantity: 2, notes: 'No sugar' }],
    }]);
    throw new Error(`Unexpected endpoint: ${path}`);
  });
  api.post.mockImplementation(async () => { status = 'READY'; return { data: { status } }; });
  await act(async () => { view = create(<KitchenDisplay user={cook} />); });
  expect(JSON.stringify(view.toJSON())).toContain('No sugar');
  expect(JSON.stringify(view.toJSON())).not.toContain('KES');
  const mark = view.root.findAllByType('button').find((button) => button.children.includes('Mark ready'));
  expect(mark).toBeTruthy();
  await act(async () => { await mark.props.onClick(); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/ticket-1/ready/', {});
  expect(view.root.findAllByType('button').some((button) => button.children.includes('Mark ready'))).toBe(false);
});
