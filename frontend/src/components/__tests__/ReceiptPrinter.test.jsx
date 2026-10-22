import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import ReceiptPrinter from '../ReceiptPrinter';

describe('ReceiptPrinter checkout animation', () => {
  it('renders the receipt printer, output paper and idle status', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter />);
    expect(html).toContain('Receipt printer');
    expect(html).toContain('receipt-printer__machine');
    expect(html).toContain('receipt-printer__output');
    expect(html).toContain('receipt-printer__paper');
    expect(html).toContain('Your sale is complete');
  });
  it('shows a processing animation while loading the receipt', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="processing" />);
    expect(html).toContain('Preparing your receipt');
    expect(html).toContain('receipt-printer__spinner');
    expect(html).toContain('Processing');
  });
  it('shows the printing stage and animated paper output', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="printing" />);
    expect(html).toContain('Printing receipt');
    expect(html).toContain('receipt-printer__output--printing');
  });
  it('does not claim paper physically printed when the print dialog opens', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="complete" />);
    expect(html).toContain('Receipt ready');
    expect(html).toContain('The print dialog has opened');
    expect(html).not.toContain('Successfully printed');
  });
  it('shows a recoverable error state', () => {
    const html = renderToStaticMarkup(<ReceiptPrinter stage="error" message="Connection lost" />);
    expect(html).toContain('Receipt could not be prepared');
    expect(html).toContain('Connection lost');
  });
});
