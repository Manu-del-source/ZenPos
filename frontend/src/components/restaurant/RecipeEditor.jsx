import React, { useEffect, useRef, useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../../services/api';
import { OrderPager, rowsOf } from './RestaurantWorkspace';

const quantityValid = (quantity) =>
  /^(?:\d{1,9}(?:\.\d{1,3})?|\.\d{1,3})$/.test(quantity) && Number(quantity) > 0;

export default function RecipeEditor({ newUnit, entry, onClose, onSaved, onBusy }) {
  const [draft, setDraft] = useState({ name: '', section: 'Mains', price: '', cost_price: '' });
  const [lines, setLines] = useState(() => (entry.ingredients || []).map((row) => ({
    ...row, quantity: String(row.quantity),
  })));
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [products, setProducts] = useState([]);
  const [count, setCount] = useState(0);
  const [selected, setSelected] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const lock = useRef(false);
  const validDish = entry.product_tracks_stock === false && entry.product_available;
  const valid = lines.every((row) => quantityValid(row.quantity)) && (validDish || !lines.length);

  useEffect(() => {
    let disposed = false;
    setLoading(true); setError(''); setProducts([]);
    const timer = setTimeout(() => {
      api.get('/products/', { params: { search: search.trim(), page, page_size: 24 } })
        .then(({ data }) => {
          if (disposed) return;
          setProducts(rowsOf(data).filter((product) =>
            product.is_active !== false && product.track_inventory === true &&
            product.unit && product.id !== entry.product));
          setCount(data?.count ?? rowsOf(data).length);
        }).catch((err) => { if (!disposed) setError(apiError(err, 'Could not load ingredients.')); })
        .finally(() => { if (!disposed) setLoading(false); });
    }, 200);
    return () => { disposed = true; clearTimeout(timer); };
  }, [search, page, entry.product]);

  const add = () => {
    const product = products.find((row) => row.id === selected);
    if (!product || lines.some((row) => row.ingredient === product.id) || lines.length >= 50) return;
    setLines((prev) => [...prev, {
      ingredient: product.id, ingredient_name: product.name,
      unit_abbreviation: product.unit_abbreviation, quantity: '',
    }]);
    setSelected('');
  };

  async function save(event) {
    event.preventDefault();
    if (lock.current || !valid) return;
    lock.current = true; setSaving(true); setError(''); onBusy(true);
    try {
      const ingredients = lines.map(({ ingredient, quantity }) => ({ ingredient, quantity }));
      if (newUnit) await api.post('/restaurant-menu/add-dish/', { ...draft, business_unit: newUnit, ingredients });
      else await api.patch(`/restaurant-menu/${entry.id}/`, { ingredients });
      toast.success(newUnit ? 'Dish added to the menu.' : 'Recipe saved.');
      onSaved();
    } catch (err) {
      setError(apiError(err, 'Could not save recipe.'));
    } finally { lock.current = false; setSaving(false); onBusy(false); }
  }

  return <form className="panel max-w-3xl space-y-5 p-5" onSubmit={save}>
    <div>
      <h2 className="text-lg font-bold">{newUnit ? 'Create dish' : <>Recipe · {entry.product_name}</>}</h2>
      <p className="text-sm text-slate-500">Enter ingredients for one serving, in each product’s inventory unit. Stock is deducted when the order is sent to the kitchen.</p>
    </div>
    {newUnit && <fieldset disabled={saving} className="grid gap-4 sm:grid-cols-2">
      {Object.entries({ name: 'Dish name', section: 'Menu section', price: 'Selling price', cost_price: 'Cost per serving' }).map(([key, label]) =>
        <label key={key} className="text-sm font-semibold">{label}
          <input required className="input mt-1 w-full" aria-label={label} value={draft[key]}
            {...(key.includes('price') ? { type: 'number', step: '0.01', min: key === 'price' ? '0.01' : '0' } : { maxLength: key === 'section' ? 64 : 255 })}
            onChange={event => setDraft({ ...draft, [key]: event.target.value })} />
        </label>)}
      {!lines.length && <p className="text-sm text-amber-800 sm:col-span-2">Without a recipe this dish will use no stock.</p>}
    </fieldset>}
    {!validDish && <p role="alert" className="rounded-lg bg-amber-100 p-3 text-sm text-amber-900">The dish must be an active catalogue product with stock tracking turned off. Packaged drinks and other stocked items do not need recipes.</p>}
    {validDish && <section className="space-y-3 rounded-xl border border-slate-200 p-4">
      <label className="block text-sm font-semibold">Find an ingredient
        <input aria-label="Search ingredients" className="input mt-1 w-full" value={search} disabled={saving}
          placeholder="Rice, cooking oil, tomatoes…" onChange={(event) => {
            setSearch(event.target.value); setPage(1); setSelected('');
          }} />
      </label>
      <div className="flex items-end gap-2">
        <label className="min-w-0 flex-1 text-sm font-semibold">Stock product
          <select aria-label="Ingredient product" className="input mt-1 w-full" value={selected}
            disabled={saving || loading} onChange={(event) => setSelected(event.target.value)}>
            <option value="">Choose an ingredient</option>
            {products.filter((product) => !lines.some((row) => row.ingredient === product.id))
              .map((product) => <option key={product.id} value={product.id}>{product.name} · {product.unit_abbreviation || 'unit'}</option>)}
          </select>
        </label>
        <button type="button" className="btn-secondary" disabled={!selected || saving || loading || lines.length >= 50}
          onClick={add}><Plus size={16} /> Add ingredient</button>
      </div>
      {!loading && !products.length && <p className="text-xs text-slate-500">No matching stocked products with an inventory unit on this page.</p>}
      {(count > 24 || page > 1) && <OrderPager count={count} page={page} onChange={(value) => { setPage(value); setSelected(''); }} />}
    </section>}
    <section className="space-y-2">
      <h3 className="font-semibold">Ingredients per serving</h3>
      {!lines.length && <p className="text-sm text-slate-500">No recipe configured. Saving an empty recipe removes automatic ingredient deductions for future orders.</p>}
      {lines.map((row) => <div key={row.ingredient} className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-200 p-3">
        <div className="min-w-[120px] flex-1">
          <strong className="text-sm">{row.ingredient_name}</strong>
          <p className="text-xs text-slate-500">{row.unit_abbreviation}</p>
        </div>
        <label className="text-xs font-semibold text-slate-500">Quantity
          <input aria-label={`Quantity of ${row.ingredient_name}`} className="input mt-1 w-28" type="number"
            min="0.001" step="0.001" max="999999999.999" required disabled={saving}
            value={row.quantity} onChange={(event) => setLines((prev) => prev.map((line) =>
              line.ingredient === row.ingredient ? { ...line, quantity: event.target.value } : line))} />
        </label>
        <button type="button" className="btn-secondary text-red-500" aria-label={`Remove ${row.ingredient_name}`}
          disabled={saving} onClick={() => setLines((prev) => prev.filter((line) => line.ingredient !== row.ingredient))}>
          <Trash2 size={16} />
        </button>
      </div>)}
    </section>
    <p className="text-xs text-slate-500">Use actual branch inventory balances. Reversing or refunding a prepared meal does not automatically restore ingredients.</p>
    {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
    <div className="flex gap-2">
      <button type="submit" className="btn-primary" disabled={saving || !valid}>{saving ? 'Saving…' : newUnit ? 'Publish dish' : 'Save recipe'}</button>
      <button type="button" className="btn-secondary" disabled={saving} onClick={onClose}>Cancel</button>
    </div>
  </form>;
}
