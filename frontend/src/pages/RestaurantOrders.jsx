import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import './RestaurantOrders.css';
import { ChevronDown, History, Minus, Plus, RefreshCw, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import RestaurantBilling from '../components/restaurant/RestaurantBilling';
import { hasPermission, lineActions, orderActions, orderName, orderTypes, restaurantCheckoutOnly } from '../lib/restaurantAccess';
import RestaurantRegister from '../components/restaurant/RestaurantRegister';
import PaymentSlip from '../components/restaurant/PaymentSlip';
import { printableSlip } from '../lib/restaurantSlip';
import {
  money, OrderPager, rowsOf, statusText, useRestaurantFeed,
  useRestaurantWorkspace,
} from '../components/restaurant/RestaurantWorkspace';

const URL = '/restaurant-orders/';
const reference = () => Array.from(crypto.getRandomValues(new Uint32Array(4)),
  (value) => value.toString(16).padStart(8, '0')).join('');

const amount = value => Number(value).toLocaleString('en-KE', { maximumFractionDigits: 2 });
const kes = value => 'KES ' + amount(value);
const phases = { OPEN: 'New', SENT: 'Preparing', READY: 'Ready', SERVED: 'Served' };

function OrderBar({ workspace, target, locked, onNew, disabled }) {
  const { station, branch, branches, changeBranch, unit, units, setUnit, loading } = workspace;
  const controls = <div className="reg-tools ro-tools">
    <select aria-label="Branch" value={branch} disabled={!!station || locked || loading}
      onChange={event => changeBranch(event.target.value)}>
      {!branch && <option value="">Choose branch</option>}
      {branches.map(row => <option value={row.id} key={row.id}>{row.name}</option>)}
    </select>
    <select aria-label="Department" value={unit} disabled={!!station || locked || loading || !branch}
      onChange={event => setUnit(event.target.value)}>
      {!unit && <option value="">Choose restaurant</option>}
      {units.map(row => <option value={row.id} key={row.id}>{row.name}</option>)}
    </select>
    {onNew && <>
      <span className="ro-help">Shortcuts: / search · F2 new order · Ctrl+Enter create</span>
      <button type="button" className="ro-cta" disabled={disabled} onClick={onNew}>New order</button>
    </>}
  </div>;
  return target ? createPortal(controls, target) : controls;
}

function OrderComposer({ branch, unit, workspace, target, revision, addition, onCreated, onDirty, onCloseAddition }) {
  const [orderType, setOrderType] = useState('DINE_IN');
  const [table, setTable] = useState('');
  const [assignTable, setAssignTable] = useState(false);
  const [tablePage, setTablePage] = useState(1);
  const tableFeed = useRestaurantFeed({ endpoint: '/restaurant-tables/', unit: addition || !assignTable || orderType !== 'DINE_IN' ? '' : unit, page: tablePage, revision });
  const freeTable = tableFeed.rows.some((row) => row.id === table && row.is_active && !row.occupied);
  const [items, setItems] = useState([]);
  const [query, setQuery] = useState('');
  const [sections, setSections] = useState([]);
  const [section, setSection] = useState('');
  const [products, setProducts] = useState([]);
  const [productPage, setProductPage] = useState(1);
  const [productCount, setProductCount] = useState(0);
  const [menuLoading, setMenuLoading] = useState(true);
  const [menuError, setMenuError] = useState('');
  const [pending, setPending] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const busy = useRef(false);
  const locked = Boolean(pending) || saving;
  const needsTable = !addition && orderType === 'DINE_IN' && assignTable;

  useEffect(() => { onDirty(items.length > 0 || Boolean(pending)); }, [items.length, pending, onDirty]);
  useEffect(() => {
    let cancelled = false;
    setMenuLoading(true);
    setMenuError('');
    const timer = setTimeout(() => {
      api.get(`${URL}menu/`, { params: { branch, business_unit: unit, search: query.trim(), section, include_sections: 1, page: productPage, page_size: 24 } })
        .then(({ data }) => {
          if (!cancelled) {
            setProducts(rowsOf(data));
            setSections([...new Set((data.sections || rowsOf(data).map(row => row.section)).filter(Boolean))]);
            setProductCount(data?.count ?? rowsOf(data).length);
          }
        }).catch((err) => {
          if (!cancelled) { setMenuError(apiError(err, 'Could not load menu.')); setProducts([]); }
        }).finally(() => { if (!cancelled) setMenuLoading(false); });
    }, 200);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [branch, unit, query, section, productPage, revision]);

  const add = product => {
    const key = reference();
    setItems(previous => {
      const existing = previous.find(row => row.product === product.id && !row.notes && Number(row.quantity) > 0);
      if (existing) return previous.map(row => row.key === existing.key ? { ...row, quantity: Number(row.quantity) + 1 } : row);
      return [...previous, { key, product: product.id, name: product.name, quantity: 1, notes: '', price: product.price }];
    });
  };
  const updateLine = (key, patch) => setItems((previous) =>
    previous.map((line) => line.key === key ? { ...line, ...patch } : line));
  const clear = () => { setItems([]); setTable(''); setError(''); };

  async function submit(event) {
    event.preventDefault();
    if (busy.current) return;
    if (!pending && (!items.length || (needsTable && (!freeTable || tableFeed.error || tableFeed.loading)) ||
      items.some((line) => !Number.isSafeInteger(Number(line.quantity)) || Number(line.quantity) < 1))) {
      setError(addition ? 'Add items with valid quantities.' : 'Add order items and valid quantities. Choose an available table if assigning one.');
      return;
    }
    const payload = pending || {
      ...(addition ? { revision: addition.revision ?? 0, expected_status: addition.status } :
        { branch, business_unit: unit, order_type: orderType, table: needsTable ? table : null }),
      client_reference: reference(),
      items: items.map((line) => ({ product: line.product, quantity: Number(line.quantity), notes: line.notes.trim() })),
    };
    busy.current = true;
    setSaving(true);
    setError('');
    setPending(payload);
    try {
      const { data } = await api.post(addition ? `${URL}${addition.id}/add-items/` : URL, payload);
      setPending(null);
      clear();
      onCreated(data);
    } catch (err) {
      // Validation rejected the request; editing is safe. For uncertain network
      // and server failures, freeze the exact payload and retry its reference.
      if ([400, 403, 404, 409].includes(err?.response?.status)) {
        setPending(null);
        setError(apiError(err, 'Order was rejected.'));
      } else {
        setError('Confirmation was not received. Retry this exact request; do not create another order or round for these items.');
      }
    } finally { busy.current = false; setSaving(false); }
  }

  const total = items.reduce((sum, line) => sum + Math.round(Number(line.price) * 100) * Number(line.quantity), 0) / 100;
  const blocked = !items.length || (needsTable && (!freeTable || tableFeed.loading || Boolean(tableFeed.error)));
  const search = useRef(null);
  const form = useRef(null);
  const [expanded, setExpanded] = useState('');
  function newOrder() {
    if (locked) return;
    if (items.length && !window.confirm('Discard this unsaved order and start a new one?')) return;
    if (addition) { onCloseAddition(); return; }
    clear(); setAssignTable(false); setTablePage(1); setOrderType('DINE_IN');
    setQuery(''); setSection(''); setProductPage(1);
    search.current?.focus();
  }

  useEffect(() => {
    if (typeof window === 'undefined' || !window.addEventListener) return;
    function shortcut(event) {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.altKey || document.querySelector('dialog[open]')) return;
      if (event.key === '/' && !event.ctrlKey && !event.metaKey &&
          !event.target.closest?.('input, textarea, select, [contenteditable]')) {
        event.preventDefault(); search.current?.focus();
      } else if (event.key === 'F2') {
        event.preventDefault(); newOrder();
      } else if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) &&
          !event.target.closest?.('.ro-live') && !locked && !blocked) {
        event.preventDefault(); form.current?.requestSubmit();
      }
    }
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  });

  return <>
    <OrderBar workspace={workspace} target={target} locked={locked || items.length > 0 || Boolean(addition)}
      onNew={newOrder} disabled={locked} />
    <section className="ro-panel ro-menu" aria-label="Restaurant menu">
      <label className="ro-search">
        Search
        <input type="search" aria-label="Search menu" ref={search} value={query} disabled={locked}
          placeholder="Name or SKU" onChange={event => { setQuery(event.target.value); setProductPage(1); }} />
        <kbd>/</kbd>
      </label>
      <div className="ro-pills" role="group" aria-label="Menu sections">
        {['', ...sections].map(name => <button type="button" key={name} aria-pressed={section === name}
          disabled={locked} onClick={() => { setSection(name); setProductPage(1); }}>{name || 'All'}</button>)}
      </div>
      {menuError ? <p role="alert">{menuError}</p> : menuLoading ? <p className="ro-hint">Loading menu…</p> :
        !products.length ? <p className="ro-hint">{query || section ? 'No matching dishes. Try another search or section.' :
          'No dishes available. Add dishes to this department in Restaurant setup.'}</p> :
        <div className="ro-dishes">
          {products.map(product =>
            <button type="button" key={product.id} disabled={locked} aria-label={'Add ' + product.name}
              onClick={() => add(product)}>
              <span>{product.name}</span><strong>{kes(product.price)}</strong>
            </button>)}
        </div>}
      {(productCount > 24 || productPage > 1) && <OrderPager page={productPage} count={productCount} onChange={setProductPage} />}
    </section>
    <form className="ro-panel ro-current" ref={form} onSubmit={submit}>
      <div className="ro-head">
        <h2>{addition ? 'Add items' : 'Current order'}</h2>
        <strong aria-live="polite">{kes(total)}</strong>
      </div>
      {addition ? <p className="ro-hint">{addition.order_number} · {money(addition.total_amount)} current total.
        {addition.status === 'OPEN' ? ' Add to the draft.' : ' New items go directly to the kitchen.'}</p> :
        <>
          <div className="ro-types" role="group" aria-label="Order type">
            {Object.entries(orderTypes).map(([key, label]) => <button key={key} type="button"
              disabled={locked} aria-pressed={key === orderType}
              onClick={() => { setOrderType(key); setTable(''); setAssignTable(false); setTablePage(1); }}>{label}</button>)}
          </div>
          {orderType === 'DINE_IN' && <div className="ro-table">
            {!assignTable ? <label>
              <input type="checkbox" checked={false} disabled={locked} onChange={event => setAssignTable(event.target.checked)} />
              Assign a table (optional)<ChevronDown size={15} />
            </label> : <>
              <select aria-label="Table reference" value={table} disabled={locked || tableFeed.loading}
                onChange={event => {
                  if (event.target.value === 'none') { setAssignTable(false); setTable(''); setTablePage(1); }
                  else setTable(event.target.value);
                }}>
                <option value="">{tableFeed.loading ? 'Loading tables…' : 'Choose a table'}</option>
                <option value="none">Continue without a table</option>
                {tableFeed.rows.map(row => <option key={row.id} value={row.id} disabled={!row.is_active || row.occupied}>
                  {row.name}{row.occupied ? ' · Occupied' : !row.is_active ? ' · Inactive' : ''}</option>)}
              </select>
              {tableFeed.error && <p role="alert">{tableFeed.error}</p>}
              {!tableFeed.loading && !tableFeed.error && !tableFeed.rows.length && <p className="ro-hint">No tables available.</p>}
              {!locked && (tableFeed.count > 24 || tablePage > 1) &&
                <OrderPager page={tablePage} count={tableFeed.count} onChange={page => { setTable(''); setTablePage(page); }} />}
              {!locked && (!table || tableFeed.error) && <button type="button" className="ro-skip"
                onClick={() => { setAssignTable(false); setTable(''); setTablePage(1); }}>Remove table</button>}
            </>}
          </div>}
        </>}
      <div className="ro-lines">
        {!items.length && <p className="ro-hint">Select a dish to add it here.</p>}
        {items.map(line => <div key={line.key} className="ro-line">
          <button type="button" className="ro-line-toggle" aria-expanded={expanded === line.key}
            aria-label={'Edit ' + line.name} disabled={locked} onClick={() => setExpanded(expanded === line.key ? '' : line.key)}>
            <span>{line.name}{line.notes && <small>{line.notes}</small>}</span>
            <span>{line.quantity || 0} × {amount(line.price)}</span>
          </button>
          {expanded === line.key && <div className="ro-edit">
            <div className="ro-steppers">
              <button type="button" disabled={locked || line.quantity <= 1} aria-label={'Decrease ' + line.name}
                onClick={() => updateLine(line.key, { quantity: Number(line.quantity) - 1 })}><Minus size={14} /></button>
              <input aria-label={'Quantity for ' + line.name} type="number" min="1" step="1"
                value={line.quantity} disabled={locked} onChange={event => updateLine(line.key, { quantity: event.target.value })} />
              <button type="button" disabled={locked} aria-label={'Increase ' + line.name}
                onClick={() => updateLine(line.key, { quantity: Number(line.quantity) + 1 })}><Plus size={14} /></button>
              <button type="button" aria-label={'Remove ' + line.name} disabled={locked}
                onClick={() => setItems(old => old.filter(row => row.key !== line.key))}><Trash2 size={15} /></button>
            </div>
            <input aria-label={'Kitchen notes for ' + line.name} value={line.notes} disabled={locked}
              placeholder="Kitchen notes (optional)" maxLength={255}
              onChange={event => updateLine(line.key, { notes: event.target.value })} />
          </div>}
        </div>)}
      </div>
      <div className="ro-submit">
        {error && <p role="alert">{error}</p>}
        <p className="ro-hint">Prices and tax are confirmed when saved.</p>
        <div>
          <button type="button" className="ro-clear" disabled={locked || (!addition && !items.length)}
            onClick={addition ? onCloseAddition : clear}>{addition ? 'Discard & return' : 'Clear draft'}</button>
          <button type="submit" className="ro-cta" disabled={saving || (!pending && blocked)}>
            {saving ? 'Saving…' : pending ? 'Retry same request' : addition ? (addition.status === 'OPEN' ? 'Add to order' : 'Add & send to kitchen') : 'Create order'}
          </button>
        </div>
      </div>
    </form>
  </>;
}

function TableTransfer({ order, unit, revision, onDone, onCancel }) {
  const [tables, setTables] = useState([]);
  const [table, setTable] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError('');
    api.get('/restaurant-tables/', { params: { business_unit: unit, page_size: 100 } })
      .then(({ data }) => {
        if (cancelled) return;
        const free = rowsOf(data).filter((row) => row.is_active && !row.occupied && row.id !== order.table);
        setTables(free);
        setTable(free[0]?.id || '');
      }).catch((err) => {
        if (!cancelled) setError(apiError(err, 'Could not load tables.'));
      }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [unit, order.table, revision]);

  async function submit(event) {
    event.preventDefault();
    if (busy || !table) return;
    setBusy(true);
    setError('');
    try {
      const payload = { table };
      if (order.revision !== undefined) payload.revision = order.revision;
      await api.post(`${URL}${order.id}/transfer/`, payload);
      toast.success('Table transferred.');
      onDone();
    } catch (err) {
      setError(apiError(err, 'Could not transfer the table. Refresh before retrying.'));
    } finally { setBusy(false); }
  }

  return (
    <form className="space-y-2 rounded-lg bg-slate-100 p-3" onSubmit={submit}>
      <label className="block text-xs font-bold">Move {order.table_reference} to
        <select aria-label="Destination table" className="input mt-1 w-full" value={table}
          disabled={busy || loading} onChange={(event) => setTable(event.target.value)}>
          <option value="">{loading ? 'Loading tables…' : 'Choose an available table'}</option>
          {tables.map((row) => <option key={row.id} value={row.id}>
            {row.name}{row.capacity ? ` · ${row.capacity} seats` : ''}
          </option>)}
        </select>
      </label>
      {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
      {!loading && !error && !tables.length && <p className="text-sm text-slate-500">No other free tables in this department.</p>}
      <div className="flex gap-2">
        <button type="submit" className="btn-secondary" disabled={busy || !table}>{busy ? 'Moving…' : 'Confirm transfer'}</button>
        <button type="button" className="btn-secondary" disabled={busy} onClick={onCancel}>Keep table</button>
      </div>
    </form>
  );
}

function OrderPayment({ order, user, onClose, refresh }) {
  const dialog = useRef(null);
  const [revision, setRevision] = useState(0);
  const feed = useRestaurantFeed({ endpoint: URL, unit: order.business_unit, orderNumber: order.order_number, revision });
  const current = feed.rows.find(row => row.id === order.id && row.status === 'SERVED');
  useEffect(() => { dialog.current?.showModal(); }, []);
  return <dialog className="ro-payment" ref={dialog} onCancel={onClose} aria-label="Restaurant payment">
    <div className="ro-head"><h2>{orderName(order)} · {order.order_number}</h2>
      <button type="button" className="ro-clear" onClick={onClose}>Close</button>
    </div>
    {feed.error ? <p role="alert">{feed.error}</p> : feed.loading ? <p>Checking bill…</p> :
      current && current.revision === order.revision ? <>
        <p className="my-3 font-bold">{money(current.total_amount)}</p>
        <RestaurantBilling order={current} user={user} startOpen refresh={() => {
          setRevision(value => value + 1); refresh();
        }} />
      </> : <p role="alert">This order changed. Close and check the latest order before payment.</p>}
  </dialog>;
}

function ticketAge(order) {
  const start = Date.parse(order.created_at);
  const minutes = Number.isFinite(start) ? Math.max(0, Math.floor((Date.now() - start) / 60000)) : null;
  const delay = minutes >= 20 ? 'late' : minutes >= 10 ? 'slow' : '';
  return { delay, text: minutes === null ? '' : minutes + ' min' + (delay ? ' · ' + delay : '') };
}

function OrderQueue({ unit, user, revision, refresh, onAddItems, composerLocked, adding }) {
  const [status, setStatus] = useState('');
  const [page, setPage] = useState(1);
  const [busyId, setBusyId] = useState('');
  const [busyLine, setBusyLine] = useState('');
  const [cancelling, setCancelling] = useState('');
  const [reason, setReason] = useState('');
  const [cancellingLine, setCancellingLine] = useState(null);
  const [lineReason, setLineReason] = useState('');
  const [transferring, setTransferring] = useState('');
  const working = useRef(false);
  const [history, setHistory] = useState(false);
  const [payment, setPayment] = useState(null);
  const feed = useRestaurantFeed({ endpoint: URL, unit, status, page, revision, live: !history });

  async function transition(order, action, pay = false) {
    if (working.current || feed.error || adding) return;
    if (action === 'cancel' && (cancelling !== order.id || !reason.trim())) {
      setCancelling(order.id);
      setReason('');
      return;
    }
    working.current = true;
    setBusyId(order.id);
    try {
      const payload = order.revision === undefined ? {} : { revision: order.revision };
      if (action === 'cancel') payload.reason = reason.trim();
      const { data } = await api.post(`${URL}${order.id}/${action}/`, payload);
      if (pay && data?.id === order.id && data.status === 'SERVED') setPayment(data);
      toast.success('Order updated.');
      setCancelling('');
      setReason('');
      refresh();
    } catch (err) {
      toast.error(apiError(err, 'Could not update order. Refresh before retrying.'));
      refresh();
    } finally { working.current = false; setBusyId(''); }
  }

  async function lineAction(order, item, action) {
    if (working.current || feed.error || adding) return;
    if (action === 'cancel' && (cancellingLine?.key !== `${order.id}:${item.id}` || !lineReason.trim())) {
      setCancellingLine({ key: `${order.id}:${item.id}`, order, item });
      setLineReason('');
      return;
    }
    working.current = true;
    setBusyLine(`${order.id}:${item.id}`);
    try {
      const payload = order.revision === undefined ? {} : { revision: order.revision };
      if (action === 'cancel') payload.reason = lineReason.trim();
      await api.post(`${URL}${order.id}/items/${item.id}/${action}/`, payload);
      toast.success(action === 'cancel' ? 'Item cancelled.' : action === 'ready' ? 'Item marked ready.' : 'Item served.');
      setCancellingLine(null);
      setLineReason('');
      refresh();
    } catch (err) {
      toast.error(apiError(err, 'Could not update this item. Refresh before retrying.'));
      refresh();
    } finally { working.current = false; setBusyLine(''); }
  }

  const counts = feed.statusCounts || feed.rows.reduce((map, row) => {
    map[row.status] = (map[row.status] || 0) + 1;
    return map;
  }, {});
  const disabled = adding || Boolean(busyId) || Boolean(busyLine) || Boolean(feed.error) || feed.loading;
  const choose = value => { setStatus(value); setPage(1); };
  return (
    <section className="ro-panel ro-live" aria-label="Restaurant orders">
      <div className="ro-head">
        <h2>{history ? 'Order history' : 'Live orders'}</h2>
        <div className="ro-icon-buttons">
          <button type="button" title={history ? 'Live orders' : 'Order history'} aria-label={history ? 'Live orders' : 'Order history'}
            aria-pressed={history} onClick={() => { setHistory(!history); choose(''); }}><History size={15} /></button>
          <button type="button" aria-label="Refresh orders" title="Refresh orders" onClick={refresh}><RefreshCw size={14} /></button>
        </div>
      </div>
      {history ? <select aria-label="Filter order status" className="input" value={status} onChange={event => choose(event.target.value)}>
        <option value="">All statuses</option>
        {Object.entries(statusText).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select> : <div className="ro-pills" role="group" aria-label="Filter order status">
        {Object.entries(phases).map(([key, name]) =>
          <button key={key} type="button" aria-pressed={key === status} title={status === key ? 'Show all live orders' : 'Show ' + name.toLowerCase() + ' orders'}
            onClick={() => choose(status === key ? '' : key)}>{name} {counts[key] || 0}</button>)}
      </div>}
      {payment && <OrderPayment order={payment} user={user} refresh={refresh} onClose={() => setPayment(null)} />}
      {feed.error && <p role="alert">Refresh failed. {feed.error}</p>}
      {feed.loading && <p className="ro-hint">Loading orders…</p>}
      {!feed.error && !feed.loading && !feed.rows.length && <p className="ro-hint">No orders found.</p>}
      {feed.rows.map(order => {
        const active = order.items.filter(item => item.preparation_status !== 'CANCELLED');
        const count = active.reduce((sum, row) => sum + Number(row.quantity), 0);
        const age = history ? { text: phases[order.status] || statusText[order.status] } : ticketAge(order);
        const canPay = hasPermission(user, 'sales.create') && hasPermission(user, 'sales.view');
        const servePay = canPay && order.status === 'READY' && hasPermission(user, 'restaurant.orders.serve');
        const quick = order.status === 'OPEN' && hasPermission(user, 'restaurant.orders.create') ? ['send', 'Start preparing'] :
          order.status === 'SENT' && hasPermission(user, 'restaurant.kitchen.view') && hasPermission(user, 'restaurant.kitchen.ready') ? ['ready', 'Mark ready'] :
          order.status === 'READY' && hasPermission(user, 'restaurant.orders.serve') ? ['serve', servePay ? 'Serve & pay' : 'Mark served'] : null;
        return <article key={order.id} className="ro-ticket" data-delay={age.delay || ''}>
          <details>
            <summary title="View order details and actions">
              <span className="ro-ticket-head">
                <strong>{orderName(order)} · {order.order_number}</strong>
                <span>{age.text}</span>
              </span>
              <span className="ro-ticket-items">{count} {count === 1 ? 'item' : 'items'} · {active.map(row => row.product_name).join(', ')}</span>
            </summary>
            <div className="ro-ticket-detail">
              <div className="ro-ticket-head"><span>{statusText[order.status]}</span><strong>{money(order.total_amount)}</strong></div>
          <ul className="space-y-2 text-sm">{order.items.map((item) => {
            const actions = lineActions(order, item, user);
            const key = `${order.id}:${item.id}`;
            const lineCancelled = item.preparation_status === 'CANCELLED';
            return <li key={item.id} className={lineCancelled ? 'text-slate-400 line-through' : ''}>
              <div className="flex flex-wrap items-center gap-2">
                <span>{item.quantity} × {item.product_name}{item.notes && <span className="ml-2 text-slate-500">— {item.notes}</span>}</span>
                {item.preparation_status && <span className="text-xs text-slate-500">{statusText[item.preparation_status] || item.preparation_status}</span>}
              </div>
              {actions.length > 0 && <div className="mt-1 flex flex-wrap gap-2">
                {actions.map((action) => <button key={action.key} type="button"
                  aria-label={`${action.label} ${item.product_name}`}
                  className={action.key === 'cancel' ? 'btn-secondary text-red-500' : 'btn-secondary'}
                  disabled={adding || Boolean(busyId) || Boolean(busyLine) || Boolean(feed.error) || feed.loading}
                  onClick={() => lineAction(order, item, action.key)}>
                  {busyLine === key ? 'Updating…' : action.label}
                </button>)}
              </div>}
              {cancellingLine?.key === key && <div className="mt-2 space-y-2 rounded-lg bg-slate-100 p-2">
                {(item.preparation_status !== 'OPEN') && <p className="text-xs text-slate-600">Recipe ingredients committed to the kitchen will not be returned to stock automatically.</p>}
                <input aria-label={`Item cancellation reason for ${item.product_name}`} className="input w-full" value={lineReason}
                  maxLength={255} placeholder="Reason for cancelling this item"
                  onChange={(event) => setLineReason(event.target.value)} />
                <div className="flex gap-2">
                  <button type="button" className="btn-secondary" disabled={!lineReason.trim() || Boolean(busyLine)}
                    onClick={() => lineAction(order, item, 'cancel')}>Confirm item cancellation</button>
                  <button type="button" className="btn-secondary" onClick={() => { setCancellingLine(null); setLineReason(''); }}>Keep item</button>
                </div>
              </div>}
            </li>;
          })}</ul>
          <div className="flex flex-wrap gap-2">

            {hasPermission(user, 'restaurant.orders.create') && order.billing?.status === 'UNBILLED' &&
              !order.billing?.split && ['OPEN', 'SENT', 'READY', 'SERVED'].includes(order.status) &&
              <button type="button" className="btn-secondary" disabled={composerLocked || Boolean(busyId) || Boolean(feed.error) || feed.loading}
                onClick={() => onAddItems(order)}><Plus size={16} /> Add items</button>}
            {hasPermission(user, 'restaurant.orders.create') && order.order_type === 'DINE_IN' &&
              order.table && order.billing?.status === 'UNBILLED' && !order.billing?.split && ['OPEN', 'SENT', 'READY', 'SERVED'].includes(order.status) &&
              <button type="button" className="btn-secondary" disabled={composerLocked || Boolean(busyId) || Boolean(feed.error) || feed.loading}
                onClick={() => setTransferring(transferring === order.id ? '' : order.id)}>Transfer table</button>}
            {orderActions(order.status, user).filter(action => (action.key === 'cancel' &&
              !order.items.some(item => item.preparation_status === 'SERVED')) || (action.key === 'serve' && servePay)).map((action) => (
              <button key={action.key} type="button" className={action.key === 'cancel' ? 'btn-secondary text-red-500' : 'btn-primary'}
                disabled={adding || Boolean(busyId) || Boolean(feed.error) || feed.loading}
                onClick={() => transition(order, action.key)}>
                {busyId === order.id ? 'Updating…' : action.label}
              </button>
            ))}
          </div>

          {transferring === order.id && <TableTransfer key={order.revision ?? 0} order={order} unit={unit} revision={revision}
            onDone={() => { setTransferring(''); refresh(); }} onCancel={() => setTransferring('')} />}
          {cancelling === order.id && <div className="space-y-2 rounded-lg bg-slate-100 p-3">
            {order.status !== 'OPEN' && <p className="text-xs text-slate-600">Recipe ingredients committed to the kitchen will not be returned to stock automatically.</p>}
            <label className="block text-xs font-bold">Cancellation reason
              <input className="input mt-1 w-full" value={reason} maxLength={255} onChange={(event) => setReason(event.target.value)} />
            </label>
            <div className="flex gap-2">
              <button type="button" className="btn-secondary" disabled={adding || !reason.trim() || Boolean(busyId) || Boolean(feed.error)}
                onClick={() => transition(order, 'cancel')}>Confirm cancellation</button>
              <button type="button" className="btn-secondary" onClick={() => setCancelling('')}>Keep order</button>
            </div>
          </div>}
            </div>
          </details>
          <div className="ro-ticket-action">
            {quick ? <button type="button" disabled={disabled} className={quick[0] === 'serve' ? 'ro-cta' : 'ro-start'}
              onClick={() => transition(order, quick[0], servePay)}>{busyId === order.id ? 'Updating…' : quick[1]}</button> :
              <span>{phases[order.status] || statusText[order.status]}</span>}
            {(hasPermission(user, 'restaurant.orders.serve') || hasPermission(user, 'restaurant.orders.create')) &&
              printableSlip(order) && <PaymentSlip key={order.revision} order={order} shop={user.organization_name} disabled={disabled} />}
          </div>
          {order.status === 'SERVED' && <RestaurantBilling key={order.revision ?? 0} order={order} user={user} refresh={refresh}
            disabled={disabled || Boolean(payment)} />}
        </article>;
      })}
      {(feed.count > 24 || page > 1) && <OrderPager count={feed.count} page={page} onChange={setPage} />}
    </section>
  );
}

export default function RestaurantOrders({ user, registerBar }) {
  const workspace = useRestaurantWorkspace(user);
  const [dirty, setDirty] = useState(false);
  const [revision, setRevision] = useState(0);
  const [newOrderKey, setNewOrderKey] = useState('');
  const [addition, setAddition] = useState(null);
  const refresh = () => setRevision((old) => old + 1);
  const canCreate = hasPermission(user, 'restaurant.orders.create');

  if (restaurantCheckoutOnly(user)) {
    return <RestaurantRegister workspace={workspace} user={user} target={registerBar} />;
  }

  return (
    <div className="ro-page">
      <h1 className="sr-only">Restaurant orders</h1>
      {(!workspace.unit || !canCreate) && <OrderBar workspace={workspace} target={registerBar} />}
      {workspace.error && <p className="ro-panel" role="alert">{workspace.error}</p>}
      {!workspace.error && !workspace.unit && <p className="ro-panel">{workspace.loading ? 'Loading restaurant…' : 'No active restaurant or café department at this branch.'}</p>}
      {workspace.unit && <div className={canCreate ? 'ro-grid' : 'ro-single'}>
        {canCreate && <OrderComposer workspace={workspace} target={registerBar} key={`${workspace.unit}:${addition?.id || 'new'}`} branch={workspace.branch} unit={workspace.unit}
          revision={revision} addition={addition}
          onCloseAddition={() => { setAddition(null); setDirty(false); refresh(); }}
          onDirty={setDirty} onCreated={(order) => {
            if (addition) {
              toast.success(order.status === 'OPEN' ? 'Items added to the draft.' : 'Items added. Check the kitchen and order status.');
              setAddition(null); setDirty(false);
            } else {
              setNewOrderKey(order.id || order.order_number);
              toast.success(`Order ${order.order_number} saved. Select Start preparing to send it to the kitchen.`);
            }
            refresh();
          }} />}
        <OrderQueue key={`${workspace.unit}:${newOrderKey}`} unit={workspace.unit} user={user} revision={revision} refresh={refresh}
          composerLocked={dirty || Boolean(addition)} adding={Boolean(addition)} onAddItems={setAddition} />
      </div>}
    </div>
  );
}
