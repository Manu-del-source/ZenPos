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
