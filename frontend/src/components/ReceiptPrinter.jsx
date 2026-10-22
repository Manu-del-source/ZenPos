import React from 'react';
import { CheckCircle2, LoaderCircle, Printer, AlertTriangle } from 'lucide-react';

const stages = {
  idle: {
    title: 'Receipt printer',
    detail: 'Your sale is complete. Print the receipt when ready.',
    state: 'Ready',
  },
  processing: {
    title: 'Preparing your receipt',
    detail: 'Fetching the receipt for this sale…',
    state: 'Processing',
  },
  printing: {
    title: 'Printing receipt',
    detail: 'Your receipt is being sent to the browser print dialog…',
    state: 'Printing',
  },
  complete: {
    title: 'Receipt ready',
    detail: 'The print dialog has opened. Choose your printer and confirm the paper settings.',
    state: 'Ready to print',
  },
  error: {
    title: 'Receipt could not be prepared',
    detail: 'The receipt could not be loaded. Try printing again.',
    state: 'Error',
  },
};

function ReceiptPrinterMachine({ stage }) {
  const busy = stage === 'processing' || stage === 'printing';
  const complete = stage === 'complete';
  const failed = stage === 'error';
  return (
    <div className={`receipt-printer__machine receipt-printer__machine--${stage}`} aria-hidden="true">
      <div className="receipt-printer__screen">
        {busy ? <LoaderCircle className="receipt-printer__screen-icon" size={17} /> : complete ? <CheckCircle2 size={17} /> : failed ? <AlertTriangle size={17} /> : <Printer size={17} />}
      </div>
      <div className="receipt-printer__slot" />
      <div className={`receipt-printer__output receipt-printer__output--${stage}`}>
        <div className="receipt-printer__paper">
          <span className="receipt-printer__paper-brand">ZENPOS</span>
          <span className="receipt-printer__paper-line receipt-printer__paper-line--long" />
          <span className="receipt-printer__paper-line" />
          <span className="receipt-printer__paper-line receipt-printer__paper-line--short" />
          <span className="receipt-printer__paper-divider" />
          <span className="receipt-printer__paper-line" />
          <span className="receipt-printer__paper-line receipt-printer__paper-line--long" />
          <span className="receipt-printer__paper-total" />
        </div>
      </div>
    </div>
  );
}

export default function ReceiptPrinter({ stage = 'idle', message = '' }) {
  const current = stages[stage] || stages.idle;
  const busy = stage === 'processing' || stage === 'printing';
  const failed = stage === 'error';
  return (
    <section className={`receipt-printer receipt-printer--${stage}`} role="status" aria-live="polite" aria-atomic="true">
      <ReceiptPrinterMachine stage={stage} />
      <div className="receipt-printer__copy">
        <p className="receipt-printer__eyebrow">CHECKOUT STATUS</p>
        <h2>{current.title}</h2>
        <p>{message || current.detail}</p>
        <span className="receipt-printer__state">{current.state}</span>
      </div>
      {busy && <LoaderCircle className="receipt-printer__spinner" size={20} aria-label="Working" />}
      {failed && <AlertTriangle className="receipt-printer__error-icon" size={20} aria-hidden="true" />}
    </section>
  );
}
