import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import qz from 'qz-tray';
import api from './api';
import { printClosingSlip, printerScope, savePrinterSettings, readPrinterSettings, printSaleReceipt, testReceiptPrinter } from './receiptPrinting';

vi.mock('qz-tray', () => ({ default: {
  websocket: { isActive: () => true },
  configs: { create: vi.fn((name, options) => ({name, options})) },
  print: vi.fn(),
  printers: { find: vi.fn() },
} }));
vi.mock('./api', () => ({ default: { get: vi.fn() } }));
const scope = printerScope({ organization: 'org' }, 'branch', 'till');
const settings = { printer: 'Thermal', paper: '58mm', copies: 2, autoPrint: true };
beforeEach(() => {
  vi.resetAllMocks();
  const values = new Map();
  vi.stubGlobal('localStorage', { getItem: k => values.get(k) ?? null, setItem: (k,v) => values.set(k,v) });
  vi.stubGlobal('navigator', {});
  qz.configs.create.mockImplementation((name, options) => ({name, options}));
  api.get.mockResolvedValue({ data: '<html>Saved receipt</html>' });
  qz.print.mockResolvedValue(undefined);
  savePrinterSettings(scope, settings);
});
afterEach(() => vi.unstubAllGlobals());
describe('receipt printing', () => {
  it('retrieves the server receipt and submits only once per till and sale', async () => {
    expect((await printSaleReceipt(scope, '1')).status).toBe('submitted');
    expect(api.get).toHaveBeenCalledWith('/sales/1/receipt/', { params: { paper: '58mm' }, responseType: 'text' });
    expect(qz.print).toHaveBeenCalledTimes(1);
    expect(qz.configs.create).toHaveBeenCalledWith('Thermal', expect.objectContaining({ copies: 2, size: {width: 58, height: 200} }));
    expect((await printSaleReceipt(scope, '1')).status).toBe('duplicate');
    expect(qz.print).toHaveBeenCalledTimes(1);
  });
  it('does not automatically submit again after an uncertain bridge failure', async () => {
    qz.print.mockRejectedValueOnce(new Error('connection lost'));
    expect((await printSaleReceipt(scope, '1')).status).toBe('unknown');
    expect((await printSaleReceipt(scope, '1', {retry: true})).status).toBe('duplicate');
    expect(qz.print).toHaveBeenCalledTimes(1);
  });
  it('allows explicit retry after a pre-submission failure', async () => {
    api.get.mockRejectedValueOnce(new Error('offline'));
    expect((await printSaleReceipt(scope, '1')).status).toBe('failed');
    expect(qz.print).not.toHaveBeenCalled();
    expect((await printSaleReceipt(scope, '1', {retry: true})).status).toBe('submitted');
  });
  it('isolates settings by branch and till and honors auto print disabled', async () => {
    expect(readPrinterSettings(printerScope({organization:'org'}, 'other', 'till')).printer).toBe('');
    savePrinterSettings(scope, { ...settings, autoPrint: false });
    expect((await printSaleReceipt(scope, '1')).status).toBe('skipped');
    expect(qz.print).not.toHaveBeenCalled();
  });
  it('test print actually submits to QZ', async () => {
    await testReceiptPrinter(settings);
    expect(qz.print).toHaveBeenCalledWith(expect.anything(), [expect.objectContaining({data: expect.stringContaining('Receipt printer test')})]);
  });
});

it('sends a single till report directly to the configured thermal printer', async () => {
  vi.stubGlobal('document', { createElement: () => ({ style: {}, outerHTML: '<pre>Close</pre>' }) });
  expect(await printClosingSlip(scope, 'Close')).toBe(true);
  expect(qz.print).toHaveBeenCalledTimes(1);
  expect(qz.configs.create).toHaveBeenCalledWith('Thermal', expect.objectContaining({ copies: 1 }));
  expect(await printClosingSlip(null, 'Close')).toBe(false);
  expect(qz.print).toHaveBeenCalledTimes(1);
});

describe('local USB printing', () => {
  beforeEach(() => {
    savePrinterSettings(scope, { ...settings, mode: 'usb', usbKey: 'local-key' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status: 204 }));
    api.get.mockResolvedValue({ data: 'TOTAL KES 600' });
  });

  it('uses thermal text and submits one closing slip regardless of sale copies', async () => {
    expect((await printSaleReceipt(scope, 'usb1')).status).toBe('submitted');
    expect(api.get).toHaveBeenCalledWith('/sales/usb1/receipt/', {
      params: { output: 'thermal', width: '58' }, responseType: 'text',
    });
    expect(await printClosingSlip(scope, 'SHORTAGE 20')).toBe(true);
    expect(fetch.mock.calls.map(([url]) => url.split('/').pop())).toEqual(['check', 'print', 'print']);
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ printer: 'Thermal', copies: 2, text: 'TOTAL KES 600' });
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ printer: 'Thermal', copies: 1, text: 'SHORTAGE 20' });
    expect(qz.print).not.toHaveBeenCalled();
  });

  it('allows retry after pairing failure but never repeats an uncertain submission', async () => {
    fetch.mockResolvedValueOnce({ status: 401 });
    expect((await printSaleReceipt(scope, 'usb2')).status).toBe('failed');
    fetch.mockResolvedValueOnce({ status: 204 }).mockRejectedValueOnce(new Error('lost response'));
    expect((await printSaleReceipt(scope, 'usb2', { retry: true })).status).toBe('unknown');
    expect((await printSaleReceipt(scope, 'usb2', { retry: true })).status).toBe('duplicate');
    expect(fetch).toHaveBeenCalledTimes(3);
  });
});

it('uses the Windows desktop printer without a network pairing key', async () => {
  const print = vi.fn().mockResolvedValue(true);
  vi.stubGlobal('zenposThermal', { print });
  try {
    await testReceiptPrinter({ mode: 'usb', printer: 'Till USB', paper: '80mm' });
    expect(print).toHaveBeenCalledWith('Till USB', expect.stringContaining('80mm'), 1);
    expect(qz.print).not.toHaveBeenCalled();
  } finally {
    vi.unstubAllGlobals();
  }
});

describe('Windows automatic USB discovery', () => {
  const till = 'org:branch:unconfigured';
  const candidate = { printer: 'Officepoint POS-80', paper: '80mm', ready: true };
  function desktop(matches) {
    const native = {
      detect: vi.fn().mockResolvedValue(matches),
      check: vi.fn().mockResolvedValue(true),
      print: vi.fn().mockResolvedValue(true),
    };
    vi.stubGlobal('zenposThermal', native);
    api.get.mockResolvedValue({ data: 'TOTAL KES 600' });
    return native;
  }

  it('remembers a single match per till and never duplicates the sale', async () => {
    const native = desktop([candidate]);
    expect((await printSaleReceipt(till, '1')).status).toBe('submitted');
    expect((await printSaleReceipt(till, '1')).status).toBe('duplicate');
    expect(await printClosingSlip(till, 'CLOSE')).toBe(true);
    expect(native.detect).toHaveBeenCalledTimes(1);
    expect(native.print.mock.calls).toEqual([[candidate.printer, 'TOTAL KES 600', 1], [candidate.printer, 'CLOSE', 1]]);
    expect(readPrinterSettings(scope).printer).toBe('Thermal');
    expect(qz.print).not.toHaveBeenCalled();
  });

  it('can discover on closing before any sale prints', async () => {
    const native = desktop([candidate]);
    expect(await printClosingSlip(till, 'CLOSE')).toBe(true);
    expect(native.print).toHaveBeenCalledWith(candidate.printer, 'CLOSE', 1);
  });

  it.each([[], [candidate, { ...candidate, printer: 'POS-58' }], [{ ...candidate, ready: false }]].map(matches => ({ matches })))(
    'avoids guessing when there is no unique ready target ($matches)', async ({ matches }) => {
      const native = desktop(matches);
      expect((await printSaleReceipt(till, '2')).status).toBe('failed');
      expect(native.print).not.toHaveBeenCalled();
      native.detect.mockResolvedValue([{ printer: 'POS-58', paper: '58mm', ready: true }]);
      expect((await printSaleReceipt(till, '2', { retry: true })).status).toBe('submitted');
      expect(api.get).toHaveBeenCalledWith('/sales/2/receipt/', { params: { output: 'thermal', width: '58' }, responseType: 'text' });
    });

  it('honours disabled printing and never reroutes a disconnected saved printer', async () => {
    const native = desktop([candidate]);
    savePrinterSettings(till, { mode: 'usb', autoPrint: false });
    expect((await printSaleReceipt(till, '3')).status).toBe('skipped');
    savePrinterSettings(till, { mode: 'usb', printer: 'Original' });
    native.check.mockRejectedValue(new Error('offline'));
    expect((await printSaleReceipt(till, '4')).status).toBe('failed');
    expect(native.detect).not.toHaveBeenCalled();
    expect(native.print).not.toHaveBeenCalled();
  });
});
