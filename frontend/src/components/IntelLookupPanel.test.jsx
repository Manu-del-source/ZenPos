import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, expect, it, vi } from 'vitest';
import { lookupProduct } from '../services/productIntelApi';
import IntelLookupPanel from './IntelLookupPanel';

vi.mock('../services/productIntelApi', () => ({ lookupProduct: vi.fn() }));
vi.mock('../services/api', () => ({ apiError: () => 'Lookup failed' }));
let view;
afterEach(() => {
  act(() => view?.unmount());
  vi.resetAllMocks();
});

async function scan(data, props = {}) {
  lookupProduct.mockResolvedValueOnce({ data });
  await act(async () => { view = create(<IntelLookupPanel branch="main" active {...props} />); });
  await act(async () => {
    view.root.findByType('input').props.onChange({ target: { value: '000123' } });
  });
  await act(async () => { view.root.findByType('form').props.onSubmit({ preventDefault() {} }); });
  expect(lookupProduct).toHaveBeenCalledWith({ barcode: '000123', barcode_format: '', branch: 'main' });
}

it('keeps leading zeros when opening registration for an unknown barcode', async () => {
  const onRegister = vi.fn();
  await scan({ status: 'new' }, { onRegister });
  view.root.findAllByType('button').find(b => b.children.includes('Register product ')).props.onClick();
  expect(onRegister).toHaveBeenCalledWith(expect.objectContaining({ barcode: '000123' }));
});

it('only offers permitted actions and clears stale results when editing', async () => {
  await scan({ status: 'existing', product: { name: 'Rice', price: '10' } });
  expect(JSON.stringify(view.toJSON())).not.toMatch(/Receive stock|Cost price|Pair phone/);
  await act(async () => {
    view.root.findByType('input').props.onChange({ target: { value: '99' } });
  });
  expect(JSON.stringify(view.toJSON())).not.toContain('IN INVENTORY');
});
