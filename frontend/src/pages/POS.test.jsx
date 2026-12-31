import React from 'react';
import { act, create } from 'react-test-renderer';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import api from '../services/api';
import POS from './POS';
import { usePOSStore } from '../store/posStore';
import qz from 'qz-tray';

vi.mock('qz-tray', () => ({ default: {
  websocket: { isActive: () => true },
  printers: { find: vi.fn() },
  configs: { create: vi.fn((name) => name) },
  print: vi.fn(),
} }));

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() }, apiError: (_e, fallback) => fallback }));
vi.mock('../hooks/useOfflineSync', () => ({ default: () => ({ online: true, queued: [], conflicts: [], history: [], enqueue: vi.fn(), retryConflict: vi.fn() }) }));
vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }));
vi.mock('../components/SaleReceipt', () => ({ default: ({ saleId }) => <div data-receipt={saleId}>Saved receipt</div> }));

const product = { id: 'p1', name: 'Milk', price: '100.00', is_active: true, track_inventory: true, stock_level: 5 };
let view;
const scanInput = () => view.root.findByProps({ 'aria-label': 'Scan product barcode' });
const nodeText = (node) => typeof node === 'string' ? node : (node.children || []).map(nodeText).join('');
const button = (text) => view.root.findAllByType('button').find((node) => nodeText(node).includes(text));
async function scan(code) {
  act(() => scanInput().props.onChange({ target: { value: code } }));
  await act(async () => scanInput().props.onKeyDown({ key: 'Enter', preventDefault() {} }));
}

beforeEach(async () => {
  vi.clearAllMocks();
  vi.useFakeTimers();
  const storage = { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() };
  vi.stubGlobal('localStorage', storage);
  vi.stubGlobal('sessionStorage', storage);
  vi.stubGlobal('window', { addEventListener: vi.fn(), removeEventListener: vi.fn() });
  vi.stubGlobal('document', { getElementById: () => null });
  vi.stubGlobal('navigator', { onLine: true });
  usePOSStore.getState().clearCart();
  api.get.mockImplementation(async (url) => ({ data: url === '/auth/me/' ? { username: 'cashier', default_branch: 'branch-1', branch_ids: ['branch-1'] } : url === '/products/search/' ? product : url === '/business-units/' ? { results: [{ id: 'retail-1', name: 'Supermarket', is_active: true }] } : { results: [] } }));
  await act(async () => { view = create(<POS />); });
});
afterEach(() => { act(() => view?.unmount()); vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe('supermarket register', () => {
  const press = key => {
    const handler = window.addEventListener.mock.calls.filter(([name]) => name === 'keydown').at(-1)[1];
    act(() => handler({ key, preventDefault() {} }));
  };
  async function assignedRegister(openedBy = 'cashier', floating = false, setReceiptAction, extraPermissions = []) {
    act(() => view.unmount());
    vi.stubGlobal('HTMLElement', class {});
    const baskets = new Map();
    vi.stubGlobal('sessionStorage', {
      setItem: (key, value) => baskets.set(key, value),
      getItem: key => baskets.get(key) ?? null,
      removeItem: key => baskets.delete(key),
    });
    const local = { 'pos.till': 't1', 'pos.till.branch': 'b1', 'pos.cashSession': 's1' };
    localStorage.getItem = key => local[key] ?? null;
    const routes = {
      '/auth/me/': {
        username: 'cashier', id: 'u1', organization: 'o1', permissions: ['cash.open', 'sales.view', ...extraPermissions],
        cashier_station: { branch: 'b1', unit: 'retail', unitName: 'Supermarket', till: floating ? null : 't1', tillName: floating ? null : 'Till 01' },
      },
      '/branches/': [{ id: 'b1', name: 'Main branch' }],
      '/tills/t1/': { id: 't1', branch: 'b1', is_active: true, open_session: { id: 's1', opened_by: openedBy } },
      '/business-units/': [
        { id: 'restaurant', name: 'Restaurant', is_active: true },
        { id: 'retail', name: 'Supermarket', is_active: true },
      ],
      '/products/search/': product,
    };
    api.get.mockImplementation(async url => ({ data: routes[url] ?? { results: [] } }));
    await act(async () => { view = create(<POS setReceiptAction={setReceiptAction} />); });
    return baskets;
  }

  it('uses the quantity prefix for only the prefixed scan', async () => {
    await assignedRegister();
    await scan('3*001');
    await scan('001');
    expect(usePOSStore.getState().cart[0].quantity).toBe(4);
    expect(api.get).toHaveBeenCalledWith('/products/search/', {params: {branch:'b1', barcode:'001'}});
  });

  it('opens a split payment from the register without charging a customer', async () => {
    await assignedRegister();
    await scan('001');
    act(() => button('Split').props.onClick());
    act(() => button('Checkout').props.onClick());
    expect(nodeText(view.root)).toContain('Split payment');
    expect(nodeText(view.root)).toContain('Cash due KES 100.00');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('shows a locked Refund button to a cashier', async () => {
    await assignedRegister();
    expect(button('Refund').props.disabled).toBe(true);
    expect(button('Refund').props.title).toBe('Refund permission required');
    act(() => button('Refund').props.onClick());
    expect(nodeText(view.root)).not.toContain('Cash receipt from this open till');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('opens Refund for an operator with refund permission', async () => {
    await assignedRegister('cashier', false, undefined, ['sales.refund', 'returns.request']);
    expect(button('Refund').props.disabled).toBe(false);
    act(() => button('Refund').props.onClick());
    expect(nodeText(view.root)).toContain('Cash receipt from this open till');
  });

  it('locks the till without losing the basket', async () => {
    await assignedRegister();
    await scan('001');
    act(() => button('Lock till').props.onClick());
    expect(usePOSStore.getState().cart).toHaveLength(1);
    expect(localStorage.setItem).toHaveBeenCalledWith('zenpos.lock.cashier', '1');
  });

  it('automatically submits a saved cash receipt to the configured printer', async () => {
    await assignedRegister();
    const previousGet = localStorage.getItem;
    const stored = new Map([['zenpos.receipt.config:o1:b1:t1', JSON.stringify({ printer: 'Till printer', paper: '58mm', autoPrint: true, copies: 1 })]]);
    localStorage.getItem = key => stored.get(key) ?? previousGet(key);
    localStorage.setItem = (key, value) => stored.set(key, value);
    const get = api.get.getMockImplementation();
    api.get.mockImplementation(async (url, ...args) => url === '/sales/print1/receipt/' ? { data: '<html>Receipt</html>' } : get(url, ...args));
    await scan('001');
    press('F8');
    act(() => view.root.findByProps({ id: 'cash-received' }).props.onChange({ target: { value: '150' } }));
    api.post.mockResolvedValueOnce({ data: { id: 'print1', sale_number: 'PRINT1', total_amount: '100.00' } });
    await act(async () => button('Complete cash sale').props.onClick());
    expect(qz.print).toHaveBeenCalledWith('Till printer', [expect.objectContaining({ data: '<html>Receipt</html>' })]);
    expect(qz.configs.create).toHaveBeenCalledWith('Till printer', expect.objectContaining({ size: expect.objectContaining({ width: 58 }) }));
    await act(async () => { vi.advanceTimersByTime(3000); });
    expect(scanInput().props.value).toBe('');
    expect(qz.print).toHaveBeenCalledTimes(1);
  });

  it('locks the hybrid branch assignment and uses it for cash checkout', async () => {
    await assignedRegister();
    expect(view.root.findAllByType('select')).toHaveLength(0);
    const header = view.root.findByProps({ className: 'reg-title' });
    expect(header.findAllByProps({ className: 'reg-location' })).toHaveLength(0);
    expect(nodeText(header)).not.toMatch(/Main branch|Supermarket|Till 01/);
    await scan('001');
    await scan('001');
    expect(view.root.findAllByType('li')).toHaveLength(1);
    press('F8');
    act(() => view.root.findByProps({ id: 'cash-received' }).props.onChange({ target: { value: '500' } }));
    expect(nodeText(view.root)).toContain('KES 300.00');
    api.post.mockResolvedValueOnce({ data: { id: 'cash1', sale_number: '001', total_amount: '200.00' } });
    await act(async () => button('Complete cash sale').props.onClick());
    expect(api.post).toHaveBeenCalledWith('/sales/', expect.objectContaining({
      branch: 'b1', business_unit: 'retail', till: 't1', payment_method: 'CASH', cash_received: '500.00',
      items: [{ product: 'p1', quantity: 2 }],
    }));
  });

  it('completes supermarket manual M-Pesa without a shortcode or STK and supports F8', async () => {
    await assignedRegister();
    await scan('001');
    api.post.mockResolvedValueOnce({ data: { id: 'sale-manual', sale_number: 'SALE-M', branch: 'b1', total_amount: '100.00' } })
      .mockResolvedValueOnce({ data: {
        id: 'pay-manual', sale: 'sale-manual', sale_number: 'SALE-M', status: 'COMPLETED',
        method: 'MPESA', source: 'MANUAL', manual_confirmation: true, amount: '100.00', provider_reference: '',
      } });
    await act(async () => button('Manual M-Pesa').props.onClick());
    expect(api.post).toHaveBeenNthCalledWith(1, '/sales/', expect.objectContaining({ payment_method: 'MPESA', till: 't1' }));
    expect(view.root.findByProps({ 'aria-label': 'Amount received (KES)' }).props.value).toBe('100.00');
    expect(view.root.findAllByProps({ type: 'checkbox' })).toHaveLength(0);
    expect(api.get.mock.calls.some(([url]) => url === '/payments/manual-accounts/')).toBe(false);
    const handler = window.addEventListener.mock.calls.filter(([name]) => name === 'keydown').at(-1)[1];
    await act(async () => { handler({ key: 'F8', preventDefault() {} }); });
    expect(api.post).toHaveBeenNthCalledWith(2, '/payments/manual-confirm/', { sale: 'sale-manual', amount: '100.00' });
    expect(api.post).toHaveBeenCalledTimes(2);
    expect(nodeText(view.root)).toContain('Manual M-Pesa · staff-confirmed');
  });

  it('allows a floating cashier to use their current open till', async () => {
    await assignedRegister('cashier', true);
    await scan('001');
    expect(button('Checkout').props.disabled).toBe(false);
    press('F8');
    act(() => view.root.findByProps({ id: 'cash-received' }).props.onChange({ target: { value: '500' } }));
    api.post.mockResolvedValueOnce({ data: { id: 'cash1', sale_number: '001', total_amount: '100.00' } });
    await act(async () => button('Complete cash sale').props.onClick());
    expect(api.post).toHaveBeenCalledWith('/sales/', expect.objectContaining({
      branch: 'b1', business_unit: 'retail', till: 't1',
    }));
  });

  it('blocks checkout and shortcuts if a different cashier owns the saved shift', async () => {
    await assignedRegister('someone else');
    await scan('001');
    expect(button('Checkout').props.disabled).toBe(true);
    for (const key of ['F3', 'F4', 'F8']) press(key);
    expect(scanInput()).toBeTruthy();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('opens the selected payment without charging and returns to the originating step', async () => {
    await assignedRegister();
    await scan('001');
    act(() => button('M-Pesa').props.onClick());
    act(() => scanInput().props.onChange({ target: { value: 'unscanned' } }));
    press('F8');
    expect(scanInput().props.value).toBe('unscanned');
    act(() => scanInput().props.onChange({ target: { value: '' } }));
    press('F8');
    expect(view.root.findByProps({ id: 'mpesa-phone' })).toBeTruthy();
    press('Escape');
    expect(button('M-Pesa').props['aria-pressed']).toBe(true);
    await scan('');
    act(() => button('Cash').props.onClick());
    act(() => button('Back').props.onClick());
    expect(view.root.findAllByType('table')).toHaveLength(1);
    expect(api.post).not.toHaveBeenCalled();
  });

  it('rechecks stock and prices before swapping baskets and keeps both on failure', async () => {
    await assignedRegister();
    const saved = { id: 'saved', at: 1234, lines: [{ id: 'p1', name: 'Milk', barcode: '001', quantity: 2 }] };
    await scan('001');
    await scan('001');
    api.post.mockResolvedValueOnce({ data: { results: [saved] } });
    await act(async () => button('Hold sale').props.onClick());
    expect(api.post).toHaveBeenCalledWith('/sales/held/', expect.objectContaining({
      lines: [{ id: 'p1', barcode: '001', quantity: 2 }],
    }), expect.anything());
    expect(usePOSStore.getState().cart).toEqual([]);
    api.get.mockResolvedValueOnce({ data: { ...product, id: 'p2', name: 'Bread' } });
    await scan('002');
    api.get.mockResolvedValueOnce({ data: { results: [saved] } });
    await act(async () => button('Held sales').props.onClick());
    api.get.mockResolvedValueOnce({ data: { ...product, stock_level: 1 } });
    await act(async () => button('Resume').props.onClick());
    expect(nodeText(view.root)).toContain('Insufficient stock');
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(usePOSStore.getState().cart[0].id).toBe('p2');
    api.get.mockResolvedValueOnce({ data: { ...product, price: '110.00' } });
    api.post.mockResolvedValueOnce({ data: { results: [] } });
    await act(async () => button('Resume').props.onClick());
    expect(usePOSStore.getState().getTotal()).toBe(220);
    expect(api.post).toHaveBeenLastCalledWith('/sales/held/', expect.objectContaining({
      recall: 'saved', lines: [{ id: 'p2', barcode: '002', quantity: 1 }],
    }), expect.anything());
  });

  it('keeps the current sale on storage failure and requires confirmation before clearing', async () => {
    await assignedRegister();
    await scan('001');
    api.post.mockRejectedValueOnce(new Error('Storage unavailable'));
    await act(async () => button('Hold sale').props.onClick());
    act(() => button('Clear sale').props.onClick());
    act(() => button('Cancel').props.onClick());
    expect(usePOSStore.getState().cart).toHaveLength(1);
    act(() => button('Clear sale').props.onClick());
    act(() => view.root.findByProps({ className: 'reg-confirm' }).props.onClick());
    expect(usePOSStore.getState().cart).toEqual([]);
  });

  it('requires receipt access and only lists completed paid sales for the department', async () => {
    const publish = vi.fn();
    await act(async () => { view.update(<POS setReceiptAction={publish} />); });
    expect(publish).not.toHaveBeenCalled();
    await assignedRegister('cashier', false, publish);
    expect(button('Receipts')).toBeUndefined();
    expect(api.get.mock.calls.some(([url]) => url === '/sales/')).toBe(false);
    api.get.mockResolvedValueOnce({ data: [{ id: 'paid', sale_number: 'S2', total_amount: '200.00' }] });
    const print = vi.fn();
    vi.stubGlobal('zenposThermal', {
      detect: async () => [{ ready: true, printer: 'USB', paper: '58mm' }], check: vi.fn(), print,
    });
    api.post.mockResolvedValueOnce({ data: { text: 'DUPLICATE RECEIPT\nS2' } });
    await act(async () => button('Reprint Receipt').props.onClick());
    expect(api.get).toHaveBeenCalledWith('/sales/reprints/', expect.objectContaining({
      params: expect.objectContaining({ branch: 'b1', business_unit: 'retail' }),
    }));
    const copy = button('Print copy');
    await act(async () => { await Promise.all([copy.props.onClick(), copy.props.onClick()]); });
    expect(api.post).toHaveBeenCalledWith('/sales/paid/reprint/', { width: '58' }, expect.anything());
    expect(print).toHaveBeenCalledTimes(1);
    expect(print).toHaveBeenCalledWith('USB', 'DUPLICATE RECEIPT\nS2', 1);
    vi.unstubAllGlobals();
  });
});

describe('cashier workflow', () => {
  it('lets a cashier choose a sole branch when the account has no default', async () => {
    act(() => view.unmount());
    api.get.mockImplementation(async (url) => ({
      data: url === '/auth/me/' ? { username: 'owner', branch_ids: [] }
        : url === '/branches/' ? { results: [{ id: 'main', name: 'Main' }] }
          : url === '/products/search/' ? product : { results: [] },
    }));
    await act(async () => { view = create(<POS />); });
    const branch = view.root.findByProps({ id: 'pos-branch' });
    expect(scanInput().props.disabled).toBe(true);
    await act(async () => branch.props.onChange({ target: { value: 'main' } }));
    expect(scanInput().props.disabled).toBe(false);
    expect(api.get).toHaveBeenCalledWith('/business-units/', { params: { branch: 'main', page_size: 100 } });
    await scan('123456');
    expect(api.get).toHaveBeenCalledWith('/products/search/', { params: { branch: 'main', barcode: '123456' } });
    expect(branch.props.disabled).toBe(true);
  });

  it('updates a single sale summary and checkout action as cart quantities change', async () => {
    const totals = () => nodeText(view.root.findByProps({ 'aria-label': 'Sale totals' }));
    expect(button('Checkout').props.disabled).toBe(true);
    await scan('123456');
    expect(view.root.findAllByType('button').filter((node) => nodeText(node).includes('Checkout'))).toHaveLength(1);
    expect(button('Checkout').props.disabled).toBe(false);
    expect(totals()).toContain('Total dueKES 100.00');
    act(() => view.root.findByProps({ 'aria-label': 'Increase quantity of Milk' }).props.onClick());
    expect(totals()).toContain('Total dueKES 200.00');
    act(() => view.root.findByProps({ 'aria-label': 'Remove Milk from cart' }).props.onClick());
    expect(totals()).toContain('Total dueKES 0.00');
    expect(button('Checkout').props.disabled).toBe(true);
  });

  it('uses exact barcode API, increments scans, and does not fetch a catalogue', async () => {
    await scan('123456');
    await scan('123456');
    expect(usePOSStore.getState().cart[0].quantity).toBe(2);
    expect(api.get).toHaveBeenCalledWith('/products/search/', { params: { barcode: '123456', branch: 'branch-1' } });
    expect(api.get.mock.calls.some(([url]) => url === '/products/')).toBe(false);
    expect(scanInput().props.value).toBe('');
  });
  it('selects a department on hybrid branches and sends it with the sale', async () => {
    act(() => view.unmount());
    api.get.mockImplementation(async (url) => ({
      data: url === '/auth/me/'
        ? { username: 'cashier', branch_ids: ['branch-1'], default_branch: 'branch-1' }
        : url === '/branches/'
          ? { results: [{ id: 'branch-1', name: 'Main branch' }] }
          : url === '/business-units/'
            ? { results: [
              { id: 'retail-1', name: 'Supermarket', is_active: true },
              { id: 'restaurant-1', name: 'Restaurant', is_active: true },
            ] }
            : url === '/products/search/' ? product : { results: [] },
    }));
    await act(async () => { view = create(<POS />); });
    const department = view.root.findByProps({ id: 'pos-business-unit' });
    expect(department.props.value).toBe('');
    await scan('123456');
    vi.stubGlobal('HTMLElement', class {});
    for (const key of ['F3', 'F4']) {
      const handler = window.addEventListener.mock.calls.filter(([name]) => name === 'keydown').at(-1)[1];
      act(() => handler({ key, preventDefault() {} }));
      expect(scanInput()).toBeTruthy();
    }
    expect(department.props.disabled).toBe(false);
    act(() => department.props.onChange({ target: { value: 'restaurant-1' } }));
    act(() => scanInput().props.onKeyDown({ key: 'Enter', preventDefault() {} }));
    act(() => button('Cash').props.onClick());
    act(() => view.root.findByProps({ id: 'cash-received' }).props.onChange({ target: { value: '150' } }));
    api.post.mockResolvedValueOnce({ data: { id: 'restaurant-sale', sale_number: 'SALE-REST', total_amount: '100.00' } });
    await act(async () => button('Complete cash sale').props.onClick());

    expect(api.post).toHaveBeenCalledWith('/sales/', expect.objectContaining({
      business_unit: 'restaurant-1',
      branch: 'branch-1',
    }));
  });

  it('accepts exact fractional stock without rounding a zero-weight label up to one', async () => {
    const weighted = { ...product, unit_allows_fraction: true, stock_level: '0.300' };
    for (const scan_quantity of [0, 0.1, 0.2]) {
      api.get.mockResolvedValueOnce({ data: { ...weighted, scan_quantity } });
      await scan('weighted');
    }
    expect(usePOSStore.getState().cart[0].quantity).toBe(0.3);
  });

  it('adds cash notes and blocks fractional cents and held Enter', async () => {
    await scan('123456');
    act(() => button('Checkout').props.onClick());
    act(() => button('Cash').props.onClick());
    const cash = () => view.root.findByProps({ id: 'cash-received' });
    act(() => button('+100').props.onClick());
    act(() => button('+50').props.onClick());
    expect(cash().props.value).toBe('150.00');
    act(() => cash().props.onKeyDown({ key: 'Enter', repeat: true }));
    act(() => cash().props.onChange({ target: { value: '100.005' } }));
    expect(button('Complete cash sale').props.disabled).toBe(true);
    act(() => cash().props.onKeyDown({ key: 'Enter' }));
    expect(api.post).not.toHaveBeenCalled();
  });

  it('shows an unknown barcode without substituting a name or SKU', async () => {
    api.get.mockRejectedValueOnce({ response: { status: 404 } });
    await scan('unknown');
    expect(usePOSStore.getState().cart).toHaveLength(0);
    expect(view.root.findByProps({ role: 'alert' }).children.join('')).toContain('Unknown barcode: unknown');
  });
  it('checks out on empty Enter and completes cash only with sufficient tender', async () => {
    await scan('123456');
    act(() => scanInput().props.onKeyDown({ key: 'Enter', preventDefault() {} }));
    expect(view.root.findAllByType('table')).toHaveLength(1);
    act(() => button('Cash').props.onClick());
    const cash = () => view.root.findByProps({ id: 'cash-received' });
    act(() => cash().props.onChange({ target: { value: '50' } }));
    expect(button('Complete cash sale').props.disabled).toBe(true);
    act(() => cash().props.onChange({ target: { value: '150' } }));
    api.post.mockResolvedValueOnce({ data: { id: 'sale1', sale_number: 'SALE-1', total_amount: '100.00' } });
    await act(async () => button('Complete cash sale').props.onClick());
    expect(api.post).toHaveBeenCalledWith('/sales/', expect.objectContaining({ payment_method: 'CASH', cash_received: '150.00' }));
    expect(nodeText(view.root)).toContain('Cash receivedKES 150.00');
    expect(nodeText(view.root)).toContain('Change dueKES 50.00');
    expect(nodeText(view.root)).not.toContain('Receipt printer ready');
    act(() => button('New sale').props.onClick());
    expect(scanInput().props.value).toBe('');
  });

  it('automatically returns to checkout and starts a fresh transaction after payment', async () => {
    await scan('123456');
    act(() => button('Checkout').props.onClick());
    act(() => button('Cash').props.onClick());
    act(() => view.root.findByProps({ id: 'cash-received' }).props.onChange({ target: { value: '150' } }));
    api.post.mockResolvedValueOnce({ data: { id: 'auto1', sale_number: 'AUTO1', total_amount: '100.00' } });
    await act(async () => button('Complete cash sale').props.onClick());
    expect(nodeText(view.root)).toContain('Sale completed');
    await act(async () => { vi.advanceTimersByTime(3000); });
    expect(scanInput().props.value).toBe('');
    expect(nodeText(view.root)).toContain('Last change due: KES 50.00');
    expect(usePOSStore.getState().cart).toEqual([]);
    await scan('123456');
    expect(usePOSStore.getState().cart).toHaveLength(1);
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('sends an STK request but does not complete until backend confirmation', async () => {
    await scan('123456');
    act(() => scanInput().props.onKeyDown({ key: 'Enter', preventDefault() {} }));
    act(() => button('M-Pesa').props.onClick());
    act(() => view.root.findByProps({ id: 'mpesa-phone' }).props.onChange({ target: { value: '0722000000' } }));
    api.post.mockResolvedValueOnce({ data: { id: 'sale-mpesa' } })
      .mockResolvedValueOnce({ data: { id: 'payment1' } });
    api.get.mockResolvedValueOnce({ data: { id: 'payment1', status: 'PENDING' } });
    await act(async () => button('Send STK push').props.onClick());
    expect(api.post).toHaveBeenCalledWith('/payments/', { sale: 'sale-mpesa', method: 'MPESA', phone: '0722000000' });
    expect(view.root.findAllByProps({ 'data-receipt': 'sale-mpesa' })).toHaveLength(0);
    expect(usePOSStore.getState().cart).toHaveLength(1);
    expect(JSON.stringify(sessionStorage.setItem.mock.calls)).not.toContain('0722000000');
    await act(async () => button('Waiting').props.onClick());
    expect(api.post).toHaveBeenCalledTimes(2);
  });

  it('recovers a sale-only legacy draft after a lost STK response without initiating a new payment', async () => {
    act(() => view.unmount());
    sessionStorage.getItem = (key) => key === 'zenpos.pos.draft' ? JSON.stringify({ saleId: 'saved-sale', phone: '0722000000' }) : null;
    api.get.mockImplementation(async (url) => ({ data:
      url === '/auth/me/' ? { username: 'cashier' } :
      url === '/sales/saved-sale/' ? { id: 'saved-sale', total_amount: '100.00' } :
      url === '/payments/' ? { results: [{ id: 'saved-payment', method: 'MPESA', status: 'COMPLETED' }] } :
      url === '/payments/saved-payment/' ? { sale: 'saved-sale', id: 'saved-payment', status: 'COMPLETED', amount: '100.00', sale_number: 'SALE-SAVED' } :
      { results: [] }
    }));
    await act(async () => { view = create(<POS />); });
    expect(nodeText(view.root)).toContain('Sale completed');
    expect(api.post).not.toHaveBeenCalled();
    expect(JSON.stringify(sessionStorage.setItem.mock.calls)).not.toContain('0722000000');
  });

  it('keeps a recovered basket unpaid when another sale is returned', async () => {
    act(() => view.unmount());
    sessionStorage.getItem = (key) => key === 'zenpos.pos.draft' ? JSON.stringify({ saleId: 'sale1', paymentId: 'p1' }) : null;
    api.get.mockImplementation(async (url) => ({ data:
      url === '/sales/sale1/' ? { total_amount: '100.00' } :
      url === '/payments/p1/' ? { id: 'p1', sale: 'sale2', status: 'COMPLETED', amount: '100.00' } :
      { results: [] }
    }));
    await act(async () => { view = create(<POS />); });
    expect(nodeText(view.root)).toContain('Payment details do not match');
    expect(nodeText(view.root)).not.toContain('Saved receipt');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('does not offer void controls to a cashier without refund permission', async () => {
    await scan('123456');
    act(() => scanInput().props.onKeyDown({ key: 'Enter', preventDefault() {} }));
    act(() => button('M-Pesa').props.onClick());
    act(() => view.root.findByProps({ id: 'mpesa-phone' }).props.onChange({ target: { value: '0722000000' } }));
    api.post.mockResolvedValueOnce({ data: { id: 'sale-mpesa', total_amount: '100.00' } })
      .mockResolvedValueOnce({ data: { id: 'payment1' } });
    api.get.mockResolvedValueOnce({ data: { status: 'PENDING' } });
    await act(async () => button('Send STK push').props.onClick());
    expect(button('Cancel & void')).toBeUndefined();
    expect(button('Void sale')).toBeUndefined();
  });

  it('can check a sale-only recovery after an outage without re-entering a phone or sending STK', async () => {
    act(() => view.unmount());
    sessionStorage.getItem = (key) => key === 'zenpos.pos.draft' ? JSON.stringify({ saleId: 'saved-sale' }) : null;
    let offline = true;
    api.get.mockImplementation(async (url) => {
      if (url === '/sales/saved-sale/' && offline) throw new Error('Offline');
      return { data: url === '/auth/me/' ? { username: 'cashier' } :
        url === '/sales/saved-sale/' ? { total_amount: '100.00' } :
        url === '/payments/' ? { results: [{ id: 'recovered', method: 'MPESA', status: 'COMPLETED' }] } :
        url === '/payments/recovered/' ? { sale: 'saved-sale', id: 'recovered', status: 'COMPLETED', amount: '100.00' } : { results: [] } };
    });
    await act(async () => { view = create(<POS />); });
    offline = false;
    await act(async () => button('Check again').props.onClick());
    expect(nodeText(view.root)).toContain('Sale completed');
    expect(api.post).not.toHaveBeenCalled();
  });

});

describe('busy counter', () => {
  it('handles out-of-order responses and repeated scans without losing quantities', async () => {
    const resolve = {};
    api.get.mockImplementation((_url, { params }) => new Promise(done => { resolve[params.barcode] = done; }));
    for (const code of ['A', 'B', 'A', 'C', 'D']) await scan(code);
    expect(Object.keys(resolve)).toEqual(['A', 'B', 'C']);
    expect(button('Checkout').props.disabled).toBe(true);
    await act(async () => resolve.B({ data: { ...product, id: 'B' } }));
    expect(usePOSStore.getState().cart).toHaveLength(0);
    await act(async () => resolve.A({ data: { ...product, id: 'A' } }));
    await act(async () => {
      resolve.D({ data: { ...product, id: 'D' } });
      resolve.C({ data: { ...product, id: 'C' } });
    });
    const cart = usePOSStore.getState().cart;
    expect(cart.find(item => item.id === 'A').quantity).toBe(2);
    expect(cart).toHaveLength(4);
    expect(button('Checkout').props.disabled).toBe(false);
    expect(view.root.findAllByProps({ 'aria-label': 'Connect phone scanner' })).toHaveLength(0);
  });

  it('keeps missed scans visible while continuing to accept valid products', async () => {
    api.get.mockRejectedValueOnce({ response: { status: 404 } });
    await scan('missing');
    await scan('123456');
    expect(usePOSStore.getState().cart).toHaveLength(1);
    expect(nodeText(view.root)).toContain('Unknown barcode: missing');
    expect(button('Checkout').props.disabled).toBe(true);
    act(() => button('Acknowledge').props.onClick());
    expect(button('Checkout').props.disabled).toBe(false);
  });

  it('accepts the next basket immediately and ignores a second simultaneous cash submit', async () => {
    await scan('123456');
    act(() => button('Checkout').props.onClick());
    expect(view.root.findByProps({ 'aria-label': 'Basket at payment' })).toBeTruthy();
    act(() => button('Exact').props.onClick());
    api.post.mockResolvedValueOnce({ data: { id: 'paid', total_amount: '100.00' } });
    const submit = button('Complete cash sale').props.onClick;
    await act(async () => { await Promise.all([submit(), submit()]); });
    expect(api.post).toHaveBeenCalledTimes(1);
    await scan('654321');
    await act(async () => { vi.advanceTimersByTime(3100); });
    expect(usePOSStore.getState().cart[0].registerBarcode).toBe('654321');
  });

  it('applies every stock check even when six identical scans share a lookup', async () => {
    let release;
    api.get.mockImplementation(() => new Promise(done => { release = done; }));
    for (let index = 0; index < 6; index++) await scan('001');
    await act(async () => release({ data: product }));
    expect(usePOSStore.getState().cart[0].quantity).toBe(5);
    expect(nodeText(view.root)).toContain('001 was not added');
    expect(button('Checkout').props.disabled).toBe(true);
  });
});
