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

it('sizes the preview to the saved document and remeasures after changing paper', async () => {
  const body = { offsetHeight: 305 };
  const disconnect = vi.fn();
  let resize;
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback) { resize = callback; }
    observe(element) { expect(element).toBe(body); }
    disconnect() { disconnect(); }
  });
  let view;
  try {
    api.get.mockResolvedValueOnce({ data: '<body>80 mm</body>' })
      .mockResolvedValueOnce({ data: '<body>58 mm</body>' });
    await act(async () => {
      view = create(<SaleReceipt saleId="s2" />, { createNodeMock: () => ({ contentDocument: { body } }) });
    });
    const frame = () => view.root.findByType('iframe');
    act(() => frame().props.onLoad());
    expect(frame().props.style.height).toBe(305);
    body.offsetHeight = 340;
    act(() => resize());
    expect(frame().props.style.height).toBe(340);
    await act(async () => view.root.findByType('select').props.onChange({ target: { value: '58mm' } }));
    expect(disconnect).toHaveBeenCalledOnce();
    expect(api.get).toHaveBeenLastCalledWith('/sales/s2/receipt/?paper=58mm', { responseType: 'text' });
    expect(view.root.findByType('button').props.disabled).toBe(true);
    body.offsetHeight = 418;
    act(() => frame().props.onLoad());
    expect(frame().props.style.height).toBe(418);
    expect(view.root.findByType('button').props.disabled).toBe(false);
  } finally {
    act(() => view?.unmount());
    vi.unstubAllGlobals();
  }
});
