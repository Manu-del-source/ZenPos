import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import api from '../services/api';
import Inventory from './Inventory';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
  apiError: (_error, fallback) => fallback,
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

let view;
afterEach(() => {
  if (view) act(() => view.unmount());
  view = undefined;
  vi.resetAllMocks();
});

it('creates and assigns a fractional stock unit without adjusting untouched stock', async () => {
  api.get.mockImplementation(async () => ({ data: { results: [], count: 0 } }));
  api.post.mockImplementation(async (path) => ({
    data: path === '/units/'
      ? { id: 'kg', name: 'Kilogram', abbreviation: 'kg', allows_fraction: true }
      : { id: 'rice', stock_level: 0 },
  }));
  const user = { permissions: ['products.view', 'products.create', 'products.update', 'inventory.adjust'] };
  await act(async () => { view = create(<Inventory user={user} />); });
  const click = (label) => view.root.findAllByType('button').find((button) =>
    button.children.some((child) => typeof child === 'string' && child.trim() === label)).props.onClick();
  const change = (label, value) => view.root.findByProps({ 'aria-label': label }).props.onChange({ target: { value } });
  await act(async () => { click('Add product'); });
  await act(async () => { click('Create stock unit'); });
  await act(async () => { change('Unit name', 'Kilogram'); change('Unit abbreviation', 'kg'); });
  const fractional = view.root.findAllByProps({ type: 'checkbox' })[0];
  await act(async () => { fractional.props.onChange({ target: { checked: true } }); });
  await act(async () => { await click('Save unit'); });
  expect(api.post).toHaveBeenCalledWith('/units/', {
    name: 'Kilogram', abbreviation: 'kg', allows_fraction: true,
  });
  expect(view.root.findByProps({ 'aria-label': 'Stock unit' }).props.value).toBe('kg');
  await act(async () => { change('Product name', 'Rice'); change('Selling Price', '100'); change('Cost Price', '80'); });
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(api.post).toHaveBeenCalledWith('/products/', expect.objectContaining({ name: 'Rice', unit: 'kg', track_inventory: true }));
  expect(api.post).not.toHaveBeenCalledWith('/adjustments/', expect.anything());
});
