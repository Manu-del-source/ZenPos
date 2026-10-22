import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import ReceiptPrinter from '../ReceiptPrinter';

describe('ReceiptPrinter', () => {
  it('shows a neutral receipt-ready state before printing', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter />);
    expect(html).toContain('Receipt ready');
    expect(html).toContain('Print a receipt for this completed sale.');
  });
  it('shows progress while preparing the receipt', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="processing" />);
    expect(html).toContain('Preparing receipt');
    expect(html).toContain('Retrieving the authenticated receipt from ZenPOS');
    expect(html).toContain('aria-live="polite"');
  });
  it('does not claim paper printed when the browser print dialog opens', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="ready" />);
    expect(html).toContain('Receipt ready to print');
    expect(html).toContain('The print dialog is open');
    expect(html).not.toContain('Successfully printed');
  });
  it('renders a recoverable error message', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="error" message="Connection lost" />);
    expect(html).toContain('Could not prepare receipt');
    expect(html).toContain('Connection lost');
  });
});
