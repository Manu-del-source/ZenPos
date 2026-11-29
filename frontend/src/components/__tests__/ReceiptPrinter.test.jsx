import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import ReceiptPrinter from '../ReceiptPrinter';

describe('ReceiptPrinter', () => {
  it('shows a neutral receipt-ready state before printing', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter />);
    expect(html).toContain('Receipt printer ready');
    expect(html).toContain('Your sale is complete. Print the receipt when ready.');
  });
  it('shows progress while preparing the receipt', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="processing" />);
    expect(html).toContain('Processing receipt');
    expect(html).toContain('Retrieving the saved receipt from ZenPOS');
    expect(html).toContain('aria-live="polite"');
  });
  it('confirms dispatch to the local printer without claiming physical printing', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="ready" />);
    expect(html).toContain('Receipt ready');
    expect(html).toContain('The receipt was sent to the selected printer.');
    expect(html).not.toContain('Successfully printed');
  });
  it('renders a recoverable error message', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="error" message="Connection lost" />);
    expect(html).toContain('Receipt could not be prepared');
    expect(html).toContain('Connection lost');
  });
});
