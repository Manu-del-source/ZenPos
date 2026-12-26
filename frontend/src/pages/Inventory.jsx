import React, { useEffect, useRef, useState } from 'react';
import api, { apiError } from '../services/api';
import toast from 'react-hot-toast';
import CatalogueTools from './CatalogueTools';
import { Package, Plus, Pencil, Trash2, Search } from 'lucide-react';

const emptyForm = { name: '', sku: '', barcode: '', price: '', cost_price: '', stock_level: '', unit: '', low_stock_threshold: 10, track_inventory: true, is_active: true, sale_by_weight: false, weighted_barcode_code: '' };

import { restaurantEnabled, hasPermission } from '../lib/restaurantAccess';
import KitchenInventory from './KitchenInventory';

function Inventory({ user = {} }) {
  const [tab, setTab] = useState('Products');
  const [busy, setBusy] = useState(false);
  const tabs = ['Products'];
  if (restaurantEnabled(user) && hasPermission(user, 'products.view')) {
    if (hasPermission(user, 'inventory.view')) tabs.push('Kitchen stock');
    if (hasPermission(user, 'restaurant.setup.manage')) tabs.push('Restaurant menu');
  }
  const active = tabs.includes(tab) ? tab : tabs[0];
  return <>
    {tabs.length > 1 && <nav aria-label="Inventory sections" className="mb-5 flex flex-wrap gap-2">
      {tabs.map(label => <button key={label} disabled={busy} aria-pressed={active === label}
        className={active === label ? 'btn-primary' : 'btn-secondary'} onClick={() => setTab(label)}>{label}</button>)}
    </nav>}
    {active === 'Products' ? <Catalogue user={user} /> :
      <KitchenInventory user={user} tab={active} busy={busy} onBusy={setBusy} />}
  </>;
}

const Catalogue = ({ user = {} }) => {
  const permissions = Array.isArray(user.permissions) ? user.permissions : [];
  const isPlatformAdmin = Boolean(user.is_superuser);
  const canCreateProducts = isPlatformAdmin || permissions.includes('products.create');
  const canUpdateProducts = isPlatformAdmin || permissions.includes('products.update');
  const canAdjustInventory = isPlatformAdmin || permissions.includes('inventory.adjust');
  const canManageProducts = canCreateProducts || canUpdateProducts;
  const [products, setProducts] = useState([]);
  const productRequest = useRef(0);
  const [loading, setLoading] = useState(true);
  const [searchTerm, setSearchTerm] = useState('');
  const [page, setPage] = useState(1);
  const [pagination, setPagination] = useState({ count: 0, next: null, previous: null });
  const [showModal, setShowModal] = useState(false);
  const [editingProduct, setEditingProduct] = useState(null);
  const [formData, setFormData] = useState(emptyForm);
  const [units, setUnits] = useState([]);
  const [unitError, setUnitError] = useState('');
  const [unitsLoading, setUnitsLoading] = useState(false);
  const [newUnit, setNewUnit] = useState(null);
  const [unitSaving, setUnitSaving] = useState(false);
  const [stockEdited, setStockEdited] = useState(false);
  const [saving, setSaving] = useState(false);
  const selectedUnitAllowsFraction = Boolean(units.find((row) => row.id === formData.unit)?.allows_fraction);

  useEffect(() => {
    if (!showModal) return undefined;
    let cancelled = false;
    setUnitsLoading(true); setUnitError(''); setUnits([]);
    async function loadUnits() {
      try {
        const rows = [];
        let page = 1;
        let more = true;
        while (more && !cancelled) {
          const { data } = await api.get('/units/', { params: { page, page_size: 100 } });
          rows.push(...(Array.isArray(data) ? data : (data.results || [])));
          more = Boolean(data?.next);
          page += 1;
        }
        if (!cancelled) setUnits(rows);
      } catch (err) {
        if (!cancelled) setUnitError(apiError(err, 'Could not load stock units.'));
      } finally { if (!cancelled) setUnitsLoading(false); }
    }
    loadUnits();
    return () => { cancelled = true; };
  }, [showModal]);

  async function saveUnit() {
    if (unitSaving || !newUnit?.name.trim() || !newUnit?.abbreviation.trim()) return;
    setUnitSaving(true); setUnitError('');
    try {
      const { data } = await api.post('/units/', {
        name: newUnit.name.trim(), abbreviation: newUnit.abbreviation.trim(),
        allows_fraction: newUnit.allows_fraction,
      });
      setUnits((prev) => [...prev.filter((row) => row.id !== data.id), data]);
      setFormData((prev) => ({ ...prev, unit: data.id }));
      setNewUnit(null);
    } catch (err) { setUnitError(apiError(err, 'Could not create stock unit.')); }
    finally { setUnitSaving(false); }
  }

  const [loadError, setLoadError] = useState('');
  const fetchProducts = async () => {
    const requestId = ++productRequest.current;
    setLoadError('');
    setProducts([]);
    setLoading(true);
    try {
      const { data } = await api.get('/products/', { params: { search: searchTerm, page, page_size: 50 } });
      if (requestId !== productRequest.current) return;
      setProducts(Array.isArray(data) ? data : (data.results || []));
      setPagination(Array.isArray(data) ? { count: data.length } : data);
    } catch (err) {
      if (requestId === productRequest.current) {
        setPagination({ count: 0 });
        setLoadError(apiError(err, 'Failed to load products'));
      }
    } finally { if (requestId === productRequest.current) setLoading(false); }
  };

  useEffect(() => { fetchProducts(); return () => { productRequest.current += 1; }; }, [searchTerm, page]);

  const handleOpenModal = (product = null) => {
    setEditingProduct(product);
    setNewUnit(null); setStockEdited(false);
    setFormData(product ? {
      barcode: product.barcodes?.find((code) => code.is_primary)?.barcode || '',
      name: product.name || '', sku: product.sku || '', price: product.price || '',
      cost_price: product.cost_price || '', stock_level: product.stock_level || 0,
      unit: product.unit || '',
      low_stock_threshold: product.low_stock_threshold ?? 10,
      track_inventory: product.track_inventory ?? true, is_active: product.is_active ?? true,
      sale_by_weight: product.sale_by_weight ?? false,
      weighted_barcode_code: product.weighted_barcode_code || '',
    } : { ...emptyForm });
    setShowModal(true);
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (saving || unitSaving || newUnit) return;
    setSaving(true);
    try {
      const payload = {
        name: formData.name.trim(), sku: formData.sku.trim(), barcode: formData.barcode.trim(),
        price: Number(formData.price), cost_price: Number(formData.cost_price),
        low_stock_threshold: Number(formData.low_stock_threshold),
        track_inventory: formData.track_inventory, is_active: formData.is_active,
        sale_by_weight: formData.sale_by_weight,
        weighted_barcode_code: formData.weighted_barcode_code.trim(),
        unit: formData.unit || null,
      };
      if (!payload.name || payload.price <= 0 || payload.cost_price < 0) {
        return toast.error('Enter a name, valid selling price and cost price.');
      }

      let product;
      if (editingProduct) {
        ({ data: product } = await api.patch('/products/' + editingProduct.id + '/', payload));
      } else {
        ({ data: product } = await api.post('/products/', payload));
      }

      const desiredStock = Number(formData.stock_level);
      const currentStock = Number(product.stock_level || 0);
      if (canAdjustInventory && stockEdited && desiredStock !== currentStock) {
        await api.post('/adjustments/', {
          product: product.id, quantity: desiredStock - currentStock,
          type: 'ADJUST', notes: editingProduct ? 'Inventory opening balance update' : 'Opening stock',
        });
      }

      toast.success(editingProduct ? 'Product updated' : 'Product created');
      setShowModal(false);
      if (page !== 1 && !editingProduct) setPage(1); else await fetchProducts();
    } catch (err) {
      const data = err.response?.data;
      const detail = data?.detail || (data && Object.values(data).flat().find(v => typeof v === 'string'));
      toast.error(detail || 'Operation failed. Check organization and permissions.');
    } finally { setSaving(false); }
  };

  const handleDelete = async (id) => {
    if (!window.confirm('Delete this product?')) return;
    try {
      await api.delete('/products/' + id + '/');
      toast.success('Product archived');
      if (products.length === 1 && page > 1) setPage(page - 1); else fetchProducts();
    } catch (err) { toast.error(err.response?.data?.detail || 'Delete failed'); }
  };

  return (
    <div className="zen-inventory-page mx-auto min-h-screen max-w-7xl p-4 text-[#171715] sm:p-6 lg:p-8">
      <div className="flex justify-between items-center mb-8">
        <div><h1 className="text-3xl font-black tracking-tight">Inventory</h1>
          <p className="text-slate-500 text-sm">{canManageProducts ? 'Manage products, pricing and stock levels.' : 'View product names, selling prices and available stock.'}</p></div>
        <div className="flex items-center gap-2 flex-wrap">
          <a href="/scan-workspace?tab=lookup" className="btn-secondary flex items-center">Scan workspace</a>
          {canCreateProducts && <button onClick={() => handleOpenModal()} className="btn-primary flex items-center">
            <Plus size={18} className="mr-2" /> Add product
          </button>}
        </div>
      </div>
      <CatalogueTools user={user} canCreate={canCreateProducts} canUpdate={canUpdateProducts}
        onImported={() => { if (page !== 1) setPage(1); else fetchProducts(); }} />
      <div className="mb-6 relative"><Search className="absolute left-4 top-1/2 -translate-y-1/2 text-slate-500" size={20} />
        <input className="w-full rounded-xl border border-[#E4DED3] bg-white p-4 pl-12 text-[#171715] outline-none transition focus:border-[#FF5938]"
          placeholder="Search product name or SKU..." value={searchTerm} onChange={(e) => { setPage(1); setSearchTerm(e.target.value); }} /></div>

      <div className="overflow-hidden rounded-2xl border border-[#E4DED3] bg-white shadow-sm">
        <div className="overflow-x-auto"><table className="w-full min-w-[680px] text-left"><thead className="bg-[#F1EDE4]"><tr className="text-slate-700 text-[10px] font-black uppercase tracking-[0.2em]">
          <th className="p-5">Product Details</th><th className="p-5 text-right">Unit Price</th><th className="p-5 text-right">Stock</th>{canManageProducts && <th className="p-5 text-center">Manage</th>}
        </tr></thead><tbody className="divide-y divide-slate-800">
          {products.map((p) => <tr key={p.id} className="group border-t border-[#EEE9DF] transition-colors hover:bg-[#FFFCF7]">
            <td className="p-5"><div className="font-bold text-[#171715] group-hover:text-blue-600">{p.name}</div><div className="text-[10px] text-slate-500 font-mono mt-1 uppercase tracking-wider">{p.sku || 'NO SKU'}</div></td>
            <td className="p-5 text-right font-black text-[#171715]">KES {Number(p.price).toLocaleString()}{p.unit_abbreviation ? <span className="ml-1 text-xs font-medium text-slate-500">/ {p.unit_abbreviation}</span> : null}</td>
            <td className="p-5 text-right"><span className={`inline-flex rounded-full border px-3 py-1 text-[10px] font-bold uppercase tracking-wider ${Number(p.stock_level || 0) <= Number(p.low_stock_threshold || 0) ? "border-amber-200 bg-amber-50 text-amber-700" : "border-emerald-200 bg-emerald-50 text-emerald-700"}`}>{p.stock_level} {p.unit_abbreviation || 'units'}</span></td>
            {canManageProducts && <td className="p-5 text-center"><div className="flex justify-center space-x-2">
              {canUpdateProducts && <button onClick={() => handleOpenModal(p)} aria-label={`Edit ${p.name}`} className="rounded-lg border border-[#E4DED3] bg-white p-2 text-[#756F66] transition hover:border-[#FF5938] hover:text-[#171715]"><Pencil size={16} /></button>}
              {canUpdateProducts && <button onClick={() => handleDelete(p.id)} aria-label={`Archive ${p.name}`} className="rounded-lg border border-[#E4DED3] bg-white p-2 text-[#756F66] transition hover:border-red-200 hover:text-red-600"><Trash2 size={16} /></button>}
            </div></td>}
          </tr>)}
        </tbody></table></div>
        {loading && <p role="status" className="p-4">Loading products…</p>}
        {loadError && <p role="alert" className="p-4 text-red-700">{loadError} <button type="button" className="btn-secondary" onClick={fetchProducts}>Retry</button></p>}
        {products.length === 0 && !loading && !loadError && <div className="p-20 text-center flex flex-col items-center"><Package size={64} className="text-slate-800 mb-4" /><p className="text-slate-500 font-bold uppercase tracking-widest text-sm">{searchTerm ? 'No matching products' : 'No products on this page'}</p></div>}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t p-4 text-sm">
          <button className="btn-secondary" disabled={loading || !pagination.previous} onClick={() => setPage(page - 1)}>Previous products</button>
          <span>Page {page} · {pagination.count || 0} products</span>
          <button className="btn-secondary" disabled={loading || !pagination.next} onClick={() => setPage(page + 1)}>Next products</button>
        </div>
      </div>

      {showModal && <div className="fixed inset-0 z-[100] flex items-center justify-center overflow-y-auto bg-black/50 p-4 backdrop-blur-sm"><div className="my-auto w-full max-w-lg rounded-2xl border border-[#E4DED3] bg-[#F7F4ED] p-5 shadow-2xl sm:p-8">
        <h3 className="text-2xl font-black mb-8 text-white tracking-tighter uppercase italic">{editingProduct ? 'Update Stock Item' : 'New Inventory Record'}</h3>
        <form onSubmit={handleSubmit} className="space-y-5">
          {[
            ['name','Part Name','text'], ['sku','SKU','text'], ['barcode','Primary barcode','text'], ['price','Selling Price','number'],
            ...(canUpdateProducts || canCreateProducts ? [['cost_price','Cost Price','number']] : []),
            ...(canAdjustInventory ? [['stock_level','Opening Stock','number'], ['low_stock_threshold','Low Stock Alert','number']] : []),
          ].map(([key,label,type]) => <div key={key}><label className="block text-[10px] font-black text-slate-500 uppercase tracking-widest mb-2">{label}</label>
            <input aria-label={label} required={['name','price','cost_price'].includes(key)} type={type} min={type === 'number' ? '0' : undefined}
              step={['price','cost_price'].includes(key) ? '0.01' : undefined} disabled={saving || unitSaving}
              className="w-full rounded-xl border border-[#E4DED3] bg-white p-3.5 text-[#171715] outline-none focus:border-[#FF5938]"
              value={formData[key]} onChange={(e) => {
                if (key === 'stock_level') setStockEdited(true);
                setFormData((prev) => ({ ...prev, [key]: e.target.value }));
              }} /></div>)}
          <div className="space-y-2">
            <label className="block text-xs font-bold text-slate-500">Stock unit
              <select aria-label="Stock unit" className="mt-2 w-full rounded-xl border border-[#E4DED3] bg-white p-3 text-[#171715]"
                value={formData.unit} disabled={unitsLoading || saving || unitSaving || Boolean(newUnit)}
                onChange={(e) => setFormData((prev) => ({ ...prev, unit: e.target.value }))}>
                <option value="">Not specified</option>
                {editingProduct?.unit && !units.some((row) => row.id === editingProduct.unit) &&
                  <option value={editingProduct.unit}>{editingProduct.unit_abbreviation || 'Current unit'}</option>}
                {units.map((row) => <option key={row.id} value={row.id}>{row.name} ({row.abbreviation}){row.allows_fraction ? ' · decimal' : ''}</option>)}
              </select>
            </label>
            <p className="text-xs text-slate-500">Use the unit you receive or count stock in. Assigning a unit does not convert existing stock balances.</p>
            {canCreateProducts && !newUnit && <button type="button" className="btn-secondary" disabled={saving || unitSaving || unitsLoading}
              onClick={() => setNewUnit({ name: '', abbreviation: '', allows_fraction: false })}>Create stock unit</button>}
            {newUnit && <div className="space-y-2 rounded-lg border border-[#E4DED3] p-3">
              <label className="block text-xs font-semibold">Unit name
                <input aria-label="Unit name" className="input mt-1 w-full" maxLength={64} value={newUnit.name} disabled={unitSaving}
                  onChange={(e) => setNewUnit((prev) => ({ ...prev, name: e.target.value }))} placeholder="Kilogram" />
              </label>
              <label className="block text-xs font-semibold">Abbreviation
                <input aria-label="Unit abbreviation" className="input mt-1 w-full" maxLength={16} value={newUnit.abbreviation} disabled={unitSaving}
                  onChange={(e) => setNewUnit((prev) => ({ ...prev, abbreviation: e.target.value }))} placeholder="kg" />
              </label>
              <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={newUnit.allows_fraction} disabled={unitSaving}
                onChange={(e) => setNewUnit((prev) => ({ ...prev, allows_fraction: e.target.checked }))} /> Allow fractional quantities</label>
              <div className="flex gap-2">
                <button type="button" className="btn-primary" disabled={unitSaving || !newUnit.name.trim() || !newUnit.abbreviation.trim()}
                  onClick={saveUnit}>{unitSaving ? 'Saving…' : 'Save unit'}</button>
                <button type="button" className="btn-secondary" disabled={unitSaving} onClick={() => setNewUnit(null)}>Cancel unit</button>
              </div>
            </div>}
            {unitError && <p role="alert" className="text-sm text-red-500">{unitError}</p>}
          </div>
          {selectedUnitAllowsFraction && (canUpdateProducts || canCreateProducts) && <div className="space-y-3 rounded-xl border border-[#E4DED3] bg-white p-4">
            <label className="flex items-center gap-3 text-sm font-semibold text-[#171715]">
              <input type="checkbox" disabled={saving || unitSaving} checked={formData.sale_by_weight}
                onChange={(e) => setFormData((prev) => ({ ...prev, sale_by_weight: e.target.checked }))} />
              Sell by weight and accept scale barcodes
            </label>
            {formData.sale_by_weight && <label className="block text-xs font-bold text-slate-600">
              Scale product code
              <input className="input mt-1 w-full" inputMode="numeric" maxLength={16} value={formData.weighted_barcode_code}
                disabled={saving || unitSaving}
                onChange={(e) => setFormData((prev) => ({ ...prev, weighted_barcode_code: e.target.value.replace(/\D/g, '') }))} />
              <span className="mt-1 block font-normal">Use the product code embedded in the configured scale label format.</span>
            </label>}
          </div>}
          <div className="flex space-x-3 pt-4"><button type="button" disabled={saving || unitSaving} onClick={() => setShowModal(false)} className="flex-1 bg-slate-800 text-slate-400 py-4 rounded-2xl font-bold uppercase">Discard</button>
            <button type="submit" disabled={saving || unitSaving || Boolean(newUnit)} className="flex-1 bg-blue-600 text-white py-4 rounded-2xl font-black uppercase">{saving ? 'Saving…' : 'Save Item'}</button></div>
          {(canUpdateProducts || canCreateProducts) && <label className="flex items-center gap-3 text-sm text-slate-300">
            <input type="checkbox" disabled={saving || unitSaving} checked={formData.track_inventory} onChange={(e) => setFormData((prev) => ({ ...prev, track_inventory: e.target.checked }))} />
            Track inventory for this product
          </label>}
        </form>
      </div></div>}
    </div>
  );
};
export default Inventory;

