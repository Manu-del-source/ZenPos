import React, { useRef, useState } from 'react';
import { ChefHat, RefreshCw } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { hasPermission } from '../lib/restaurantAccess';
import {
  OrderPager, useRestaurantFeed, useRestaurantWorkspace, WorkspacePicker,
} from '../components/restaurant/RestaurantWorkspace';

const URL = '/restaurant-orders/';

function KitchenBoard({ unit, user }) {
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState('');
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState('');
  const working = useRef(false);
  const feed = useRestaurantFeed({ endpoint: `${URL}kitchen/`, unit, status: statusFilter, page, revision });
  const refresh = () => setRevision((old) => old + 1);

  async function ready(order, item) {
    const id = order.id;
    if (working.current || feed.error) return;
    working.current = true;
    setBusy(item ? `${order.id}:${item.id}` : id);
    try {
      const payload = order.revision === undefined ? {} : { revision: order.revision };
      // Partial acknowledgement: one line can leave the pass while the rest
      // of the ticket is still cooking.
      await api.post(item ? `${URL}${id}/items/${item.id}/ready/` : `${URL}${id}/ready/`, payload);
      toast.success(item ? `${item.product_name} marked ready.` : 'Order marked ready.');
    } catch (err) {
      toast.error(apiError(err, 'Could not mark ready. Check the queue before retrying.'));
    } finally { working.current = false; setBusy(''); refresh(); }
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-500">{feed.error ? 'Ticket count unavailable' : `${feed.count} active tickets`} · refreshes every 10 seconds</p>
        <div className="flex flex-wrap items-center gap-2">
          <select aria-label="Filter kitchen tickets" className="input !w-auto" value={statusFilter}
            onChange={(event) => { setStatusFilter(event.target.value); setPage(1); }}>
            <option value="">All active tickets</option><option value="SENT">To prepare</option><option value="READY">Ready for service</option>
          </select>
          <button type="button" className="btn-secondary" onClick={refresh}><RefreshCw size={16} /> Refresh</button>
        </div>
      </div>
      {feed.error && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700">Connection problem. Displayed tickets may be stale. {feed.error}</p>}
      {feed.loading && <p className="text-sm text-slate-500">Loading tickets…</p>}
      {!feed.error && !feed.loading && !feed.rows.length && <div className="panel p-8 text-center text-slate-500">No active kitchen tickets.</div>}
      <div className="grid gap-4 xl:grid-cols-2">
        {[['SENT', 'To prepare'], ['READY', 'Ready for service']].map(([status, label]) => (
          <div key={status} className="space-y-3">
            <h2 className="text-lg font-bold">{label}</h2>
            {feed.rows.filter((order) => order.status === status).map((order) => (
              <article key={order.id} className={`panel space-y-4 border-l-4 p-5 ${status === 'SENT' ? 'border-l-amber-500' : 'border-l-emerald-500'}`}>
                <div className="flex justify-between gap-2">
                  <div><h3 className="text-xl font-bold">{order.table_reference || 'Takeaway'}</h3>
                    <p className="text-xs text-slate-500">{order.order_number}</p></div>
                  <span className="text-xs font-semibold text-slate-500">
                    {order.sent_at ? new Date(order.sent_at).toLocaleTimeString('en-KE', { hour: '2-digit', minute: '2-digit' }) : ''}
                  </span>
                </div>
                <ul className="divide-y divide-slate-200">{order.items.map((item) => (
                  <li key={item.id} className="py-3">
                    <div className="flex flex-wrap items-baseline gap-3"><strong className="text-2xl">{item.quantity}×</strong>
                      <span className="text-lg font-semibold">{item.product_name}</span>
                      {item.addition && <span className="rounded bg-slate-100 px-2 py-1 text-xs font-semibold">Additional item</span>}
                      {item.preparation_status && item.preparation_status !== order.status &&
                        <span className="rounded bg-emerald-50 px-2 py-1 text-xs font-semibold text-emerald-700">
                          {item.preparation_status === 'READY' ? 'Ready' : item.preparation_status === 'SERVED' ? 'Served' : item.preparation_status}
                        </span>}</div>
                    {item.notes && <p className="mt-1 rounded-md bg-amber-50 p-2 font-semibold text-amber-800">{item.notes}</p>}
                    {item.preparation_status === 'SENT' && hasPermission(user, 'restaurant.kitchen.ready') &&
                      <button type="button" className="btn-secondary mt-2 w-full"
                        aria-label={`Mark ${item.product_name} ready`}
                        disabled={Boolean(busy) || Boolean(feed.error)}
                        onClick={() => ready(order, item)}>
                        {busy === `${order.id}:${item.id}` ? 'Updating…' : `Mark ${item.product_name} ready`}
                      </button>}
                  </li>
                ))}</ul>
                {status === 'SENT' && hasPermission(user, 'restaurant.kitchen.ready') &&
                  <button type="button" className="btn-primary w-full" disabled={Boolean(busy) || Boolean(feed.error)}
                    onClick={() => ready(order)}>{busy === order.id ? 'Updating…' : 'Mark all ready'}</button>}
              </article>
            ))}
            {!feed.error && !feed.loading && !feed.rows.some((order) => order.status === status) && <p className="text-sm text-slate-500">No tickets on this page.</p>}
          </div>
        ))}
      </div>
      {(feed.count > 24 || page > 1) && <OrderPager count={feed.count} page={page} onChange={setPage} />}
    </section>
  );
}

export default function KitchenDisplay({ user }) {
  const workspace = useRestaurantWorkspace(user);
  return (
    <div className="page-shell space-y-5 p-4 sm:p-6">
      <header className="flex items-center gap-3"><ChefHat size={28} />
        <div><h1 className="page-title">Kitchen display</h1><p className="page-subtitle">Preparation tickets and orders ready to serve.</p></div>
      </header>
      <WorkspacePicker workspace={workspace} />
      {workspace.unit && <KitchenBoard key={workspace.unit} unit={workspace.unit} user={user} />}
    </div>
  );
}
