import React from 'react';
import { AlertTriangle, CheckCircle2, LoaderCircle, Printer } from 'lucide-react';

const stages = {
  idle: {
    title: 'Receipt preview',
    detail: 'Your sale is complete. View the animated receipt when ready.',
    state: 'Ready',
  },
  processing: {
    title: 'Preparing receipt preview',
    detail: 'Getting the receipt preview ready…',
    state: 'Preparing',
  },
  printing: {
    title: 'Animating your receipt',
    detail: 'Watch the receipt paper feed out of the ZenPOS printer animation.',
    state: 'Animating',
  },
  ready: {
    title: 'Receipt preview ready',
    detail: 'This is a visual preview only. No printer or print dialog is required.',
    state: 'Preview ready',
  },
  error: {
    title: 'Receipt preview unavailable',
    detail: 'The receipt preview could not be prepared. Try viewing it again.',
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
