import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { checkoutTills, readStation, saveStation, stationHome, stationTills } from './station';
import { loginDestination } from './restaurantAccess';

const user = { organization: 'shop', business_type: 'HYBRID', username: 'sam',
  permissions: ['restaurant.orders.view', 'sales.create'] };
const config = { branch: 'b', unit: 'cafe', till: 'dining' };
it('prioritizes cashier assignment over a restaurant PC preference', () => {
  saveStation(user, config);
  const retail = { ...user, cashier_station: { branch: 'b', unit: 'shop', till: 'retail', restaurant: false } };
  expect(loginDestination(retail)).toBe('/pos');
  expect(stationTills(tills, retail).map(row => row.id)).toEqual(['retail']);
  saveStation(user, null);
  const dining = { ...user, cashier_station: { ...config, restaurant: true } };
  expect(loginDestination(dining)).toBe('/restaurant-orders');
  expect(stationTills(tills, dining).map(row => row.id)).toEqual(['dining']);
});

const tills = ['retail', 'dining'].map(id => ({
  id, branch: 'b', is_active: true, open_session: { opened_by: 'sam' },
}));

function pc() {
  const store = new Map();
  return {
    localStorage: {
      getItem: key => store.get(key) ?? null,
      setItem: (key, value) => store.set(key, value),
      removeItem: key => store.delete(key),
    },
    dispatchEvent: vi.fn(),
  };
}

beforeEach(() => vi.stubGlobal('window', pc()));
afterEach(() => vi.unstubAllGlobals());

it('keeps the supermarket browser independent and remembers the restaurant across staff changes', () => {
  const restaurant = window;
  saveStation(user, config);
  expect(loginDestination(user)).toBe('/restaurant-orders');
  expect(readStation({ ...user, username: 'other' })).toEqual(config);
  vi.stubGlobal('window', pc());
  expect(loginDestination(user)).toBe('/pos');
  vi.stubGlobal('window', restaurant);
  expect(stationTills(tills, user)).toEqual([tills[1]]);
  saveStation(user, null);
  expect(loginDestination(user)).toBe('/pos');
});

it('never falls back to the supermarket drawer when the restaurant shift cannot be used', () => {
  saveStation(user, config);
  expect(checkoutTills(tills, user, 'b')).toEqual([tills[1]]);
  expect(checkoutTills(tills, user, 'other')).toEqual([]);
  for (const overrides of [{ is_active: false }, { open_session: null },
    { open_session: { opened_by: 'another' } }, { branch: 'other' }]) {
    expect(checkoutTills([tills[0], { ...tills[1], ...overrides }], user, 'b')).toEqual([]);
  }
  expect(stationTills([tills[0]], user)).toEqual([]);
});

it('respects organisation, business type and staff permissions', () => {
  saveStation(user, config);
  expect(readStation({ ...user, organization: 'another' })).toBeNull();
  expect(stationHome({ ...user, business_type: 'RETAIL' })).toBeNull();
  expect(stationHome({ ...user, permissions: ['restaurant.kitchen.view'] })).toBe('/kitchen');
  expect(stationHome({ ...user, permissions: ['sales.create'] })).toBeNull();
});

it('lets a floating cashier choose any active branch till but only check out their own shift', () => {
  const floating = { ...user, cashier_station: { branch: 'b', unit: 'cafe', till: null, restaurant: true } };
  const rows = [
    tills[0], { ...tills[1], open_session: { opened_by: 'other' } },
    { ...tills[0], id: 'elsewhere', branch: 'other' },
    { ...tills[0], id: 'inactive', is_active: false },
  ];
  expect(stationHome(floating)).toBe('/restaurant-orders');
  expect(stationTills(rows, floating).map(row => row.id)).toEqual(['retail', 'dining']);
  expect(checkoutTills(rows, floating, 'b').map(row => row.id)).toEqual(['retail']);
});
