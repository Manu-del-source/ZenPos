import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import api from '../services/api';
import RestaurantSetup from './RestaurantSetup';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
  apiError: (_error, fallback) => fallback,
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

const branch = { id: 'branch-1', name: 'Nairobi', is_active: true };
const unit = { id: 'unit-1', branch: branch.id, name: 'Cafe', unit_type: 'CAFE', is_active: true };
const user = { id: 'manager', default_branch: branch.id, organization: 'org', business_type: 'HYBRID' };
const product = { id: 'tea', name: 'Tea', price: '60.00', is_active: true };
const rice = { id: 'rice', name: 'Rice', unit: 'kg', unit_abbreviation: 'kg', track_inventory: true, is_active: true };
const dish = { id: 'menu-dish', product: 'dish', product_name: 'Pilau', price: '100.00', section: 'Food',
  is_active: true, product_available: true, product_tracks_stock: false, ingredients: [] };
const table = { id: 't1', name: 'Table 1', capacity: 4, is_active: true, occupied: true };
const paginated = (rows) => ({ data: { count: rows.length, results: rows } });
let view;
const change = (label, value) => view.root.findByProps({ 'aria-label': label }).props.onChange({ target: { value } });
const submit = () => view.root.findByType('form').props.onSubmit({ preventDefault() {} });

beforeEach(() => {
  vi.useFakeTimers();
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return paginated([branch]);
    if (path === '/business-units/') return paginated([unit]);
    if (path === '/restaurant-tables/') return paginated([table]);
    if (path === '/products/') return paginated([product, rice]);
    if (path === '/restaurant-menu/') return paginated([dish]);
    return paginated([]);
  });
  api.post.mockResolvedValue({ data: {} });
  api.patch.mockResolvedValue({ data: {} });
});
afterEach(() => {
  if (view) act(() => view.unmount());
  view = undefined;
  vi.useRealTimers();
  vi.resetAllMocks();
});

it('creates a table in the selected department and preserves occupied table identity', async () => {
  await act(async () => { view = create(<RestaurantSetup user={user} />); });
  await act(async () => { change('Table name', 'Table 2'); change('Table capacity', '6'); });
  await act(async () => { await submit(); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-tables/', {
    business_unit: unit.id, name: 'Table 2', capacity: 6, is_active: true,
  });
  const edit = view.root.findAllByType('button').find((button) => button.children.includes('Edit table'));
  await act(async () => { edit.props.onClick(); });
  expect(view.root.findByProps({ 'aria-label': 'Table name' }).props.disabled).toBe(true);
  expect(view.root.findByProps({ type: 'checkbox' }).props.disabled).toBe(true);
});

it('assigns the selected catalogue product to the restaurant menu without inventing prices', async () => {
  await act(async () => { view = create(<RestaurantSetup user={user} />); });
  const menu = view.root.findAllByType('button').find((button) => button.children.includes('Menu'));
  await act(async () => { menu.props.onClick(); await vi.advanceTimersByTimeAsync(250); });
  await act(async () => { change('Menu product', product.id); change('Menu section', 'Drinks'); });
  await act(async () => { await submit(); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-menu/', {
    business_unit: unit.id, product: product.id, section: 'Drinks', is_active: true,
  });
});

it('edits a recipe in the selected department with decimal ingredient quantities', async () => {
  await act(async () => { view = create(<RestaurantSetup user={user} />); });
  const click = (label) => view.root.findAllByType('button').find((button) => button.children.some((child) => typeof child === 'string' && child.trim() === label)).props.onClick();
  await act(async () => { click('Menu'); await vi.advanceTimersByTimeAsync(250); });
  await act(async () => { click('Edit recipe'); await vi.advanceTimersByTimeAsync(250); });
  await act(async () => { change('Ingredient product', rice.id); });
  await act(async () => { click('Add ingredient'); });
  await act(async () => { change('Quantity of Rice', '0.250'); });
  await act(async () => { await submit(); });
  expect(api.patch).toHaveBeenCalledWith('/restaurant-menu/menu-dish/', {
    ingredients: [{ ingredient: rice.id, quantity: '0.250' }],
  });
});
