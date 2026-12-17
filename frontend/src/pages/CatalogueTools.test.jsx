import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import api from '../services/api';
import { CatalogueImport, LowStockAlerts, WeightedBarcodeSettings } from './CatalogueTools';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  apiError: (_error, fallback) => fallback,
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

let view;
afterEach(() => {
  if (view) act(() => view.unmount());
  view = undefined;
  vi.resetAllMocks();
});

const button = (label) => view.root.findAllByType('button').find((item) => item.children.includes(label));

it('requires a successful CSV validation before writing the same file', async () => {
  const source = 'name,barcode,price,cost_price\nMilk,001,100,80\n';
  const onImported = vi.fn();
  api.post.mockImplementation(async (_path, data) => ({
    data: { dry_run: data.dry_run, valid: 1, created: data.dry_run ? 0 : 1, errors: [] },
  }));
  await act(async () => { view = create(<CatalogueImport onImported={onImported} />); });
  expect(button('Create products').props.disabled).toBe(true);
  await act(async () => {
    await view.root.findByProps({ 'aria-label': 'Product CSV' }).props.onChange({
      target: { files: [{ name: 'products.csv', size: source.length, text: async () => source }] },
    });
  });
  expect(button('Create products').props.disabled).toBe(true);
  await act(async () => { await button('Validate CSV').props.onClick(); });
  expect(button('Create products').props.disabled).toBe(false);
  await act(async () => { await button('Create products').props.onClick(); });
  expect(api.post.mock.calls).toEqual([
    ['/products/import-csv/', { csv: source, dry_run: true }],
    ['/products/import-csv/', { csv: source, dry_run: false }],
  ]);
  expect(onImported).toHaveBeenCalledOnce();
  expect(button('Create products').props.disabled).toBe(true);
});

it('shows validation rows and prevents creating an invalid import', async () => {
  api.post.mockRejectedValue({ response: { data: {
    dry_run: true, valid: 0, created: 0, errors: [{ row: 2, errors: { barcode: ['Already exists'] } }],
  } } });
  await act(async () => { view = create(<CatalogueImport onImported={vi.fn()} />); });
  await act(async () => {
    await view.root.findByProps({ 'aria-label': 'Product CSV' }).props.onChange({
      target: { files: [{ name: 'products.csv', size: 50, text: async () => 'invalid' }] },
    });
  });
  await act(async () => { await button('Validate CSV').props.onClick(); });
  expect(button('Create products').props.disabled).toBe(true);
  expect(JSON.stringify(view.toJSON())).toContain('Already exists');
});

it('loads branch-specific stock alerts and labels uninitialized stock', async () => {
  api.get.mockImplementation(async (path, config) => {
    if (path === '/branches/') return { data: { results: [{ id: 'a', name: 'First' }, { id: 'b', name: 'Second' }] } };
    return { data: { count: 1, results: [{ id: '1', name: config.params.branch, has_branch_balance: false, low_stock_threshold: 5 }] } };
  });
  await act(async () => { view = create(<LowStockAlerts />); });
  expect(api.get).toHaveBeenCalledWith('/products/low-stock/', { params: { branch: 'a', page: 1, page_size: 50 } });
  expect(JSON.stringify(view.toJSON())).toContain('No branch balance recorded');
  await act(async () => {
    view.root.findByProps({ 'aria-label': 'Low-stock branch' }).props.onChange({ target: { value: 'b' } });
  });
  expect(api.get).toHaveBeenCalledWith('/products/low-stock/', { params: { branch: 'b', page: 1, page_size: 50 } });
});

it('loads and saves the organization weighted-barcode layout', async () => {
  const initial = {
    name: 'Scale A', barcode_length: 13, prefix: '20',
    product_code_start: 2, product_code_length: 5,
    quantity_start: 7, quantity_length: 5, quantity_decimal_places: 3,
    verify_ean13_check_digit: true, is_active: true,
  };
  api.get.mockResolvedValue({ data: initial });
  api.put.mockImplementation(async (_path, data) => ({ data }));
  await act(async () => { view = create(<WeightedBarcodeSettings />); });
  expect(api.get).toHaveBeenCalledWith('/products/weighted-barcode-format/');
  await act(async () => { await view.root.findByType('form').props.onSubmit({ preventDefault: vi.fn() }); });
  expect(api.put).toHaveBeenCalledWith('/products/weighted-barcode-format/', initial);
});
