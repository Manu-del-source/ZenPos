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

it('registers a new restaurant till without assigning it until the manager confirms', async () => {
  const storage = new Map();
  vi.stubGlobal('window', {
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: key => storage.delete(key),
    },
    dispatchEvent: vi.fn(),
  });
  try {
    const manager = { ...user, permissions: ['restaurant.setup.manage', 'tills.manage'] };
    await act(async () => { view = create(<RestaurantSetup user={manager} />); });
    act(() => change('New till name', 'Restaurant 01'));
    api.post.mockResolvedValueOnce({ data: { id: 't-1', name: 'Restaurant 01', branch: branch.id, is_active: true } });
    const form = view.root.findAllByType('form').find(node => node.findAllByProps({ 'aria-label': 'New till name' }).length);
    await act(async () => { await form.props.onSubmit({ preventDefault() {} }); });
    expect(api.post).toHaveBeenCalledWith('/tills/', { branch: branch.id, name: 'Restaurant 01', is_active: true });
    expect(storage.size).toBe(0);
    expect(view.root.findByProps({ 'aria-label': 'Restaurant till' }).props.value).toBe('t-1');
    const save = view.root.findAllByType('button').find(node => node.children.includes('Use this restaurant till'));
    act(() => save.props.onClick());
    expect(JSON.parse([...storage.values()][0])).toMatchObject({ branch: branch.id, unit: unit.id, till: 't-1' });
  } finally {
    vi.unstubAllGlobals();
  }
});

it('publishes a new dish directly to the selected department', async () => {
  await act(async () => { view = create(<RestaurantSetup user={{ ...user, permissions: ['products.create'] }} />); });
  for (const label of ['Menu', 'Create dish']) {
    await act(async () => { view.root.findAllByType('button').find(button => button.children.includes(label)).props.onClick(); });
  }
  for (const [label, value] of [['Dish name', 'Pilau'], ['Selling price', '450'], ['Cost per serving', '200']]) {
    await act(async () => { change(label, value); });
  }
  await act(async () => { await submit(); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-menu/add-dish/', {
    business_unit: unit.id, name: 'Pilau', section: 'Mains', price: '450', cost_price: '200', ingredients: [],
  });
});

it('keeps the dish draft when a manager adds missing stock', async () => {
  const manager = { ...user, permissions: ['products.create', 'inventory.adjust'] };
  await act(async () => { view = create(<RestaurantSetup user={manager} />); });
  const click = async label => act(async () => {
    view.root.findAllByType('button').find(button => button.children.includes(label)).props.onClick();
  });
  await click('Menu');
  await click('Create dish');
  await act(async () => { change('Dish name', 'Chicken pilau'); change('Search ingredients', 'Basmati'); });
  await click('Create ingredient');
  await act(async () => { change('Cost', '150'); change('Catalogue selling price', '200'); change('Opening stock', '5'); });
  api.post.mockResolvedValueOnce({ data: { ...rice, name: 'Basmati' } });
  await act(async () => { await submit(); });
  expect(api.post).toHaveBeenCalledWith('/restaurant-menu/add-ingredient/', {
    name: 'Basmati', business_unit: unit.id, abbreviation: 'kg', price: '200', cost_price: '150', opening: '5',
  });
  expect(view.root.findByProps({ 'aria-label': 'Dish name' }).props.value).toBe('Chicken pilau');
  expect(view.root.findByProps({ 'aria-label': 'Quantity of Basmati' }).props.value).toBe('');
});
