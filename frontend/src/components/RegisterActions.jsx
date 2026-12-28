import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Monitor, PauseCircle, Receipt, Trash2, X } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { basketSnapshot, readHeld, resolveHeld, writeHeld } from '../lib/heldSales';
import SaleReceipt from './SaleReceipt';

export function RegisterDialog({ title, children, close, locked }) {
  const ref = useRef(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog ref={ref} aria-label={title} className="reg-dialog"
      onCancel={event => { event.preventDefault(); if (!locked) close(); }}>
      <div className="reg-dialog-head">
        <h2>{title}</h2>
        <button type="button" aria-label="Close" disabled={locked} onClick={close}><X size={20} /></button>
      </div>
      {children}
    </dialog>
  );
}

function RecentReceipts({ branch, unit, money }) {
  const [state, setState] = useState({});
  const [selected, setSelected] = useState(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let live = true;
    setState({});
    api.get('/sales/', { timeout: 15000, params: {
      branch, business_unit: unit || undefined, status: 'COMPLETED', page_size: 25,
    } }).then(({ data }) => {
      const rows = (Array.isArray(data) ? data : data.results)
        .filter(sale => sale.status === 'COMPLETED' && sale.payment_status === 'PAID');
      if (live) setState({ rows });
    }).catch(error => {
      if (live) setState({ error: apiError(error, 'Could not load receipts.') });
    });
    return () => { live = false; };
  }, [branch, unit, retry]);

  if (selected) return <SaleReceipt saleId={selected} onClose={() => setSelected(null)} />;
  if (state.error) return <p role="alert">{state.error} <button className="underline" onClick={() => setRetry(n => n + 1)}>Retry</button></p>;
  if (!state.rows) return <p role="status">Loading receipts…</p>;
  if (!state.rows.length) return <p>No paid receipts in the most recent sales.</p>;
  return state.rows.map(sale => (
    <div className="reg-entry" key={sale.id}>
      <div><strong>{sale.sale_number}</strong><small>{new Date(sale.created_at).toLocaleString('en-KE')} · KES {money(sale.total_amount)}</small></div>
      <button className="reg-outline" onClick={() => setSelected(sale.id)}>View</button>
    </div>
  ));
}

export default function RegisterActions({
  holdButton, recallButton, target, me, branch, unit, storageKey, onTill, shift, cart, locked, hasBarcode, money, focusScan, replaceCart,
}) {
  const [held, setHeld] = useState(() => readHeld(storageKey));
  const [dialog, setDialog] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const pending = useRef(null);
  useEffect(() => () => pending.current?.abort(), []);
  const close = () => { setDialog(''); setError(''); setTimeout(focusScan, 0); };
  const can = code => me?.is_superuser || me?.permissions?.includes(code);
  const unavailable = !storageKey || !held || locked || hasBarcode || loading;
  const saveError = 'Could not save held sales in this tab. Your cart is unchanged.';

  const hold = () => {
    if (unavailable || !cart.length) return;
    const next = [basketSnapshot(cart), ...held];
    if (!writeHeld(storageKey, next)) return toast.error(saveError);
    setHeld(next);
    replaceCart([]);
    toast.success('Sale held in this tab. Resume it before signing out.');
  };

  const resume = async basket => {
    if (unavailable || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setLoading(true);
    setError('');
    try {
      const items = await resolveHeld(basket, branch, api, controller.signal);
      if (controller.signal.aborted) return;
      const next = held.filter(item => item !== basket);
      if (cart.length) next.unshift(basketSnapshot(cart));
      if (!writeHeld(storageKey, next)) throw new Error(saveError);
      setHeld(next);
      replaceCart(items);
      close();
      toast.success('Sale resumed with current prices.');
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err.isAxiosError ? apiError(err, 'Could not check stock. The sale is still held.') : err.message);
      }
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  };

  const toolbar = (
    <div className="reg-tools">
      <button type="button" aria-current="page" onClick={focusScan}><Monitor size={19} />Register</button>
      <button ref={recallButton} type="button" onClick={() => setDialog('held')} disabled={loading}>
        <PauseCircle size={19} />Held sales{held?.length > 0 && <span>{held.length}</span>}
      </button>
      {can('sales.view') && <button type="button" disabled={!branch} onClick={() => setDialog('receipts')}>
        <Receipt size={19} />Receipts
      </button>}
      {onTill && can(shift.open ? 'cash.close' : 'cash.open') && (
        <button type="button" className="reg-shift" data-open={shift.open} disabled={locked || loading}
          onClick={() => onTill(!held || held.length ? 'Resolve held sales in this tab before closing.' : '')}>
          {shift.open ? 'Close till' : 'Open till'}
        </button>
      )}
    </div>
  );

  return (
    <>
      {target ? createPortal(toolbar, target) : toolbar}
      <div className="reg-secondary">
        <button ref={holdButton} className="reg-outline" onClick={hold} disabled={!cart.length || unavailable}>
          <PauseCircle size={18} />Hold sale
        </button>
        <button className="reg-outline" onClick={() => setDialog('clear')} disabled={!cart.length || locked || loading}>
          <Trash2 size={17} />Clear sale
        </button>
      </div>
      {held === null && <p role="alert">Held baskets are unavailable. Check browser storage.</p>}
      {dialog === 'clear' && (
        <RegisterDialog title="Clear this sale?" close={close}>
          <p>This will remove the current items. Held sales will stay available.</p>
          <div className="reg-secondary mt-5">
            <button className="reg-outline" onClick={close}>Cancel</button>
            <button className="reg-confirm" disabled={locked} onClick={() => { replaceCart([]); close(); }}>Clear sale</button>
          </div>
        </RegisterDialog>
      )}
      {dialog === 'held' && (
        <RegisterDialog title="Held sales" close={close} locked={loading}>
          {!storageKey ? <p>Check your branch, department and shift first.</p>
            : !held ? <p role="alert">Held baskets are unavailable in this tab.</p>
              : !held.length ? <p>No sales on hold for this register in this tab.</p>
                : <p className="text-sm text-stone-600">Held in this tab until sign-out. Stock is checked when you resume.
                  {cart.length > 0 && ' Resuming will put your current basket on hold.'}</p>}
          {loading && <p role="status">Checking prices and stock…</p>}
          {error && <p role="alert" className="text-red-700">{error}</p>}
          {held?.map((basket, index) => (
            <div className="reg-entry" key={basket.at + '-' + index}>
              <div>
                <strong>{new Date(basket.at).toLocaleTimeString('en-KE')} · {basket.lines.length} {basket.lines.length === 1 ? 'line' : 'lines'}</strong>
                <small>{basket.lines.map(line => line.quantity + ' × ' + line.name).join(', ')}</small>
              </div>
              <button className="reg-outline" disabled={unavailable} onClick={() => resume(basket)}>Resume</button>
            </div>
          ))}
        </RegisterDialog>
      )}
      {dialog === 'receipts' && can('sales.view') && (
        <RegisterDialog title="Recent receipts" close={close}>
          <RecentReceipts branch={branch} unit={unit} money={money} />
        </RegisterDialog>
      )}
    </>
  );
}
