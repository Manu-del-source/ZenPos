import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router-dom';
import { ArrowRight, ReceiptText, ScanBarcode, Store, Utensils } from 'lucide-react';
import api from '../../services/api';
import toast from 'react-hot-toast';
import { printerScope, printSaleReceipt } from '../../services/receiptPrinting';
import { hasPermission, orderName } from '../../lib/restaurantAccess';
import { checkoutTills } from '../../lib/station';
import RestaurantBilling from './RestaurantBilling';
import { parseSlip, slipCode } from '../../lib/restaurantSlip';
import { useRestaurantFeed } from './RestaurantWorkspace';
import './RestaurantRegister.css';

const amount = value => Number(value).toLocaleString('en-KE', {
  minimumFractionDigits: 2, maximumFractionDigits: 2,
});

function RegisterTools({ workspace, user, reset, target }) {
  const { station, branch } = workspace;
  const [open, setOpen] = useState(false);
  const canShift = hasPermission(user, 'cash.open');
  const till = station?.till;
  useEffect(() => {
    setOpen(false);
    if (!target || !canShift || !till || !branch) return;
    let disposed = false;
    const check = () => api.get('/tills/' + till + '/', { timeout: 10000 })
      .then(({ data }) => {
        if (!disposed) setOpen(checkoutTills([data], user, branch).some(row => row.id === till));
      }).catch(() => { if (!disposed) setOpen(false); });
    check();
    window.addEventListener('focus', check);
    return () => { disposed = true; window.removeEventListener('focus', check); };
  }, [canShift, branch, till, user, target]);

  if (!target) return null;
  return createPortal(
    <div className="reg-tools">
      <button type="button" aria-current="page" onClick={reset}><Utensils size={18} />Bills</button>
      <Link to="/orders"><ReceiptText size={18} />Sales history</Link>
      {canShift && <Link className="reg-shift" data-open={open} to="/shift">{open ? 'Shift open' : 'My shift'}</Link>}
    </div>, target,
  );
}

function StationTitle({ workspace }) {
  const { station, branches, units, branch, unit, changeBranch, setUnit, loading } = workspace;
  return <div className="rt-title">
    <h1>Restaurant cashier</h1>
    <div className="rt-location">
      <Store aria-hidden="true" size={18} />
      {station ? <>
        <span>{branches.find(row => row.id === branch)?.name || 'Assigned branch'}</span>
        <span>{units.find(row => row.id === unit)?.name || station.unitName || 'Restaurant'}</span>
        {station.tillName && <span>{station.tillName}</span>}
      </> : <>
        <select aria-label="Branch" value={branch} disabled={loading || !branches.length}
          onChange={event => changeBranch(event.target.value)}>
          <option value="">Choose branch</option>
          {branches.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
        </select>
        <select aria-label="Department" value={unit} disabled={loading || !branch}
          onChange={event => setUnit(event.target.value)}>
          <option value="">Choose restaurant</option>
          {units.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
        </select>
      </>}
    </div>
  </div>;
}

function SlipLookup({ onLookUp }) {
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const submit = event => {
    event.preventDefault();
    const slip = parseSlip(code);
    if (!slip) {
      setError('Enter the full bill number, including the dash and the digits after it.');
      return;
    }
    onLookUp(slip);
  };
  return <form className="rt-lookup" onSubmit={submit}>
    <div className="rt-symbol"><ScanBarcode size={34} strokeWidth={1.8} /></div>
    <h2>Scan customer bill</h2>
    <p>Scan the barcode or enter the bill number printed below it.</p>
    <div className="rt-entry">
      <input autoFocus aria-label="Bill number" autoComplete="off" spellCheck={false} maxLength={64}
        placeholder="Bill number" value={code} onChange={e => { setCode(e.target.value); setError(''); }} />
      <button type="submit" className="btn-primary" disabled={!code.trim()}>Find bill <ArrowRight size={17} /></button>
    </div>
    {error && <p role="alert" className="rt-alert">{error}</p>}
  </form>;
}

function BillDetails({ order }) {
  const items = order.items.filter(item => item.preparation_status !== 'CANCELLED');
  return <section className="rt-bill" aria-label="Customer bill">
    <div className="rt-summary">
      <div><h2>{orderName(order)}</h2><ReceiptText size={22} /></div>
      <small>Bill number {slipCode(order)}</small>
      <div className="rt-sum"><span>KES</span><strong>{amount(order.total_amount)}</strong></div>
      <div className="rt-breakdown">
        <span>Bill total</span>
        {order.tax_amount != null && <span>VAT / tax &nbsp; KES {amount(order.tax_amount)}</span>}
      </div>
    </div>
    <div className="rt-lines">
      <h3>Order items</h3>
      <ul>{items.map(item => (
        <li key={item.id}>
          <b>{item.quantity}×</b><div>{item.product_name}</div>
          {item.line_total != null && <strong>{amount(item.line_total)}</strong>}
        </li>
      ))}</ul>
    </div>
  </section>;
}

function ScannedBill({ slip, workspace, user, reset }) {
  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision(value => value + 1);
  const feed = useRestaurantFeed({
    endpoint: '/restaurant-orders/', unit: workspace.unit, orderNumber: slip.number, revision,
  });
  // Fail closed if a proxy or older API ignores the exact lookup filter.
  const order = feed.count === 1 && feed.rows.length === 1 ? feed.rows[0] : null;
  const matches = order && order.order_number === slip.number && order.branch === workspace.branch &&
    order.business_unit === workspace.unit && order.status === 'SERVED' && order.billing?.status;
  // Splitting an order bumps its revision. Keep existing bills accessible
  // for the next guest and allow paid receipts to be retrieved on a rescan.
  const changed = matches && slipCode(order) !== slip.number.slice(2) + '-' + slip.revision;
  const problem = feed.error || (!matches ? 'Bill unavailable. Check the number and confirm the order was served here.' :
    changed ? 'This order changed. Ask the waiter for a new bill.' : '');
  const paid = matches && order.billing.status === 'PAID';
  const observedUnpaid = useRef(false);
  const [confirmation, setConfirmation] = useState(false);
  useEffect(() => {
    if (feed.loading) return undefined;
    if (!matches || problem) { observedUnpaid.current = false; return undefined; }
    if (!paid) { observedUnpaid.current = true; return undefined; }
    if (!observedUnpaid.current) return undefined; // historical paid bills must not auto-print
    observedUnpaid.current = false;
    setConfirmation(true);
    const saleIds = order.billing.split ? (order.billing.bills || []).map(bill => bill.billing?.sale_id) : [order.billing.sale_id];
    for (const id of saleIds.filter(Boolean)) {
      // Use the saved sale's actual till, not an assumed workstation.
      void api.get('/sales/' + id + '/').then(({ data }) =>
        printSaleReceipt(printerScope(user, data.branch, data.till), id)
      ).then(job => {
        if (['failed', 'unknown'].includes(job.status)) toast.error('Receipt not confirmed. Sale remains saved.');
      }).catch(() => toast.error('Receipt printing unavailable. Sale remains saved.'));
    }
    return undefined;
  }, [matches, paid, problem, feed.loading, order, user]);
  useEffect(() => {
    if (!confirmation) return undefined;
    const timer = setTimeout(reset, 3000);
    return () => clearTimeout(timer);
  }, [confirmation]);
  if (confirmation) return <section className="panel p-5 text-center" role="status">
    <h2 className="text-xl font-bold">Sale completed</h2>
    <p>KES {amount(order?.total_amount)}</p>
    <button className="btn-primary mt-3" type="button" onClick={reset}>Next bill</button>
  </section>;

  return <>
    <div className="rt-controls">
      <button className="btn-secondary" type="button" onClick={reset}><ScanBarcode size={18} />Next bill</button>
      {matches && !problem && <span role="status" className={paid ? 'rt-paid' : ''}>
        {paid ? 'Already paid. Do not collect again.' : 'Check the total against the printed bill.'}
      </span>}
    </div>
    {feed.loading ? <p className="rt-message" role="status">Checking bill…</p> :
      problem ? <div className="rt-message">
        <p role="alert" className="rt-alert">{problem}</p>
        <button type="button" className="btn-secondary" onClick={refresh}>Try again</button>
      </div> :
      <div className="rt-grid">
        <BillDetails order={order} />
        <section className="rt-footer" aria-label="Payment">
          <h2>Payment</h2>
          <RestaurantBilling key={order.id + '-' + order.revision} order={order} user={user}
            refresh={refresh} disabled={false} />
        </section>
      </div>}
  </>;
}

function CashierDesk({ workspace, user, target }) {
  const [slip, setSlip] = useState(null);
  const reset = () => setSlip(null);
  return <>
    <RegisterTools workspace={workspace} user={user} reset={reset} target={target} />
    {slip ? <ScannedBill slip={slip} workspace={workspace} user={user} reset={reset} /> :
      <SlipLookup onLookUp={setSlip} />}
  </>;
}

export default function RestaurantRegister({ workspace, user, target }) {
  return (
    <div className="rt-page">
      <StationTitle workspace={workspace} />
      {workspace.error ? <p className="rt-alert" role="alert">{workspace.error}</p> :
        workspace.loading ? <p role="status">Loading restaurant…</p> :
          !workspace.unit ? <p>No active restaurant or café department at this branch.</p> :
            <CashierDesk key={workspace.unit} workspace={workspace} user={user} target={target} />}
    </div>
  );
}
