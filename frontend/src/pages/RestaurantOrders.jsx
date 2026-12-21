import React, { useEffect, useRef, useState } from 'react';
import { Plus, RefreshCw, Trash2, Utensils } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import RestaurantBilling from '../components/restaurant/RestaurantBilling';
import { hasPermission, lineActions, orderActions, restaurantCheckoutOnly } from '../lib/restaurantAccess';
import RestaurantRegister from '../components/restaurant/RestaurantRegister';
import PaymentSlip from '../components/restaurant/PaymentSlip';
import { printableSlip } from '../lib/restaurantSlip';
import {
  money, OrderPager, rowsOf, statusText, useRestaurantFeed,
  useRestaurantWorkspace, WorkspacePicker,
} from '../components/restaurant/RestaurantWorkspace';

const URL = '/restaurant-orders/';
const reference = () => Array.from(crypto.getRandomValues(new Uint32Array(4)),
  (value) => value.toString(16).padStart(8, '0')).join('');

function OrderComposer({ branch, unit, revision, addition, onCreated, onDirty, onCloseAddition }) {
  const [orderType, setOrderType] = useState('DINE_IN');
  const [table, setTable] = useState('');
  const [assignTable, setAssignTable] = useState(false);
  const [tablePage, setTablePage] = useState(1);
  const tableFeed = useRestaurantFeed({ endpoint: '/restaurant-tables/', unit: addition || !assignTable || orderType !== 'DINE_IN' ? '' : unit, page: tablePage, revision });
  const freeTable = tableFeed.rows.some((row) => row.id === table && row.is_active && !row.occupied);
  const [items, setItems] = useState([]);
  const [query, setQuery] = useState('');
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
      api.get(`${URL}menu/`, { params: { branch, business_unit: unit, search: query.trim(), page: productPage, page_size: 24 } })
        .then(({ data }) => {
          if (!cancelled) {
            setProducts(rowsOf(data));
            setProductCount(data?.count ?? rowsOf(data).length);
          }
        }).catch((err) => {
          if (!cancelled) { setMenuError(apiError(err, 'Could not load menu.')); setProducts([]); }
        }).finally(() => { if (!cancelled) setMenuLoading(false); });
    }, 200);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [branch, unit, query, productPage, revision]);

  const add = (product) => setItems((previous) => [
    ...previous, { key: reference(), product: product.id, name: product.name, quantity: 1, notes: '', price: product.price },
  ]);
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

  return (
    <form className="panel space-y-4 p-4 sm:p-5" onSubmit={submit}>
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-lg font-bold">{addition ? `Add items · ${addition.table_reference || addition.order_number}` : 'New order'}</h2>
        {addition ? <button type="button" className="btn-secondary" disabled={locked} onClick={onCloseAddition}>Discard & return</button> :
          <button type="button" className="btn-secondary" disabled={locked || !items.length} onClick={clear}>Clear draft</button>}
      </div>
      {addition && <p className="text-sm text-slate-500">{addition.order_number} · {money(addition.total_amount)} current total. {addition.status === 'OPEN' ? 'New items will be added to the draft.' : 'New items will be sent directly to the kitchen.'}</p>}
      {!addition && <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-xs font-bold text-slate-500">Order type
          <select className="input mt-1 w-full" value={orderType} disabled={locked}
            onChange={(event) => { setOrderType(event.target.value); setTable(''); }}>
            <option value="DINE_IN">Dine in</option><option value="TAKEAWAY">Takeaway</option>
          </select>
        </label>
        {orderType === 'DINE_IN' && <label className="flex items-center gap-2 self-end text-sm">
          <input type="checkbox" checked={assignTable} disabled={locked} onChange={event => {
            setAssignTable(event.target.checked); setTable(''); setTablePage(1);
          }} /> Assign a table (optional)
        </label>}
        {needsTable && <div className="space-y-2">
          <label className="block text-xs font-bold text-slate-500">Table
            <select aria-label="Table reference" className="input mt-1 w-full" value={table}
              disabled={locked || tableFeed.loading || Boolean(tableFeed.error)} required
              onChange={(event) => setTable(event.target.value)}>
              <option value="">Choose an available table</option>
              {tableFeed.rows.map((row) => <option key={row.id} value={row.id}
                disabled={!row.is_active || row.occupied}>{row.name}{row.capacity ? ` · ${row.capacity} seats` : ''}
                {row.occupied ? ' · Occupied' : !row.is_active ? ' · Inactive' : ' · Available'}</option>)}
            </select>
          </label>
          {tableFeed.error && <p role="alert" className="text-xs text-red-500">{tableFeed.error}</p>}
          {!tableFeed.loading && !tableFeed.error && !tableFeed.rows.length &&
            <p className="text-xs text-slate-500">No tables configured. Uncheck Assign a table to continue.</p>}
          {!locked && (tableFeed.count > 24 || tablePage > 1) &&
            <OrderPager page={tablePage} count={tableFeed.count} onChange={(page) => { setTable(''); setTablePage(page); }} />}
        </div>}
      </div>}
      <label className="block text-xs font-bold text-slate-500">Search menu
        <input className="input mt-1 w-full" value={query} disabled={locked}
          onChange={(event) => { setQuery(event.target.value); setProductPage(1); }} placeholder="Search by name or SKU" />
      </label>
      {menuError && <p role="alert" className="text-sm text-red-500">{menuError}</p>}
      <div className="max-h-60 divide-y divide-slate-200 overflow-y-auto rounded-xl border border-slate-200">
        {menuLoading ? <p className="p-4 text-sm text-slate-500">Loading menu…</p> :
          products.length === 0 ? <p className="p-4 text-sm text-slate-500">No matching menu items. Ask a manager to assign products to this department.</p> :
          products.map((product) => (
            <button type="button" key={product.id} aria-label={`Add ${product.name}`} disabled={locked} onClick={() => add(product)}
              className="flex w-full items-center justify-between gap-3 p-3 text-left hover:bg-slate-100 disabled:opacity-50">
              <span className="min-w-0"><span className="block truncate font-semibold">{product.name}</span>
                <span className="text-xs text-slate-500">{[product.section, product.sku].filter(Boolean).join(' · ')}</span></span>
              <span className="flex shrink-0 items-center gap-2 text-sm">{money(product.price)}<Plus size={16} /></span>
            </button>
          ))}
      </div>
      {productCount > 24 && <OrderPager page={productPage} count={productCount} onChange={setProductPage} />}
      <div className="space-y-2">
        <h3 className="text-sm font-bold">Items</h3>
        {!items.length && <p className="text-sm text-slate-500">Add items from the menu.</p>}
        {items.map((line) => (
          <div key={line.key} className="space-y-2 rounded-lg border border-slate-200 p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold">{line.name}</span>
              <div className="flex shrink-0 items-center gap-2">
                <input aria-label={`Quantity for ${line.name}`} className="input !w-20" type="number" min="1" step="1"
                  value={line.quantity} disabled={locked} onChange={(event) => updateLine(line.key, { quantity: event.target.value })} />
                <button type="button" aria-label={`Remove ${line.name}`} disabled={locked}
                  className="p-2 text-red-500" onClick={() => setItems((old) => old.filter((row) => row.key !== line.key))}><Trash2 size={17} /></button>
              </div>
            </div>
            <input aria-label={`Kitchen notes for ${line.name}`} className="input w-full text-sm" value={line.notes}
              placeholder="Kitchen notes (optional)" maxLength={255} disabled={locked}
              onChange={(event) => updateLine(line.key, { notes: event.target.value })} />
          </div>
        ))}
      </div>
      {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      <p className="text-xs text-slate-500">Menu prices are indicative. The server calculates the order total and tax when saved.</p>
      <button type="submit" disabled={saving || (!pending && (!items.length || (needsTable && (!freeTable || tableFeed.loading || Boolean(tableFeed.error)))))} className="btn-primary w-full">
        {saving ? 'Saving…' : pending ? 'Retry same request' : addition ? (addition.status === 'OPEN' ? 'Add to order' : 'Add & send to kitchen') : 'Create order'}
      </button>
    </form>
  );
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
  const feed = useRestaurantFeed({ endpoint: URL, unit, status, page, revision });

  async function transition(order, action) {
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
      await api.post(`${URL}${order.id}/${action}/`, payload);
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

  return (
    <section className="panel space-y-4 p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-bold">Orders</h2>
        <div className="flex items-center gap-2">
          <select aria-label="Filter order status" className="input !w-auto" value={status}
            onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
            <option value="">All statuses</option>
            {Object.entries(statusText).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <button type="button" aria-label="Refresh orders" className="btn-secondary" onClick={refresh}><RefreshCw size={16} /></button>
        </div>
      </div>
      {feed.error && <p role="alert" className="text-sm text-red-500">Refresh failed. {feed.error}</p>}
      {feed.loading && <p className="text-sm text-slate-500">Loading orders…</p>}
      {!feed.error && !feed.loading && !feed.rows.length && <p className="text-sm text-slate-500">No orders found.</p>}
      {feed.rows.map((order) => (
        <article key={order.id} className="space-y-3 rounded-xl border border-slate-200 p-4">
          <div className="flex flex-wrap justify-between gap-2">
            <div><h3 className="font-bold">{order.table_reference || (order.order_type === 'DINE_IN' ? 'Dine in' : 'Takeaway')} · {order.order_number}</h3>
              <p className="text-xs text-slate-500">{statusText[order.status] || order.status}</p></div>
            <strong>{money(order.total_amount)}</strong>
          </div>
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
            {(hasPermission(user, 'restaurant.orders.serve') || hasPermission(user, 'restaurant.orders.create')) &&
              printableSlip(order) && <PaymentSlip key={order.revision} order={order} shop={user.organization_name}
                disabled={adding || Boolean(busyId) || Boolean(busyLine) || Boolean(feed.error) || feed.loading} />}
            {hasPermission(user, 'restaurant.orders.create') && order.billing?.status === 'UNBILLED' &&
              !order.billing?.split && ['OPEN', 'SENT', 'READY', 'SERVED'].includes(order.status) &&
              <button type="button" className="btn-secondary" disabled={composerLocked || Boolean(busyId) || Boolean(feed.error) || feed.loading}
                onClick={() => onAddItems(order)}><Plus size={16} /> Add items</button>}
            {hasPermission(user, 'restaurant.orders.create') && order.order_type === 'DINE_IN' &&
              order.table && order.billing?.status === 'UNBILLED' && !order.billing?.split && ['OPEN', 'SENT', 'READY', 'SERVED'].includes(order.status) &&
              <button type="button" className="btn-secondary" disabled={composerLocked || Boolean(busyId) || Boolean(feed.error) || feed.loading}
                onClick={() => setTransferring(transferring === order.id ? '' : order.id)}>Transfer table</button>}
            {orderActions(order.status, user).filter((action) => action.key !== 'cancel' ||
              !order.items.some((item) => item.preparation_status === 'SERVED')).map((action) => (
              <button key={action.key} type="button" className={action.key === 'cancel' ? 'btn-secondary text-red-500' : 'btn-primary'}
                disabled={adding || Boolean(busyId) || Boolean(feed.error) || feed.loading}
                onClick={() => transition(order, action.key)}>
                {busyId === order.id ? 'Updating…' : action.label}
              </button>
            ))}
          </div>
          {order.status === 'SERVED' && <RestaurantBilling key={order.revision ?? 0} order={order} user={user} refresh={refresh}
            disabled={adding || Boolean(busyId) || Boolean(feed.error) || feed.loading} />}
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
        </article>
      ))}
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
    <div className="page-shell space-y-5 p-4 sm:p-6">
      <header className="flex items-center gap-3"><Utensils size={28} />
        <div><h1 className="page-title">Restaurant orders</h1><p className="page-subtitle">Take, prepare, serve and settle orders.</p></div>
      </header>
      {workspace.station && hasPermission(user, 'cash.open') && !dirty && !addition && (
        <a className="btn-secondary inline-flex" href="/shift">My restaurant shift</a>
      )}
      <WorkspacePicker workspace={workspace} locked={dirty || Boolean(addition)} />
      {workspace.unit && <div className={`grid gap-5 ${canCreate ? 'xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]' : ''}`}>
        {canCreate && <OrderComposer key={`${workspace.unit}:${addition?.id || 'new'}`} branch={workspace.branch} unit={workspace.unit}
          revision={revision} addition={addition}
          onCloseAddition={() => { setAddition(null); setDirty(false); refresh(); }}
          onDirty={setDirty} onCreated={(order) => {
            if (addition) {
              toast.success(order.status === 'OPEN' ? 'Items added to the draft.' : 'Items added. Check the kitchen and order status.');
              setAddition(null); setDirty(false);
            } else {
              setNewOrderKey(order.id || order.order_number);
              toast.success(`Order ${order.order_number} saved. Send it from the order list.`);
            }
            refresh();
          }} />}
        <OrderQueue key={`${workspace.unit}:${newOrderKey}`} unit={workspace.unit} user={user} revision={revision} refresh={refresh}
          composerLocked={dirty || Boolean(addition)} adding={Boolean(addition)} onAddItems={setAddition} />
      </div>}
    </div>
  );
}
