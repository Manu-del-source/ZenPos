import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  PackageCheck, Plus, Printer, Trash2, X,
} from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import StockPrintPreview from '../components/StockPrintPreview';
import StockProductPicker from '../components/StockProductPicker';
import { codeFor, unitFor, purchaseOrderDocument } from '../lib/stockDocuments';
import '../styles/stock-workbench.css';

const STATUS_STYLES = {
  DRAFT: 'bg-slate-500/10 text-slate-400 border-slate-500/20',
  SUBMITTED: 'bg-amber-500/10 text-amber-400 border-amber-500/20',
  APPROVED: 'bg-blue-500/10 text-blue-400 border-blue-500/20',
  PARTIALLY_RECEIVED: 'bg-purple-500/10 text-purple-400 border-purple-500/20',
  RECEIVED: 'bg-green-500/10 text-green-400 border-green-500/20',
  CANCELLED: 'bg-red-500/10 text-red-400 border-red-500/20',
};

/** Actions the signed-in user may take on an order in this status. */
const STATUS_ACTIONS = {
  DRAFT: ['submit', 'cancel'],
  SUBMITTED: ['approve', 'reject', 'cancel'],
  APPROVED: ['cancel'],
  PARTIALLY_RECEIVED: [],
  RECEIVED: [],
  CANCELLED: [],
};

const money = (value) =>
  Number(value || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });


const PurchaseOrders = () => {
  const navigate = useNavigate();
  const [orders, setOrders] = useState([]);
  const [suppliers, setSuppliers] = useState([]);
  const [branches, setBranches] = useState([]);
  const [printDoc, setPrintDoc] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [searchTerm, setSearchTerm] = useState('');
  const [statusFilter, setStatusFilter] = useState('');

  const [showModal, setShowModal] = useState(false);
  const [draft, setDraft] = useState(null); // { branch, supplier, expected_date, notes, lines }
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState(null);

  const fetchOrders = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const params = {};
      if (searchTerm) params.search = searchTerm;
      if (statusFilter) params.status = statusFilter;
      const { data } = await api.get('/purchase-orders/', { params });
      setOrders(Array.isArray(data) ? data : data.results || []);
    } catch (err) {
      const message = apiError(err, 'Failed to load purchase orders');
      setLoadError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [searchTerm, statusFilter]);

  useEffect(() => { fetchOrders(); }, [fetchOrders]);

  useEffect(() => {
    // The order form needs three directories. Each may 403 for a
    // view-only user; a read-only user still sees the list.
    Promise.all([
      api.get('/suppliers/', { params: { page_size: 200 } }).catch(() => ({ data: { results: [] } })),
      api.get('/branches/', { params: { page_size: 100 } }).catch(() => ({ data: { results: [] } })),
    ]).then(([s, b]) => {
      setSuppliers(Array.isArray(s.data) ? s.data : s.data.results || []);
      setBranches(Array.isArray(b.data) ? b.data : b.data.results || []);
    });
  }, []);

  const openNewDraft = () => {
    setDraft({
      branch: branches[0]?.id || '',
      supplier: '',
      expected_date: '',
      notes: '',
      lines: [],
    });
    setShowModal(true);
  };

  const updateLine = (index, key, value) => {
    setDraft((current) => {
      const lines = current.lines.map((line, i) =>
        i === index ? { ...line, [key]: value } : line,
      );
      return { ...current, lines };
    });
  };

  const addProduct = product => setDraft(current => {
    if (!current || current.lines.some(line => line.product === product.id)) return current;
    return { ...current, lines: [...current.lines, {
      product: product.id, name: product.name, sku: product.sku,
      barcodes: product.barcodes, unit_abbreviation: product.unit_abbreviation,
      quantity: '1', unit_cost: product.cost_price ?? '', default_cost: product.cost_price ?? 0,
    }] };
  });
  const removeLine = (index) =>
    setDraft((c) => ({
      ...c,
      lines: c.lines.filter((_, i) => i !== index),
    }));

  const draftTotal = useMemo(
    () =>
      (draft?.lines || []).reduce((sum, line) => {
        const qty = Number(line.quantity);
        const cost = Number(line.unit_cost === '' ? line.default_cost : line.unit_cost);
        return sum + (Number.isFinite(qty) && Number.isFinite(cost) ? qty * cost : 0);
      }, 0),
    [draft],
  );

  const handleSaveDraft = async () => {
    if (!draft.branch) return toast.error('Choose a branch to deliver to.');
    if (!draft.supplier) return toast.error('Choose a supplier.');
    if (draft.lines.some(line => !line.product || !Number.isFinite(Number(line.quantity)) || Number(line.quantity) <= 0 || (line.unit_cost !== '' && (!Number.isFinite(Number(line.unit_cost)) || Number(line.unit_cost) < 0)))) return toast.error('Check every quantity and unit cost before saving.');
    const lines = draft.lines
      .map((line) => ({
        product: line.product,
        quantity: String(line.quantity),
        ...(line.unit_cost !== '' ? { unit_cost: String(line.unit_cost) } : {}),
      }));
    if (lines.length === 0) return toast.error('Add at least one product with a quantity.');

    setSaving(true);
    try {
      await api.post('/purchase-orders/', { ...draft, expected_date: draft.expected_date || null, lines });
      toast.success('Purchase order created as draft');
      setShowModal(false);
      await fetchOrders();
    } catch (err) {
      toast.error(apiError(err, 'Could not save the purchase order'));
    } finally {
      setSaving(false);
    }
  };

  const act = async (order, action, body = {}) => {
    setBusyId(order.id);
    try {
      await api.post(`/purchase-orders/${order.id}/${action}/`, body);
      toast.success(
        { submit: 'Order submitted for approval', approve: 'Order approved', reject: 'Order returned to draft', cancel: 'Order cancelled' }[action],
      );
      await fetchOrders();
    } catch (err) {
      toast.error(apiError(err, `Could not ${action} the order`));
    } finally {
      setBusyId(null);
    }
  };

  const reject = (order) => {
    const note = window.prompt('Return this order to draft — what should change?');
    if (note === null) return;
    if (!note.trim()) return toast.error('A note is required to reject an order.');
    act(order, 'reject', { notes: note.trim() });
  };

  const remove = async (order) => {
    if (!window.confirm(`Delete draft ${order.number}? This cannot be undone.`)) return;
    try {
      await api.delete(`/purchase-orders/${order.id}/`);
      toast.success('Draft deleted');
      await fetchOrders();
    } catch (err) {
      toast.error(apiError(err, 'Could not delete the draft'));
    }
  };

  const userCan = (code) => {
    let user = {};
    try { user = JSON.parse(localStorage.getItem('user') || '{}'); } catch { /* ignore */ }
    if (user.is_superuser) return true;
    return Array.isArray(user.permissions) && user.permissions.includes(code);
  };
  const canCreate = userCan('purchases.create');
  const canApprove = userCan('purchases.approve');

  const actionButton = (order, action) => {
    if (['approve', 'reject'].includes(action) ? !canApprove : !canCreate) return null;
    return <button key={action} type="button" className="stock-button" disabled={busyId === order.id}
      onClick={() => action === 'reject' ? reject(order) : act(order, action)}>
      {action[0].toUpperCase() + action.slice(1)}
    </button>;

  };

  return (
    <div className="stock-workbench">
      <header className="stock-heading">
        <div><h1>Purchase orders</h1><p>Order products from suppliers and track deliveries.</p></div>
        <div className="stock-actions">
          <button type="button" className="stock-button" onClick={() => navigate('/goods-receiving')}>Goods receiving</button>
          {canCreate && !showModal && <button type="button" className="stock-primary" onClick={openNewDraft}><Plus size={16} /> New order</button>}
        </div>
      </header>

      {showModal && draft && (
        <section className="stock-card" aria-label="New purchase order">
          <header className="stock-section-head"><div><h2>Order products</h2><p>Select a supplier and scan products to build a draft.</p></div>
            <button type="button" className="stock-button" disabled={saving} onClick={() => setShowModal(false)}><X size={14} /> Close</button>
          </header>
          <form onSubmit={event => { event.preventDefault(); handleSaveDraft(); }}>
            <div className="stock-form-body">
              <div className="stock-grid">
                <label><span className="stock-label">Branch *</span><select className="stock-input" required value={draft.branch} disabled={saving}
                  onChange={event => {
                    if (draft.lines.length && !window.confirm('Change branch and clear the current product lines?')) return;
                    setDraft(current => ({ ...current, branch: event.target.value, supplier: '', lines: [] }));
                  }}>
                  <option value="">Choose branch</option>{branches.map(branch => <option key={branch.id} value={branch.id}>{branch.name}</option>)}
                </select></label>
                <label><span className="stock-label">Supplier *</span><select className="stock-input" required value={draft.supplier} disabled={saving}
                  onChange={event => setDraft(current => ({ ...current, supplier: event.target.value }))}>
                  <option value="">Choose supplier</option>{suppliers.filter(supplier => supplier.status === 'ACTIVE' &&
                    (!branches.find(branch => branch.id === draft.branch)?.organization || !supplier.organization ||
                      String(supplier.organization) === String(branches.find(branch => branch.id === draft.branch)?.organization)))
                    .map(supplier => <option key={supplier.id} value={supplier.id}>{supplier.name}</option>)}
                </select></label>
                <label><span className="stock-label">Expected date</span><input type="date" className="stock-input" value={draft.expected_date}
                  disabled={saving} onChange={event => setDraft(current => ({ ...current, expected_date: event.target.value }))} /></label>
                <label><span className="stock-label">Notes</span><input className="stock-input" value={draft.notes} disabled={saving}
                  onChange={event => setDraft(current => ({ ...current, notes: event.target.value }))} /></label>
              </div>
              <StockProductPicker branch={branches.find(branch => branch.id === draft.branch)} disabled={saving} onPick={addProduct} />
            </div>
            <div className="stock-table-scroll"><table className="stock-table">
              <thead><tr><th>Barcode / SKU</th><th>Product</th><th>Unit</th><th className="stock-num">Order qty</th><th className="stock-num">Unit cost (KES)</th><th className="stock-num">Total (KES)</th><th>Remove</th></tr></thead>
              <tbody>{draft.lines.map((line, index) => <tr key={line.product}>
                <td className="stock-code">{codeFor(line)}</td><td><strong>{line.name}</strong></td><td>{unitFor(line)}</td>
                <td className="stock-num"><input aria-label={`Quantity for ${line.name}`} type="number" min="0.001" step="0.001" required className="stock-input stock-qty" disabled={saving}
                  value={line.quantity} onChange={event => updateLine(index, 'quantity', event.target.value)} onKeyDown={event => { if (event.key === 'Enter') event.preventDefault(); }} /></td>
                <td className="stock-num"><input aria-label={`Unit cost for ${line.name}`} type="number" min="0" step="0.01" className="stock-input stock-qty" disabled={saving}
                  value={line.unit_cost} onChange={event => updateLine(index, 'unit_cost', event.target.value)} onKeyDown={event => { if (event.key === 'Enter') event.preventDefault(); }} /></td>
                <td className="stock-num"><strong>{money(Number(line.quantity || 0) * Number(line.unit_cost === '' ? line.default_cost : line.unit_cost))}</strong></td>
                <td><button type="button" className="stock-button" disabled={saving} aria-label={`Remove ${line.name}`} onClick={() => removeLine(index)}><X size={14} /></button></td>
              </tr>)}
              {!draft.lines.length && <tr><td className="stock-empty" colSpan={7}>Scan or search for a product to add it to the order.</td></tr>}</tbody>
            </table></div>
            <footer className="stock-bottom"><div className="stock-total">{draft.lines.length} items · KES {money(draftTotal)}</div>
              <div className="stock-actions"><button type="button" className="stock-button" disabled={saving} onClick={() => setShowModal(false)}>Discard</button>
                <button type="submit" className="stock-primary" disabled={saving || !draft.lines.length}>{saving ? 'Saving…' : 'Save draft'}</button></div>
            </footer>
          </form>
        </section>
      )}

      <section className="stock-card">
        <header className="stock-section-head"><div><h2>Order history</h2><p>Saved orders and their current status.</p></div>
          <div className="stock-toolbar"><input aria-label="Search orders" className="stock-input" placeholder="Order number or supplier" value={searchTerm} onChange={event => setSearchTerm(event.target.value)} />
            <select aria-label="Order status" className="stock-input" value={statusFilter} onChange={event => setStatusFilter(event.target.value)}>
              <option value="">All statuses</option>{Object.keys(STATUS_STYLES).map(status => <option key={status} value={status}>{status.replaceAll('_', ' ')}</option>)}
            </select>
          </div>
        </header>
        {loadError && <div className="stock-form-body" role="alert"><p className="stock-error">{loadError}</p><button className="stock-button" onClick={fetchOrders}>Retry</button></div>}
        <div className="stock-table-scroll"><table className="stock-table">
          <thead><tr><th>Order no.</th><th>Supplier</th><th>Branch</th><th>Expected</th><th className="stock-num">Items</th><th className="stock-num">Total (KES)</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>{orders.map(order => <tr key={order.id}>
            <td><strong>{order.number}</strong></td><td>{order.supplier_name}</td><td>{order.branch_name}</td><td>{order.expected_date || '—'}</td>
            <td className="stock-num">{order.lines?.length || 0}</td><td className="stock-num">{money(order.total_cost)}</td>
            <td><span className="stock-state" data-status={order.status}>{order.status?.replaceAll('_', ' ')}</span></td>
            <td><div className="stock-actions">
              <button type="button" className="stock-button" onClick={() => setPrintDoc(purchaseOrderDocument(order))}><Printer size={13} /> Print</button>
              {(STATUS_ACTIONS[order.status] || []).map(action => actionButton(order, action))}
              {['APPROVED','PARTIALLY_RECEIVED'].includes(order.status) && canCreate && <button type="button" className="stock-primary"
                onClick={() => navigate(`/goods-receiving?po=${order.id}`)}><PackageCheck size={14} /> Receive</button>}
              {order.status === 'DRAFT' && canCreate && <button type="button" className="stock-button" aria-label={`Delete draft ${order.number}`} onClick={() => remove(order)}><Trash2 size={13} /></button>}
            </div></td>
          </tr>)}
          {!orders.length && <tr><td className="stock-empty" colSpan={8}>{loading ? 'Loading purchase orders…' : 'No purchase orders found.'}</td></tr>}</tbody>
        </table></div>
      </section>
      {printDoc && <StockPrintPreview document={printDoc} onClose={() => setPrintDoc(null)} />}
    </div>
  );
};
export default PurchaseOrders;
