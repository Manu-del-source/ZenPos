import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Monitor, PauseCircle, Printer, Trash2, X } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { checkedRows, holdPayload, resolveHeld } from '../lib/heldSales';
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
      <button className="reg-outline" onClick={() => setSelected(sale.id)}>View / print</button>
    </div>
  ));
}

export default function RegisterActions({
  adjusted, setReceiptAction, setSaving, holdButton, recallButton, target, me, branch, unit, storageKey, onTill, shift, cart, locked, hasBarcode, money, focusScan, replaceCart,
}) {
  const [held, setHeld] = useState([]);
  const [history, setHistory] = useState(null);
  const [more, setMore] = useState(false);
  const requestId = useRef(0);
  const attempt = useRef(null);
  const [dialog, setDialog] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const pending = useRef(null);
  useEffect(() => () => pending.current?.abort(), []);
  const close = () => { setDialog(''); setError(''); setTimeout(focusScan, 0); };
  const can = code => me?.is_superuser || me?.permissions?.includes(code);
  const allowReceipts = Boolean(branch && can('sales.view') && !locked && !loading && !dialog);
  useEffect(() => {
    if (!setReceiptAction || !allowReceipts) return;
    setReceiptAction({ open: () => setDialog('receipts') });
    return () => setReceiptAction(null);
  }, [allowReceipts, setReceiptAction]);

  const unavailable = !storageKey || locked || hasBarcode || loading;
  const params = { branch, ...(unit ? { unit } : {}) };

  const refresh = async (archive = false, offset = 0) => {
    if (!storageKey || pending.current) return;
    const id = ++requestId.current;
    setError('');
    try {
      const { data } = await api.get('/sales/held/', {
        params: { ...params, ...(archive ? { history: true, offset } : {}) }, timeout: 15000,
      });
      if (requestId.current !== id) return;
      const rows = checkedRows(data);
      if (archive) {
        setHistory(previous => offset ? [...previous, ...rows] : rows);
        setMore(Boolean(data.more));
      } else {
        setHeld(rows);
        setHistory(null);
      }
    } catch {
      if (requestId.current === id) setError('Could not load saved baskets. Try again.');
    }
  };

  useEffect(() => {
    refresh();
    return () => { requestId.current += 1; };
  }, [storageKey]);

  const changeBasket = async (basket = null) => {
    if (adjusted) {
      toast.error('Remove the customer, salesperson and discounts before holding or recalling. Held sales store items only.');
      return;
    }
    if (unavailable || pending.current || (!basket && !cart.length)) return;
    const controller = new AbortController();
    pending.current = controller;
    requestId.current += 1;
    setLoading(true);
    setSaving(true);
    setError('');
    try {
      const items = basket ? await resolveHeld(basket, branch, api, controller.signal) : [];
      if (controller.signal.aborted) return;
      if (attempt.current?.cart !== cart || attempt.current?.basket !== basket?.id) {
        attempt.current = {
          cart, basket: basket?.id,
          payload: { ...params, ...(cart.length ? holdPayload(cart) : {}),
            ...(basket ? { recall: basket.id } : {}) },
        };
      }
      const { data } = await api.post('/sales/held/', attempt.current.payload,
        { signal: controller.signal, timeout: 15000 });
      if (controller.signal.aborted) return;
      const rows = checkedRows(data);
      setHeld(rows);
      attempt.current = null;
      replaceCart(items);
      close();
      toast.success(basket ? 'Sale resumed with current prices.' : 'Sale held. Press F5 to resume.');
    } catch (err) {
      if (!controller.signal.aborted) {
        const message = err.isAxiosError ? apiError(err, 'Check Held sales before retrying.') : err.message;
        setError(message);
        toast.error(message);
      }
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) { setLoading(false); setSaving(false); }
    }
  };

  const toolbar = (
    <div className="reg-tools">
      <button type="button" aria-current="page" onClick={focusScan}><Monitor size={19} />Register</button>
      <button ref={recallButton} type="button" onClick={() => { setDialog('held'); refresh(); }} disabled={loading}>
        <PauseCircle size={19} />Held sales{held?.length > 0 && <span>{held.length}</span>}
      </button>
      {onTill && can(shift.open ? 'cash.close' : 'cash.open') && (
        <button type="button" className="reg-shift" data-open={shift.open} disabled={locked || loading}
          onClick={() => onTill('')}>
          {shift.open ? 'Close till' : 'Open till'}
        </button>
      )}
    </div>
  );

  return (
    <>
      {target ? createPortal(toolbar, target) : toolbar}
      <div className="reg-secondary">
        <button type="button" className="reg-outline" disabled={!allowReceipts}
          onClick={() => setDialog('receipts')}><Printer size={18} />Reprint Receipt</button>
        <button ref={holdButton} className="reg-outline" onClick={() => changeBasket()} disabled={!cart.length || unavailable}>
          <PauseCircle size={18} />Hold sale
        </button>
        <button className="reg-outline" onClick={() => setDialog('clear')} disabled={!cart.length || locked || loading}>
          <Trash2 size={17} />Clear sale
        </button>
      </div>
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
          {!storageKey ? <p>Check your branch, department and till first.</p> : <>
            <div className="reg-secondary">
              <button disabled={loading} className="reg-outline" onClick={() => refresh()}>On hold</button>
              <button disabled={loading} className="reg-outline" onClick={() => refresh(true)}>Recall history</button>
            </div>
            {history ? <p>Previously recalled baskets. Check sales history before recreating a sale.</p>
              : <p>Saved under your account across shifts. Prices and stock are checked on resume.
                {cart.length > 0 && ' Your current basket will be held.'}</p>}
            {!error && !(history ?? held).length && <p>{history ? 'No previous recalls.' : 'No sales on hold.'}</p>}
          </>}
          {loading && <p role="status">Checking stock and saving…</p>}
          {error && <p role="alert" className="text-red-700">{error}</p>}
          {(history ?? held).map(basket => (
            <div className="reg-entry" key={basket.id}>
              <div>
                <strong>{new Date(basket.at).toLocaleString('en-KE')} · {basket.lines.length} {basket.lines.length === 1 ? 'line' : 'lines'}</strong>
                <small>{basket.lines.map(line => line.quantity + ' × ' + line.name).join(', ')}</small>
              </div>
              {!history && <button className="reg-outline" disabled={unavailable} onClick={() => changeBasket(basket)}>Resume</button>}
            </div>
          ))}
          {history && more && <button className="reg-outline" onClick={() => refresh(true, history.length)}>Load more</button>}
        </RegisterDialog>
      )}
      {dialog === 'receipts' && can('sales.view') && (
        <RegisterDialog title="Reprint Receipt" close={close}>
          <RecentReceipts branch={branch} unit={unit} money={money} />
        </RegisterDialog>
      )}
    </>
  );
}
