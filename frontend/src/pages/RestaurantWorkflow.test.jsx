import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import api from '../services/api';
import RestaurantOrders from './RestaurantOrders';
import { SlipContent } from '../components/restaurant/PaymentSlip';
import { parseSlip, printableSlip, slipCode } from '../lib/restaurantSlip';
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
    view.root.findByProps({ type: 'checkbox' }).props.onChange({ target: { checked: true } });
  });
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

const restaurantCashier = {
  ...user, roles: ['CASHIER'], username: 'cashier',
  permissions: ['restaurant.orders.view', 'sales.create', 'sales.view', 'cash.open'],
  cashier_station: { branch: branch.id, unit: unit.id, unitName: unit.name, till: 'till1', tillName: 'Restaurant Till 01', restaurant: true },
};
const served = {
  id: 'order-a', order_number: 'R-AC1234BDEF', revision: 5, business_unit: unit.id, branch: branch.id, status: 'SERVED', table_reference: 'Table 4',
  total_amount: '100.00', billing: { status: 'UNBILLED' },
  items: [
    { id: 1, product_name: 'Tea', quantity: 2, line_total: '100.00' },
    { id: 2, product_name: 'Coffee', quantity: 1, preparation_status: 'CANCELLED' },
  ],
};

function queueFixture(getRows) {
  api.get.mockImplementation(async (path, options) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/') return paginated(getRows(options.params));
    return paginated([]);
  });
}

async function scan(code = 'AC1234BDEF-5') {
  act(() => view.root.findByProps({ 'aria-label': 'Bill number' }).props.onChange({ target: { value: code } }));
  await act(async () => view.root.findByType('form').props.onSubmit({ preventDefault() {} }));
}

const checkoutButton = () => view.root.findAllByType('button').find(button => button.children.includes('Checkout'));

it('prints only the served items and authoritative total on an unpaid customer bill', () => {
  expect(printableSlip(served)).toBe(true);
  expect(printableSlip({ ...served, status: 'READY' })).toBe(false);
  expect(printableSlip({ ...served, billing: { status: 'PAID' } })).toBe(false);
  expect(printableSlip({ ...served, billing: { status: 'UNBILLED', split: true } })).toBe(false);
  expect(parseSlip(slipCode(served))).toEqual({ number: served.order_number, revision: 5 });
  act(() => { view = create(<SlipContent order={served} shop="Demo" />); });
  const rendered = JSON.stringify(view.toJSON());
  expect(rendered).toContain('UNPAID BILL');
  expect(rendered).toContain('Bill number');
  expect(rendered).toContain('100.00');
  expect(rendered).toContain('Tea');
  expect(rendered).not.toContain('Coffee');
  expect(view.root.findByType('strong').children).toEqual(['AC1234BDEF-5']);
  expect(view.root.findAllByType('rect').length).toBeGreaterThan(30);
  expect(api.post).not.toHaveBeenCalled();
});

it('accepts spaces from printed bills while requiring the full order and revision', () => {
  const spaced = 'F 0 B 9 A D 1 E 4 7 - 5';
  expect(parseSlip(spaced)).toEqual({ number: 'R-F0B9AD1E47', revision: 5 });
  expect(parseSlip(spaced)).toEqual(parseSlip('F0B9AD1E47-5'));
  expect(parseSlip('F0B9AD1E47')).toBeNull();
  expect(parseSlip('F0B9AD1E47 5')).toBeNull();
  expect(parseSlip('F0B9AD1E4-5')).toBeNull();
});

it('waiter can print an unpaid bill without gaining any checkout controls', async () => {
  queueFixture(() => [served]);
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.serve'] };
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  expect(JSON.stringify(view.toJSON())).toContain('Customer bill');
  expect(checkoutButton()).toBeUndefined();
  expect(api.post).not.toHaveBeenCalled();
});

it('only requests the exact printed number in the assigned restaurant after a complete scan', async () => {
  queueFixture(() => [served]);
  await act(async () => { view = create(<RestaurantOrders user={restaurantCashier} />); });
  expect(view.root.findAllByProps({ 'aria-label': 'Branch' })).toHaveLength(0);
  expect(JSON.stringify(view.toJSON())).toContain('Restaurant Till 01');
  await scan('T1');
  await vi.advanceTimersByTimeAsync(11000);
  expect(api.get.mock.calls.some(([path]) => path === '/restaurant-orders/')).toBe(false);
  expect(checkoutButton()).toBeUndefined();
  await scan(' ac 12 34 bd ef - 5 ');
  expect(api.get).toHaveBeenLastCalledWith('/restaurant-orders/', { params: {
    business_unit: unit.id, order_number: served.order_number, page: 1, page_size: 24,
  } });
  expect(checkoutButton()).toBeTruthy();
  act(() => view.root.findAllByType('button').find(button => button.children.includes('Next bill')).props.onClick());
  expect(view.root.findByProps({ 'aria-label': 'Bill number' }).props.value).toBe('');
  expect(checkoutButton()).toBeUndefined();
});

it('blocks a stale, incomplete or mismatched result and cannot collect a paid bill again', async () => {
  let rows = [served];
  queueFixture(() => rows);
  await act(async () => { view = create(<RestaurantOrders user={restaurantCashier} />); });
  await scan();
  expect(checkoutButton()).toBeTruthy();
  for (const result of [[], [{ ...served, revision: 6 }], [{ ...served, business_unit: 'other' }],
    [{ ...served, order_number: 'R-AB00000000' }], [{ ...served, status: 'CANCELLED' }],
    [served, served], [{ ...served, billing: { status: 'PAID', sale_id: 'sale-3' } }]]) {
    rows = result;
    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    expect(checkoutButton()).toBeUndefined();
  }
  expect(JSON.stringify(view.toJSON())).toContain('Already paid');
  expect(api.post).not.toHaveBeenCalled();
});

it('cashier settles served order from the saved bill and can recover the paid receipt', async () => {
  const cashier = { ...user, username: 'cashier', permissions: ['restaurant.orders.view', 'sales.create', 'sales.view'] };
  let billing = { status: 'UNBILLED' };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/tills/') return paginated([{ id: 'till-1', branch: branch.id, name: 'Restaurant till', is_active: true, open_session: { opened_by: 'cashier' } }]);
    if (path === '/restaurant-orders/') return paginated([{
      id: 'order-1', order_number: served.order_number, business_unit: unit.id, branch: branch.id, status: 'SERVED', revision: 5, table_reference: 'T1',
      total_amount: '100.00', items: [{ id: 1, product_name: 'Tea', quantity: 2 }], billing,
    }]);
    throw new Error('Unexpected request');
  });
  api.post.mockImplementation(async () => {
    billing = { status: 'PAID', sale_id: 'sale-1', sale_number: 'SALE-1' };
    return { data: { billing }, status: 201 };
  });
  await act(async () => { view = create(<RestaurantOrders user={cashier} />); });
  await scan();
  const checkout = view.root.findAllByType('button').find((button) => button.children.includes('Checkout'));
  await act(async () => { checkout.props.onClick(); });
  const field = view.root.findByProps({ 'aria-label': 'Restaurant cash received' });
  await act(async () => { field.props.onChange({ target: { value: '150.00' } }); });
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/order-1/checkout/', {
    cash_received: '150.00', payment_method: 'CASH', till: 'till-1', revision: 5,
  });
  expect(JSON.stringify(view.toJSON())).toContain('Sale completed');
  expect(checkoutButton()).toBeUndefined();
  await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
  expect(view.root.findByProps({ 'aria-label': 'Bill number' }).props.value).toBe('');
  // A historical rescan must still expose the paid receipt, never another checkout.
  await scan();
  expect(JSON.stringify(view.toJSON())).toContain('Already paid');
  expect(view.root.findAllByType('button').some((button) => button.children.includes('View receipt'))).toBe(true);
  expect(api.post).toHaveBeenCalledTimes(1);
});

it('cashier sends STK only for an existing unpaid bill and cannot repeat while pending', async () => {
  const cashier = { ...user, username: 'cashier', permissions: ['restaurant.orders.view', 'sales.create', 'sales.view'] };
  let billing = { status: 'UNPAID', sale_id: 'sale-1', payment_method: 'MPESA' };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/') return paginated([{
      id: 'order-1', order_number: served.order_number, business_unit: unit.id, branch: branch.id, status: 'SERVED', revision: 5, total_amount: '100.00', items: [], billing,
    }]);
    if (path === '/payments/pay-1/') return { data: { status: 'PENDING' } };
    throw new Error('Unexpected request');
  });
  api.post.mockImplementation(async () => {
    billing = { ...billing, status: 'PENDING', pending_payment_id: 'pay-1' };
    return { data: { id: 'pay-1', status: 'PENDING' } };
  });
  await act(async () => { view = create(<RestaurantOrders user={cashier} />); });
  await scan();
  await act(async () => { view.root.findByProps({ 'aria-label': 'Restaurant M-Pesa phone' }).props.onChange({ target: { value: '0722000000' } }); });
  const stkForm = view.root.findAllByType('form').find((form) => form.findAllByType('button')
    .some((button) => button.children.includes('Send M-Pesa prompt')));
  await act(async () => { await stkForm.props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/payments/', { sale: 'sale-1', method: 'MPESA', phone: '0722000000' });
  expect(JSON.stringify(view.toJSON())).not.toContain('0722000000');
  expect(view.root.findAllByType('form')).toHaveLength(0);
  const check = view.root.findAllByType('button').find((button) => button.children.includes('Check M-Pesa status'));
  expect(check).toBeTruthy();
  await act(async () => { await check.props.onClick(); });
  expect(api.get).toHaveBeenCalledWith('/payments/pay-1/');
  expect(api.post).toHaveBeenCalledTimes(1);
});

it('restaurant cashier completes a fractional manual M-Pesa bill without a prompt or reference', async () => {
  const cashier = { ...user, username: 'cashier', permissions: ['restaurant.orders.view', 'sales.create', 'sales.view'] };
  let billing = { status: 'UNBILLED' };
  const order = { ...served, id: 'order-1', total_amount: '100.50', items: [] };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/tills/') return paginated([{ id: 'till-1', branch: branch.id, name: 'Restaurant till', is_active: true, open_session: { opened_by: 'cashier' } }]);
    if (path === '/restaurant-orders/') return paginated([{ ...order, billing }]);
    return paginated([]);
  });
  api.post.mockImplementation(async (path) => {
    if (path === '/restaurant-orders/order-1/checkout/') {
      billing = { status: 'UNPAID', sale_id: 'sale-1', payment_method: 'MPESA' };
      return { data: { billing }, status: 201 };
    }
    if (path === '/payments/manual-confirm/') {
      billing = { ...billing, status: 'PAID' };
      return { data: { sale: 'sale-1', method: 'MPESA', source: 'MANUAL', manual_confirmation: true, status: 'COMPLETED', amount: '100.50', provider_reference: '' } };
    }
    throw new Error(`Unexpected payment: ${path}`);
  });
  await act(async () => { view = create(<RestaurantOrders user={cashier} />); });
  await scan();
  await act(async () => checkoutButton().props.onClick());
  await act(async () => view.root.findByProps({ 'aria-label': 'Billing payment method' }).props.onChange({ target: { value: 'MANUAL_MPESA' } }));
  const checkoutForm = view.root.findAllByType('form').find((form) => form.findAllByType('button')
    .some((button) => button.children.includes('Prepare manual M-Pesa')));
  await act(async () => checkoutForm.props.onSubmit({ preventDefault() {} }));
  expect(api.post).toHaveBeenNthCalledWith(1, '/restaurant-orders/order-1/checkout/', {
    till: 'till-1', payment_method: 'MPESA', manual_confirmation: true, revision: 5,
  });
  expect(view.root.findByProps({ 'aria-label': 'Amount received (KES)' }).props.value).toBe('100.50');
  expect(view.root.findAllByProps({ 'aria-label': 'Restaurant M-Pesa phone' })).toHaveLength(0);
  const manualForm = view.root.findAllByType('form').find((form) => form.findAllByType('button')
    .some((button) => button.children.includes('Complete Payment')));
  await act(async () => manualForm.props.onKeyDown({ key: 'Enter', target: { tagName: 'INPUT' }, preventDefault() {} }));
  expect(api.post).toHaveBeenNthCalledWith(2, '/payments/manual-confirm/', { sale: 'sale-1', amount: '100.50' });
  expect(api.post).toHaveBeenCalledTimes(2);
});

it('waiter can see payment status but never checkout or send a payment prompt', async () => {
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.serve'] };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    return paginated([{ id: 'order-1', order_number: served.order_number, business_unit: unit.id, branch: branch.id, status: 'SERVED',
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
  await act(async () => { view.root.findByProps({ type: 'checkbox' }).props.onChange({ target: { checked: true } }); });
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

it('cashier splits a served order into two item bills and settles each separately', async () => {
  const cashier = { ...user, username: 'cashier', permissions: ['restaurant.orders.view', 'sales.create', 'sales.view'] };
  let order = {
    id: 'order-1', order_number: served.order_number, business_unit: unit.id, branch: branch.id, status: 'SERVED', revision: 5,
    total_amount: '250.00',
    items: [
      { id: 1, product_name: 'Tea', quantity: 1, notes: '', preparation_status: 'SERVED' },
      { id: 2, product_name: 'Cake', quantity: 1, notes: '', preparation_status: 'SERVED' },
    ],
    billing: { status: 'UNBILLED' },
  };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/tills/') return paginated([{ id: 'till-1', branch: branch.id, name: 'Restaurant till', is_active: true, open_session: { opened_by: 'cashier' } }]);
    if (path === '/restaurant-orders/') return paginated([order]);
    throw new Error(`Unexpected endpoint: ${path}`);
  });
  api.post.mockImplementation(async (url, payload) => {
    if (url === '/restaurant-orders/order-1/split-bills/') {
      order = {
        ...order, revision: 6,
        billing: {
          status: 'UNBILLED', split: true, bills: [
            { id: 'bill-a', position: 1, customer_name: 'Alice', amount: '100.00', lines: [],
              billing: { status: 'UNBILLED' } },
            { id: 'bill-b', position: 2, customer_name: 'Bob', amount: '150.00', lines: [],
              billing: { status: 'UNBILLED' } },
          ],
        },
      };
      return { data: order, status: 201 };
    }
    if (url === '/restaurant-orders/order-1/bills/bill-a/checkout/') {
      order = {
        ...order,
        billing: {
          ...order.billing, status: 'PARTIAL',
          bills: order.billing.bills.map((bill) => (bill.id === 'bill-a'
            ? { ...bill, billing: { status: 'PAID', sale_id: 'sale-a', sale_number: 'SALE-A', payment_method: 'CASH' } }
            : bill)),
        },
      };
      return { data: order, status: 201 };
    }
    return { data: order };
  });
  await act(async () => { view = create(<RestaurantOrders user={cashier} />); });
  await scan();
  const splitButton = view.root.findAllByType('button').find((button) => button.children.includes('Split bill'));
  await act(async () => { splitButton.props.onClick(); });
  // Item split is initialized from the order lines: Tea to bill 1, Cake to bill 1.
  await act(async () => {
    view.root.findByProps({ 'aria-label': 'Guest name for bill 1' }).props.onChange({ target: { value: 'Alice' } });
    view.root.findByProps({ 'aria-label': 'Guest name for bill 2' }).props.onChange({ target: { value: 'Bob' } });
    view.root.findByProps({ 'aria-label': 'Bill 1 quantity for Tea' }).props.onChange({ target: { value: '1' } });
    view.root.findByProps({ 'aria-label': 'Bill 1 quantity for Cake' }).props.onChange({ target: { value: '0' } });
    view.root.findByProps({ 'aria-label': 'Bill 2 quantity for Tea' }).props.onChange({ target: { value: '0' } });
    view.root.findByProps({ 'aria-label': 'Bill 2 quantity for Cake' }).props.onChange({ target: { value: '1' } });
  });
  const splitForm = view.root.findAllByType('form').find((form) => form.findAllByType('button')
    .some((button) => button.children.includes('Split into bills')));
  await act(async () => { await splitForm.props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/order-1/split-bills/', {
    revision: 5, mode: 'ITEMS',
    bills: [
      { customer_name: 'Alice', lines: [{ item: 1, quantity: 1 }] },
      { customer_name: 'Bob', lines: [{ item: 2, quantity: 1 }] },
    ],
  });
  expect(view.root.findAllByType('button').some((button) => button.children.includes('Clear split'))).toBe(true);
  expect(view.root.findAllByProps({ 'aria-label': 'Checkout bill 2' })).toHaveLength(1);

  const checkoutButtons = view.root.findAllByType('button').filter((button) => button.props['aria-label'] === 'Checkout bill 1');
  expect(checkoutButtons).toHaveLength(1);
  await act(async () => { checkoutButtons[0].props.onClick(); });
  const cashField = view.root.findByProps({ 'aria-label': 'Bill 1 cash received' });
  await act(async () => { cashField.props.onChange({ target: { value: '100.00' } }); });
  const billForm = view.root.findAllByType('form').find((form) => form.findAllByType('button')
    .some((button) => button.children.includes('Record payment')));
  await act(async () => { await billForm.props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/order-1/bills/bill-a/checkout/', {
    revision: 6, payment_method: 'CASH', cash_received: '100.00', till: 'till-1',
  });
  expect(JSON.stringify(view.toJSON())).toContain('Paid');
});

it('records a split-tender cash leg and sends the M-Pesa prompt for a bill remainder', async () => {
  const cashier = { ...user, username: 'cashier', permissions: ['restaurant.orders.view', 'sales.create', 'sales.view'] };
  let bill = {
    id: 'bill-a', position: 1, customer_name: 'Alice', amount: '150.00', lines: [],
    billing: { status: 'UNPAID', sale_id: 'sale-a', sale_number: 'SALE-A', payment_method: 'SPLIT' },
  };
  let legs = [];
  let order = {
    id: 'order-1', order_number: served.order_number, business_unit: unit.id, branch: branch.id, status: 'SERVED', revision: 6,
    total_amount: '150.00', items: [{ id: 1, product_name: 'Tea', quantity: 3, preparation_status: 'SERVED' }],
    billing: { status: 'UNPAID', split: true, bills: [bill] },
  };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/tills/') return paginated([{ id: 'till-1', branch: branch.id, name: 'Restaurant till', is_active: true, open_session: { opened_by: 'cashier' } }]);
    if (path === '/restaurant-orders/') return paginated([order]);
    if (path === '/payments/') return paginated(legs);
    throw new Error(`Unexpected endpoint: ${path}`);
  });
  api.post.mockImplementation(async (url, payload) => {
    if (url === '/payments/') {
      if (payload.method === 'CASH') {
        legs = [...legs, { id: 'leg-1', sale: 'sale-a', method: 'CASH', amount: payload.amount, status: 'COMPLETED' }];
        bill = { ...bill, billing: { ...bill.billing, status: 'PARTIAL' } };
      } else {
        legs = [...legs, { id: 'leg-2', sale: 'sale-a', method: 'MPESA', amount: '100.00', status: 'PENDING' }];
        bill = { ...bill, billing: { ...bill.billing, status: 'PENDING', pending_payment_id: 'leg-2' } };
      }
      order = { ...order, billing: { ...order.billing, status: bill.billing.status, bills: [bill] } };
      return { data: legs[legs.length - 1], status: 201 };
    }
    throw new Error(`Unexpected post: ${url}`);
  });
  await act(async () => { view = create(<RestaurantOrders user={cashier} />); });
  await scan();
  expect(view.root.findAllByProps({ 'aria-label': 'Checkout bill 1' })).toHaveLength(0);
  // 150.00 bill: a 50.00 cash leg leaves a whole-shilling 100.00 for M-Pesa.
  await act(async () => {
    view.root.findByProps({ 'aria-label': 'Bill 1 cash leg amount' }).props.onChange({ target: { value: '50.00' } });
  });
  const cashForm = view.root.findAllByType('form').find((form) => form.findAllByType('button')
    .some((button) => button.children.join('').includes('Record cash leg')));
  await act(async () => { await cashForm.props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/payments/', { sale: 'sale-a', method: 'CASH', amount: '50.00' });
  expect(view.root.findAllByType('button').some((button) => button.children.join('').includes('Record cash leg (Ksh\u00a0100.00)'))).toBe(true);
  await act(async () => {
    view.root.findByProps({ 'aria-label': 'Bill 1 M-Pesa phone' }).props.onChange({ target: { value: '0722000000' } });
  });
  const mpesaForm = view.root.findAllByType('form').find((form) => form.findAllByType('button')
    .some((button) => button.children.join('').includes('Send M-Pesa prompt')));
  await act(async () => { await mpesaForm.props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/payments/', { sale: 'sale-a', method: 'MPESA', phone: '0722000000' });
});

it('restaurant split tender prefills only the outstanding M-Pesa portion', async () => {
  const cashier = { ...user, username: 'cashier', permissions: ['restaurant.orders.view', 'sales.create', 'sales.view'] };
  let legs = [{ id: 'cash', method: 'CASH', status: 'COMPLETED', amount: '50.00' }];
  const bill = { id: 'bill-a', position: 1, customer_name: 'Alice', amount: '150.50', lines: [],
    billing: { status: 'PARTIAL', sale_id: 'sale-a', payment_method: 'SPLIT' } };
  const order = { ...served, id: 'order-1', total_amount: '150.50', items: [], revision: 6,
    billing: { status: 'PARTIAL', split: true, bills: [bill] } };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/') return paginated([order]);
    if (path === '/payments/') return paginated(legs);
    return paginated([]);
  });
  api.post.mockImplementation(async (path, data) => {
    if (path !== '/payments/manual-confirm/') throw new Error(`Unexpected: ${path}`);
    legs = [...legs, { id: 'manual', method: 'MPESA', status: 'COMPLETED', manual_confirmation: true, amount: data.amount }];
    return { data: { sale: 'sale-a', method: 'MPESA', source: 'MANUAL', manual_confirmation: true, status: 'COMPLETED', amount: data.amount } };
  });
  await act(async () => { view = create(<RestaurantOrders user={cashier} />); });
  await scan();
  const amount = view.root.findByProps({ 'aria-label': 'Amount received (KES)' });
  expect(amount.props.value).toBe('100.50');
  expect(view.root.findAllByType('button').find((button) => button.children.join('').includes('Send M-Pesa prompt')).props.disabled).toBe(true);
  const manualForm = view.root.findAllByType('form').find((form) => form.findAllByType('button')
    .some((button) => button.children.includes('Complete Payment')));
  await act(async () => manualForm.props.onSubmit({ preventDefault() {} }));
  expect(api.post).toHaveBeenCalledWith('/payments/manual-confirm/', { sale: 'sale-a', amount: '100.50' });
});

it('waiter sees a redacted split bill summary without per-bill amounts or controls', async () => {
  const waiter = { ...user, username: 'waiter', permissions: ['restaurant.orders.view'] };
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/') return paginated([{
      id: 'order-1', order_number: served.order_number, business_unit: unit.id, branch: branch.id, status: 'SERVED', revision: 2,
      total_amount: '250.00', items: [{ id: 1, product_name: 'Tea', quantity: 1, preparation_status: 'SERVED' }],
      billing: { status: 'PARTIAL', split: true },
    }]);
    throw new Error(`Unexpected endpoint: ${path}`);
  });
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  expect(view.root.findAllByProps({ 'aria-label': 'Checkout bill 1' })).toHaveLength(0);
  expect(view.root.findAllByType('button').some((button) => button.children.includes('Split bill'))).toBe(false);
  expect(JSON.stringify(view.toJSON())).toContain('Split into separate bills');
});


it('creates a dine-in order without configuring any tables', async () => {
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.create'] };
  api.get.mockImplementation(async path => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/menu/') return paginated([menuItem]);
    if (path === '/restaurant-tables/') throw new Error('Tables unavailable');
    return paginated([]);
  });
  api.post.mockResolvedValueOnce({ data: { order_number: 'R-1' } });
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  await act(async () => { await vi.advanceTimersByTimeAsync(250); });
  expect(view.root.findAllByProps({ 'aria-label': 'Table reference' })).toHaveLength(0);
  await act(async () => { view.root.findByProps({ 'aria-label': 'Add Tea' }).props.onClick(); });
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post.mock.calls[0][1]).toMatchObject({ order_type: 'DINE_IN', table: null });
  expect(api.get.mock.calls.some(([path]) => path === '/restaurant-tables/')).toBe(false);
});

it('filters menu categories and saves delivery with quantities, prices and notes', async () => {
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.create'] };
  api.get.mockImplementation(async path => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-orders/menu/') return { data: {
      results: [menuItem], count: 1, sections: ['Mains', 'Drinks'],
    } };
    return paginated([]);
  });
  api.post.mockResolvedValueOnce({ data: { order_number: 'R-42' } });
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  const click = label => act(async () => {
    view.root.findAllByType('button').find(button => button.children.includes(label)).props.onClick();
  });
  await act(async () => { await vi.advanceTimersByTimeAsync(250); });
  await click('Drinks');
  await act(async () => { await vi.advanceTimersByTimeAsync(250); });
  expect(api.get).toHaveBeenCalledWith('/restaurant-orders/menu/', {
    params: expect.objectContaining({ section: 'Drinks', include_sections: 1, business_unit: unit.id }),
  });
  await click('Delivery');
  const add = view.root.findByProps({ 'aria-label': 'Add Tea' });
  act(() => { add.props.onClick(); add.props.onClick(); });
  expect(view.root.findByProps({ 'aria-live': 'polite' }).children).toEqual(['KES 100']);
  act(() => view.root.findByProps({ 'aria-label': 'Edit Tea' }).props.onClick());
  act(() => view.root.findByProps({ 'aria-label': 'Kitchen notes for Tea' }).props.onChange({ target: { value: 'No sugar' } }));
  await act(async () => view.root.findByType('form').props.onSubmit({ preventDefault() {} }));
  expect(api.post.mock.calls[0][1]).toMatchObject({
    order_type: 'DELIVERY', table: null, items: [{ product: menuItem.id, quantity: 2, notes: 'No sugar' }],
  });
});

it('limits live order actions to the waiter permissions and sends the observed revision', async () => {
  const waiter = { ...user, permissions: ['restaurant.orders.view', 'restaurant.orders.create', 'restaurant.orders.serve'] };
  queueFixture(() => ['OPEN', 'SENT', 'READY'].map(status => ({ ...served, id: status, status })));
  api.post.mockResolvedValueOnce({ data: {} });
  await act(async () => { view = create(<RestaurantOrders user={waiter} />); });
  const buttons = view.root.findAllByType('button');
  expect(buttons.some(button => button.children.includes('Serve & pay'))).toBe(false);
  expect(buttons.some(button => button.children.includes('Mark ready'))).toBe(false);
  expect(buttons.some(button => button.children.includes('Mark served'))).toBe(true);
  expect(api.get).toHaveBeenCalledWith('/restaurant-orders/', {
    params: expect.objectContaining({ live: 1, business_unit: unit.id }),
  });
  await act(async () => buttons.find(button => button.children.includes('Start preparing')).props.onClick());
  expect(api.post).toHaveBeenCalledWith('/restaurant-orders/OPEN/send/', { revision: 5 });
});
