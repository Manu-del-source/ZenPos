import React, { useEffect, useRef, useState } from 'react';
import { RefreshCw, Utensils } from 'lucide-react';
import toast from 'react-hot-toast';
import StationSetup from '../components/restaurant/StationSetup';
import RecipeEditor from '../components/restaurant/RecipeEditor';
import api, { apiError } from '../services/api';
import {
  money, OrderPager, rowsOf, useRestaurantFeed, useRestaurantWorkspace, WorkspacePicker,
} from '../components/restaurant/RestaurantWorkspace';

const TABLES = '/restaurant-tables/';
const MENU = '/restaurant-menu/';

function Status({ children, color }) {
  return <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${color}`}>{children}</span>;
}

function Tables({ unit, onBusy }) {
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [editing, setEditing] = useState(null);
  const [name, setName] = useState('');
  const [capacity, setCapacity] = useState('');
  const [active, setActive] = useState(true);
  const [saving, setSaving] = useState(false);
  const lock = useRef(false);
  const feed = useRestaurantFeed({ endpoint: TABLES, unit, page, revision });
  const refresh = () => setRevision((value) => value + 1);
  function edit(row = null) {
    setEditing(row);
    setName(row?.name || '');
    setCapacity(row?.capacity ?? '');
    setActive(row?.is_active ?? true);
  }
  async function save(event) {
    event.preventDefault();
    if (lock.current || !name.trim() || !Number.isInteger(Number(capacity)) || Number(capacity) < 1 || Number(capacity) > 200) return;
    lock.current = true; setSaving(true); onBusy(true);
    const data = { name: name.trim(), capacity: Number(capacity), is_active: active };
    try {
      if (editing) await api.patch(`${TABLES}${editing.id}/`, data);
      else await api.post(TABLES, { ...data, business_unit: unit });
      toast.success(editing ? 'Table updated.' : 'Table added.');
      edit(); refresh();
    } catch (error) {
      toast.error(apiError(error, 'Could not save table.')); refresh();
    } finally { lock.current = false; setSaving(false); onBusy(false); }
  }
  return <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,0.75fr)_minmax(0,1.25fr)]">
    <form className="panel space-y-4 p-5" onSubmit={save}>
      <h2 className="text-lg font-bold">{editing ? 'Edit table' : 'Add table'}</h2>
      <label className="block text-sm font-semibold">Table name or number
        <input aria-label="Table name" className="input mt-1 w-full" value={name} required maxLength={40}
          disabled={saving || editing?.occupied} onChange={(event) => setName(event.target.value)} placeholder="Table 1" />
      </label>
      <label className="block text-sm font-semibold">Number of seats
        <input aria-label="Table capacity" className="input mt-1 w-full" type="number" min="1" max="200" step="1"
          required value={capacity} disabled={saving} onChange={(event) => setCapacity(event.target.value)} />
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={active} disabled={saving || editing?.occupied}
          onChange={(event) => setActive(event.target.checked)} /> Available for new orders
      </label>
      {editing?.occupied && <p className="text-sm text-slate-500">Occupied tables cannot be renamed or disabled.</p>}
      <div className="flex gap-2">
        <button type="submit" className="btn-primary flex-1" disabled={saving}>{saving ? 'Saving…' : 'Save table'}</button>
        {editing && <button type="button" className="btn-secondary" disabled={saving} onClick={() => edit()}>Cancel</button>}
      </div>
    </form>
    <section className="panel space-y-4 p-5">
      <div className="flex items-center justify-between"><h2 className="text-lg font-bold">Tables</h2>
        <button type="button" className="btn-secondary" aria-label="Refresh tables" onClick={refresh}><RefreshCw size={16} /></button>
      </div>
      {feed.error && <p role="alert" className="text-sm text-red-500">{feed.error}</p>}
      {feed.loading && <p className="text-sm text-slate-500">Loading tables…</p>}
      {!feed.loading && !feed.rows.length && <p className="text-sm text-slate-500">No tables have been set up yet.</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        {feed.rows.map((row) => <article key={row.id} className="space-y-3 rounded-xl border border-slate-200 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <strong>{row.name}</strong>
            {row.occupied ? <Status color="bg-amber-100 text-amber-800">Occupied</Status> :
              row.is_active ? <Status color="bg-emerald-100 text-emerald-800">Available</Status> :
                <Status color="bg-slate-100 text-slate-600">Inactive</Status>}
          </div>
          <p className="text-sm text-slate-500">{row.capacity ? `${row.capacity} seats` : 'Capacity not set'}</p>
          <button type="button" className="btn-secondary w-full" disabled={saving || Boolean(feed.error)} onClick={() => edit(row)}>Edit table</button>
        </article>)}
      </div>
      {(feed.count > 24 || page > 1) && <OrderPager count={feed.count} page={page} onChange={setPage} />}
    </section>
  </div>;
}

export function Menu({ unit, onBusy, user }) {
  const [query, setQuery] = useState('');
  const [products, setProducts] = useState([]);
  const [productPage, setProductPage] = useState(1);
  const [productCount, setProductCount] = useState(0);
  const [productError, setProductError] = useState('');
  const [product, setProduct] = useState('');
  const [section, setSection] = useState('Menu');
  const [editing, setEditing] = useState(null);
  const [recipeEntry, setRecipeEntry] = useState(null);
  const [enabled, setEnabled] = useState(true);
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);
  const lock = useRef(false);
  const feed = useRestaurantFeed({ endpoint: MENU, unit, page, revision });
  const refresh = () => setRevision((value) => value + 1);

  useEffect(() => {
    if (editing) return undefined;
    let disposed = false;
    setProductError('');
    const timer = setTimeout(() => {
      api.get('/products/', { params: { search: query.trim(), page: productPage, page_size: 24 } })
        .then(({ data }) => {
          if (disposed) return;
          setProducts(rowsOf(data).filter((row) => row.is_active !== false));
          setProductCount(data?.count ?? rowsOf(data).length);
        })
        .catch((error) => { if (!disposed) { setProducts([]); setProductError(apiError(error, 'Could not read the product catalogue.')); } });
    }, 200);
    return () => { disposed = true; clearTimeout(timer); };
  }, [query, productPage, editing]);

  function edit(row = null) {
    setEditing(row);
    setProduct(row?.product || '');
    setSection(row?.section || 'Menu');
    setEnabled(row?.is_active ?? true);
  }
  async function save(event) {
    event.preventDefault();
    if (lock.current || !product || !section.trim() || (editing && enabled && !editing.product_available)) return;
    lock.current = true; setSaving(true); onBusy(true);
    const data = { section: section.trim(), is_active: enabled };
    try {
      if (editing) await api.patch(`${MENU}${editing.id}/`, data);
      else await api.post(MENU, { ...data, business_unit: unit, product });
      toast.success(editing ? 'Menu item updated.' : 'Product added to menu.');
      edit(); refresh();
    } catch (error) { toast.error(apiError(error, 'Could not save menu item.')); refresh(); }
    finally { lock.current = false; setSaving(false); onBusy(false); }
  }
  if (recipeEntry) return <RecipeEditor user={user} department={unit} newUnit={recipeEntry.newUnit} key={recipeEntry.id} entry={recipeEntry} onBusy={onBusy}
    onClose={() => setRecipeEntry(null)} onSaved={() => { setRecipeEntry(null); refresh(); }} />;
  return <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,0.75fr)_minmax(0,1.25fr)]">
    <form className="panel space-y-4 p-5" onSubmit={save}>
      <h2 className="text-lg font-bold">{editing ? 'Edit menu item' : 'Add menu item'}</h2>
      {!editing && user?.permissions?.includes('products.create') && <button type="button" className="btn-primary" disabled={saving}
        onClick={() => setRecipeEntry({ newUnit: unit, product_tracks_stock: false, product_available: true })}>Create dish</button>}
      {editing ? <p className="font-semibold">{editing.product_name}</p> : <>
        <label className="block text-sm font-semibold">Search catalogue
          <input aria-label="Search catalogue" className="input mt-1 w-full" value={query} disabled={saving}
            onChange={(event) => { setQuery(event.target.value); setProductPage(1); setProduct(''); }} placeholder="Product name or SKU" />
        </label>
        <label className="block text-sm font-semibold">Product
          <select aria-label="Menu product" className="input mt-1 w-full" required value={product} disabled={saving || Boolean(productError)}
            onChange={(event) => setProduct(event.target.value)}>
            <option value="">Choose a product</option>
            {products.map((row) => <option key={row.id} value={row.id}>{row.name} · {money(row.price)}</option>)}
          </select>
        </label>
        {productError && <p role="alert" className="text-sm text-red-500">{productError}</p>}
        {(productCount > 24 || productPage > 1) && <OrderPager page={productPage} count={productCount}
          onChange={(value) => { setProductPage(value); setProduct(''); }} />}
      </>}
      <label className="block text-sm font-semibold">Menu section
        <input aria-label="Menu section" className="input mt-1 w-full" required maxLength={64} value={section} disabled={saving}
          onChange={(event) => setSection(event.target.value)} placeholder="Food, Drinks, Desserts" />
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={enabled} disabled={saving || (editing && !editing.product_available && !enabled)}
          onChange={(event) => setEnabled(event.target.checked)} /> Available on menu
      </label>
      {editing && !editing.product_available && <p className="text-sm text-amber-700">This catalogue product is inactive or archived. It cannot be enabled.</p>}
      <p className="text-xs text-slate-500">Prices and tax come from the existing catalogue. Menu assignment does not create additional inventory.</p>
      <div className="flex gap-2">
        <button type="submit" className="btn-primary flex-1" disabled={saving || !product || (editing && enabled && !editing.product_available)}>
          {saving ? 'Saving…' : 'Save menu item'}
        </button>
        {editing && <button type="button" className="btn-secondary" disabled={saving} onClick={() => edit()}>Cancel</button>}
      </div>
    </form>
    <section className="panel space-y-4 p-5">
      <div className="flex items-center justify-between"><h2 className="text-lg font-bold">Department menu</h2>
        <button type="button" className="btn-secondary" aria-label="Refresh menu" onClick={refresh}><RefreshCw size={16} /></button></div>
      {feed.error && <p role="alert" className="text-sm text-red-500">{feed.error}</p>}
      {feed.loading && <p className="text-sm text-slate-500">Loading menu…</p>}
      {!feed.loading && !feed.rows.length && <p className="text-sm text-slate-500">No products assigned. Add food and drinks from the catalogue.</p>}
      {feed.rows.map((row) => <article key={row.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 p-3">
        <div><strong>{row.product_name}</strong><p className="text-xs text-slate-500">{row.section} · {money(row.price)}</p>
          {row.product_tracks_stock === false && <p className="text-xs text-slate-500">
            {row.ingredients?.length ? `${row.ingredients.length} ingredients` : 'No recipe configured'}
          </p>}
        </div>
        <div className="flex items-center gap-2">
          {row.is_active && row.product_available ? <Status color="bg-emerald-100 text-emerald-800">Available</Status> :
            <Status color="bg-slate-100 text-slate-600">Unavailable</Status>}
          <button type="button" className="btn-secondary" disabled={saving || Boolean(feed.error)} onClick={() => edit(row)}>Edit item</button>
          {(row.product_tracks_stock === false || Boolean(row.ingredients?.length)) &&
            <button type="button" className="btn-secondary" disabled={saving || Boolean(feed.error)} onClick={() => setRecipeEntry(row)}>Edit recipe</button>}
        </div>
      </article>)}
      {(feed.count > 24 || page > 1) && <OrderPager count={feed.count} page={page} onChange={setPage} />}
    </section>
  </div>;
}

export default function RestaurantSetup({ user }) {
  const workspace = useRestaurantWorkspace(user, true);
  const [tab, setTab] = useState('tables');
  const [busy, setBusy] = useState(false);
  return <div className="page-shell space-y-5 p-4 sm:p-6">
    <header className="flex items-center gap-3"><Utensils size={28} />
      <div><h1 className="page-title">Restaurant setup</h1><p className="page-subtitle">Set up this computer, tables, menu and recipes.</p></div>
    </header>
    <WorkspacePicker workspace={workspace} locked={busy} />
    <StationSetup key={workspace.unit || workspace.branch} user={user} workspace={workspace} busy={busy} />
    {workspace.unit && <>
      <div className="flex gap-2">
        <button type="button" className={tab === 'tables' ? 'btn-primary' : 'btn-secondary'} disabled={busy} onClick={() => setTab('tables')}>Tables</button>
        <button type="button" className={tab === 'menu' ? 'btn-primary' : 'btn-secondary'} disabled={busy} onClick={() => setTab('menu')}>Menu</button>
      </div>
      {tab === 'tables' ? <Tables key={workspace.unit} unit={workspace.unit} onBusy={setBusy} /> :
        <Menu user={user} key={workspace.unit} unit={workspace.unit} onBusy={setBusy} />}
    </>}
  </div>;
}
