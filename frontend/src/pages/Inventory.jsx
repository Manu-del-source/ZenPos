import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import api, { apiError } from '../services/api';
import toast from 'react-hot-toast';
import { lookupProduct } from '../services/productIntelApi';
import CatalogueTools from './CatalogueTools';
import { MapPin, Package, Plus, Pencil, Trash2, ScanLine, Search, Upload, X } from 'lucide-react';

const emptyForm = { name: '', sku: '', barcode: '', product_type: '', category: '', brand: '', tax_rate: '', price: '', cost_price: '', stock_level: '', unit: '', low_stock_threshold: 10, track_inventory: true, is_active: true, sale_by_weight: false, weighted_barcode_code: '' };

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

/** A stable idempotency reference for one opening-stock attempt.
 *
 * Retrying a submission reuses the reference the modal was opened with, so a
 * lost response cannot leave the same balance recorded twice on the server.
 */
const newReference = () => (
  globalThis.crypto?.randomUUID?.()
    ? `opening-${globalThis.crypto.randomUUID()}`
    : `opening-${Date.now()}-${Math.random().toString(16).slice(2)}`
);

const defaultSpecifications = () => [
  { name: 'Pages', value: '' }, { name: 'Size', value: '' },
  { name: 'Variant', value: '' }, { name: 'Pack size', value: '' },
];
const renderDialog = (node) => typeof document !== 'undefined' && document.body ? createPortal(node, document.body) : node;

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
  const [specRows, setSpecRows] = useState(defaultSpecifications);
  const [masters, setMasters] = useState({ category: [], brand: [], tax_rate: [] });
  const [masterError, setMasterError] = useState('');
  const [importRequest, setImportRequest] = useState(0);
  const importArea = useRef(null);

  useEffect(() => {
    if (!showModal) return undefined;
    let live = true;
    setMasterError('');
    async function loadAll(path) {
      const rows = [];
      let page = 1, more = true;
      while (more && live) {
        const { data } = await api.get(path, { params: { page, page_size: 100 } });
        rows.push(...(Array.isArray(data) ? data : data?.results || []));
        more = Boolean(data?.next);
        page += 1;
      }
      return rows;
    }
    Promise.allSettled(['/categories/', '/brands/', '/tax-rates/'].map(loadAll)).then(results => {
      if (!live) return;
      setMasters(Object.fromEntries(['category','brand','tax_rate'].map((key, i) =>
        [key, results[i].status === 'fulfilled' ? results[i].value : []])));
      if (results.some(row => row.status === 'rejected')) setMasterError('Some catalogue options could not be loaded. Existing selections will be preserved.');
    });
    return () => { live = false; };
  }, [showModal]);
  const [units, setUnits] = useState([]);
  const [unitError, setUnitError] = useState('');
  const [unitsLoading, setUnitsLoading] = useState(false);
  const [newUnit, setNewUnit] = useState(null);
  const [unitSaving, setUnitSaving] = useState(false);
  const [stockEdited, setStockEdited] = useState(false);
  const [saving, setSaving] = useState(false);

  // Branch context: opening stock always belongs to a branch. A one-branch
  // employee never has to choose; a multi-branch one is asked, once, here.
  const allowedBranchIds = Array.isArray(user.branch_ids) ? user.branch_ids : [];
  const branchKey = allowedBranchIds.join(',');
  const [branches, setBranches] = useState([]);
  const [stockBranch, setStockBranch] = useState('');
  const [branchError, setBranchError] = useState('');
  const openingReference = useRef(newReference());

  // Scan-to-inventory: resolve a barcode, then either register the product
  // with its opening stock or record an authorised stock addition.
  const [registrationCode, setRegistrationCode] = useState('');
  const [scanCode, setScanCode] = useState('');
  const [scanBusy, setScanBusy] = useState(false);
  const [scanResult, setScanResult] = useState(null);
  const [addQuantity, setAddQuantity] = useState('');
  const [addReason, setAddReason] = useState('');
  const [addBusy, setAddBusy] = useState(false);

  const selectedUnitAllowsFraction = Boolean(units.find((row) => row.id === formData.unit)?.allows_fraction);
  const stockBranchName = branches.find((row) => row.id === stockBranch)?.name || '';

  useEffect(() => {
    let cancelled = false;
    setBranchError('');
    async function loadBranches() {
      try {
        const rows = [];
        let nextPage = 1;
        let more = true;
        while (more && !cancelled) {
          const { data } = await api.get('/branches/', { params: { page: nextPage, page_size: 100 } });
          rows.push(...(Array.isArray(data) ? data : (data.results || [])));
          more = Boolean(data?.next);
          nextPage += 1;
        }
        const options = rows.filter((row) => (
          (row.is_active !== false) && (!allowedBranchIds.length || allowedBranchIds.includes(row.id))
        ));
        if (cancelled) return;
        setBranches(options);
        // Exactly one assigned branch is selected automatically. More than one
        // is a deliberate choice, so no branch is silently assumed.
        setStockBranch((current) => (
          options.some((row) => row.id === current) ? current : (options.length === 1 ? options[0].id : '')
        ));
        if (!options.length) {
          setBranchError('You are not assigned to a branch, so stock cannot be recorded here yet. Ask an administrator to post you to a branch.');
        }
      } catch (err) {
        if (!cancelled) setBranchError(apiError(err, 'Could not load your assigned branches.'));
      }
    }
    loadBranches();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [branchKey]);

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

  const handleOpenModal = (product = null, prefill = {}) => {
    setRegistrationCode(prefill.barcode || '');
    setEditingProduct(product);
    setNewUnit(null); setStockEdited(false);
    setSpecRows(product && Object.keys(product.specifications || {}).length ? Object.entries(product.specifications).map(([name, value]) => ({ name, value })) : defaultSpecifications());
    openingReference.current = newReference();
    setFormData(product ? {
      barcode: product.barcodes?.find((code) => code.is_primary)?.barcode || '',
      name: product.name || '', sku: product.sku || '', price: product.price || '',
      cost_price: product.cost_price || '', stock_level: product.stock_level || 0,
      unit: product.unit || '', product_type: product.product_type || '',
      category: product.category || '', brand: product.brand || '', tax_rate: product.tax_rate || '',
      low_stock_threshold: product.low_stock_threshold ?? 10,
      track_inventory: product.track_inventory ?? true, is_active: product.is_active ?? true,
      sale_by_weight: product.sale_by_weight ?? false,
      weighted_barcode_code: product.weighted_barcode_code || '',
    } : { ...emptyForm, ...prefill });
    setShowModal(true);
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (saving || unitSaving || newUnit) return;
    setSaving(true);
    try {
      const specifications = {};
      const seen = new Set();
      for (const row of specRows) {
        const name = row.name.trim(), value = row.value.trim();
        if (!value) continue;
        if (!name || seen.has(name.toLowerCase())) return toast.error('Give each specification a unique name.');
        if (name.toLowerCase() === 'pages' && (!/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 100000)) {
          return toast.error('Pages must be a whole number between 1 and 100000.');
        }
        seen.add(name.toLowerCase());
        Object.defineProperty(specifications, name, { value, enumerable: true });
      }
      const payload = {
        name: formData.name.trim(), sku: formData.sku.trim(), barcode: registrationCode || formData.barcode.trim(),
        price: Number(formData.price), cost_price: Number(formData.cost_price),
        low_stock_threshold: Number(formData.low_stock_threshold),
        track_inventory: formData.track_inventory, is_active: formData.is_active,
        sale_by_weight: formData.sale_by_weight,
        weighted_barcode_code: formData.weighted_barcode_code.trim(),
        unit: formData.unit || null,
        product_type: formData.product_type.trim(), specifications,
        category: formData.category || null, brand: formData.brand || null, tax_rate: formData.tax_rate || null,
      };
      if (!payload.name || payload.price <= 0 || payload.cost_price < 0) {
        return toast.error('Enter a name, valid selling price and cost price.');
      }

      let product;
      if (editingProduct) {
        ({ data: product } = await api.patch('/products/' + editingProduct.id + '/', payload));
      } else {
        const openingStock = canAdjustInventory && stockEdited ? Number(formData.stock_level) : 0;
        if (openingStock > 0) {
          if (!stockBranch) {
            return toast.error('Choose the branch that receives this opening stock.');
          }
          // Product and opening balance are written by the server in one
          // transaction, keyed by opening_stock_reference so a retry cannot
          // add the same stock twice.
          payload.opening_stock = openingStock;
          payload.opening_stock_branch = stockBranch;
          payload.opening_stock_reason = 'Opening stock';
          payload.opening_stock_reference = openingReference.current;
        }
        ({ data: product } = await api.post('/products/', payload));
      }

      toast.success(editingProduct ? 'Product updated' : (payload.opening_stock ? 'Product and opening stock recorded' : 'Product created'));
      if (registrationCode) { setScanCode(''); setScanResult(null); }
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

  const handleScan = async (event) => {
    event?.preventDefault?.();
    const code = scanCode.trim();
    if (!code || scanBusy || addBusy) return;
    setScanBusy(true); setScanResult(null); setAddQuantity(''); setAddReason('');
    try {
      const { data } = await api.get('/products/search/', {
        params: { barcode: code, ...(stockBranch ? { branch: stockBranch } : {}) },
      });
      setScanResult({ product: data, barcode: code });
    } catch (err) {
      if (err.response?.status === 404) setScanResult({ missing: code });
      else toast.error(apiError(err, 'Could not look up that barcode.'));
    } finally { setScanBusy(false); }
  };

  const registerScannedProduct = async (useLookup) => {
    const code = scanResult?.missing;
    if (!code || scanBusy || !canCreateProducts) return;
    if (!useLookup) {
      handleOpenModal(null, { barcode: code });
      return;
    }
    setScanBusy(true);
    try {
      const { data } = await lookupProduct({ barcode: code, barcode_format: '', branch: stockBranch || null });
      if (data.status === 'existing') {
        // Recheck the local record for branch-specific stock before receiving.
        await handleScan();
        return;
      }
      if (data.status !== 'new') {
        toast.error('Could not confirm this barcode. Scan again.');
        return;
      }
      const name = data.suggestion?.name || '';
      if (!name) toast('No product name found. Enter the details manually.');
      handleOpenModal(null, { barcode: code, name });
    } catch (err) {
      toast.error(apiError(err, 'Lookup failed. Retry or enter details manually.'));
    } finally { setScanBusy(false); }
  };

  const recordScannedStock = async () => {
    if (!scanResult?.product || addBusy) return;
    if (!stockBranch) return toast.error('Choose the branch whose stock is changing.');
    const quantity = Number(addQuantity);
    if (!Number.isFinite(quantity) || quantity <= 0) {
      return toast.error('Enter the quantity received.');
    }
    setAddBusy(true);
    try {
      await api.post('/adjustments/', {
        product: scanResult.product.id,
        branch: stockBranch,
        quantity,
        type: 'RESTOCK',
        notes: addReason.trim() || 'Scan-to-inventory stock addition',
        idempotency_key: newReference(),
      });
      toast.success(`${quantity} added to ${scanResult.product.name} at ${stockBranchName || 'the selected branch'}.`);
      setScanResult(null); setScanCode(''); setAddQuantity(''); setAddReason('');
      await fetchProducts();
    } catch (err) {
      toast.error(apiError(err, 'Could not record that stock.'));
    } finally { setAddBusy(false); }
  };

  return (
    <div className="zen-inventory-page mx-auto min-h-screen max-w-7xl p-4 text-[#171715] sm:p-6 lg:p-8">
      <div className="flex justify-between items-center mb-8">
        <div><h1 className="text-3xl font-black tracking-tight">Inventory</h1>
          <p className="text-slate-500 text-sm">{canManageProducts ? 'Manage products, pricing and stock levels.' : 'View product names, selling prices and available stock.'}</p></div>
        <div className="flex items-center gap-2 flex-wrap">
          <a href="/scan-workspace?tab=lookup" className="btn-secondary flex items-center">Scan workspace</a>
          {canCreateProducts && <button className="btn-secondary flex items-center gap-2" onClick={() => {
            setImportRequest(value => value + 1);
            importArea.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
          }}><Upload size={17}/> Import products</button>}
          {canCreateProducts && <button disabled={scanBusy} onClick={() => handleOpenModal()} className="btn-primary flex items-center">
            <Plus size={18} className="mr-2" /> Add product
          </button>}
        </div>
      </div>

      <section aria-label="Scan to inventory" className="mb-6 rounded-2xl border border-[#E4DED3] bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-black uppercase tracking-wider"><ScanLine size={16} /> Scan to inventory</h2>
            <p className="mt-1 text-xs text-slate-500">
              Scan or type a barcode and press Enter. For new items, type the details or look them up.
              Stock added after registration is recorded with Goods Receiving or an authorised stock adjustment.
            </p>
          </div>
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-600">
            <MapPin size={14} />
            {stockBranchName ? `Recording at ${stockBranchName}` : 'Choose a branch below'}
          </div>
        </div>
        {branches.length > 1 && <label className="mt-3 block text-xs font-bold text-slate-600">
          Stock branch
          <select aria-label="Stock branch" disabled={scanBusy || addBusy} className="input mt-1 w-full" value={stockBranch}
            onChange={(e) => { setStockBranch(e.target.value); setScanResult(null); }}>
            <option value="">Choose the branch</option>
            {branches.map((row) => <option key={row.id} value={row.id}>{row.name} ({row.code})</option>)}
          </select>
        </label>}
        {/* Not a <form>: the product modal owns the page's form, and a nested
            form would make Enter ambiguous. Enter in the scan box is handled here. */}
        <div className="mt-3 flex flex-wrap gap-2">
          <input aria-label="Scan barcode" disabled={scanBusy || addBusy} className="input min-w-[220px] flex-1" value={scanCode}
            placeholder="Scan or type a barcode"
            onChange={(e) => { setScanCode(e.target.value); setScanResult(null); }}
            onKeyDown={(e) => { if (e.key === 'Enter') handleScan(e); }} />
          <button type="button" className="btn-primary" disabled={scanBusy || addBusy || !scanCode.trim()} onClick={handleScan}>
            {scanBusy ? 'Looking up…' : 'Scan'}
          </button>
        </div>
        {scanResult?.missing && <div role="status" className="mt-3 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm">
          <p className="font-bold">Not in the catalogue: {scanResult.missing}</p>
          {canCreateProducts && <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" className="btn-primary" disabled={scanBusy} onClick={() => registerScannedProduct(false)}>
              Enter details manually
            </button>
            <button type="button" className="btn-secondary" disabled={scanBusy} onClick={() => registerScannedProduct(true)}>
              Look up product details
            </button>
          </div>}
        </div>}
        {scanResult?.product && <div role="status" className="mt-3 rounded-xl border border-[#E4DED3] p-3 text-sm">
          <p className="font-bold">{scanResult.product.name} · {scanResult.barcode}</p>
          <p className="mt-1 text-slate-600">
            {scanResult.product.stock_level} {scanResult.product.unit_abbreviation || 'units'} on hand
            {stockBranchName ? ` · ${stockBranchName}` : ''}
          </p>
          {canAdjustInventory ? <div className="mt-2 flex flex-wrap items-end gap-2">
            <label className="text-xs font-bold text-slate-600">Quantity received
              <input aria-label="Quantity received" type="number" min="0" step="0.001" className="input mt-1 w-32"
                value={addQuantity} disabled={addBusy} onChange={(e) => setAddQuantity(e.target.value)} />
            </label>
            <label className="flex-1 text-xs font-bold text-slate-600">Reason
              <input aria-label="Stock addition reason" className="input mt-1 w-full" value={addReason}
                disabled={addBusy} placeholder="Delivery note, scan-to-inventory…"
                onChange={(e) => setAddReason(e.target.value)} />
            </label>
            <button type="button" className="btn-primary" disabled={addBusy} onClick={recordScannedStock}>
              {addBusy ? 'Recording…' : 'Record stock'}
            </button>
          </div> : <p className="mt-2 text-xs text-slate-500">
            Recording stock here needs the inventory adjust permission at your branch.
          </p>}
        </div>}
        {branchError && <p role="alert" className="mt-3 text-sm text-red-700">{branchError}</p>}
      </section>

      <div ref={importArea}><CatalogueTools user={user} canCreate={canCreateProducts} canUpdate={canUpdateProducts} importRequest={importRequest}
        onImported={() => { if (page !== 1) setPage(1); else fetchProducts(); }} /></div>
      <div className="mb-6 relative"><Search className="absolute left-4 top-1/2 -translate-y-1/2 text-slate-500" size={20} />
        <input className="w-full rounded-xl border border-[#E4DED3] bg-white p-4 pl-12 text-[#171715] outline-none transition focus:border-[#FF5938]"
          placeholder="Search product name or SKU..." value={searchTerm} onChange={(e) => { setPage(1); setSearchTerm(e.target.value); }} /></div>

      <div className="overflow-hidden rounded-2xl border border-[#E4DED3] bg-white shadow-sm">
        <div className="overflow-x-auto"><table className="w-full min-w-[680px] text-left"><thead className="bg-[#F1EDE4]"><tr className="text-slate-700 text-[10px] font-black uppercase tracking-[0.2em]">
          <th className="p-5">Product Details</th><th className="p-5 text-right">Unit Price</th><th className="p-5 text-right">Stock</th>{canManageProducts && <th className="p-5 text-center">Manage</th>}
        </tr></thead><tbody className="divide-y divide-slate-800">
          {products.map((p) => <tr key={p.id} className="group border-t border-[#EEE9DF] transition-colors hover:bg-[#FFFCF7]">
            <td className="p-5"><div className="font-bold text-[#171715] group-hover:text-blue-600">{p.name}</div><div className="text-[10px] text-slate-500 font-mono mt-1 uppercase tracking-wider">{p.sku || 'NO SKU'}</div>{(p.product_type || Object.keys(p.specifications || {}).length > 0) && <div className="mt-1 text-xs text-slate-600">{[p.product_type, ...Object.entries(p.specifications || {}).map(([name,value]) => name + ': ' + value)].filter(Boolean).join(' · ')}</div>}</td>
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

      {showModal && renderDialog(<div className="fixed inset-0 z-[200] flex items-center justify-center bg-black/50 p-3 sm:p-5">
        <form role="dialog" aria-modal="true" aria-labelledby="product-form-title" onSubmit={handleSubmit}
          className="flex max-h-[calc(100dvh-1.5rem)] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-[#E4DED3] bg-[#F7F4ED] text-[#171715] shadow-2xl">
          <header className="flex shrink-0 items-center justify-between gap-4 border-b border-[#E4DED3] bg-white px-5 py-4 sm:px-7">
            <div><h3 id="product-form-title" className="text-2xl font-black">{editingProduct ? 'Edit product' : 'Add product'}</h3>
              <p className="mt-1 text-sm text-slate-600">{registrationCode ? 'Barcode linked to this product. Verify details before saving.' : 'Register an item for checkout and inventory.'}</p></div>
            <button type="button" aria-label="Close product form" className="btn-secondary" disabled={saving || unitSaving} onClick={() => setShowModal(false)}><X size={18}/></button>
          </header>
          <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5 sm:p-7">
          <section className="rounded-xl border border-[#E4DED3] bg-white p-4 sm:p-5">
            <h4 className="mb-4 text-base font-bold">Product identity</h4>
            <div className="grid gap-4 sm:grid-cols-2">
              {[
                ['name','Product name','text'], ['product_type','Product type','text'], ['sku','SKU','text'], ['barcode','Primary barcode','text'],
              ].map(([key,label,type]) => <label key={key} className="block text-xs font-bold text-slate-600">{label}
                <input readOnly={key === 'barcode' && Boolean(registrationCode)} aria-label={label} required={key === 'name'} type={type}
                  maxLength={key === 'name' ? 255 : key === 'product_type' ? 80 : 64}
                  placeholder={key === 'sku' ? 'Auto-generated if left blank' : key === 'product_type' ? 'e.g. Exercise book' : key === 'name' ? 'e.g. Kasuku 48-page exercise book' : undefined}
                  disabled={saving || unitSaving} className="input mt-2 w-full" value={formData[key]}
                  onChange={e => setFormData(prev => ({ ...prev, [key]: e.target.value }))} />
              </label>)}
              {['category','brand','tax_rate'].map(key => <label key={key} className="block text-xs font-bold text-slate-600">
                {{ category:'Category', brand:'Brand', tax_rate:'Tax rate' }[key]}
                <select className="input mt-2 w-full" aria-label={{ category:'Category', brand:'Brand', tax_rate:'Tax rate' }[key]} value={formData[key]} disabled={saving}
                  onChange={e => setFormData(prev => ({ ...prev, [key]: e.target.value }))}>
                  <option value="">Not specified</option>
                  {formData[key] && !masters[key].some(row => row.id === formData[key]) && <option value={formData[key]}>{editingProduct?.[key + '_name'] || 'Current selection'}</option>}
                  {masters[key].map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
                </select>
              </label>)}
            </div>
            <p className="mt-2 text-xs text-slate-500">Leave SKU blank to generate a unique code when saving. A barcode is separate from the SKU.</p>
            {masterError && <p className="mt-2 text-xs text-amber-800" role="status">{masterError}</p>}
          </section>
          <section className="rounded-xl border border-[#E4DED3] bg-white p-4 sm:p-5">
            <h4 className="font-bold">Product specifications</h4>
            <p className="mb-4 text-xs text-slate-500">Enter only attributes that apply, such as pages, ruling, paper size, weight, colour or pack quantity. Different sellable variants should have their own barcodes.</p>
            <div className="grid gap-3 sm:grid-cols-2">
              {specRows.map((row, i) => <div key={i} className="flex items-end gap-2">
                <div className="min-w-0 flex-1"><label className="text-xs font-bold text-slate-600">Specification
                  <input aria-label={'Specification name ' + (i+1)} maxLength={60} className="input mt-1 w-full" value={row.name} disabled={saving}
                    onChange={e => setSpecRows(prev => prev.map((item, j) => j === i ? { ...item, name: e.target.value } : item))}/>
                </label><input aria-label={row.name || 'Specification value ' + (i+1)} maxLength={200} className="input mt-1 w-full"
                  placeholder={row.name === 'Pages' ? '48' : row.name === 'Size' ? 'A4 / 500 ml' : 'Value'} value={row.value} disabled={saving}
                  onChange={e => setSpecRows(prev => prev.map((item, j) => j === i ? { ...item, value: e.target.value } : item))}/></div>
                <button type="button" className="btn-secondary" disabled={saving} aria-label={'Remove specification ' + (i+1)} onClick={() => setSpecRows(prev => prev.filter((_, j) => j !== i))}><X size={15}/></button>
              </div>)}
            </div>
            <button type="button" className="btn-secondary mt-3" disabled={saving || specRows.length >= 20} onClick={() => setSpecRows(prev => [...prev, { name: '', value: '' }])}>Add specification</button>
          </section>
          <section className="rounded-xl border border-[#E4DED3] bg-white p-4 sm:p-5">
            <h4 className="mb-4 font-bold">Pricing and stock</h4>
            <div className="grid gap-4 sm:grid-cols-2">
              {[
                ['price','Selling Price','number'], ['cost_price','Cost Price','number'],
                ...(canAdjustInventory && !editingProduct ? [['stock_level','Opening Stock','number']] : []),
                ['low_stock_threshold','Low Stock Alert','number'],
              ].map(([key,label,type]) => <label key={key} className="block text-xs font-bold text-slate-600">{label}
                <input aria-label={label} required={['price','cost_price'].includes(key)} type={type} min="0"
                  step={['price','cost_price'].includes(key) ? '0.01' : key === 'stock_level' && selectedUnitAllowsFraction ? '0.001' : '1'} disabled={saving || unitSaving}
                  className="input mt-2 w-full" value={formData[key]} onChange={e => {
                    if (key === 'stock_level') setStockEdited(true);
                    setFormData(prev => ({ ...prev, [key]: e.target.value }));
                  }}/></label>)}
            </div>
            {formData.price !== '' && formData.cost_price !== '' && <p className={'mt-3 text-sm font-semibold ' + (Number(formData.price) < Number(formData.cost_price) ? 'text-red-700' : 'text-slate-600')}>
              {Number(formData.price) < Number(formData.cost_price) ? 'Warning: selling below cost. ' : ''}Gross profit per unit: KES {(Number(formData.price)-Number(formData.cost_price)).toFixed(2)}
            </p>}
          </section>

          {canAdjustInventory && !editingProduct && <div className="space-y-2 rounded-xl border border-[#E4DED3] bg-white p-4">
            <label className="block text-[10px] font-black text-slate-500 uppercase tracking-widest">Opening stock branch</label>
            {branches.length > 1 ? <select aria-label="Opening stock branch" className="w-full rounded-xl border border-[#E4DED3] bg-white p-3 text-[#171715]"
              value={stockBranch} onChange={(e) => setStockBranch(e.target.value)}>
              <option value="">Choose the branch receiving this stock</option>
              {branches.map((row) => <option key={row.id} value={row.id}>{row.name} ({row.code})</option>)}
            </select> : branches.length === 1 ? <select aria-label="Opening stock branch" className="w-full rounded-xl border border-[#E4DED3] bg-white p-3 text-[#171715]"
              value={stockBranch} disabled>
              <option value={branches[0].id}>{branches[0].name} ({branches[0].code})</option>
            </select> : <p className="text-sm text-red-700">You are not assigned to a branch, so opening stock cannot be recorded.</p>}
            <p className="text-xs text-slate-500">
              Opening stock is recorded once per product at one branch, with your name and the reason in the stock ledger.
              Add later stock with Goods Receiving or an authorised stock adjustment.
            </p>
          </div>}

          {editingProduct && <p className="rounded-xl border border-[#E4DED3] bg-white p-4 text-xs text-slate-600">
            Stock is not edited here. Add deliveries with Goods Receiving, and correct counts with Stock Counts —
            both record who changed what, where and why.
          </p>}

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
          <div className="flex flex-wrap gap-4 rounded-xl border border-[#E4DED3] bg-white p-4">
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" disabled={saving || unitSaving} checked={formData.track_inventory}
              onChange={e => setFormData(prev => ({ ...prev, track_inventory: e.target.checked }))}/> Track inventory</label>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" disabled={saving || unitSaving} checked={formData.is_active}
              onChange={e => setFormData(prev => ({ ...prev, is_active: e.target.checked }))}/> Active for sale</label>
          </div>
          </div>
          <footer className="flex shrink-0 justify-end gap-3 border-t border-[#E4DED3] bg-white px-5 py-4 sm:px-7">
            <button type="button" disabled={saving || unitSaving} onClick={() => setShowModal(false)} className="btn-secondary">Discard</button>
            <button type="submit" disabled={saving || unitSaving || Boolean(newUnit)} className="btn-primary">{saving ? 'Saving…' : 'Save Item'}</button>
          </footer>
        </form>
      </div>)}
    </div>
  );
};
export default Inventory;
