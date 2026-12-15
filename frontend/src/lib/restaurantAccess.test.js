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
