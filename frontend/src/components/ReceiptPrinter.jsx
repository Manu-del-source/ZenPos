import React from 'react';
import { AlertTriangle, CheckCircle2, LoaderCircle, Printer } from 'lucide-react';

const stages = {
  idle: {
    title: 'Receipt printer ready',
    detail: 'Your sale is complete. Print the receipt when ready.',
    state: 'Ready',
  },
  processing: {
    title: 'Processing receipt',
    detail: 'Retrieving the saved receipt from ZenPOS…',
    state: 'Processing',
  },
  printing: {
    title: 'Printing your receipt',
    detail: 'Preparing the receipt for the browser print dialog…',
    state: 'Printing',
  },
  ready: {
    title: 'Receipt ready',
    detail: 'The print dialog has opened. Confirm the printer and paper settings.',
    state: 'Ready to print',
  },
  error: {
    title: 'Receipt could not be prepared',
    detail: 'The saved receipt could not be loaded. Try printing again.',
    state: 'Error',
  },
};

function ReceiptPaper({ total, saleNumber, method, reference }) {
  return (
    <article className="receipt-printer__paper" aria-label="Receipt preview">
      <strong className="receipt-printer__brand">ZENPOS</strong>
      <span className="receipt-printer__paper-caption">SALES RECEIPT</span>
      {saleNumber ? <span className="receipt-printer__paper-meta">{saleNumber}</span> : null}
      <span className="receipt-printer__paper-rule" />
      <span className="receipt-printer__paper-row"><span>Payment</span><b>{method === 'MPESA' ? 'M-Pesa' : method === 'CASH' ? 'Cash' : 'Sale'}</b></span>
      {reference ? <span className="receipt-printer__paper-meta">Ref: {reference}</span> : null}
      <span className="receipt-printer__paper-rule" />
      <span className="receipt-printer__paper-row receipt-printer__paper-total"><span>TOTAL</span><b>KES {Number(total || 0).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</b></span>
      <span className="receipt-printer__paper-thanks">Thank you</span>
    </article>
  );
}

function ReceiptPrinterMachine({ stage, total, saleNumber, method, reference }) {
  const busy = stage === 'processing' || stage === 'printing';
  const complete = stage === 'ready';
  const failed = stage === 'error';
  return (
    <div className={`receipt-printer__machine receipt-printer__machine--${stage}`} aria-label="Animated receipt printer">
      <div className="receipt-printer__screen">
        <span className="receipt-printer__screen-brand">ZENPOS</span>
        {busy ? <LoaderCircle className="receipt-printer__screen-icon" size={17} /> : complete ? <CheckCircle2 size={17} /> : failed ? <AlertTriangle size={17} /> : <Printer size={17} />}
        <span className="receipt-printer__screen-label">{stages[stage]?.state || 'Ready'}</span>
      </div>
      <div className="receipt-printer__slot" />
      <div className={`receipt-printer__output receipt-printer__output--${stage}`}>
        <ReceiptPaper total={total} saleNumber={saleNumber} method={method} reference={reference} />
      </div>
      <div className="receipt-printer__base" />
    </div>
  );
}

export default function ReceiptPrinter({ stage = 'idle', message = '', total = 0, saleNumber = '', method = '', reference = '' }) {
  const current = stages[stage] || stages.idle;
  const busy = stage === 'processing' || stage === 'printing';
  const failed = stage === 'error';
  return (
    <section className={`receipt-printer receipt-printer--${stage}`} role="status" aria-live="polite" aria-atomic="true">
      <div className="receipt-printer__scene">
        <ReceiptPrinterMachine stage={stage} total={total} saleNumber={saleNumber} method={method} reference={reference} />
      </div>
      <div className="receipt-printer__copy">
        <p className="receipt-printer__eyebrow">ZENPOS · CHECKOUT</p>
        <h2>{current.title}</h2>
        <p>{stage === 'error' ? (message || current.detail) : (message || current.detail)}</p>
        <span className="receipt-printer__state">{current.state}</span>
      </div>
      {busy && <LoaderCircle className="receipt-printer__spinner" size={20} aria-label="Working" />}
      {failed && <AlertTriangle className="receipt-printer__error-icon" size={20} aria-hidden="true" />}
    </section>
  );
}
