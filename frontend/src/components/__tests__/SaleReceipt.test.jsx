import React from 'react';
import { act, create } from 'react-test-renderer';
import { expect, it, vi } from 'vitest';
import SaleReceipt from '../SaleReceipt';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() }, apiError: () => 'Receipt unavailable' }));

it('retrieves the persisted 80 mm receipt inline and prints its frame without a popup', async () => {
  api.get.mockResolvedValueOnce({ data: '<html><body>SALE-1</body></html>' });
  const print = vi.fn();
  let view;
  await act(async () => {
    view = create(<SaleReceipt saleId="sale1" />, { createNodeMock: () => ({ contentWindow: { focus: vi.fn(), print } }) });
  });
  expect(api.get).toHaveBeenCalledWith('/sales/sale1/receipt/?paper=80mm', { responseType: 'text' });
  const frame = view.root.findByType('iframe');
  expect(frame.props.srcDoc).toContain('SALE-1');
  expect(frame.props.sandbox).not.toContain('allow-scripts');
  act(() => frame.props.onLoad());
  act(() => view.root.findAllByType('button')[0].props.onClick());
  expect(print).toHaveBeenCalledOnce();
  act(() => view.unmount());
});
