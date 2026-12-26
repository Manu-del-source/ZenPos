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

const INVENTORY_MANAGER = {
  branch_ids: ['branch-1'],
  permissions: ['products.view', 'products.create', 'products.update', 'inventory.adjust'],
};

function mockApi({ branches, userBranchIds = [], search } = {}) {
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return { data: { results: branches, next: null } };
    if (path === '/units/') return { data: { results: [], next: null } };
    if (path === '/products/search/') {
      if (search instanceof Error) throw search;
      return { data: search };
    }
    return { data: { results: [], count: 0 } };
  });
  api.post.mockImplementation(async (path) => {
    if (path === '/products/') return { data: { id: 'new-product', stock_level: 12 } };
    if (path === '/adjustments/') return { data: { id: 'adj-1' } };
    return { data: {} };
  });
  return userBranchIds;
}

async function render(user) {
  await act(async () => { view = create(<Inventory user={user} />); });
}

const clickButton = (label) => {
  const button = view.root.findAllByType('button').find((node) =>
    node.children.some((child) => typeof child === 'string' && child.trim() === label));
  if (!button) throw new Error(`No button labelled ${label}`);
  return button;
};
const change = (label, value) => view.root.findByProps({ 'aria-label': label }).props.onChange({ target: { value } });
const press = async (label) => { await act(async () => { await clickButton(label).props.onClick(); }); };

async function fillProduct({ name = 'Sugar 2kg', openingStock } = {}) {
  await press('Add product');
  await act(async () => {
    change('Product name', name);
    change('Selling Price', '150');
    change('Cost Price', '120');
  });
  if (openingStock !== undefined) {
    await act(async () => { change('Opening Stock', String(openingStock)); });
  }
}

async function submit() {
  await act(async () => {
    await view.root.findByType('form').props.onSubmit({ preventDefault() {} });
  });
}

it('auto-selects the only branch an Inventory Manager is assigned to', async () => {
  mockApi({ branches: [{ id: 'branch-1', name: 'Westlands', code: 'BR-001', is_active: true }] });
  await render({ ...INVENTORY_MANAGER });
  await fillProduct({ openingStock: 12 });

  expect(view.root.findByProps({ 'aria-label': 'Opening stock branch' }).props.value).toBe('branch-1');

  await submit();

  expect(api.post).toHaveBeenCalledWith('/products/', expect.objectContaining({
    name: 'Sugar 2kg',
    opening_stock: 12,
    opening_stock_branch: 'branch-1',
    opening_stock_reason: 'Opening stock',
    opening_stock_reference: expect.stringContaining('opening-'),
  }));
  // One atomic request carries the product and its opening stock; no second
  // adjustment call is needed for a registration.
  expect(api.post).not.toHaveBeenCalledWith('/adjustments/', expect.anything());
});

it('asks for a branch when the Inventory Manager is assigned to several', async () => {
  mockApi({
    branches: [
      { id: 'branch-1', name: 'Westlands', code: 'BR-001', is_active: true },
      { id: 'branch-2', name: 'Karen', code: 'BR-002', is_active: true },
    ],
  });
  await render({
    ...INVENTORY_MANAGER,
    branch_ids: ['branch-1', 'branch-2'],
  });
  await fillProduct({ openingStock: 4 });

  const selector = view.root.findByProps({ 'aria-label': 'Opening stock branch' });
  expect(selector.props.value).toBe('');
  await act(async () => { selector.props.onChange({ target: { value: 'branch-2' } }); });

  await submit();

  expect(api.post).toHaveBeenCalledWith('/products/', expect.objectContaining({
    name: 'Sugar 2kg',
    opening_stock_branch: 'branch-2',
  }));
});

it('does not send opening stock without a branch and says what is missing', async () => {
  mockApi({ branches: [] });
  const toast = (await import('react-hot-toast')).default;
  await render({ ...INVENTORY_MANAGER, branch_ids: [] });
  await fillProduct({ openingStock: 9 });

  await submit();

  expect(api.post).not.toHaveBeenCalled();
  expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('branch'));
  expect(view.root.findByProps({ role: 'alert' }).children.join('')).toContain('not assigned to a branch');
});

it('registers a scanned unknown barcode with opening stock at the chosen branch', async () => {
  const notFound = Object.assign(new Error('Not found'), { response: { status: 404 } });
  mockApi({ branches: [{ id: 'branch-1', name: 'Westlands', code: 'BR-001', is_active: true }], search: notFound });
  await render({ ...INVENTORY_MANAGER });

  await act(async () => { change('Scan barcode', '6001234567890'); });
  await press('Scan');

  expect(api.get).toHaveBeenCalledWith('/products/search/', {
    params: { barcode: '6001234567890', branch: 'branch-1' },
  });
  expect(view.root.findByProps({ role: 'status' }).children[0].props.children.join('')).toContain('Not in the catalogue');

  await press('Enter details manually');

  expect(view.root.findByProps({ 'aria-label': 'Primary barcode' }).props.value).toBe('6001234567890');
  await act(async () => {
    change('Product name', 'Scanned Soap');
    change('Selling Price', '90');
    change('Cost Price', '70');
    change('Opening Stock', '5');
  });
  await submit();

  expect(api.post).toHaveBeenCalledWith('/products/', expect.objectContaining({
    barcode: '6001234567890',
    opening_stock: 5,
    opening_stock_branch: 'branch-1',
  }));
});

it('records a scanned known product as a branch-scoped authorised adjustment', async () => {
  mockApi({
    branches: [{ id: 'branch-1', name: 'Westlands', code: 'BR-001', is_active: true }],
    search: { id: 'prod-1', name: 'Milk 1L', stock_level: 3, unit_abbreviation: 'pc' },
  });
  await render({ ...INVENTORY_MANAGER });

  await act(async () => { change('Scan barcode', '111111'); });
  await press('Scan');
  await act(async () => {
    change('Quantity received', '6');
    change('Stock addition reason', 'Delivery note 88');
  });
  await press('Record stock');

  expect(api.post).toHaveBeenCalledWith('/adjustments/', expect.objectContaining({
    product: 'prod-1',
    branch: 'branch-1',
    quantity: 6,
    type: 'RESTOCK',
    notes: 'Delivery note 88',
    idempotency_key: expect.stringContaining('opening-'),
  }));
});

it('keeps stock read-only when editing an existing product', async () => {
  mockApi({ branches: [{ id: 'branch-1', name: 'Westlands', code: 'BR-001', is_active: true }] });
  api.get.mockImplementation(async (path) => {
    if (path === '/branches/') return { data: { results: [{ id: 'branch-1', name: 'Westlands', code: 'BR-001' }], next: null } };
    if (path === '/units/') return { data: { results: [], next: null } };
    if (path === '/products/') {
      return {
        data: {
          results: [{ id: 'prod-1', name: 'Milk 1L', price: '100.00', cost_price: '80.00', stock_level: 50, low_stock_threshold: 10, track_inventory: true, is_active: true, barcodes: [] }],
          count: 1,
        },
      };
    }
    return { data: { results: [], count: 0 } };
  });
  api.patch.mockResolvedValue({ data: { id: 'prod-1', stock_level: 50 } });
  await render({ ...INVENTORY_MANAGER });

  await act(async () => { await clickButtonByAria('Edit Milk 1L').props.onClick(); });

  expect(view.root.findAllByProps({ 'aria-label': 'Opening Stock' })).toHaveLength(0);
  expect(view.root.findAll((node) => typeof node.children?.[0] === 'string'
    && node.children[0].includes('Stock is not edited here')).length).toBeGreaterThan(0);
});

function clickButtonByAria(label) {
  return view.root.findAllByType('button').find((node) => node.props['aria-label'] === label);
}

it('keeps the scanned barcode through suggestion review and explicit save', async () => {
  mockApi({
    branches: [{ id: 'branch-1', name: 'Westlands', is_active: true }],
    search: Object.assign(new Error('Not found'), { response: { status: 404 } }),
  });
  await render({ ...INVENTORY_MANAGER });
  await act(async () => { change('Scan barcode', '00123456'); });
  await press('Scan');
  api.post.mockResolvedValueOnce({ data: { status: 'new', suggestion: { name: 'Soap' } } });
  await press('Look up product details');
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/product-intel/lookup/', {
    barcode: '00123456', barcode_format: '', branch: 'branch-1',
  });
  expect(view.root.findByProps({ 'aria-label': 'Primary barcode' }).props).toMatchObject({
    value: '00123456', readOnly: true,
  });
  expect(view.root.findByProps({ 'aria-label': 'Product name' }).props.value).toBe('Soap');
  await act(async () => {
    change('Product name', 'Soap 100g');
    change('Selling Price', '90');
    change('Cost Price', '70');
  });
  await submit();
  expect(api.post).toHaveBeenCalledWith('/products/', expect.objectContaining({
    barcode: '00123456', name: 'Soap 100g',
  }));
});

it('saves book type and individual product specifications', async () => {
  mockApi({ branches: [{ id: 'branch-1', name: 'Main Branch', code: 'BR-001', is_active: true }] });
  await render(INVENTORY_MANAGER);
  await fillProduct({ name: 'Kasuku 48 pages' });
  await act(async () => {
    change('Product type', 'Exercise book');
    change('Pages', '48');
    change('Size', 'A5');
  });
  await submit();
  expect(api.post).toHaveBeenCalledWith('/products/', expect.objectContaining({
    product_type: 'Exercise book', specifications: { Pages: '48', Size: 'A5' },
  }));
});
