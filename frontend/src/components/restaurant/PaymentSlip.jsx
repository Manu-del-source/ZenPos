import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import JsBarcode from 'jsbarcode';
import { Printer } from 'lucide-react';
import api from '../../services/api';
import { printableSlip, slipCode } from '../../lib/restaurantSlip';

const paper = `<!doctype html><html lang="en"><head><title>Unpaid restaurant bill</title>
<style>
  @page {margin: 0}
  body {width: 48mm; margin: 0 auto; padding: 2mm 0; color: black; background: white;
    font: 10pt/1.28 monospace; text-align: center; overflow-wrap: anywhere}
  h1 {font: bold 12pt/1.25 sans-serif; margin: 0 0 1mm}
  .lines {border-block: 1px dashed; margin: 2mm 0; padding: 1.5mm 0}
  .row {display: flex; justify-content: space-between; text-align: left; gap: 2mm; break-inside: avoid}
  .row + .row {margin-top: 1mm}
  .row span:last-child {white-space: nowrap}
  .due {font: bold 12pt/1.2 sans-serif; margin-bottom: 2mm}
  footer {break-inside: avoid}
  svg {display: block; width: 100%; height: 12mm; margin: 2.5mm auto 1mm}
  .bill-label {font: bold 9pt/1.4 sans-serif}
  strong {display: block; font-size: 13pt}
  strong.long-code {font-size: 10pt}
  small {display: block; font-size: 9pt; margin-top: 1.5mm}
</style></head><body></body></html>`;

const money = value => Number(value).toFixed(2);

export function SlipContent({ order, shop }) {
  const code = slipCode(order);
  const barcode = {};
  JsBarcode(barcode, code, { format: 'CODE128' });
  const bars = barcode.encodings.map(part => part.data).join('');
  return <>
    <h1>{shop || 'Restaurant'}</h1>
    <b>UNPAID BILL</b>
    <div>{order.table_reference || (order.order_type === 'DINE_IN' ? 'Dine in' : 'Takeaway')}</div>
    <div className="lines">
      {order.items.filter(item => item.preparation_status !== 'CANCELLED').map(item =>
        <div className="row" key={item.id}>
          <span>{item.quantity} × {item.product_name}</span>
          <span>{money(item.line_total)}</span>
        </div>)}
    </div>
    <footer>
      <div className="due">Due KES {money(order.total_amount)}</div>
      <svg role="img" aria-label="Bill barcode" viewBox={`0 0 ${bars.length + 20} 40`}
        preserveAspectRatio="none" shapeRendering="crispEdges">
        {[...bars.matchAll(/1+/g)].map(run =>
          <rect key={run.index} x={10 + run.index} width={run[0].length} height="40" />)}
      </svg>
      <div className="bill-label">Bill number</div>
      <strong className={code.length > 16 ? 'long-code' : undefined}>{code}</strong>
      <small>Pay at the cashier</small>
    </footer>
  </>;
}

function SlipPreview({ order, shop, close, disabled }) {
  const dialog = useRef(null);
  const frame = useRef(null);
  const [body, setBody] = useState(null);
  const [verified, setVerified] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    dialog.current?.showModal();
    let current = true;
    api.get('/restaurant-orders/' + order.id + '/', { timeout: 10000 }).then(({ data }) => {
      if (!current) return;
      if (data.id !== order.id || !printableSlip(data) || slipCode(data) !== slipCode(order) ||
          data.total_amount !== order.total_amount) {
        setError('This bill changed. Refresh the order before printing.');
      } else setVerified(data);
    }).catch(() => {
      if (current) setError('Could not verify this bill. Check the connection and try again.');
    });
    return () => { current = false; };
  }, [order.id, order.revision, order.total_amount]);

  function print() {
    try {
      frame.current.contentWindow.focus();
      frame.current.contentWindow.print();
    } catch {
      setError('Printing failed. Check browser print permissions.');
    }
  }

  return <dialog ref={dialog} aria-label="Unpaid restaurant bill" onCancel={close}
    className="m-auto w-80 max-w-[94vw] rounded-xl bg-white p-4 text-stone-900 shadow-xl backdrop:bg-black/50">
    <h3 className="text-center font-bold">Customer bill · 58 mm</h3>
    {error ? <p className="my-4 text-sm text-red-700" role="alert">{error}</p> : <>
      {!verified && <p role="status" className="py-4 text-center text-sm">Checking bill…</p>}
      <iframe ref={frame} title="58 mm unpaid bill" sandbox="allow-same-origin allow-modals"
        srcDoc={paper} onLoad={event => setBody(event.currentTarget.contentDocument.body)}
        className="mx-auto my-3 w-full border-0" style={{ height: verified ? 'min(54dvh, 360px)' : 0 }} />
      {body && verified && createPortal(<SlipContent order={verified} shop={shop} />, body)}
    </>}
    <div className="flex justify-between gap-2">
      <button type="button" className="btn-secondary" onClick={close}>Close</button>
      <button type="button" className="btn-primary" disabled={disabled || !body || !verified || !!error}
        onClick={print}><Printer size={16} />Print bill</button>
    </div>
  </dialog>;
}

export default function PaymentSlip({ order, shop, disabled }) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="btn-primary" disabled={disabled} onClick={() => setOpen(true)}>
      <Printer size={16} />Customer bill
    </button>
    {open && <SlipPreview order={order} shop={shop} disabled={disabled} close={() => setOpen(false)} />}
  </>;
}
