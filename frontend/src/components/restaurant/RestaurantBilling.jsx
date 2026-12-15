import React, { useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import api, { apiError } from '../../services/api';
import SaleReceipt from '../SaleReceipt';
import { hasPermission } from '../../lib/restaurantAccess';
import { money, rowsOf } from './RestaurantWorkspace';

const labels = {
  UNBILLED: 'Not billed', UNPAID: 'Awaiting payment', PENDING: 'M-Pesa pending',
  PAID: 'Paid', PARTIAL: 'Partially paid — supervisor review',
  FAILED: 'Payment failed', VOIDED: 'Voided — supervisor review',
};

export default function RestaurantBilling({ order, user, refresh, disabled }) {
  const billing = order.billing || { status: 'UNBILLED' };
  const canCheckout = hasPermission(user, 'sales.create') && hasPermission(user, 'sales.view');
  const [open, setOpen] = useState(false);
  const [tills, setTills] = useState([]);
  const [till, setTill] = useState('');
  const [method, setMethod] = useState('CASH');
  const [cash, setCash] = useState('');
  const [phone, setPhone] = useState('');
  const [busy, setBusy] = useState(false);
  const [receipt, setReceipt] = useState(false);
  const [tillError, setTillError] = useState('');
  const inFlight = useRef(false);
  const total = Number(order.total_amount);
  const paymentDue = billing.payment_method === 'MPESA' && ['UNPAID', 'FAILED'].includes(billing.status);

  useEffect(() => {
    if (!open || billing.status !== 'UNBILLED') return undefined;
    let disposed = false;
    setTillError('');
    api.get('/tills/', { params: { branch: order.branch, page_size: 100 } })
      .then(({ data }) => {
        if (disposed) return;
        const available = rowsOf(data).filter((row) => row.branch === order.branch &&
          row.is_active && row.open_session?.opened_by === user.username);
        setTills(available);
        setTill(available[0]?.id || '');
        if (!available.length) setTillError('Open your own till shift at this branch first.');
      }).catch((error) => {
        if (!disposed) setTillError(apiError(error, 'Could not load your open tills.'));
      });
    return () => { disposed = true; };
  }, [open, billing.status, order.branch, user.username]);

  async function run(callback, failure, privatePayment = false) {
    if (inFlight.current || disabled) return;
    inFlight.current = true;
    setBusy(true);
    try { await callback(); }
    catch (error) {
      // Provider and transport errors must not echo a customer's phone number.
      toast.error(privatePayment ? failure : apiError(error, failure));
    } finally {
      inFlight.current = false;
      setBusy(false);
      refresh();
    }
  }

  const createBill = (event) => {
    event.preventDefault();
    return run(async () => {
      const payload = { till, payment_method: method };
      if (order.revision !== undefined) payload.revision = order.revision;
      if (method === 'CASH') payload.cash_received = cash;
      const { data, status } = await api.post(`/restaurant-orders/${order.id}/checkout/`, payload);
      setOpen(false);
      setCash('');
      if (status === 200) toast.success('Existing bill recovered. Do not collect payment again.');
      else toast.success(data.billing?.status === 'PAID' ? 'Cash payment recorded.' : 'Bill saved. Send M-Pesa prompt next.');
    }, 'Bill confirmation unavailable. Refresh the order before retrying; do not take another payment.');
  };

  const sendPush = (event) => {
    event.preventDefault();
    const number = phone.trim();
    if (!/^0[17]\d{8}$/.test(number) || inFlight.current || disabled) return;
    setPhone('');
    return run(async () => {
      await api.post('/payments/', { sale: billing.sale_id, method: 'MPESA', phone: number });
      toast.success('M-Pesa request submitted. Wait for provider confirmation.');
    }, 'M-Pesa confirmation unavailable. Check the order status before retrying. Reconcile any reported debit.', true);
  };

  const checkPayment = () => run(async () => {
    await api.get(`/payments/${billing.pending_payment_id}/`);
  }, 'Could not verify this M-Pesa payment. Do not request another push.', true);

  return (
    <div className="space-y-3 rounded-lg border border-slate-200 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className={`text-sm font-bold ${billing.status === 'PAID' ? 'text-emerald-600' : 'text-slate-500'}`}>
            {labels[billing.status] || 'Check billing status'}
          </p>
          {billing.sale_number && <p className="text-xs text-slate-500">{billing.sale_number}</p>}
        </div>
        {billing.status === 'PAID' && billing.sale_id && hasPermission(user, 'sales.view') &&
          <button type="button" className="btn-secondary" onClick={() => setReceipt((value) => !value)}>
            {receipt ? 'Hide receipt' : 'View receipt'}
          </button>}
        {billing.status === 'UNBILLED' && canCheckout && order.status === 'SERVED' &&
          <button type="button" className="btn-primary" disabled={disabled || busy} onClick={() => setOpen((value) => !value)}>
            {open ? 'Close checkout' : 'Checkout'}
          </button>}
      </div>
      {open && billing.status === 'UNBILLED' && canCheckout && order.status === 'SERVED' &&
        <form className="space-y-3" onSubmit={createBill}>
          <label className="block text-xs font-bold">Open till
            <select aria-label="Billing till" className="input mt-1 w-full" value={till} required disabled={busy}
              onChange={(event) => setTill(event.target.value)}>
              <option value="">Choose your till</option>
              {tills.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select>
          </label>
          {tillError && <p role="alert" className="text-sm text-red-500">{tillError} <a className="underline" href="/shift">Open shift</a></p>}
          <label className="block text-xs font-bold">Payment method
            <select aria-label="Billing payment method" className="input mt-1 w-full" value={method} disabled={busy}
              onChange={(event) => { setMethod(event.target.value); setCash(''); }}>
              <option value="CASH">Cash</option><option value="MPESA">M-Pesa</option>
            </select>
          </label>
          <div className="flex justify-between font-bold"><span>Bill total</span><span>{money(total)}</span></div>
          {method === 'CASH' && <>
            <label className="block text-xs font-bold">Cash received
              <input aria-label="Restaurant cash received" className="input mt-1 w-full" type="number" min={total} step="0.01"
                value={cash} required disabled={busy} onChange={(event) => setCash(event.target.value)} />
            </label>
            <div className="flex justify-between text-sm"><span>Change</span><strong>{money(Math.max(0, Number(cash) - total))}</strong></div>
          </>}
          {method === 'MPESA' && !Number.isInteger(total) &&
            <p className="text-sm text-red-500">M-Pesa billing requires a whole-shilling total. Use cash.</p>}
          <button type="submit" className="btn-primary w-full" disabled={busy || disabled || !till ||
            (method === 'CASH' && (!cash || Number(cash) < total)) || (method === 'MPESA' && !Number.isInteger(total))}>
            {busy ? 'Recording…' : method === 'CASH' ? 'Record cash payment' : 'Create M-Pesa bill'}
          </button>
        </form>}
      {canCheckout && paymentDue && billing.sale_id &&
        <form className="space-y-2" onSubmit={sendPush}>
          {billing.status === 'FAILED' && <p className="text-sm text-amber-600">If the customer reports a debit, reconcile it before retrying.</p>}
          <label className="block text-xs font-bold">Customer phone (not saved)
            <input aria-label="Restaurant M-Pesa phone" className="input mt-1 w-full" type="tel" autoComplete="off"
              inputMode="tel" value={phone} required maxLength={10} pattern="0[17][0-9]{8}" disabled={busy}
              onChange={(event) => setPhone(event.target.value)} placeholder="07XXXXXXXX" />
          </label>
          <button type="submit" className="btn-primary w-full" disabled={disabled || busy || !/^0[17]\d{8}$/.test(phone)}>
            {busy ? 'Submitting…' : 'Send M-Pesa prompt'}
          </button>
        </form>}
      {canCheckout && billing.status === 'PENDING' && billing.pending_payment_id && <>
        <p className="text-sm text-slate-500">Do not take another payment until M-Pesa confirms the result.</p>
        <button type="button" className="btn-secondary" disabled={disabled || busy} onClick={checkPayment}>Check M-Pesa status</button>
      </>}
      {receipt && billing.status === 'PAID' && billing.sale_id &&
        <SaleReceipt saleId={billing.sale_id} onClose={() => setReceipt(false)} />}
    </div>
  );
}
