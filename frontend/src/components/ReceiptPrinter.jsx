import React from 'react';
import { CheckCircle2, LoaderCircle, Printer, AlertTriangle } from 'lucide-react';

export default function ReceiptPrinter({ stage = 'idle', message = '' }) {
  const states = {
    idle: { icon: Printer, title: 'Receipt ready', detail: 'Print a receipt for this completed sale.', tone: 'receipt-printer--idle' },
    processing: { icon: LoaderCircle, title: 'Preparing receipt', detail: 'Retrieving the authenticated receipt from ZenPOS…', tone: 'receipt-printer--active' },
    printing: { icon: Printer, title: 'Sending to printer', detail: 'Opening the browser print dialog…', tone: 'receipt-printer--active' },
    ready: { icon: CheckCircle2, title: 'Receipt ready to print', detail: 'The print dialog is open. Confirm the printer and paper settings there.', tone: 'receipt-printer--success' },
    error: { icon: AlertTriangle, title: 'Could not prepare receipt', detail: message || 'Check the connection and try again.', tone: 'receipt-printer--error' },
  };
  const current = states[stage] || states.idle;
  const Icon = current.icon;
  return (
    <section className={`receipt-printer ${current.tone}`} role="status" aria-live="polite" aria-atomic="true">
      <div className="receipt-printer__visual" aria-hidden="true">
        <div className={`receipt-printer__paper receipt-printer__paper--${stage}`}><span /><span /><span /></div>
        <div className="receipt-printer__machine"><Printer size={24} strokeWidth={1.8} /><div className="receipt-printer__slot" /></div>
        <span className="receipt-printer__status-icon"><Icon size={17} /></span>
      </div>
      <div className="receipt-printer__copy">
        <p className="receipt-printer__eyebrow">ZENPOS RECEIPT</p>
        <h2>{current.title}</h2>
        <p>{stage === 'error' ? current.detail : message || current.detail}</p>
      </div>
      {(stage === 'processing' || stage === 'printing') && <LoaderCircle className="receipt-printer__spinner" size={19} aria-label="Working" />}
    </section>
  );
}
