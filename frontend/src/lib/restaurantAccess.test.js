import { describe, expect, it } from 'vitest';
import { loginDestination, orderActions, restaurantEnabled } from './restaurantAccess';

const profile = (permissions, business_type = 'HYBRID') => ({
  organization: 'org', business_type, permissions, roles: [],
});

describe('restaurant workspace access', () => {
  it('only enables restaurant and hybrid tenant workspaces', () => {
    expect(restaurantEnabled(profile([], 'RESTAURANT'))).toBe(true);
    expect(restaurantEnabled(profile([], 'HYBRID'))).toBe(true);
    expect(restaurantEnabled(profile([], 'RETAIL'))).toBe(false);
    expect(restaurantEnabled({ ...profile([]), is_superuser: true })).toBe(false);
    expect(restaurantEnabled({ ...profile([]), organization: null })).toBe(false);
  });

  it('lands dedicated staff on the correct screen and cashiers at the till', () => {
    expect(loginDestination(profile(['restaurant.orders.view', 'restaurant.orders.create']))).toBe('/restaurant-orders');
    expect(loginDestination(profile(['restaurant.kitchen.view']))).toBe('/kitchen');
    expect(loginDestination(profile(['sales.create', 'restaurant.orders.view']))).toBe('/pos');
  });

  it('only shows role- and state-appropriate order actions', () => {
    const waiter = profile(['restaurant.orders.view', 'restaurant.orders.create', 'restaurant.orders.serve']);
    expect(orderActions('OPEN', waiter).map((action) => action.key)).toEqual(['send']);
    expect(orderActions('READY', waiter).map((action) => action.key)).toEqual(['serve']);
    expect(orderActions('SENT', waiter)).toEqual([]);
    expect(orderActions('OPEN', profile(['restaurant.orders.view']))).toEqual([]);
    expect(orderActions('SERVED', profile(['restaurant.orders.cancel']))).toEqual([]);
  });
});

describe('restaurant line actions', () => {
  it('exposes per-line ready, serve and cancel only to permitted roles', async () => {
    const { lineActions } = await import('./restaurantAccess');
    const order = { status: 'SENT', billing: { status: 'UNBILLED' } };
    const sent = { preparation_status: 'SENT' };
    const ready = { preparation_status: 'READY' };
    const served = { preparation_status: 'SERVED' };
    const cancelled = { preparation_status: 'CANCELLED' };
    const cook = profile(['restaurant.kitchen.view', 'restaurant.kitchen.ready']);
    const waiter = profile(['restaurant.orders.view', 'restaurant.orders.serve', 'restaurant.orders.cancel']);
    const cashier = profile(['sales.create']);

    expect(lineActions(order, sent, cook).map((a) => a.key)).toEqual(['ready']);
    expect(lineActions(order, ready, cook)).toEqual([]);
    expect(lineActions(order, ready, waiter).map((a) => a.key)).toEqual(['serve', 'cancel']);
    expect(lineActions(order, sent, waiter).map((a) => a.key)).toEqual(['cancel']);
    expect(lineActions(order, served, waiter)).toEqual([]);
    expect(lineActions(order, cancelled, waiter)).toEqual([]);
    expect(lineActions(order, sent, cashier)).toEqual([]);
    const billed = { status: 'SENT', billing: { status: 'PAID' } };
    expect(lineActions(billed, sent, waiter)).toEqual([]);
  });
});
