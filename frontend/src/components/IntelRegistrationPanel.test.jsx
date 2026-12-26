import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import IntelRegistrationPanel from './IntelRegistrationPanel';
import { registerProduct } from '../services/productIntelApi';

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));
vi.mock('../services/api', () => ({ apiError: (_error, fallback) => fallback, default: {} }));
vi.mock('../services/productIntelApi', () => ({
  recognizeProductImage: vi.fn(),
  registerProduct: vi.fn(),
  submitSharedCatalogEntry: vi.fn(),
}));

const references = { categories: [], brands: [], units: [], taxRates: [], suppliers: [] };
const branches = [{ id: 'branch-1', name: 'Westlands' }];
const event = {
  id: 'event-1', mode: 'PRODUCT_REGISTRATION', operation: 'register-1', barcode: '4006381333931',
};
const textOf = (node) => typeof node === 'string' ? node : (node.children || []).map(textOf).join('');
let view;

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('window', { confirm: vi.fn(() => true) });
});

afterEach(() => {
  act(() => view?.unmount());
  view = null;
  vi.unstubAllGlobals();
});

describe('IntelRegistrationPanel', () => {
  it('reconciles a duplicate without reposting or claiming a new registration', async () => {
    registerProduct.mockRejectedValue({
      response: {
        status: 409,
        data: { product: { id: 'product-1', name: 'Existing milk', sku: 'MILK-1' } },
      },
    });
    const onAcknowledge = vi.fn(async () => ({}));
    await act(async () => {
      view = create(<IntelRegistrationPanel
        branch="branch-1"
        branches={branches}
        references={references}
        seed={{
          barcode: '4006381333931', barcode_format: 'EAN_13',
          suggestion: { name: 'Existing milk' }, event,
        }}
        onSeedConsumed={vi.fn()}
        onAcknowledge={onAcknowledge}
      />);
      await Promise.resolve();
    });
    const change = (label, value) => {
      const input = view.root.findByProps({ 'aria-label': label });
      act(() => input.props.onChange({ target: { value } }));
    };
    change('Selling price', '100');
    change('Cost price', '70');
    await act(async () => {
      await view.root.findByType('form').props.onSubmit({ preventDefault() {} });
      await Promise.resolve();
    });

    expect(registerProduct).toHaveBeenCalledTimes(1);
    expect(onAcknowledge).not.toHaveBeenCalled();
    expect(textOf(view.root)).toContain('EXISTING PRODUCT');
    expect(textOf(view.root)).toContain('this request changed no stock');
    expect(view.root.findAllByType('button').some((node) => textOf(node).includes('Submit shared metadata'))).toBe(false);

    const confirm = view.root.findAllByType('button').find((node) => textOf(node).includes('Confirm phone processed'));
    await act(async () => { await confirm.props.onClick(); });
    expect(onAcknowledge).toHaveBeenCalledWith(
      event, 'PROCESSED', null, 'already_registered',
    );
    expect(registerProduct).toHaveBeenCalledTimes(1);
  });
});
