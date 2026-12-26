import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ClipboardCheck, PackageCheck, Printer, ScanBarcode, X } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import StockPrintPreview from '../components/StockPrintPreview';
import { codeFor, goodsReceipt, matchesCode, money, quantity, receivingWorksheet, today, unitFor, unwrap } from '../lib/stockDocuments';
import '../styles/stock-workbench.css';

const userCan = code => {
  try {
    const user = JSON.parse(localStorage.getItem('user') || '{}') || {};
    return user.is_superuser || user.permissions?.includes(code);
  } catch { return false; }
};
const statuses = ['DRAFT', 'POSTED', 'CANCELLED'];
const receivable = ['APPROVED', 'PARTIALLY_RECEIVED'];
const fromOrder = order => ({
  id: null, status: 'DRAFT', purchase_order: order.id, purchase_order_number: order.number,
  supplier_name: order.supplier_name, branch_name: order.branch_name, organization_name: order.organization_name,
  delivery_note: '', received_date: today(), notes: '',
  lines: (order.lines || []).filter(line => Number(line.quantity_outstanding) > 0).map(line => ({
    ...line, purchase_order_line: line.id, ordered_quantity: line.quantity,
    previously_received: line.quantity_received ?? 0,
    // The operator must explicitly verify the delivered quantity.
    quantity_received: '',
  })),
});

export default function GoodsReceiving() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const poId = params.get('po');
  const [notes, setNotes] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [searchTerm, setSearchTerm] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [poSearch, setPoSearch] = useState('');
  const [orders, setOrders] = useState([]);
  const [orderId, setOrderId] = useState('');
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [ordersError, setOrdersError] = useState('');
  const [form, setForm] = useState(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [scan, setScan] = useState('');
  const [activeLine, setActiveLine] = useState(null);
  const [printDoc, setPrintDoc] = useState(null);
  const canCreate = userCan('purchases.create');
  const canReceive = userCan('purchases.receive');
  const editable = Boolean(form && form.status === 'DRAFT' && canCreate && !saving);

  const fetchNotes = useCallback(async () => {
    setLoading(true);
    setLoadError('');
    try {
      const query = {};
      if (searchTerm) query.search = searchTerm;
      if (statusFilter) query.status = statusFilter;
      const { data } = await api.get('/goods-receipts/', { params: query });
      setNotes(unwrap(data));
    } catch (err) {
      setLoadError(apiError(err, 'Failed to load goods received notes'));
    } finally { setLoading(false); }
  }, [searchTerm, statusFilter]);
  useEffect(() => { fetchNotes(); }, [fetchNotes]);

  const fetchOrders = useCallback(async () => {
    if (!canCreate) return;
    setOrdersLoading(true);
    setOrdersError('');
    try {
      const results = await Promise.all(receivable.map(status => api.get('/purchase-orders/', {
        params: { status, search: poSearch, page_size: 100 },
      })));
      setOrders(results.flatMap(({data}) => unwrap(data)));
    } catch (err) {
      setOrdersError(apiError(err, 'Could not load open orders'));
    } finally { setOrdersLoading(false); }
  }, [canCreate, poSearch]);
  useEffect(() => { const timer = setTimeout(fetchOrders, 200); return () => clearTimeout(timer); }, [fetchOrders]);

  const openFromPo = useCallback(async id => {
    if (!canCreate || !id) return;
    try {
      const { data: order } = await api.get(`/purchase-orders/${id}/`);
      if (!receivable.includes(order.status)) return toast.error('Goods can only be received against an approved order.');
      setForm(fromOrder(order));
      setScan('');
      setActiveLine(null);
    } catch (err) { toast.error(apiError(err, 'Could not load the purchase order')); }
  }, [canCreate]);
  useEffect(() => { if (poId) openFromPo(poId); }, [poId, openFromPo]);

  const openExisting = async grn => {
    try {
      const { data } = await api.get(`/goods-receipts/${grn.id}/`);
      setForm({ ...data, delivery_note: data.delivery_note || '', notes: data.notes || '', lines: data.lines || [] });
      setScan('');
      setActiveLine(null);
    } catch (err) { toast.error(apiError(err, 'Could not load the GRN')); }
  };
  const closeForm = () => {
    setForm(null);
    if (poId) {
      const next = new URLSearchParams(params);
      next.delete('po');
      setParams(next, { replace: true });
    }
  };
  const change = (key, value) => setForm(current => ({ ...current, [key]: value }));
  const updateLine = (index, value) => setForm(current => ({
    ...current, lines: current.lines.map((line, i) => i === index ? { ...line, quantity_received: value } : line),
  }));
  const findLine = () => {
    if (!scan.trim() || !editable) return;
    const matches = form.lines.filter(line => matchesCode(line, scan));
    if (matches.length !== 1) return toast.error(matches.length ? 'Multiple matching order lines. Select the correct row.' : 'This product is not on the selected order.');
    const id = matches[0].purchase_order_line;
    setActiveLine(id);
    setScan('');
    const input = document.getElementById(`receiving-${id}`);
    input?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    input?.focus();
    input?.select();
  };

  const payloadFromForm = () => {
    if (form.lines.some(line => {
      const amount = Number(line.quantity_received);
      return !Number.isFinite(amount) || amount < 0 || amount > Number(line.quantity_outstanding);
    })) {
      toast.error('Check each received quantity; it cannot exceed the outstanding order quantity.');
      return null;
    }
    const lines = form.lines.filter(line => Number(line.quantity_received) > 0).map(line => ({
      purchase_order_line: line.purchase_order_line,
      quantity_received: String(line.quantity_received), unit_cost: String(line.unit_cost),
      ...(line.batch_number !== undefined ? { batch_number: line.batch_number } : {}),
      ...(line.expiry_date !== undefined ? { expiry_date: line.expiry_date } : {}),
    }));
    if (!lines.length) { toast.error('Enter at least one verified received quantity.'); return null; }
    return { purchase_order: form.purchase_order, delivery_note: form.delivery_note, received_date: form.received_date, notes: form.notes, lines };
  };
  const saveDraft = async () => {
    if (!editable) return;
    const body = payloadFromForm();
    if (!body) return;
    setSaving(true);
    try {
      const { data } = form.id ? await api.patch(`/goods-receipts/${form.id}/`, body) : await api.post('/goods-receipts/', body);
      setForm(current => ({ ...current, id: data.id, number: data.number, status: data.status, received_by_name: data.received_by_name }));
      toast.success('GRN saved as draft');
      await fetchNotes();
    } catch (err) { toast.error(apiError(err, 'Could not save the GRN')); }
    finally { setSaving(false); }
  };
  const postGrn = async () => {
    if (!canReceive || saving || form.status !== 'DRAFT' || (!form.id && !canCreate)) return;
    const body = canCreate ? payloadFromForm() : null;
    if (canCreate && !body) return;
    if (!window.confirm('Post this GRN? Stock will be updated and this cannot be undone.')) return;
    setSaving(true);
    try {
      let id = form.id;
      if (!id) {
        const { data } = await api.post('/goods-receipts/', body);
        id = data.id;
        // Keep the saved draft ID if posting fails; a retry must not create a second GRN.
        setForm(current => ({ ...current, id, number: data.number, status: data.status, received_by_name: data.received_by_name }));
      } else if (canCreate) {
        await api.patch(`/goods-receipts/${id}/`, body);
      }
      await api.post(`/goods-receipts/${id}/post/`);
      toast.success('GRN posted — inventory updated');
      closeForm();
      await Promise.all([fetchNotes(), fetchOrders()]);
    } catch (err) { toast.error(apiError(err, 'Could not post the GRN')); await fetchNotes(); }
    finally { setSaving(false); }
  };
  const cancelGrn = async grn => {
    if (!window.confirm(`Cancel ${grn.number}?`)) return;
    setBusyId(grn.id);
    try {
      await api.post(`/goods-receipts/${grn.id}/cancel/`);
      if (form?.id === grn.id) closeForm();
      toast.success('GRN cancelled');
      await fetchNotes();
    } catch (err) { toast.error(apiError(err, 'Could not cancel the GRN')); }
    finally { setBusyId(null); }
  };
  const printSaved = async grn => {
    try {
      const { data } = await api.get(`/goods-receipts/${grn.id}/`);
      setPrintDoc(goodsReceipt(data));
    } catch (err) { toast.error(apiError(err, 'Could not load the saved GRN')); }
  };
  const formTotal = useMemo(() => (form?.lines || []).reduce((sum, line) => sum + Number(line.quantity_received || 0) * Number(line.unit_cost || 0), 0), [form]);
  return (
    <div className="stock-workbench">
      <header className="stock-heading"><div><h1>Goods receiving</h1><p>Verify deliveries against purchase orders and post the actual stock received.</p></div>
        <div className="stock-actions"><button type="button" className="stock-button" onClick={() => navigate('/purchase-orders')}>Purchase orders</button>
          {(canCreate || canReceive) && <button type="button" className="stock-primary" onClick={() => {
            const context = form?.status === 'DRAFT' && form.id ? `grn=${form.id}` :
              form?.purchase_order || poId ? `po=${form?.purchase_order || poId}` : '';
            navigate(`/scan-workspace?tab=receiving${context ? `&${context}` : ''}`);
          }}><ScanBarcode size={15} /> Scan receiving</button>}</div></header>

      {canCreate && !form && <section className="stock-card">
        <header className="stock-section-head"><div><h2>Stock-in</h2><p>Choose an approved purchase order to receive.</p></div></header>
        <div className="stock-form-body">
          <div className="stock-grid">
            <label><span className="stock-label">Find order</span><input className="stock-input" placeholder="PO number or supplier" value={poSearch} onChange={event => { setPoSearch(event.target.value); setOrderId(''); }} /></label>
            <label><span className="stock-label">Open purchase order</span><select className="stock-input" value={orderId} onChange={event => setOrderId(event.target.value)}>
              <option value="">{ordersLoading ? 'Loading orders…' : 'Select order'}</option>
              {orders.map(order => <option key={order.id} value={order.id}>{order.number} · {order.supplier_name} · {order.branch_name}</option>)}
            </select></label>
          </div>
          {ordersError && <p role="alert" className="stock-error">{ordersError}</p>}
          <div className="stock-actions"><button type="button" className="stock-primary" disabled={!orderId || ordersLoading} onClick={() => openFromPo(orderId)}><PackageCheck size={15} /> Receive delivery</button></div>
        </div>
      </section>}

      {form && <section className="stock-card" aria-label="Goods receiving entry">
        <header className="stock-section-head">
          <div><h2>{form.status === 'POSTED' ? 'Posted goods receipt' : 'Stock-in'}</h2>
            <p>{form.purchase_order_number} · {form.supplier_name} · {form.branch_name} {form.number ? ' · ' + form.number : ''}</p></div>
          <div className="stock-actions"><span className="stock-state" data-status={form.status}>{form.status}</span>
            <button type="button" className="stock-button" onClick={closeForm} disabled={saving}><X size={14} /> Close</button></div>
        </header>
        <div className="stock-form-body">
          <div className="stock-grid">
            <label><span className="stock-label">Delivery note</span><input className="stock-input" value={form.delivery_note} disabled={!editable} onChange={event => change('delivery_note', event.target.value)} /></label>
            <label><span className="stock-label">Received date</span><input className="stock-input" type="date" value={form.received_date} disabled={!editable} onChange={event => change('received_date', event.target.value)} /></label>
            <label><span className="stock-label">Notes / discrepancies</span><input className="stock-input" value={form.notes} disabled={!editable} onChange={event => change('notes', event.target.value)} /></label>
          </div>
          {editable && <div><label htmlFor="grn-barcode" className="stock-label">Scan product barcode or SKU on this order</label>
            <div className="stock-scan-row"><ScanBarcode size={20} /><input id="grn-barcode" className="stock-input" placeholder="Scan barcode, then enter received quantity" value={scan}
              autoComplete="off" onChange={event => setScan(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); findLine(); } }} />
              <button type="button" className="stock-button" onClick={findLine} disabled={!scan.trim()}>Find line</button></div>
          </div>}
        </div>
        <div className="stock-table-scroll"><table className="stock-table">
          <thead><tr><th>Barcode / SKU</th><th>Product</th><th>Unit</th><th className="stock-num">Ordered</th><th className="stock-num">Received before</th><th className="stock-num">Outstanding</th><th className="stock-num">Receiving now</th><th className="stock-num">Cost (KES)</th><th className="stock-num">Total (KES)</th></tr></thead>
          <tbody>{form.lines.map((line, index) => <tr key={line.purchase_order_line} className={activeLine === line.purchase_order_line ? 'stock-row-active' : ''}>
            <td className="stock-code">{codeFor(line)}</td><td><strong>{line.product_name}</strong></td><td>{unitFor(line)}</td>
            <td className="stock-num">{quantity(line.ordered_quantity)}</td><td className="stock-num">{quantity(line.previously_received)}</td><td className="stock-num">{quantity(line.quantity_outstanding)}</td>
            <td className="stock-num"><input id={`receiving-${line.purchase_order_line}`} aria-label={`Receiving quantity for ${line.product_name}`} type="number" min="0" step="0.001" max={line.quantity_outstanding}
              className="stock-input stock-qty" value={line.quantity_received} disabled={!editable} placeholder="0" onChange={event => updateLine(index, event.target.value)}
              onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); document.getElementById('grn-barcode')?.focus(); } }} /></td>
            <td className="stock-num">{money(line.unit_cost)}</td><td className="stock-num">{money(Number(line.quantity_received || 0) * Number(line.unit_cost || 0))}</td>
          </tr>)}
          {!form.lines.length && <tr><td colSpan={9} className="stock-empty">No outstanding order lines.</td></tr>}</tbody>
        </table></div>
        <footer className="stock-bottom"><div className="stock-total">Receiving value · KES {money(formTotal)}</div>
          <div className="stock-actions">
            {form.status === 'DRAFT' && <button type="button" className="stock-button" onClick={() => setPrintDoc(receivingWorksheet(form))} disabled={saving || !form.lines.length}><Printer size={15} /> Print receiving sheet</button>}
            {form.id && <button type="button" className="stock-button" disabled={saving} onClick={() => printSaved(form)}><Printer size={15} /> Print saved GRN</button>}
            {editable && <button type="button" className="stock-button" onClick={saveDraft}>Save draft</button>}
            {form.status === 'DRAFT' && canReceive && (form.id || canCreate) && <button type="button" className="stock-primary" disabled={saving} onClick={postGrn}><ClipboardCheck size={15} /> {saving ? 'Working…' : 'Post GRN'}</button>}
          </div>
        </footer>
      </section>}

      <section className="stock-card">
        <header className="stock-section-head"><div><h2>Received stock history</h2><p>Open a draft or print a saved receipt.</p></div>
          <div className="stock-toolbar">
            <input className="stock-input" aria-label="Search receipts" placeholder="GRN, PO or delivery note" value={searchTerm} onChange={event => setSearchTerm(event.target.value)} />
            <select className="stock-input" aria-label="Receipt status" value={statusFilter} onChange={event => setStatusFilter(event.target.value)}><option value="">All statuses</option>{statuses.map(status => <option key={status}>{status}</option>)}</select>
          </div>
        </header>
        {loadError && <div className="stock-form-body"><p className="stock-error" role="alert">{loadError}</p><button type="button" className="stock-button" onClick={fetchNotes}>Retry</button></div>}
        <div className="stock-table-scroll"><table className="stock-table">
          <thead><tr><th>GRN</th><th>Purchase order</th><th>Supplier</th><th>Branch</th><th>Date received</th><th className="stock-num">Value (KES)</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>{notes.map(grn => <tr key={grn.id}>
            <td><strong>{grn.number}</strong></td><td>{grn.purchase_order_number}</td><td>{grn.supplier_name}</td><td>{grn.branch_name}</td>
            <td>{grn.received_date}</td><td className="stock-num">{money(grn.total_cost)}</td><td><span className="stock-state" data-status={grn.status}>{grn.status}</span></td>
            <td><div className="stock-actions">
              <button type="button" className="stock-button" disabled={saving} onClick={() => openExisting(grn)}>Open</button>
              <button type="button" className="stock-button" onClick={() => printSaved(grn)}><Printer size={13} /> Print</button>
              {grn.status === 'DRAFT' && canCreate && <button type="button" className="stock-button" disabled={busyId === grn.id || saving} onClick={() => cancelGrn(grn)}>Cancel</button>}
            </div></td>
          </tr>)}
          {!notes.length && <tr><td className="stock-empty" colSpan={8}>{loading ? 'Loading receipts…' : 'No goods received notes found.'}</td></tr>}</tbody>
        </table></div>
      </section>
      {printDoc && <StockPrintPreview document={printDoc} onClose={() => setPrintDoc(null)} />}
    </div>
  );
}
