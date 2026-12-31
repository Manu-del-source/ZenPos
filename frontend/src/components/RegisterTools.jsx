import React, { useRef, useState } from 'react';
import {
  Search,
  ListOrdered,
  Percent,
  Tag,
  PauseCircle,
  History,
  Trash2,
  Ban,
  User,
  BadgeCheck,
  Star,
  Undo2,
  Banknote,
  Lock,
  Store,
  LayoutDashboard,
} from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { reference as newReference } from '../lib/heldSales';
import { RegisterDialog } from './RegisterActions';
import './RegisterTools.css';

const commands = [
  ['Search', Search],
  ['Quantity', ListOrdered],
  ['Discount', Percent],
  ['Price check', Tag],
  ['Hold', PauseCircle],
  ['Recall', History],
  ['Remove', Trash2],
  ['Void', Ban],
  ['Customer', User],
  ['Salesman', BadgeCheck],
  ['Loyalty', Star],
  ['Refund', Undo2],
  ['Cash drop', Banknote],
  ['Lock till', Lock],
  ['Close till', Store],
  ['Back office', LayoutDashboard],
];
const cents = (value) => Math.round(Number(value || 0) * 100);
const amount = (value) => (value / 100).toFixed(2);
const lookup = {
  Search: 'search',
  'Price check': 'search',
  Customer: 'customers',
  Loyalty: 'customers',
  Salesman: 'staff',
};
const tender = ['CASH', 'MPESA', 'MANUAL_MPESA', 'CARD', 'SPLIT'];
const labels = {
  CASH: 'Cash',
  MPESA: 'Manual M-Pesa',
  MANUAL_MPESA: 'Manual M-Pesa',
  CARD: 'Card',
  SPLIT: 'Split payment',
};

export function splitAmounts(total, values) {
  const card = cents(values.card),
    mpesa = cents(values.mpesa),
    received = cents(values.received);
  const cash = cents(total) - mpesa - card;
  const change = received - cash;
  return { cash, mpesa, card, received, change };
}

function Credentials() {
  return (
    <fieldset>
      <legend>Supervisor approval</legend>
      <label>
        Manager username
        <input required autoComplete="off" name="manager" />
      </label>
      <label>
        Manager password
        <input type="password" autoComplete="new-password" required name="password" />
      </label>
    </fieldset>
  );
}

function Tender({ mode, total, meta, uncertain }) {
  const [values, setValues] = useState({});
  const split = mode === 'SPLIT';
  const { cash, change } = splitAmounts(total, values);
  const field = (name, label) => (
    <label>
      {label}
      <input
        name={name}
        type="number"
        min="0"
        step=".01"
        placeholder="0.00"
        readOnly={uncertain}
        defaultValue={split ? '' : total.toFixed(2)}
        required={!split}
        onChange={(event) => setValues({ ...values, [name]: event.target.value })}
      />
    </label>
  );
  return (
    <>
      <strong>Amount due · KES {total.toFixed(2)}</strong>
      {(split || mode.includes('MPESA')) && field('mpesa', 'M-Pesa received')}
      {(split || mode === 'CARD') && field('card', 'Approved on card terminal')}
      {(split || mode === 'CASH') && field('received', 'Cash received')}
      {split && (
        <output>
          Cash due KES {amount(cash)} · {change < 0 ? 'Balance' : 'Change'} KES {amount(Math.abs(change))}
        </output>
      )}
      {mode !== 'CASH' && (
        <label>
          <input type="checkbox" name="confirmed" required /> I verified the non-cash payment on the merchant
          device.
        </label>
      )}
      {!!meta.points && (
        <p>
          Redeem {meta.points} points for KES {meta.points}
        </p>
      )}
      {!!(meta.discount || meta.points) && <Credentials />}
    </>
  );
}

export default function RegisterTools({
  me,
  branch,
  unit,
  till,
  open,
  disabled,
  cart,
  total,
  due,
  meta,
  setMeta,
  panel,
  setPanel,
  actions,
  add,
  focus,
  complete,
  reset,
  reference,
}) {
  const [rows, setRows] = useState(null);
  const [receipt, setReceipt] = useState(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const sending = useRef(false);
  const drop = useRef(null);
  const lockKey = 'zenpos.lock.' + me?.username;
  const locked = panel === 'Lock till' || (!!me && localStorage.getItem(lockKey) === '1');
  const canRefund = me?.is_superuser || me?.permissions?.includes('sales.refund');
  const active = locked ? 'Lock till' : panel;
  const payment = tender.includes(active);
  const op = lookup[active];
  const person = active === 'Salesman' ? 'seller' : 'customer';
  const call = async (op, body = {}) =>
    (await api.post('/sales/register/', { op, branch, till, ...body }, { timeout: 30000 })).data;
  const items = () => cart.map(({ id, quantity }) => ({ product: id, quantity }));
  const close = () => {
    setUncertain(false);
    setPanel('');
    setRows(null);
    setReceipt(null);
    setError('');
    drop.current = null;
    setTimeout(focus, 0);
  };
  function choose(name) {
    if (actions[name]) return actions[name]();
    if (name === 'Back office') {
      if (cart.length) return toast.error('Hold or finish this basket first.');
      if (me?.is_superuser || me?.permissions?.some((p) => ['reports.view', 'users.manage'].includes(p))) {
        window.location.assign('/dashboard');
      } else toast.error('Sign in with a back office account.');
      return;
    }
    if (name === 'Lock till') localStorage.setItem(lockKey, '1');
    else if (!branch) return toast.error('Select a branch first.');
    setPanel(name);
  }
  function pick(row) {
    if (op === 'search') {
      if (!add(row, 1)) return;
    } else if (person === 'seller') setMeta({ ...meta, seller: row });
    else {
      setMeta({ ...meta, customer: row, points: 0 });
      if (active === 'Loyalty' && row) {
        setPanel('Redeem');
        setRows(null);
        return;
      }
    }
    close();
  }
  async function submit(event) {
    event.preventDefault();
    if (sending.current) return;
    const form = event.currentTarget;
    const d = Object.fromEntries(new FormData(form));
    if (form.elements.password) form.elements.password.value = '';
    sending.current = true;
    setPending(true);
    setError('');
    try {
      if (locked) {
        await call('unlock', { password: d.password });
        localStorage.removeItem(lockKey);
      } else if (op) {
        setRows(null);
        setRows(await call(op, { term: d.term }));
        return;
      } else if (active === 'Discount' || active === 'Redeem') {
        const updated = { ...meta, [active === 'Discount' ? 'discount' : 'points']: Number(d.value) };
        if ((updated.points || 0) + (updated.discount || 0) >= total && Number(d.value)) {
          throw Error('Leave a positive balance to pay.');
        }
        setMeta(updated);
      } else if (active === 'Void') {
        await call('void', { ...d, items: items() });
        reset();
      } else if (active === 'Cash drop') {
        drop.current ||= newReference();
        await call('drop', { ...d, ref: drop.current });
        toast.success('Cash drop recorded');
      } else if (active === 'Refund') {
        if (!receipt) {
          const found = await call('receipt', { term: d.term });
          setReceipt({ ...found, term: d.term });
          return;
        }
        const result = await call('return', {
          password: d.password,
          term: receipt.term,
          snapshot: receipt.items,
          restock: !!d.restock,
          qty: Object.fromEntries(receipt.items.map((row) => [row.id, d['q' + row.id]])),
        });
        toast.success('Refund recorded · Hand back KES ' + result.refund, { duration: 8000 });
      } else if (payment) {
        if (!open || due <= 0) throw Error('Check the till and amount due.');
        const { cash, card, mpesa, received, change } = splitAmounts(due, d);
        if (
          cash < 0 ||
          change < 0 ||
          (!cash && received) ||
          (active === 'SPLIT' && [cash, card, mpesa].filter(Boolean).length < 2)
        ) {
          throw Error('Check the amounts. Split requires two or more payment methods.');
        }
        reference.current ||= newReference();
        const sale = await call('pay', {
          ref: reference.current,
          unit: unit || null,
          items: items(),
          customer: meta.customer?.id || null,
          seller: meta.seller?.id || null,
          points: meta.points || 0,
          discount: meta.discount || 0,
          cash: amount(cash),
          card: amount(card),
          mpesa: amount(mpesa),
          received: amount(received),
          confirmed: !!d.confirmed,
          manager: d.manager,
          password: d.password,
        });
        complete({
          status: 'paid',
          saleId: sale.id,
          saleNumber: sale.sale_number,
          total: Number(sale.total_amount),
          cashReceived: received / 100,
          change: change / 100,
          method: active === 'MPESA' ? 'MANUAL_MPESA' : active,
        });
      }
      close();
    } catch (err) {
      if (payment && err.isAxiosError && (!err.response || err.response.status >= 500)) {
        setUncertain(true);
        setError('Payment status unknown. Retry this same sale without collecting again.');
        return;
      }
      setError(
        err.isAxiosError
          ? apiError(err, 'No confirmation. Retry here before collecting again.')
          : err.message,
      );
    } finally {
      sending.current = false;
      setPending(false);
    }
  }
  const summary = [
    meta.customer && meta.customer.name + ' · ' + meta.customer.points + ' pts',
    meta.seller && 'Salesman · ' + meta.seller.name,
    meta.discount && 'Discount KES ' + meta.discount,
    meta.points && 'Redeeming ' + meta.points + ' pts',
  ].filter(Boolean);
  return (
    <>
      <div className="zkeys" role="group" aria-label="Register tools">
        {commands.map(([name, Glyph], i) => {
          const restricted = name === 'Refund' && !canRefund;
          const Icon = restricted ? Lock : Glyph;
          return (
            <button
              key={name}
              data-z={i}
              type="button"
              title={restricted ? 'Refund permission required' : undefined}
              disabled={restricted || !me || disabled || (!cart.length && [1, 2, 4, 6, 7].includes(i))}
              onClick={() => !restricted && choose(name)}
            >
              <i>
                <Icon aria-hidden="true" />
              </i>
              <span>{name === 'Close till' && !open ? 'Open till' : name}</span>
            </button>
          );
        })}
      </div>
      {!!summary.length && <div className="zinfo">{summary.join('   /   ')}</div>}
      {active && (
        <RegisterDialog
          title={labels[active] || (locked ? 'Till locked' : active)}
          close={close}
          locked={locked || pending || uncertain}
        >
          <form className="zform" key={active + (receipt?.term || '')} autoComplete="off" onSubmit={submit}>
            {locked && (
              <label>
                Password for {me.username}
                <input autoFocus type="password" name="password" required />
              </label>
            )}
            {op && (
              <>
                <label>
                  {op === 'staff'
                    ? 'Name or employee number'
                    : op === 'customers'
                      ? 'Name or phone'
                      : 'Product name, SKU or barcode'}
                  <input autoFocus name="term" required={op !== 'staff'} />
                </label>
                {op !== 'search' && meta[person] && (
                  <button type="button" disabled={pending} onClick={() => pick(null)}>
                    Remove {meta[person].name}
                  </button>
                )}
              </>
            )}
            {active === 'Discount' && (
              <label>
                Discount in KES · zero to remove
                <input
                  autoFocus
                  name="value"
                  type="number"
                  min="0"
                  step=".01"
                  defaultValue={meta.discount || 0}
                  required
                />
              </label>
            )}
            {active === 'Redeem' && (
              <label>
                {meta.customer.name} · {meta.customer.rule}
                <br />
                Use points · 1 point = KES 1
                <input
                  autoFocus
                  name="value"
                  type="number"
                  min="0"
                  max={Math.max(0, meta.customer.points)}
                  defaultValue="0"
                  required
                />
              </label>
            )}
            {active === 'Cash drop' && (
              <label>
                Cash handed over (KES)
                <input autoFocus type="number" min=".01" step=".01" name="amount" required />
              </label>
            )}
            {['Cash drop', 'Void'].includes(active) && (
              <>
                <label>
                  Reason
                  <input name="reason" maxLength="120" required />
                </label>
                <Credentials />
              </>
            )}
            {active === 'Refund' &&
              (!receipt ? (
                <label>
                  Cash receipt from this open till
                  <input autoFocus name="term" required />
                </label>
              ) : (
                <>
                  {receipt.full && <p>Member and discounted receipts require a full return.</p>}
                  {receipt.items.map((row) => (
                    <label key={row.id}>
                      {row.name} · {Number(row.qty)} available
                      <input
                        type="number"
                        name={'q' + row.id}
                        min="0"
                        max={row.qty}
                        step={row.fraction ? '.001' : '1'}
                        readOnly={receipt.full}
                        defaultValue={receipt.full ? row.qty : 0}
                      />
                    </label>
                  ))}
                  <label>
                    <input type="checkbox" name="restock" /> Return to sellable stock
                  </label>
                  <label>
                    Confirm your password ({me.username})
                    <input type="password" name="password" required autoComplete="current-password" />
                  </label>
                </>
              ))}
            {payment && <Tender uncertain={uncertain} mode={active} total={due} meta={meta} />}
            {error && <p role="alert">{error}</p>}
            <button disabled={pending} type="submit" className="zgo">
              {pending
                ? 'Working…'
                : op
                  ? 'Search'
                  : locked
                    ? 'Unlock till'
                    : uncertain
                      ? 'Retry same sale'
                      : payment
                        ? 'Complete sale'
                        : active === 'Refund'
                          ? receipt
                            ? 'Approve cash refund'
                            : 'Find receipt'
                          : active === 'Void'
                            ? 'Void basket'
                            : active === 'Cash drop'
                              ? 'Record handover'
                              : 'Apply'}
            </button>
            {rows && !rows.length && <p>No matches</p>}
            {rows?.map((row) => (
              <button
                type="button"
                key={row.id}
                disabled={active === 'Price check' || pending}
                onClick={() => pick(row)}
              >
                {row.name}
                <small>
                  {op === 'search'
                    ? (row.sku || '') +
                      ' · KES ' +
                      row.displayPrice +
                      (row.track_inventory ? ' · ' + Number(row.stock_level) + ' available' : '')
                    : op === 'customers'
                      ? '••' + row.last + ' · ' + row.points + ' pts · ' + row.rule
                      : 'Assign to this sale'}
                </small>
              </button>
            ))}
          </form>
        </RegisterDialog>
      )}
    </>
  );
}
