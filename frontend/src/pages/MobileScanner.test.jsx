import React from 'react';
import { act, create } from 'react-test-renderer';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import MobileScanner from './MobileScanner';
import {
  claimScannerPairing,
  getScannerSession,
  pollScanAck,
  readScannerToken,
  submitScanEvent,
} from '../services/scannerApi';

vi.mock('../services/scannerApi', () => {
  class ScannerApiError extends Error {
    constructor(message, options = {}) {
      super(message);
      this.status = options.status || 0;
    }
  }
  return {
    ScannerApiError,
    claimScannerPairing: vi.fn(),
    clearScannerToken: vi.fn(),
    disconnectScannerSession: vi.fn(async () => ({})),
    getScannerSession: vi.fn(),
    heartbeatScannerSession: vi.fn(async () => ({ id: 'scan-1', status: 'ACTIVE', till_name: 'Till 1' })),
    pollScanAck: vi.fn(),
    readScannerToken: vi.fn(() => null),
    saveScannerToken: vi.fn(),
    submitScanEvent: vi.fn(),
  };
});

vi.mock('@zxing/browser', () => ({
  BrowserMultiFormatReader: class {
    static async listVideoInputDevices() { return []; }

    async decodeFromVideoDevice() { return { stop: vi.fn() }; }
  },
}));
vi.mock('@zxing/library', () => ({
  BarcodeFormat: {
    EAN_13: 7, EAN_8: 6, UPC_A: 14, UPC_E: 15, CODE_128: 4, CODE_39: 2, ITF: 8,
  },
  DecodeHintType: { POSSIBLE_FORMATS: 2, TRY_HARDER: 3 },
}));

const nodeText = (node) => (typeof node === 'string' ? node : (node.children || []).map(nodeText).join(''));
let view;

async function render(entry = '/scanner') {
  await act(async () => {
    view = create(
      <MemoryRouter initialEntries={[entry]}>
        <MobileScanner />
      </MemoryRouter>,
    );
  });
  await act(async () => {});
}

const button = (text) => view.root.findAllByType('button').find((node) => nodeText(node).includes(text));

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('document', {
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    visibilityState: 'visible',
  });
  readScannerToken.mockReturnValue(null);
  claimScannerPairing.mockResolvedValue({
    scanner_token: 'zp_scan_new', till_name: 'Till 1', device_label: 'Android phone',
  });
  getScannerSession.mockResolvedValue({ id: 'scan-1', status: 'ACTIVE', till_name: 'Till 1' });
  submitScanEvent.mockResolvedValue({ id: 'ev-1' });
  pollScanAck.mockResolvedValue({
    id: 'ev-1', status: 'ACKED', outcome: 'ADDED', product_name: 'Milk 1L',
  });
});

afterEach(() => {
  act(() => view?.unmount());
  view = null;
  vi.unstubAllGlobals();
});

describe('MobileScanner page', () => {
  it('claims the pairing token from the QR link without any cashier login', async () => {
    await render('/scanner?pair=zp_pair_from-qr');
    expect(claimScannerPairing).toHaveBeenCalledWith('zp_pair_from-qr', expect.any(String));
    const text = nodeText(view.root);
    expect(text).toContain('Till 1');
    expect(text).toContain('connected');
    expect(button('Start camera')).toBeTruthy();
  });

  it('resumes a stored scanner token after a reload', async () => {
    readScannerToken.mockReturnValue('zp_scan_stored');
    await render('/scanner');
    expect(getScannerSession).toHaveBeenCalledWith('zp_scan_stored');
    expect(claimScannerPairing).not.toHaveBeenCalled();
    expect(nodeText(view.root)).toContain('Till 1');
  });

  it('shows the manual pairing form when there is no token', async () => {
    await render('/scanner');
    expect(nodeText(view.root)).toContain('Pair phone scanner');
    const input = view.root.findByProps({ id: 'scanner-pairing-input' });
    act(() => input.props.onChange({ target: { value: 'not-a-code' } }));
    const form = view.root.findAllByType('form').at(-1);
    await act(async () => { form.props.onSubmit({ preventDefault() {} }); });
    expect(nodeText(view.root)).toContain('Paste the pairing link or code');
    expect(claimScannerPairing).not.toHaveBeenCalled();
  });

  it('sends a typed barcode and shows the added product from the ack', async () => {
    await render('/scanner?pair=zp_pair_from-qr');
    act(() => button('Type code').props.onClick());
    const input = view.root.findByProps({ id: 'scanner-manual-barcode' });
    act(() => input.props.onChange({ target: { value: '0012345678905' } }));
    const form = view.root.findAllByType('form').at(-1);
    await act(async () => { form.props.onSubmit({ preventDefault() {} }); });
    await act(async () => {});
    expect(submitScanEvent).toHaveBeenCalledWith('zp_scan_new', {
      clientEventId: expect.any(String),
      barcode: '0012345678905',
      barcodeFormat: '',
    });
    const text = nodeText(view.root);
    expect(text).toContain('Milk 1L added to the sale');
    expect(text).toContain('0012345678905');
  });

  it('reports product-not-found from the till ack', async () => {
    pollScanAck.mockResolvedValue({ id: 'ev-1', status: 'ACKED', outcome: 'NOT_FOUND' });
    await render('/scanner?pair=zp_pair_from-qr');
    act(() => button('Type code').props.onClick());
    const input = view.root.findByProps({ id: 'scanner-manual-barcode' });
    act(() => input.props.onChange({ target: { value: '999999' } }));
    const form = view.root.findAllByType('form').at(-1);
    await act(async () => { form.props.onSubmit({ preventDefault() {} }); });
    await act(async () => {});
    expect(nodeText(view.root)).toContain('Product not found: 999999');
  });

  it('describes an inventory receipt outcome without calling it a sale', async () => {
    claimScannerPairing.mockResolvedValue({
      scanner_token: 'zp_scan_inventory', mode: 'GOODS_RECEIVING', operation: 'receipt-1',
      branch_name: 'Westlands', device_label: 'Android phone',
    });
    pollScanAck.mockResolvedValue({
      id: 'ev-1', status: 'ACKED', outcome: 'RECEIVED', product_name: 'Milk 1L',
    });
    await render('/scanner?pair=zp_pair_inventory');
    act(() => button('Type code').props.onClick());
    const input = view.root.findByProps({ id: 'scanner-manual-barcode' });
    act(() => input.props.onChange({ target: { value: '4006381333931' } }));
    const form = view.root.findAllByType('form').at(-1);
    await act(async () => { form.props.onSubmit({ preventDefault() {} }); });
    await act(async () => {});
    const text = nodeText(view.root);
    expect(text).toContain('GOODS RECEIVING');
    expect(text).toContain('Milk 1L received and posted to stock');
    expect(text).not.toContain('added to the sale');
  });

  it('does not auto-replay: a lost submission shows not-sent and stops', async () => {
    submitScanEvent.mockRejectedValue(new Error('offline'));
    await render('/scanner?pair=zp_pair_from-qr');
    act(() => button('Type code').props.onClick());
    const input = view.root.findByProps({ id: 'scanner-manual-barcode' });
    act(() => input.props.onChange({ target: { value: '111111' } }));
    const form = view.root.findAllByType('form').at(-1);
    await act(async () => { form.props.onSubmit({ preventDefault() {} }); });
    await act(async () => {});
    expect(nodeText(view.root)).toContain('was not sent');
    expect(pollScanAck).not.toHaveBeenCalled();
  });
});
