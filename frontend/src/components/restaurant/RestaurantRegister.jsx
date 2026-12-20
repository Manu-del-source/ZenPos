import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router-dom';
import {
  ArrowRight, CheckCircle2, ChevronRight, Clock3, CookingPot, ReceiptText,
  RefreshCw, Search, ShoppingBag, Store, Utensils, X,
} from 'lucide-react';
import api from '../../services/api';
import { hasPermission } from '../../lib/restaurantAccess';
import { checkoutTills } from '../../lib/station';
import RestaurantBilling from './RestaurantBilling';
import { OrderPager, statusText, useRestaurantFeed } from './RestaurantWorkspace';
import './RestaurantRegister.css';

const amount = value => Number(value).toLocaleString('en-KE', {
  minimumFractionDigits: 2, maximumFractionDigits: 2,
});
const orderName = order => order.table_reference || (order.order_type === 'DINE_IN' ? 'Dine in' : 'Takeaway');
const statusLabels = {
  OPEN: 'Open', SENT: 'In kitchen', READY: 'Ready', SERVED: 'To pay', CANCELLED: 'Cancelled',
  PAID: 'Paid', PENDING: 'Pending', FAILED: 'Failed', VOIDED: 'Voided', PARTIAL: 'Partial', UNPAID: 'To pay',
};
const stateOf = order => order.status === 'SERVED' && order.billing?.status && order.billing.status !== 'UNBILLED'
  ? order.billing.status : order.status;
const itemCount = order => order.items.reduce((count, item) =>
  item.preparation_status === 'CANCELLED' ? count : count + Number(item.quantity), 0);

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
      <button type="button" aria-current="page" onClick={reset}><Utensils size={18} />Orders</button>
      <Link to="/orders"><ReceiptText size={18} />Sales history</Link>
      {canShift && <Link className="reg-shift" data-open={open} to="/shift">{open ? 'Shift open' : 'My shift'}</Link>}
    </div>, target,
  );
}

function StationTitle({ workspace }) {
  const { station, branches, units, branch, unit, changeBranch, setUnit, loading } = workspace;
  return <div className="rt-title">
    <h1>Restaurant orders</h1>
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

function OrderStatus({ order }) {
  const state = stateOf(order);
  return <span className="rt-status" data-state={state}>{statusLabels[state] || state}</span>;
}

function QueueRow({ order, selected, onSelect }) {
  const Icon = order.table_reference || order.order_type === 'DINE_IN' ? Utensils : ShoppingBag;
  const count = itemCount(order);
  const time = order.created_at && new Date(order.created_at).toLocaleTimeString('en-KE', {
    hour: '2-digit', minute: '2-digit', hour12: false,
  });
  return <li>
    <button type="button" aria-pressed={selected} onClick={onSelect} className="rt-row">
      <span className="rt-icon"><Icon size={20} /></span>
      <span className="rt-name"><strong>{orderName(order)}</strong><small>{order.order_number}</small></span>
      <span className="rt-time">{time && <span><Clock3 size={14} />{time}</span>}
        <small>{count} {count === 1 ? 'item' : 'items'}</small></span>
      <OrderStatus order={order} />
      <strong className="rt-price">KES {amount(order.total_amount)}</strong>
      <ChevronRight size={16} />
    </button>
  </li>;
}

function EmptyQueue({ filtered, reset }) {
  return <div className="rt-empty">
    <div className="rt-illustration" aria-hidden="true">
      {filtered ? <Search size={44} strokeWidth={1.6} /> :
        <svg width="88" height="74" viewBox="0 0 88 74" fill="none" stroke="currentColor" strokeWidth="2.8" strokeLinecap="round" strokeLinejoin="round">
          <ellipse cx="44" cy="64" rx="30" ry="3.5" fill="#ffd9c6" stroke="none" />
          <path d="M15 50a29 29 0 0 1 58 0" fill="#fff" />
          <path d="M25 43q3-9 12-12M40 21v-2a4 4 0 0 1 8 0v2" />
          <path d="M9 50h70l-6 8H15z" fill="#ff946b" />
          <path d="M13 20h9m-4.5-4.5v9M66 10h6m-3-3v6M76 28h7m-3.5-3.5v7" stroke="#ff7845" strokeWidth="2.2" />
        </svg>}
    </div>
    <h3>{filtered ? 'No matching orders' : 'Waiting for orders'}</h3>
    <p>{filtered ? 'Try another table or order number.' : 'Orders from the restaurant team will appear here automatically.'}</p>
    {filtered && <button className="rt-text" onClick={reset}>Clear filters</button>}
  </div>;
}

function OrderBill({ order, user, refresh, disabled, missing }) {
  const paid = order?.billing?.status === 'PAID';
  return <aside className="rt-bill" aria-label="Selected bill">
    <div className="rt-summary">
      <div><h2>{order ? orderName(order) : 'Order bill'}</h2>
        {order ? <OrderStatus order={order} /> : <ReceiptText size={22} />}</div>
      {order && <small>{order.order_number}{order.billing?.split && ' · Split bill'}</small>}
      <div className="rt-sum"><span>KES</span><strong>{amount(order?.total_amount ?? 0)}</strong></div>
      <div className="rt-breakdown">
        <span>{paid ? 'Paid in full' : 'Bill total'}</span>
        {order?.tax_amount != null && <span>VAT / tax &nbsp; KES {amount(order.tax_amount)}</span>}
      </div>
    </div>
    {!order ? <div className="rt-bill-empty">
      <ReceiptText size={38} strokeWidth={1.5} />
      <h3>{missing ? 'Order no longer listed' : 'No order selected'}</h3>
      <p>Select an order to review items and take payment.</p>
    </div> : <>
      <div className="rt-lines">
        <h3>Order items <span>{itemCount(order)}</span></h3>
        <ul>{order.items.map(item => (
          <li key={item.id} data-cancelled={item.preparation_status === 'CANCELLED'}>
            <b>{item.quantity}×</b>
            <div>{item.product_name}
              {item.preparation_status === 'CANCELLED' ? <small>Cancelled</small> : item.notes && <small>{item.notes}</small>}
            </div>
            {item.line_total != null && <strong>{amount(item.line_total)}</strong>}
          </li>
        ))}</ul>
      </div>
      <div className="rt-footer">
        {order.status === 'SERVED' ?
          <RestaurantBilling key={order.id + '-' + (order.revision ?? 0)} order={order}
            user={user} refresh={refresh} disabled={disabled} /> :
          <p className="rt-note"><CookingPot size={19} />{order.status === 'CANCELLED'
            ? 'This order was cancelled.' : 'Checkout opens when the waiter marks the order as served.'}</p>}
      </div>
    </>}
  </aside>;
}

function CashierQueue({ workspace, user, target }) {
  const [filter, setFilter] = useState({ status: '', page: 1, search: '' });
  const [query, setQuery] = useState('');
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState(null);
  const bill = useRef(null);
  const { unit } = workspace;
  const { status, page, search } = filter;
  const feed = useRestaurantFeed({ endpoint: '/restaurant-orders/', unit, ...filter, revision });
  const pendingSearch = query.trim() !== search;
  const refresh = () => setRevision(value => value + 1);
  const reset = () => {
    setQuery('');
    setFilter({ status: '', search: '', page: 1 });
    setSelected(null);
  };
  useEffect(() => {
    if (!pendingSearch) return;
    const timer = setTimeout(() => {
      setFilter(old => ({ ...old, search: query.trim(), page: 1 }));
      setSelected(null);
    }, 250);
    return () => clearTimeout(timer);
  }, [query, pendingSearch]);

  // Pin the first bill once selected. A poll inserting a newer order must
  // never redirect a cash entry or payment to another table.
  const first = feed.rows.find(row => row.status === 'SERVED' && row.billing?.status === 'UNBILLED') || feed.rows[0];
  const current = selected === null ? first : feed.rows.find(row => row.id === selected);
  useEffect(() => {
    if (selected === null && first) setSelected(first.id);
  }, [first, selected]);

  const select = id => {
    setSelected(id);
    if (typeof window !== 'undefined' && window.matchMedia?.('(max-width: 800px)').matches) {
      bill.current?.scrollIntoView({ block: 'start' });
    }
  };
  const noOrders = !feed.loading && !feed.error && !feed.rows.length;
  return <>
    <RegisterTools workspace={workspace} user={user} reset={reset} target={target} />
    <div className="rt-grid">
      <section className="rt-queue" aria-label="Restaurant order queue">
        <div className="rt-queue-top">
          <h2>Order queue <span>{feed.count}</span></h2>
          <button type="button" className="rt-refresh" aria-label="Refresh orders" onClick={refresh}>
            <RefreshCw size={16} />Refresh
          </button>
        </div>
        <div className="rt-filter">
          <label>
            <Search size={19} />
            <input aria-label="Search table or order number" placeholder="Search table or order number"
              type="search" value={query} onChange={event => setQuery(event.target.value)} />
            {query && <button type="button" onClick={() => setQuery('')} aria-label="Clear search"><X size={16} /></button>}
          </label>
          <select aria-label="Filter order status" value={status}
            onChange={event => { setSelected(null); setFilter({ ...filter, status: event.target.value, page: 1 }); }}>
            <option value="">All statuses</option>
            {Object.entries(statusText).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select>
        </div>
        {feed.error && <p className="rt-alert" role="alert">Refresh failed. {feed.error}</p>}
        {feed.loading && <p className="rt-loading" role="status">Loading orders…</p>}
        {noOrders && <EmptyQueue filtered={Boolean(status || query || page > 1)} reset={reset} />}
        {feed.rows.length > 0 && <ul className="rt-orders">
          {feed.rows.map(order => <QueueRow key={order.id} order={order} selected={current?.id === order.id}
            onSelect={() => select(order.id)} />)}
        </ul>}
        <div className="rt-bottom">
          {feed.count > 24 || page > 1 ?
            <OrderPager page={page} count={feed.count} onChange={next => { setFilter({ ...filter, page: next }); setSelected(null); }} /> :
            !feed.error && !feed.loading && <span><CheckCircle2 size={15} />Refreshes every 10 seconds</span>}
        </div>
      </section>
      <div className="rt-bill-anchor" ref={bill}>
        <OrderBill order={current} user={user} refresh={refresh} missing={selected !== null && !feed.loading && !current}
          disabled={Boolean(feed.error) || feed.loading || pendingSearch} />
        <a href="#restaurant-queue" className="rt-return">Back to orders <ArrowRight size={16} /></a>
      </div>
    </div>
  </>;
}

export default function RestaurantRegister({ workspace, user, target }) {
  return (
    <div className="rt-page" id="restaurant-queue">
      <StationTitle workspace={workspace} />
      {workspace.error ? <p className="rt-alert" role="alert">{workspace.error}</p> :
        workspace.loading ? <p role="status">Loading restaurant…</p> :
          !workspace.unit ? <p>No active restaurant or café department at this branch.</p> :
            <CashierQueue key={workspace.unit} workspace={workspace} user={user} target={target} />}
    </div>
  );
}
