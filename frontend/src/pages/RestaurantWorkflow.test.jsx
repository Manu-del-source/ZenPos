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
const table = { id: 'table-1', name: 'T1', capacity: 4, is_active: true, occupied: false };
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
    if (path === '/restaurant-tables/') return paginated([table]);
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
    view.root.findByProps({ 'aria-label': 'Table reference' }).props.onChange({ target: { value: table.id } });
    view.root.findByProps({ 'aria-label': 'Add Tea' }).props.onClick();
  });
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledTimes(1);
  const first = api.post.mock.calls[0][1];
  expect(first).toMatchObject({
    branch: branch.id, business_unit: unit.id, table: table.id,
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
  const mark = view.root.findAllByType('button').find((button) => button.children.includes('Mark all ready'));
  expect(mark).toBeTruthy();
  await act(async () => { await mark.props.onClick(); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/ticket-1/ready/', {});
  expect(view.root.findAllByType('button').some((button) => button.children.includes('Mark ready'))).toBe(false);
});

it('cashier settles served order from the saved bill and can recover the paid receipt', async () => {
  const cashier = { ...user, username: 'cashier', permissions: ['restaurant.orders.view', 'sales.create', 'sales.view'] };
  let billing = { status: 'UNBILLED' };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/tills/') return paginated([{ id: 'till-1', branch: branch.id, name: 'Restaurant till', is_active: true, open_session: { opened_by: 'cashier' } }]);
    if (path === '/restaurant-orders/') return paginated([{
      id: 'order-1', order_number: 'R-1', branch: branch.id, status: 'SERVED', table_reference: 'T1',
      total_amount: '100.00', items: [{ id: 1, product_name: 'Tea', quantity: 2 }], billing,
    }]);
    throw new Error('Unexpected request');
  });
  api.post.mockImplementation(async () => {
    billing = { status: 'PAID', sale_id: 'sale-1', sale_number: 'SALE-1' };
    return { data: { billing }, status: 201 };
  });
  await act(async () => { view = create(<RestaurantOrders user={cashier} />); });
  const checkout = view.root.findAllByType('button').find((button) => button.children.includes('Checkout'));
  await act(async () => { checkout.props.onClick(); });
  const field = view.root.findByProps({ 'aria-label': 'Restaurant cash received' });
  await act(async () => { field.props.onChange({ target: { value: '150.00' } }); });
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/order-1/checkout/', {
    cash_received: '150.00', payment_method: 'CASH', till: 'till-1',
  });
  expect(JSON.stringify(view.toJSON())).toContain('Paid');
  expect(view.root.findAllByType('button').some((button) => button.children.includes('View receipt'))).toBe(true);
});

it('cashier sends STK only for an existing unpaid bill and cannot repeat while pending', async () => {
  const cashier = { ...user, username: 'cashier', permissions: ['restaurant.orders.view', 'sales.create', 'sales.view'] };
  let billing = { status: 'UNPAID', sale_id: 'sale-1', payment_method: 'MPESA' };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/') return paginated([{
      id: 'order-1', order_number: 'R-1', branch: branch.id, status: 'SERVED', total_amount: '100.00', items: [], billing,
    }]);
    if (path === '/payments/pay-1/') return { data: { status: 'PENDING' } };
    throw new Error('Unexpected request');
  });
  api.post.mockImplementation(async () => {
    billing = { ...billing, status: 'PENDING', pending_payment_id: 'pay-1' };
    return { data: { id: 'pay-1', status: 'PENDING' } };
  });
  await act(async () => { view = create(<RestaurantOrders user={cashier} />); });
  await act(async () => { view.root.findByProps({ 'aria-label': 'Restaurant M-Pesa phone' }).props.onChange({ target: { value: '0722000000' } }); });
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/payments/', { sale: 'sale-1', method: 'MPESA', phone: '0722000000' });
  expect(JSON.stringify(view.toJSON())).not.toContain('0722000000');
  expect(view.root.findAllByType('form')).toHaveLength(0);
  const check = view.root.findAllByType('button').find((button) => button.children.includes('Check M-Pesa status'));
  expect(check).toBeTruthy();
  await act(async () => { await check.props.onClick(); });
  expect(api.get).toHaveBeenCalledWith('/payments/pay-1/');
  expect(api.post).toHaveBeenCalledTimes(1);
});

it('waiter can see payment status but never checkout or send a payment prompt', async () => {
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.serve'] };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    return paginated([{ id: 'order-1', order_number: 'R-1', branch: branch.id, status: 'SERVED',
      total_amount: '100.00', items: [], billing: { status: 'UNBILLED' } }]);
  });
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  expect(JSON.stringify(view.toJSON())).toContain('Not billed');
  expect(view.root.findAllByType('button').some((button) => button.children.includes('Checkout'))).toBe(false);
  expect(api.post).not.toHaveBeenCalled();
});


it('waiter cannot choose an occupied table and menu requests specify department', async () => {
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.create'] };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/menu/') return paginated([menuItem]);
    if (path === '/restaurant-tables/') return paginated([{ ...table, occupied: true }]);
    return paginated([]);
  });
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  await act(async () => { await vi.advanceTimersByTimeAsync(250); });
  expect(api.get).toHaveBeenCalledWith('/restaurant-orders/menu/', expect.objectContaining({
    params: expect.objectContaining({ business_unit: unit.id, branch: branch.id }),
  }));
  expect(view.root.findAllByType('option').find((option) => option.props.value === table.id).props.disabled).toBe(true);
  await act(async () => { view.root.findByProps({ 'aria-label': 'Add Tea' }).props.onClick(); });
  const submit = view.root.findAllByType('button').find((button) => button.props.type === 'submit');
  expect(submit.props.disabled).toBe(true);
  expect(api.post).not.toHaveBeenCalled();
});

it('waiter adds to a served unbilled order and retries the identical round after network failure', async () => {
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.create'] };
  let order = {
    id: 'order-1', order_number: 'R-1', branch: branch.id, table_reference: 'T1',
    status: 'SERVED', revision: 2, total_amount: '100.00',
    items: [{ id: 1, product_name: 'Tea', quantity: 2, preparation_status: 'SERVED' }],
    billing: { status: 'UNBILLED' },
  };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/menu/') return paginated([menuItem]);
    if (path === '/restaurant-tables/') return paginated([{ ...table, occupied: true }]);
    if (path === '/restaurant-orders/') return paginated([order]);
    throw new Error(`Unexpected endpoint: ${path}`);
  });
  api.post.mockRejectedValueOnce(new Error('Network Error')).mockImplementationOnce(async () => {
    order = { ...order, status: 'SENT', revision: 3, total_amount: '150.00' };
    return { data: order, status: 201 };
  });
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  const add = view.root.findAllByType('button').find((button) =>
    button.children.some((child) => typeof child === 'string' && child.trim() === 'Add items'));
  await act(async () => { add.props.onClick(); });
  await act(async () => { await vi.advanceTimersByTimeAsync(250); });
  expect(view.root.findAllByProps({ 'aria-label': 'Table reference' })).toHaveLength(0);
  await act(async () => { view.root.findByProps({ 'aria-label': 'Add Tea' }).props.onClick(); });
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  const first = api.post.mock.calls[0];
  expect(first[0]).toBe('/restaurant-orders/order-1/add-items/');
  expect(first[1]).toMatchObject({
    expected_status: 'SERVED', revision: 2,
    items: [{ product: menuItem.id, quantity: 1, notes: '' }],
  });
  expect(first[1].client_reference).toBeTruthy();
  expect(view.root.findAllByType('button').find((button) => button.children.includes('Discard & return')).props.disabled).toBe(true);
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post.mock.calls[1]).toEqual(first);
  expect(JSON.stringify(view.toJSON())).toContain('Sent to kitchen');
});

it('kitchen sends the observed revision when marking an additional round ready', async () => {
  const cook = { ...user, permissions: ['restaurant.kitchen.view', 'restaurant.kitchen.ready'] };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/kitchen/') return paginated([{
      id: 'ticket-1', order_number: 'R-001', table_reference: 'T1', status: 'SENT', revision: 4,
      items: [{ id: 1, product_name: 'Tea', quantity: 1, addition: 'new-round', preparation_status: 'SENT' }],
    }]);
    throw new Error(`Unexpected endpoint: ${path}`);
  });
  api.post.mockResolvedValue({ data: { status: 'READY' } });
  await act(async () => { view = create(<KitchenDisplay user={cook} />); });
  expect(JSON.stringify(view.toJSON())).toContain('Additional item');
  const mark = view.root.findAllByType('button').find((button) => button.children.includes('Mark all ready'));
  await act(async () => { await mark.props.onClick(); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/ticket-1/ready/', { revision: 4 });
});

it('kitchen marks one item ready without waiting for the rest of the ticket', async () => {
  const cook = { ...user, permissions: ['restaurant.kitchen.view', 'restaurant.kitchen.ready'] };
  let items = [
    { id: 1, product_name: 'Tea', quantity: 1, notes: '', preparation_status: 'SENT' },
    { id: 2, product_name: 'Cake', quantity: 1, notes: '', preparation_status: 'SENT' },
  ];
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/kitchen/') return paginated([{
      id: 'ticket-1', order_number: 'R-001', table_reference: 'T1', status: 'SENT', revision: 2, items,
    }]);
    throw new Error(`Unexpected endpoint: ${path}`);
  });
  api.post.mockImplementation(async (url) => {
    items = items.map((item) => (url.endsWith(`items/${item.id}/ready/`) ? { ...item, preparation_status: 'READY' } : item));
    return { data: { status: 'SENT' } };
  });
  await act(async () => { view = create(<KitchenDisplay user={cook} />); });
  const teaReady = view.root.findByProps({ 'aria-label': 'Mark Tea ready' });
  await act(async () => { await teaReady.props.onClick(); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/ticket-1/items/1/ready/', { revision: 2 });
  // The other line is still on the pass with its own ready control.
  expect(view.root.findAllByProps({ 'aria-label': 'Mark Cake ready' })).toHaveLength(1);
});

it('waiter cancels one line with a mandatory reason and transfers a table', async () => {
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.create', 'restaurant.orders.cancel'] };
  let order = {
    id: 'order-1', order_number: 'R-1', branch: branch.id, table: table.id, order_type: 'DINE_IN',
    table_reference: 'T1', status: 'SENT', revision: 3, total_amount: '150.00',
    items: [
      { id: 1, product_name: 'Tea', quantity: 1, preparation_status: 'SENT' },
      { id: 2, product_name: 'Cake', quantity: 1, preparation_status: 'SENT' },
    ],
    billing: { status: 'UNBILLED' },
  };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-tables/') return paginated([
      { ...table, occupied: true },
      { id: 'table-2', name: 'T2', capacity: 4, is_active: true, occupied: false },
    ]);
    if (path === '/restaurant-orders/') return paginated([order]);
    throw new Error(`Unexpected endpoint: ${path}`);
  });
  api.post.mockImplementation(async (url, payload) => {
    if (url.endsWith('/items/1/cancel/')) {
      order = { ...order, revision: 4, total_amount: '50.00',
        items: order.items.map((item) => (item.id === 1 ? { ...item, preparation_status: 'CANCELLED' } : item)) };
      return { data: order };
    }
    if (url.endsWith('/transfer/')) return { data: { ...order, table: payload.table, table_reference: 'T2' } };
    return { data: order };
  });
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  const cancelLine = view.root.findByProps({ 'aria-label': 'Cancel item Tea' });
  await act(async () => { cancelLine.props.onClick(); });
  expect(api.post).not.toHaveBeenCalled();
  const reasonInput = view.root.findByProps({ 'aria-label': 'Item cancellation reason for Tea' });
  await act(async () => { reasonInput.props.onChange({ target: { value: 'Spilled' } }); });
  const confirm = view.root.findAllByType('button').find((button) => button.children.includes('Confirm item cancellation'));
  await act(async () => { await confirm.props.onClick(); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/order-1/items/1/cancel/', { revision: 3, reason: 'Spilled' });

  const transfer = view.root.findAllByType('button').find((button) => button.children.includes('Transfer table'));
  await act(async () => { transfer.props.onClick(); });
  const destination = view.root.findByProps({ 'aria-label': 'Destination table' });
  expect(destination.props.children.length).toBeGreaterThan(1);
  await act(async () => { destination.props.onChange({ target: { value: 'table-2' } }); });
  const transferForm = view.root.findAllByType('form').find((form) => form.props.onSubmit?.name === 'submit' && form.findAllByType('select').some((select) => select.props['aria-label'] === 'Destination table'));
  await act(async () => { await transferForm.props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/order-1/transfer/', { table: 'table-2', revision: 4 });
});
