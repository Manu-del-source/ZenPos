import React, { useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import api, { apiError } from '../../services/api';
import { checkoutTills } from '../../lib/station';
import SaleReceipt from '../SaleReceipt';
import ManualMpesaPayment from '../ManualMpesaPayment';
import { hasPermission } from '../../lib/restaurantAccess';
import { money, rowsOf } from './RestaurantWorkspace';

const labels = {
  UNBILLED: 'Not billed', UNPAID: 'Awaiting payment', PENDING: 'M-Pesa pending',
  PAID: 'Paid', PARTIAL: 'Partially paid — supervisor review',
  FAILED: 'Payment failed', VOIDED: 'Voided — supervisor review',
};

const billLabels = {
  ...labels, UNBILLED: 'Bill not created',
};

const legLabels = { CASH: 'Cash', MPESA: 'M-Pesa' };
const legStatus = { COMPLETED: 'Recorded', PENDING: 'Awaiting customer PIN', FAILED: 'Failed', VOIDED: 'Voided' };

function cents(value) {
  return Math.round(Number(value || 0) * 100);
}

function SplitTender({ branch, saleId, total, label, disabled, refresh }) {
  const [legs, setLegs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [amount, setAmount] = useState('');
  const [phone, setPhone] = useState('');
  const [busy, setBusy] = useState('');
  const inFlight = useRef(false);
  const disposed = useRef(false);

  async function reload() {
    try {
      const { data } = await api.get('/payments/', { params: { sale: saleId, page_size: 100 } });
      if (!disposed.current) {
        setLegs(rowsOf(data));
        setError('');
      }
    } catch (err) {
      if (!disposed.current) setError(apiError(err, 'Could not load the split payment legs.'));
    } finally {
      if (!disposed.current) setLoading(false);
    }
  }

  useEffect(() => {
    disposed.current = false;
    reload();
    return () => { disposed.current = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saleId]);

  const paidCents = legs
    .filter((leg) => leg.status === 'COMPLETED')
    .reduce((sum, leg) => sum + cents(leg.amount), 0);
  const remainingCents = Math.max(0, cents(total) - paidCents);
  const pending = legs.find((leg) => leg.status === 'PENDING');
  const wholeShilling = remainingCents % 100 === 0;
  const mpesaRecorded = legs.some((leg) => leg.method === 'MPESA' && leg.status === 'COMPLETED');
  const done = remainingCents === 0;

  async function postLeg(payload, success, failure) {
    if (inFlight.current || disabled || busy) return;
    inFlight.current = true;
    setBusy(payload.method);
    try {
      await api.post('/payments/', payload);
      toast.success(success);
      await reload();
      refresh();
    } catch (err) {
      toast.error(payload.method === 'MPESA' ? failure : apiError(err, failure));
      await reload();
    } finally {
      inFlight.current = false;
      setBusy('');
    }
  }

  const addCashLeg = (event) => {
    event.preventDefault();
    const figure = amount.trim() || (remainingCents / 100).toFixed(2);
    if (!(cents(figure) > 0) || cents(figure) > remainingCents || inFlight.current || disabled) return;
    setAmount('');
    return postLeg(
      { sale: saleId, method: 'CASH', amount: figure },
      `${label}: cash leg recorded.`,
      'The cash leg could not be recorded. Refresh before retrying.',
    );
  };

  const sendMpesaLeg = (event) => {
    event.preventDefault();
    const number = phone.trim();
    if (!/^0[17]\d{8}$/.test(number) || inFlight.current || disabled) return;
    setPhone('');
    return postLeg(
      { sale: saleId, method: 'MPESA', phone: number },
      `${label}: M-Pesa prompt sent for the remaining balance.`,
      'M-Pesa confirmation unavailable. Check the payment status before retrying; reconcile any reported debit.',
    );
  };

  const checkPending = async () => {
    if (!pending || inFlight.current || disabled) return;
    inFlight.current = true;
    setBusy('CHECK');
    try {
      await api.get(`/payments/${pending.id}/`);
    } catch {
      toast.error('Could not verify this M-Pesa leg. Do not request another prompt.');
    } finally {
      inFlight.current = false;
      setBusy('');
      await reload();
      refresh();
    }
  };

  if (done) {
    return (
      <p className="text-xs font-bold text-emerald-600">{label}: split tender fully paid.</p>
    );
  }

  return (
    <div className="space-y-2 rounded-lg bg-slate-50 p-3">
      <div className="flex flex-wrap justify-between gap-2 text-xs">
        <strong>{label}: split tender</strong>
        <span>Paid {money(paidCents / 100)} of {money(total)} · remaining {money(remainingCents / 100)}</span>
      </div>
      {loading && <p className="text-xs text-slate-500">Loading recorded legs…</p>}
      {error && <p role="alert" className="text-xs text-red-500">{error}</p>}
      {!loading && !error && (
        <ul className="space-y-1 text-xs">
          {legs.map((leg) => (
            <li key={leg.id} className="flex justify-between gap-2">
              <span>{leg.manual_confirmation ? 'Manual M-Pesa (staff-confirmed)' : legLabels[leg.method] || leg.method} · {money(leg.amount)}</span>
              <span className={leg.status === 'COMPLETED' ? 'text-emerald-600' : 'text-slate-500'}>
                {legStatus[leg.status] || leg.status}
              </span>
            </li>
          ))}
          {!legs.length && <li className="text-slate-500">No payment legs recorded yet.</li>}
        </ul>
      )}
      {pending ? (
        <>
          <p className="text-xs text-slate-600">Do not take another payment until the M-Pesa leg confirms the result.</p>
          <button type="button" className="btn-secondary w-full" disabled={disabled || Boolean(busy)}
            onClick={checkPending}>
            {busy === 'CHECK' ? 'Checking…' : `${label}: check M-Pesa status`}
          </button>
        </>
      ) : (
        <>
          <form className="space-y-1" onSubmit={addCashLeg}>
            <label className="block text-xs font-bold">Cash leg amount
              <input aria-label={`${label} cash leg amount`} className="input mt-1 w-full" type="number"
                min="0.01" step="0.01" max={(remainingCents / 100).toFixed(2)} value={amount}
                placeholder={(remainingCents / 100).toFixed(2)} disabled={disabled || Boolean(busy)}
                onChange={(event) => setAmount(event.target.value)} />
            </label>
            <button type="submit" className="btn-secondary w-full" disabled={disabled || Boolean(busy) ||
              (amount.trim() !== '' && (!(cents(amount) > 0) || cents(amount) > remainingCents))}>
              {busy === 'CASH' ? 'Recording…' : `Record cash leg (${amount.trim() ? money(amount) : money(remainingCents / 100)})`}
            </button>
          </form>
          {!mpesaRecorded && <form className="space-y-1" onSubmit={sendMpesaLeg}>
            {!wholeShilling && (
              <p className="text-xs text-amber-600">STK charges whole shillings: take the cents as cash first, or use manual M-Pesa.</p>
            )}
            <label className="block text-xs font-bold">Customer phone (not saved)
              <input aria-label={`${label} M-Pesa phone`} className="input mt-1 w-full" type="tel" autoComplete="off"
                inputMode="tel" value={phone} required maxLength={10} pattern="0[17][0-9]{8}"
                disabled={disabled || Boolean(busy)} onChange={(event) => setPhone(event.target.value)}
                placeholder="07XXXXXXXX" />
            </label>
            <button type="submit" className="btn-secondary w-full" disabled={disabled || Boolean(busy) ||
              !wholeShilling || !/^0[17]\d{8}$/.test(phone)}>
              {busy === 'MPESA' ? 'Submitting…' : `Send M-Pesa prompt for ${money(remainingCents / 100)}`}
            </button>
          </form>}
          {mpesaRecorded && <p className="text-xs text-emerald-700">M-Pesa recorded. Settle any remaining balance in cash.</p>}
          {!loading && !error && remainingCents > 0 && !mpesaRecorded &&
            <ManualMpesaPayment key={saleId} branch={branch} saleId={saleId} total={remainingCents / 100} split
              disabled={disabled || Boolean(busy)} onBusy={(value) => setBusy(value ? 'MANUAL' : '')}
              onConfirmed={async () => { await reload(); refresh(); }} />}
        </>
      )}
    </div>
  );
}

function BillCheckout({ order, bill, user, tills, till, setTill, refresh, disabled }) {
  const canCheckout = hasPermission(user, 'sales.create') && hasPermission(user, 'sales.view');
  const [open, setOpen] = useState(false);
  const [method, setMethod] = useState('CASH');
  const [cash, setCash] = useState('');
  const [busy, setBusy] = useState(false);
  const [phone, setPhone] = useState('');
  const inFlight = useRef(false);
  const billing = bill.billing || { status: 'UNBILLED' };
  const total = Number(bill.amount);
  const due = ['UNBILLED', 'UNPAID', 'FAILED'].includes(billing.status);
  const unbilled = billing.status === 'UNBILLED';
  const splitTender = !unbilled && billing.sale_id && billing.payment_method === 'SPLIT'
    && ['UNPAID', 'PARTIAL', 'PENDING', 'FAILED'].includes(billing.status);

  async function createSale(event) {
    event.preventDefault();
    if (inFlight.current || disabled) return;
    inFlight.current = true;
    setBusy(true);
    try {
      if (!checkoutTills(tills, user, order.branch).some(row => row.id === till)) {
        toast.error('Open your assigned till and reload the order before payment.');
        return;
      }
      const payload = { till, payment_method: method === 'MANUAL_MPESA' ? 'MPESA' : method };
      if (order.revision !== undefined) payload.revision = order.revision;
      if (method === 'CASH') payload.cash_received = cash;
      if (method === 'MANUAL_MPESA') payload.manual_confirmation = true;
      const { data, status } = await api.post(
        `/restaurant-orders/${order.id}/bills/${bill.id}/checkout/`, payload,
      );
      setOpen(false);
      setCash('');
      if (status === 200) toast.success('Existing bill sale recovered. Do not collect payment again.');
      else toast.success(`Bill ${bill.position} recorded.`);
      refresh(data);
    } catch (error) {
      toast.error(apiError(error, 'Bill confirmation unavailable. Refresh before retrying; do not take another payment.'));
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  const sendMpesa = (event) => {
    event.preventDefault();
    const number = phone.trim();
    if (!/^0[17]\d{8}$/.test(number) || inFlight.current || disabled || !billing.sale_id) return;
    setPhone('');
    inFlight.current = true;
    setBusy(true);
    api.post('/payments/', { sale: billing.sale_id, method: 'MPESA', phone: number })
      .then(() => {
        toast.success(`Bill ${bill.position}: M-Pesa request submitted.`);
        refresh();
      })
      .catch(() => {
        toast.error('M-Pesa confirmation unavailable. Check the bill status before retrying.');
        refresh();
      })
      .finally(() => { inFlight.current = false; setBusy(false); });
  };

  if (!canCheckout) {
    return (
      <div className="space-y-1 rounded-lg border border-slate-200 p-3">
        <p className="text-sm font-bold">{bill.customer_name || `Bill ${bill.position}`} · {money(bill.amount)}</p>
        <p className="text-xs text-slate-500">{billLabels[billing.status] || 'Check billing status'}</p>
      </div>
    );
  }

  return (
    <div className="space-y-2 rounded-lg border border-slate-200 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-sm font-bold">{bill.customer_name || `Bill ${bill.position}`} · {money(bill.amount)}</p>
          <p className={`text-xs ${billing.status === 'PAID' ? 'text-emerald-600' : 'text-slate-500'}`}>
            {billLabels[billing.status] || 'Check billing status'}
          </p>
          {billing.sale_number && <p className="text-xs text-slate-500">{billing.sale_number}</p>}
        </div>
        {unbilled && canCheckout && (
          <button type="button" className="btn-primary" aria-label={`Checkout bill ${bill.position}`}
            disabled={disabled || busy} onClick={() => setOpen((value) => !value)}>
            {open ? 'Close checkout' : 'Checkout bill'}
          </button>
        )}
      </div>
      {bill.billing?.status === 'PAID' && billing.sale_id && (
        <PaidReceipt bill={bill} />
      )}
      {splitTender && (
        <SplitTender branch={order.branch} saleId={billing.sale_id} total={total} label={`Bill ${bill.position}`}
          disabled={disabled || Boolean(busy)} refresh={refresh} />
      )}
      {open && unbilled && (
        <form className="space-y-2" onSubmit={createSale}>
          <label className="block text-xs font-bold">Open till
            <select aria-label={`Bill ${bill.position} till`} className="input mt-1 w-full" value={till}
              required disabled={busy || disabled} onChange={(event) => setTill(event.target.value)}>
              <option value="">Choose your till</option>
              {tills.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select>
          </label>
          {!tills.length && <p className="text-xs text-red-500">Open your own till shift at this branch first.</p>}
          <label className="block text-xs font-bold">Payment method
            <select aria-label={`Bill ${bill.position} payment method`} className="input mt-1 w-full" value={method}
              disabled={busy || disabled} onChange={(event) => { setMethod(event.target.value); setCash(''); }}>
              <option value="CASH">Cash</option>
              <option value="MPESA">M-Pesa (STK prompt)</option>
              <option value="MANUAL_MPESA">Manual M-Pesa (already received)</option>
              <option value="SPLIT">Split (cash + M-Pesa)</option>
            </select>
          </label>
          {method === 'CASH' && (
            <label className="block text-xs font-bold">Cash received
              <input aria-label={`Bill ${bill.position} cash received`} className="input mt-1 w-full" type="number"
                min={total} step="0.01" value={cash} required disabled={busy}
                onChange={(event) => setCash(event.target.value)} />
            </label>
          )}
          {method === 'MPESA' && !Number.isInteger(total) && (
            <p className="text-xs text-red-500">STK requires a whole-shilling total. Choose manual M-Pesa for this amount.</p>
          )}
          <button type="submit" className="btn-primary w-full" disabled={busy || disabled || !till ||
            (method === 'CASH' && (!cash || Number(cash) < total)) ||
            (method === 'MPESA' && !Number.isInteger(total))}>
            {busy ? 'Recording…' : method === 'SPLIT' ? 'Create bill for split tender' : method === 'MANUAL_MPESA' ? 'Prepare manual M-Pesa' : 'Record payment'}
          </button>
        </form>
      )}
      {due && billing.status !== 'UNBILLED' && billing.sale_id && billing.payment_method === 'MPESA' &&
        Number.isInteger(total) && method !== 'MANUAL_MPESA' && (
        <form className="space-y-2" onSubmit={sendMpesa}>
          <label className="block text-xs font-bold">Customer phone (not saved)
            <input aria-label={`Bill ${bill.position} M-Pesa phone`} className="input mt-1 w-full" type="tel"
              autoComplete="off" inputMode="tel" value={phone} required maxLength={10} pattern="0[17][0-9]{8}"
              disabled={busy || disabled} onChange={(event) => setPhone(event.target.value)} placeholder="07XXXXXXXX" />
          </label>
          <button type="submit" className="btn-secondary w-full" disabled={disabled || busy || !/^0[17]\d{8}$/.test(phone)}>
            {busy ? 'Submitting…' : 'Send M-Pesa prompt'}
          </button>
        </form>
      )}
      {canCheckout && due && !unbilled && billing.sale_id && billing.payment_method === 'MPESA' &&
        <ManualMpesaPayment key={billing.sale_id} branch={order.branch} saleId={billing.sale_id}
          total={total} disabled={disabled || busy} onBusy={setBusy} onConfirmed={() => refresh()} />}
      {!splitTender && billing.status === 'PENDING' && billing.pending_payment_id && (
        <button type="button" className="btn-secondary" disabled={disabled || busy}
          onClick={() => api.get(`/payments/${billing.pending_payment_id}/`).then(() => refresh())}>
          Check bill {bill.position} M-Pesa status
        </button>
      )}
    </div>
  );
}

function PaidReceipt({ bill }) {
  const [show, setShow] = useState(false);
  return (
    <>
      <button type="button" className="btn-secondary" onClick={() => setShow((value) => !value)}>
        {show ? 'Hide receipt' : `View receipt${bill.position ? ` · bill ${bill.position}` : ''}`}
      </button>
      {show && <SaleReceipt saleId={bill.billing.sale_id} onClose={() => setShow(false)} />}
    </>
  );
}

function SplitBuilder({ order, refresh, disabled }) {
  const [mode, setMode] = useState('ITEMS');
  const [billCount, setBillCount] = useState(2);
  const [count, setCount] = useState(2);
  const [names, setNames] = useState({});
  const [allocation, setAllocation] = useState({});
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const active = order.items.filter((item) => item.preparation_status !== 'CANCELLED');
  const key = (billIndex, itemId) => `${billIndex}:${itemId}`;

  useEffect(() => {
    // Initialize the per-bill allocation so every unit starts assigned and
    // the operator only moves quantities between named bills.
    const next = {};
    active.forEach((item, itemIndex) => {
      const target = active.length >= 2 ? Number(billCount) || 2 : 1;
      for (let unit = 0; unit < item.quantity; unit += 1) {
        const billIndex = (itemIndex + unit) % Math.max(target, 1);
        next[key(billIndex, item.id)] = (next[key(billIndex, item.id)] || 0) + 1;
      }
    });
    setAllocation(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [order.id, order.revision, billCount]);

  const assignedTo = (itemId) => Object.entries(allocation)
    .filter(([entry]) => entry.split(':')[1] === String(itemId))
    .reduce((sum, [, value]) => sum + Number(value || 0), 0);

  const billIndexes = Array.from({ length: Math.max(2, Math.min(20, Number(billCount) || 2)) }, (_, index) => index);
  const valid = active.every((item) => assignedTo(item.id) === item.quantity)
    && billIndexes.every((index) => active.some((item) => Number(allocation[key(index, item.id)] || 0) > 0));

  async function submit(event) {
    event.preventDefault();
    if (inFlight.current || disabled || !valid) return;
    inFlight.current = true;
    setBusy(true);
    try {
      let payload;
      if (mode === 'EVEN') {
        payload = { revision: order.revision, mode: 'EVEN', count: Number(count) };
      } else {
        const bills = billIndexes.map((index) => ({
          customer_name: (names[index] || '').trim(),
          lines: active
            .filter((item) => Number(allocation[key(index, item.id)] || 0) > 0)
            .map((item) => ({ item: item.id, quantity: Number(allocation[key(index, item.id)]) })),
        }));
        payload = { revision: order.revision, mode: 'ITEMS', bills };
      }
      const { data } = await api.post(`/restaurant-orders/${order.id}/split-bills/`, payload);
      toast.success('Order split into bills.');
      refresh(data);
    } catch (error) {
      toast.error(apiError(error, 'Could not split the bill. Refresh before retrying.'));
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <form className="space-y-3 rounded-lg border border-slate-200 p-3" onSubmit={submit}>
      <h3 className="text-sm font-bold">Split bill</h3>
      <label className="block text-xs font-bold">Split type
        <select aria-label="Split bill mode" className="input mt-1 w-full" value={mode} disabled={busy || disabled}
          onChange={(event) => setMode(event.target.value)}>
          <option value="ITEMS">By items and guest names</option>
          <option value="EVEN">Evenly across bills</option>
        </select>
      </label>
      {mode === 'EVEN' ? (
        <label className="block text-xs font-bold">Number of bills
          <input aria-label="Split bill count" className="input mt-1 w-full" type="number" min="2" max="20"
            value={count} disabled={busy || disabled} onChange={(event) => setCount(event.target.value)} />
        </label>
      ) : (
        <div className="space-y-3">
          <label className="block text-xs font-bold">Number of bills
            <input aria-label="Number of item bills" className="input mt-1 w-full" type="number" min="2" max="20"
              value={billCount} disabled={busy || disabled}
              onChange={(event) => setBillCount(event.target.value)} />
          </label>
          {billIndexes.map((index) => (
            <div key={index} className="space-y-2 rounded-lg bg-slate-50 p-3">
              <label className="block text-xs font-bold">Guest / bill {index + 1} name
                <input aria-label={`Guest name for bill ${index + 1}`} className="input mt-1 w-full"
                  maxLength={80} value={names[index] || ''} disabled={busy || disabled}
                  placeholder={`Guest ${index + 1}`} onChange={(event) => setNames((old) => ({ ...old, [index]: event.target.value }))} />
              </label>
              {active.map((item) => (
                <label key={item.id} className="flex items-center justify-between gap-2 text-sm">
                  <span>{item.product_name} (ordered {item.quantity})</span>
                  <input aria-label={`Bill ${index + 1} quantity for ${item.product_name}`} className="input !w-20"
                    type="number" min="0" max={item.quantity} step="1"
                    value={allocation[key(index, item.id)] ?? 0} disabled={busy || disabled}
                    onChange={(event) => setAllocation((old) => ({ ...old, [key(index, item.id)]: event.target.value }))} />
                </label>
              ))}
            </div>
          ))}
          {!valid && <p className="text-xs text-amber-600">Assign every item quantity across the bills before splitting.</p>}
        </div>
      )}
      <button type="submit" className="btn-secondary w-full" disabled={busy || disabled || (mode === 'ITEMS' && !valid)}>
        {busy ? 'Splitting…' : 'Split into bills'}
      </button>
    </form>
  );
}

export default function RestaurantBilling({ order, user, refresh, disabled, startOpen = false }) {
  const billing = order.billing || { status: 'UNBILLED' };
  const splitBills = billing.split ? (billing.bills || []) : [];
  const canCheckout = hasPermission(user, 'sales.create') && hasPermission(user, 'sales.view');
  const [open, setOpen] = useState(startOpen && canCheckout);
  const [tills, setTills] = useState([]);
  const [till, setTill] = useState('');
  const [method, setMethod] = useState('CASH');
  const [cash, setCash] = useState('');
  const [phone, setPhone] = useState('');
  const [busy, setBusy] = useState(false);
  const [receipt, setReceipt] = useState(false);
  const [tillError, setTillError] = useState('');
  const [splitting, setSplitting] = useState(false);
  const inFlight = useRef(false);
  const total = Number(order.total_amount);
  const paymentDue = billing.payment_method === 'MPESA' && ['UNPAID', 'FAILED'].includes(billing.status);
  const splitTender = !billing.split && billing.sale_id && billing.payment_method === 'SPLIT'
    && ['UNPAID', 'PARTIAL', 'PENDING', 'FAILED'].includes(billing.status);

  useEffect(() => {
    if (!open || billing.status !== 'UNBILLED' || billing.split) return undefined;
    let disposed = false;
    setTillError('');
    setTills([]);
    setTill('');
    api.get('/tills/', { params: { branch: order.branch, page_size: 100 } })
      .then(({ data }) => {
        if (disposed) return;
        const available = checkoutTills(rowsOf(data), user, order.branch);
        setTills(available);
        setTill(available[0]?.id || '');
        if (!available.length) setTillError('Open your own till shift at this branch first.');
      }).catch((error) => {
        if (!disposed) setTillError(apiError(error, 'Could not load your open tills.'));
      });
    return () => { disposed = true; };
  }, [open, billing.status, billing.split, order.branch, user.username]);

  useEffect(() => {
    if (!splitBills.length) return undefined;
    let disposed = false;
    setTills([]);
    setTill('');
    api.get('/tills/', { params: { branch: order.branch, page_size: 100 } })
      .then(({ data }) => {
        if (disposed) return;
        const available = checkoutTills(rowsOf(data), user, order.branch);
        setTills(available);
        setTill(available[0]?.id || '');
      }).catch(() => { /* the checkout form surfaces the missing till */ });
    return () => { disposed = true; };
  }, [billing.split, splitBills.length, order.branch, user.username]);

  async function run(callback, failure, privatePayment = false) {
    if (inFlight.current || disabled) return;
    inFlight.current = true;
    setBusy(true);
    try { await callback(); }
    catch (error) {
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
      if (!checkoutTills(tills, user, order.branch).some(row => row.id === till)) {
        toast.error('Open your assigned till and reload the order before payment.');
        return;
      }
      const payload = { till, payment_method: method === 'MANUAL_MPESA' ? 'MPESA' : method };
      if (order.revision !== undefined) payload.revision = order.revision;
      if (method === 'CASH') payload.cash_received = cash;
      if (method === 'MANUAL_MPESA') payload.manual_confirmation = true;
      const { data, status } = await api.post(`/restaurant-orders/${order.id}/checkout/`, payload);
      setOpen(false);
      setCash('');
      if (status === 200) toast.success('Existing bill recovered. Do not collect payment again.');
      else toast.success(data.billing?.status === 'PAID' ? 'Cash payment recorded.' : 'Bill saved. Choose an M-Pesa payment method next.');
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

  if (billing.split) {
    if (!Array.isArray(billing.bills)) {
      return (
        <div className="space-y-1 rounded-lg border border-slate-200 p-3">
          <p className={`text-sm font-bold ${billing.status === 'PAID' ? 'text-emerald-600' : 'text-slate-500'}`}>
            Split into separate bills · {labels[billing.status] || 'Check billing status'}
          </p>
          <p className="text-xs text-slate-500">Ask the cashier to settle the guest bills.</p>
        </div>
      );
    }
    return (
      <div className="space-y-3 rounded-lg border border-slate-200 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className={`text-sm font-bold ${billing.status === 'PAID' ? 'text-emerald-600' : 'text-slate-500'}`}>
              Split into {splitBills.length} bills · {labels[billing.status] || 'Check billing status'}
            </p>
            <p className="text-xs text-slate-500">Settle each bill separately; the table frees when all are paid.</p>
          </div>
          {canCheckout && splitBills.length > 0 &&
            splitBills.every((bill) => bill.billing?.status === 'UNBILLED') && (
            <button type="button" className="btn-secondary" disabled={disabled || busy}
              onClick={() => run(async () => {
                await api.post(`/restaurant-orders/${order.id}/clear-bills/`, { revision: order.revision });
                toast.success('Split cleared. The order can be billed as one sale.');
              }, 'Could not clear the split. Refresh before retrying.')}>
              Clear split
            </button>
          )}
        </div>
        {splitBills.map((bill) => (
          <BillCheckout key={bill.id} order={order} bill={bill} user={user} tills={tills}
            till={till} setTill={setTill} refresh={refresh} disabled={disabled || busy} />
        ))}
      </div>
    );
  }

  return (
    <div className="restaurant-payment space-y-3 rounded-lg border border-slate-200 p-3">
      <div className="restaurant-payment-actions flex flex-wrap items-center justify-between gap-2">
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
          <button type="button" className="btn-primary" disabled={disabled || busy} onClick={() => { setSplitting(false); setOpen((value) => !value); }}>
            {open ? 'Close checkout' : 'Checkout'}
          </button>}
        {billing.status === 'UNBILLED' && canCheckout && order.status === 'SERVED' &&
          <button type="button" className="btn-secondary" disabled={disabled || busy}
            onClick={() => { setOpen(false); setSplitting((value) => !value); }}>
            {splitting ? 'Close split' : 'Split bill'}
          </button>}
      </div>
      {splitting && billing.status === 'UNBILLED' && canCheckout && order.status === 'SERVED' &&
        <SplitBuilder order={order} refresh={refresh} disabled={disabled || busy} />}
      {open && billing.status === 'UNBILLED' && canCheckout && order.status === 'SERVED' &&
        <form className="restaurant-checkout space-y-3" onSubmit={createBill}>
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
              <option value="CASH">Cash</option><option value="MPESA">M-Pesa (STK prompt)</option>
              <option value="MANUAL_MPESA">Manual M-Pesa (already received)</option>
              <option value="SPLIT">Split (cash + M-Pesa)</option>
            </select>
          </label>
          <div className="restaurant-amount flex justify-between font-bold"><span>Bill total</span><span>{money(total)}</span></div>
          {method === 'CASH' && <>
            <label className="block text-xs font-bold">Cash received
              <input aria-label="Restaurant cash received" className="input mt-1 w-full" type="number" min={total} step="0.01"
                value={cash} required disabled={busy} onChange={(event) => setCash(event.target.value)} />
            </label>
            <div className="restaurant-change flex justify-between text-sm"><span>Change</span><strong>{money(Math.max(0, Number(cash) - total))}</strong></div>
          </>}
          {method === 'MPESA' && !Number.isInteger(total) &&
            <p className="text-sm text-red-500">STK requires a whole-shilling total. Choose manual M-Pesa for this amount.</p>}
          <button type="submit" className="btn-primary w-full" disabled={busy || disabled || !till ||
            (method === 'CASH' && (!cash || Number(cash) < total)) || (method === 'MPESA' && !Number.isInteger(total))}>
            {busy ? 'Recording…' : method === 'CASH' ? 'Record cash payment' : method === 'MANUAL_MPESA' ? 'Prepare manual M-Pesa' : method === 'MPESA' ? 'Create M-Pesa bill' : 'Create bill for split tender'}
          </button>
        </form>}
      {canCheckout && paymentDue && billing.sale_id && Number.isInteger(total) && method !== 'MANUAL_MPESA' &&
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
      {canCheckout && paymentDue && billing.sale_id &&
        <ManualMpesaPayment key={billing.sale_id} branch={order.branch} saleId={billing.sale_id}
          total={total} disabled={disabled || busy} onBusy={setBusy} onConfirmed={() => refresh()} />}
      {splitTender && <SplitTender branch={order.branch} saleId={billing.sale_id} total={total} label="Order"
        disabled={disabled || busy} refresh={refresh} />}
      {canCheckout && !splitTender && billing.status === 'PENDING' && billing.pending_payment_id && <>
        <p className="text-sm text-slate-500">Do not take another payment until M-Pesa confirms the result.</p>
        <button type="button" className="btn-secondary" disabled={disabled || busy} onClick={checkPayment}>Check M-Pesa status</button>
      </>}
      {receipt && billing.status === 'PAID' && billing.sale_id &&
        <SaleReceipt saleId={billing.sale_id} onClose={() => setReceipt(false)} />}
    </div>
  );
}

