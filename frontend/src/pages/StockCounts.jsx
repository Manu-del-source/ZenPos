import React, { useCallback, useEffect, useState } from 'react';
import { ClipboardCheck, Plus, Printer, RefreshCw, X } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { can } from '../App';
import StockProductPicker from '../components/StockProductPicker';
import StockPrintPreview from '../components/StockPrintPreview';
import { codeFor, eligibleProduct, postedStockCount, quantity, stockCountWorksheet, unitFor, unwrap } from '../lib/stockDocuments';
import '../styles/stock-workbench.css';

const readUser = () => {
  try { return JSON.parse(localStorage.getItem('user') || '{}') || {}; } catch { return {}; }
};
const toLine = product => ({
  product: product.id, name: product.name, sku: product.sku, barcodes: product.barcodes || [],
  unit_abbreviation: product.unit_abbreviation, counted_quantity: '',
});
const NewCountForm = ({ branches, onPosted, onClose, onPrint }) => {
  const [branch, setBranch] = useState('');
  const [lines, setLines] = useState([]);
  const [notes, setNotes] = useState('');
  const [posting, setPosting] = useState(false);
  const [catalogueLoading, setCatalogueLoading] = useState(false);
  const selectedBranch = branches.find(row => row.id === branch);
  const busy = posting || catalogueLoading;
  const addProducts = products => setLines(previous => {
    const existing = new Set(previous.map(line => line.product));
    const added = [];
    for (const product of products) {
      if (!eligibleProduct(product, selectedBranch) || existing.has(product.id)) continue;
      existing.add(product.id);
      added.push(toLine(product));
    }
    return [...previous, ...added];
  });
  const loadCatalogue = async () => {
    if (!selectedBranch || busy) return;
    setCatalogueLoading(true);
    try {
      const products = [];
      let page = 1;
      while (true) {
        const { data } = await api.get('/products/', { params: { page, page_size: 200 } });
        products.push(...unwrap(data).filter(product => eligibleProduct(product, selectedBranch)));
        if (Array.isArray(data) || !data?.next) break;
        if (++page > 100) throw new Error('The catalogue is too large for a single count. Add products in smaller groups.');
      }
      addProducts(products);
      toast.success('Catalogue loaded. Counted quantities remain blank until entered.');
    } catch (err) { toast.error(apiError(err, err?.message || 'Could not load the catalogue')); }
    finally { setCatalogueLoading(false); }
  };
  const submit = async event => {
    event.preventDefault();
    if (!branch) return toast.error('Choose the branch being counted.');
    if (!lines.length) return toast.error('Add at least one product from the shelf.');
    const counts = lines.map(line => ({ product: line.product, counted_quantity: line.counted_quantity }));
    if (counts.some(line => String(line.counted_quantity).trim() === '' || !Number.isFinite(Number(line.counted_quantity)) || Number(line.counted_quantity) < 0)) {
      return toast.error('Enter a verified count for every selected product, or remove the uncounted rows.');
    }
    if (!window.confirm('Post the physical count? Stock will be corrected and this record cannot be edited.')) return;
    setPosting(true);
    try {
      const { data } = await api.post('/stock-counts/', { branch, counts, notes });
      toast.success(`Count ${data.number} posted — inventory updated.`);
      onPosted(data);
    } catch (err) { toast.error(apiError(err, 'Could not post the count')); }
    finally { setPosting(false); }
  };
  const entered = lines.filter(line => String(line.counted_quantity).trim() !== '').length;
  return (
    <section className="stock-card" aria-label="New stock count">
      <header className="stock-section-head"><div><h2>Physical count entry</h2><p>Select products, print a blind count sheet, then enter verified quantities.</p></div>
        <button type="button" className="stock-button" disabled={busy} onClick={onClose}><X size={14} /> Close</button></header>
      <form onSubmit={submit}>
        <div className="stock-form-body">
          <div className="stock-grid">
            <label><span className="stock-label">Branch *</span><select className="stock-input" required value={branch} disabled={busy} onChange={event => {
              if (lines.length && !window.confirm('Change branch and clear the current count lines?')) return;
              setBranch(event.target.value); setLines([]);
            }}>
              <option value="">Choose the branch being counted</option>
              {branches.filter(row => row.is_active !== false).map(row => <option key={row.id} value={row.id}>{row.name} ({row.code})</option>)}
            </select></label>
            <label><span className="stock-label">Notes</span><input className="stock-input" value={notes} maxLength={1000} disabled={busy} onChange={event => setNotes(event.target.value)} placeholder="Shelf, section or reason" /></label>
          </div>
          <StockProductPicker branch={selectedBranch} disabled={busy} onPick={product => addProducts([product])} />
          <div className="stock-actions">
            <button type="button" className="stock-button" onClick={loadCatalogue} disabled={busy || !branch}>{catalogueLoading ? 'Loading catalogue…' : 'Add active stock catalogue'}</button>
            <button type="button" className="stock-button" disabled={busy || !branch}
              onClick={() => onPrint(stockCountWorksheet({ branchName: selectedBranch?.name, organizationName: selectedBranch?.organization_name, lines, notes }))}>
              <Printer size={15} /> {lines.length ? 'Print count sheet' : 'Print blank count sheet'}
            </button>
          </div>
        </div>
        <div className="stock-table-scroll"><table className="stock-table">
          <thead><tr><th>Barcode / SKU</th><th>Product</th><th>Stock unit</th><th className="stock-num">Physical count</th><th>Remove</th></tr></thead>
          <tbody>{lines.map(line => <tr key={line.product}>
            <td className="stock-code">{codeFor(line)}</td><td><strong>{line.name}</strong></td><td>{unitFor(line)}</td>
            <td className="stock-num"><input aria-label={`Physical count for ${line.name}`} className="stock-input stock-qty" type="number" min="0" step="0.001" required
              placeholder="Count" disabled={busy} value={line.counted_quantity}
              onChange={event => setLines(previous => previous.map(item => item.product === line.product ? { ...item, counted_quantity: event.target.value } : item))}
              onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); document.getElementById('stock-product-search')?.focus(); } }} /></td>
            <td><button className="stock-button" type="button" disabled={busy} aria-label={`Remove ${line.name}`} onClick={() => setLines(previous => previous.filter(item => item.product !== line.product))}><X size={14} /></button></td>
          </tr>)}
          {!lines.length && <tr><td colSpan={5} className="stock-empty">Scan products, add the stock catalogue, or print a blank sheet.</td></tr>}</tbody>
        </table></div>
        <footer className="stock-bottom"><div className="stock-total">{entered} of {lines.length} counts entered</div>
          <div className="stock-actions">
            <button type="button" className="stock-button" disabled={busy || !lines.some(line => line.counted_quantity === '')} onClick={() => {
              if (window.confirm('Remove products with no physical count entered? They will not be adjusted.')) setLines(previous => previous.filter(line => line.counted_quantity !== ''));
            }}>Remove uncounted</button>
            <button type="submit" className="stock-primary" disabled={busy || !lines.length || entered !== lines.length}><ClipboardCheck size={15} /> {posting ? 'Posting…' : 'Post count'}</button>
          </div></footer>
      </form>
    </section>
  );
};

export default function StockCounts() {
  const canCount = can(readUser(), 'inventory.adjust');
  const [counts, setCounts] = useState([]);
  const [branches, setBranches] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [expanded, setExpanded] = useState(null);
  const [freshNumber, setFreshNumber] = useState(null);
  const [formOpen, setFormOpen] = useState(false);
  const [printDoc, setPrintDoc] = useState(null);
  const [filter, setFilter] = useState('');
  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [{ data }, { data: branchData }] = await Promise.all([
        api.get('/stock-counts/', { params: { page_size: 100 } }),
        api.get('/branches/', { params: { page_size: 100 } }).catch(() => ({ data: [] })),
      ]);
      setCounts(unwrap(data));
      setBranches(unwrap(branchData));
      setError('');
    } catch (err) { setError(apiError(err, 'Could not load stock counts')); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);
  const visibleCounts = counts.filter(count => [count.number, count.branch_name, count.counted_by_name].some(value => String(value || '').toLowerCase().includes(filter.toLowerCase())));
  const printPosted = async count => {
    try {
      const { data } = await api.get(`/stock-counts/${count.id}/`);
      setPrintDoc(postedStockCount(data));
    } catch (err) { toast.error(apiError(err, 'Could not load the posted stock count')); }
  };
  return (
    <div className="stock-workbench">
      <header className="stock-heading"><div><h1>Stock take</h1><p>Count physical stock, verify differences and keep signed records.</p></div>
        <div className="stock-actions">{canCount && <a className="stock-button" href="/scan-workspace?tab=count">Scanner count</a>}
          <button type="button" className="stock-button" disabled={loading} onClick={load}><RefreshCw size={15} /> Refresh</button>
          {canCount && !formOpen && <button type="button" className="stock-primary" onClick={() => setFormOpen(true)}><Plus size={15} /> New count</button>}
        </div></header>
      {error && <p className="stock-error" role="alert">{error}</p>}
      {formOpen && <NewCountForm branches={branches} onClose={() => setFormOpen(false)} onPrint={setPrintDoc}
        onPosted={posted => { setFormOpen(false); setFreshNumber(posted.number); setExpanded(posted.id); load(); }} />}
      <section className="stock-card">
        <header className="stock-section-head"><div><h2>Posted counts</h2><p>History of stock corrections in your accessible branches.</p></div>
          <div className="stock-toolbar"><input className="stock-input" aria-label="Filter stock counts" placeholder="Count, branch or staff" value={filter} onChange={event => setFilter(event.target.value)} /></div></header>
        <div className="stock-table-scroll"><table className="stock-table">
          <thead><tr><th>Count</th><th>Branch</th><th>Counted at</th><th>Counted by</th><th className="stock-num">Products</th><th className="stock-num">Discrepancies</th><th>Actions</th></tr></thead>
          <tbody>{visibleCounts.map(count => <React.Fragment key={count.id}>
            <tr className={freshNumber === count.number ? 'stock-row-active' : ''}>
              <td><strong>{count.number}</strong></td><td>{count.branch_name}</td>
              <td>{count.counted_at ? new Date(count.counted_at).toLocaleString('en-KE', { timeZone: 'Africa/Nairobi' }) : '—'}</td>
              <td>{count.counted_by_name || '—'}</td><td className="stock-num">{count.lines?.length || 0}</td>
              <td className="stock-num">{(count.lines || []).filter(line => Number(line.variance) !== 0).length}</td>
              <td><div className="stock-actions"><button type="button" className="stock-button" aria-expanded={expanded === count.id} onClick={() => setExpanded(expanded === count.id ? null : count.id)}>{expanded === count.id ? 'Hide' : 'View'}</button>
                <button type="button" className="stock-button" onClick={() => printPosted(count)}><Printer size={13} /> Print</button></div></td>
            </tr>
            {expanded === count.id && <tr><td colSpan={7}>
              <table className="stock-table"><thead><tr><th>Barcode / SKU</th><th>Product</th><th>Unit</th><th className="stock-num">Book</th><th className="stock-num">Counted</th><th className="stock-num">Variance</th><th className="stock-num">Variance value (KES)</th></tr></thead>
                <tbody>{(count.lines || []).map(line => <tr key={line.id}>
                  <td className="stock-code">{codeFor(line)}</td><td>{line.product_name || '—'}</td><td>{unitFor(line)}</td><td className="stock-num">{quantity(line.book_quantity)}</td>
                  <td className="stock-num">{quantity(line.counted_quantity)}</td><td className="stock-num">{quantity(line.variance)}</td><td className="stock-num">{line.variance_cost == null ? '—' : Number(line.variance_cost).toFixed(2)}</td>
                </tr>)}</tbody>
              </table>
              {count.notes && <p className="stock-section-head">{count.notes}</p>}
            </td></tr>}
          </React.Fragment>)}
          {!visibleCounts.length && <tr><td colSpan={7} className="stock-empty">{loading ? 'Loading stock counts…' : 'No matching stock counts.'}</td></tr>}</tbody>
        </table></div>
      </section>
      {printDoc && <StockPrintPreview document={printDoc} onClose={() => setPrintDoc(null)} />}
    </div>
  );
}
