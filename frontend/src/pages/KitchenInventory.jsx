import React, { useState } from 'react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { hasPermission } from '../lib/restaurantAccess';
import { OrderPager, useRestaurantFeed, useRestaurantWorkspace, WorkspacePicker } from '../components/restaurant/RestaurantWorkspace';
import { Menu } from './RestaurantSetup';

export default function KitchenInventory({ user, tab, busy, onBusy }) {
  const workspace = useRestaurantWorkspace(user, true);
  const { unit } = workspace;
  return <div className="space-y-4">
    <h1 className="text-2xl font-bold">{tab}</h1>
    <WorkspacePicker workspace={workspace} locked={busy} />
    {unit && (tab === 'Restaurant menu'
      ? <Menu user={user} unit={unit} key={unit} onBusy={onBusy} />
      : <Balances unit={unit} key={unit} busy={busy} onBusy={onBusy} canMove={hasPermission(user, 'inventory.transfer')} />)}
  </div>;
}

function Balances({ unit, busy, onBusy, canMove }) {
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [revision, refresh] = useState(0);
  const [chosen, select] = useState(null);
  const [error, setError] = useState('');
  const feed = useRestaurantFeed({
    endpoint: '/restaurant-menu/kitchen-stock/?search=' + encodeURIComponent(search.trim()), unit, page, revision,
  });

  async function move(event) {
    event.preventDefault();
    if (busy) return;
    onBusy(true);
    setError('');
    try {
      await api.post('/restaurant-menu/transfer-ingredient/', {
        ...Object.fromEntries(new FormData(event.currentTarget)), business_unit: unit,
        product: chosen.product, expected_kitchen: chosen.kitchen,
      });
      toast.success('Stock transferred.');
      select(null);
    } catch (err) {
      setError(apiError(err, 'Transfer failed. Check current balances.'));
    } finally {
      refresh(n => n + 1);
      onBusy(false);
    }
  }

  return <section className="panel space-y-4 p-5">
    <p className="text-sm text-slate-600">The first transfer reserves this ingredient for this kitchen. From then on, recipes here draw only from its kitchen balance, even when empty. Shared ingredients draw from the store.</p>
    {chosen ? <form onSubmit={move} className="rounded-xl bg-orange-50 p-4">
      <h2 className="mb-3 font-bold">{chosen.name} · Store {chosen.store} · Kitchen {chosen.kitchen} {chosen.unit}</h2>
      <fieldset disabled={busy} className="flex flex-wrap items-center gap-3">
        <select name="direction" aria-label="Direction" className="input">
          <option value="TO_KITCHEN">Store → Kitchen</option>
          {Number(chosen.kitchen) > 0 && <option value="TO_STORE">Kitchen → Store</option>}
        </select>
        <input name="quantity" aria-label="Quantity" type="number" required min="0.001" step="0.001" placeholder={'Quantity in ' + chosen.unit} className="input" />
        <button className="btn-primary">Confirm transfer</button>
        <button className="btn-secondary" type="button" onClick={() => select(null)}>Cancel</button>
      </fieldset>
      {error && <p role="alert" className="mt-2 text-red-700">{error} Close and reopen to refresh the selected balances.</p>}
    </form> : <input className="input w-full" placeholder="Search ingredients" aria-label="Search kitchen stock" value={search}
      onChange={event => { setSearch(event.target.value); setPage(1); }} />}
    {feed.error && <p role="alert">{feed.error}</p>}
    {feed.loading ? <p>Loading stock…</p> : !feed.rows.length && !feed.error && <p>No matching stock. Receive tracked products with inventory units at this branch first.</p>}
    <div className="divide-y divide-slate-200">
      {feed.rows.map(row => <div key={row.product} className="flex flex-wrap items-center gap-4 py-3 text-sm">
        <strong className="min-w-36 flex-1">{row.name}</strong>
        <span>Store {row.store} {row.unit}</span>
        <span className="min-w-36 font-semibold">{row.separate ? 'Kitchen ' + row.kitchen + ' ' + row.unit : 'Shared'}</span>
        {canMove && !chosen && <button className="btn-secondary" onClick={() => { select(row); setError(''); }}>Transfer</button>}
      </div>)}
    </div>
    {!chosen && (feed.count > 24 || page > 1) && <OrderPager count={feed.count} page={page} onChange={setPage} />}
  </section>;
}
