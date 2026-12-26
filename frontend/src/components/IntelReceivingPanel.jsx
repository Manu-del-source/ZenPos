import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, PackageCheck, Plus, RotateCcw, ScanBarcode } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { confirmReceipt, scanReceipt } from '../services/productIntelApi';
import { newClientEventId } from '../lib/mobileScanner';
import {
  emptyReceiving,
  isPositiveNumber,
  productIdFromReceipt,
  receiptPayload,
} from '../lib/intelligentScan';
import { quantity, unwrap } from '../lib/stockDocuments';

const readDraft = (key) => {
  try {
    const value = JSON.parse(window.sessionStorage.getItem(key) || 'null');
    return value && typeof value === 'object' ? value : null;
  } catch { return null; }
};

export default function IntelReceivingPanel({
  branch,
  branches,
  suppliers,
  seed,
  initialGrn,
  initialPo,
  onSeedConsumed,
  onRegister,
  onAcknowledge,
}) {
  const storageKey = `zenpos.intel.receiving.${branch || 'none'}`;
  const [restored] = useState(() => readDraft(storageKey));
  const [form, setForm] = useState(() => ({ ...emptyReceiving(), ...(restored?.form || {}) }));
  const [grn, setGrn] = useState(null);
  const [draftId, setDraftId] = useState(restored?.draftId || initialGrn || '');
  const [drafts, setDrafts] = useState([]);
  const [orders, setOrders] = useState([]);
  const [loadedEvent, setLoadedEvent] = useState(null);
  const [scanEvents, setScanEvents] = useState(restored?.scanEvents || []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [missingProduct, setMissingProduct] = useState(null);
  const scanKey = useRef(restored?.scanKey || newClientEventId());
  const confirmationKey = useRef(restored?.confirmationKey || newClientEventId());
  const confirmationFor = useRef(restored?.confirmationFor || '');

  const change = (key, value) => setForm((current) => ({ ...current, [key]: value }));
  const applyGrn = (data) => {
    setGrn(data);
    setDraftId(data.id);
    setForm((current) => ({
      ...current,
      grn: data.id,
      purchase_order: data.purchase_order || '',
      supplier: data.purchase_order ? '' : data.supplier || '',
      invoice_reference: data.invoice_reference || '',
      delivery_note: data.delivery_note || '',
      notes: data.notes || '',
    }));
    if (data.status === 'DRAFT' && confirmationFor.current !== data.id) {
      confirmationFor.current = data.id;
      confirmationKey.current = newClientEventId();
    }
  };

  const loadDraft = async (id) => {
    if (!id) return null;
    const { data } = await api.get(`/goods-receipts/${id}/`);
    if (data.branch !== branch) throw new Error('That receipt belongs to another branch.');
    applyGrn(data);
    return data;
  };

  useEffect(() => {
    let live = true;
    setError('');
    const load = async () => {
      const results = await Promise.allSettled([
        api.get('/goods-receipts/', { params: { branch, status: 'DRAFT', page_size: 100 } }),
        api.get('/purchase-orders/', { params: { branch, status: 'APPROVED', page_size: 100 } }),
        api.get('/purchase-orders/', { params: { branch, status: 'PARTIALLY_RECEIVED', page_size: 100 } }),
      ]);
      if (!live) return;
      const rows = (result) => result.status === 'fulfilled' ? unwrap(result.value.data) : [];
      setDrafts(rows(results[0]));
      setOrders([...rows(results[1]), ...rows(results[2])]);
      if (results.some((result) => result.status === 'rejected')) {
        setNotice('Some draft/order lists are unavailable with your permissions. A direct draft or PO link can still be opened.');
      }
      try {
        const id = restored?.draftId || initialGrn;
        if (id) await loadDraft(id);
        else if (initialPo) {
          const { data: order } = await api.get(`/purchase-orders/${initialPo}/`);
          if (!live) return;
          if (order.branch !== branch) throw new Error('That purchase order belongs to another branch.');
          setForm((current) => ({ ...current, purchase_order: order.id, supplier: '' }));
        }
      } catch (err) {
        if (live) setError(apiError(err, 'Could not open the requested receipt or purchase order.'));
      }
    };
    load();
    return () => { live = false; };
    // Initial URL/restored draft is loaded once for this branch-mounted panel.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [branch]);

  useEffect(() => {
    if (!seed?.barcode) return;
    setForm((current) => ({
      ...current,
      barcode: seed.barcode,
      barcode_format: seed.barcode_format || '',
      scanned_quantity: '1',
      quantity_damaged: '0',
      quantity_rejected: '0',
    }));
    setLoadedEvent(seed.event || null);
    setMissingProduct(null);
    setError('');
    onSeedConsumed?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed]);

  useEffect(() => {
    try {
      if (grn?.status === 'POSTED' && scanEvents.length === 0) {
        window.sessionStorage.removeItem(storageKey);
        return;
      }
      window.sessionStorage.setItem(storageKey, JSON.stringify({
        form,
        draftId,
        scanKey: scanKey.current,
        confirmationKey: confirmationKey.current,
        confirmationFor: confirmationFor.current,
        scanEvents,
      }));
    } catch { /* Storage can be unavailable in private mode; the server keys still protect retries. */ }
  }, [draftId, form, grn?.status, scanEvents, storageKey]);

  const selectDraft = async (id) => {
    setError('');
    setNotice('');
    if (!id) {
      setGrn(null);
      setDraftId('');
      setForm((current) => ({
        ...current,
        grn: '',
        purchase_order: '',
        supplier: '',
        invoice_reference: '',
        delivery_note: '',
        notes: '',
      }));
      confirmationFor.current = '';
      confirmationKey.current = newClientEventId();
      return;
    }
    setBusy(true);
    try { await loadDraft(id); } catch (err) { setError(apiError(err, 'Could not open that receipt draft.')); }
    finally { setBusy(false); }
  };

  const selectOrder = (id) => {
    const order = orders.find((row) => row.id === id);
    setForm((current) => ({
      ...current,
      grn: '',
      purchase_order: id,
      supplier: '',
      unit_cost: '',
    }));
    setGrn(null);
    setDraftId('');
    setNotice(order ? `${order.number} · supplier ${order.supplier_name} · branch verified by the API.` : '');
  };

  const addScan = async (e) => {
    e.preventDefault();
    setError('');
    setNotice('');
    setMissingProduct(null);
    if (grn && grn.status !== 'DRAFT') return setError('This receipt is already posted. Start a new receipt for more stock.');
    if (!branch) return setError('Choose a receiving branch.');
    if (!form.barcode.trim()) return setError('Scan or enter a product barcode.');
    if (!isPositiveNumber(form.scanned_quantity)) return setError('Scanned quantity must be greater than zero.');
    if (form.pack_type !== 'UNIT' && !isPositiveNumber(form.units_per_pack)) return setError('Enter the supplier-confirmed units per pack/carton.');
    if (!isPositiveNumber(form.quantity_damaged, { allowZero: true }) || !isPositiveNumber(form.quantity_rejected, { allowZero: true })) {
      return setError('Damaged and rejected quantities must be zero or more base units.');
    }
    const conversion = form.pack_type === 'UNIT' ? 1 : Number(form.units_per_pack);
    const total = Number(form.scanned_quantity) * conversion;
    if (Number(form.quantity_damaged) + Number(form.quantity_rejected) >= total) {
      return setError('At least one accepted base unit is required; discrepancies cannot equal the full scan.');
    }
    if (!form.purchase_order && !form.grn && !form.supplier) return setError('Choose a purchase order or a supplier for non-PO receiving.');
    if (form.unit_cost !== '' && !isPositiveNumber(form.unit_cost, { allowZero: true })) return setError('Unit cost must be zero or more.');

    setBusy(true);
    try {
      const payload = receiptPayload({ ...form, grn: grn?.id || form.grn }, branch, scanKey.current);
      const { data } = await scanReceipt(payload);
      const productId = data.scanned_product || productIdFromReceipt(data, payload.barcode);
      applyGrn(data);
      if (loadedEvent) {
        setScanEvents((current) => [
          ...current.filter((row) => row.event.id !== loadedEvent.id),
          { event: loadedEvent, product: productId, grn: data.id, clientKey: scanKey.current },
        ]);
      }
      setNotice(`${data.number} draft updated. Accepted stock is not posted yet${loadedEvent ? '; the phone will be acknowledged after confirmation' : ''}.`);
      setLoadedEvent(null);
      scanKey.current = newClientEventId();
      setForm((current) => ({
        ...current,
        grn: data.id,
        barcode: '',
        scanned_quantity: '1',
        quantity_damaged: '0',
        quantity_rejected: '0',
        batch_number: '',
        expiry_date: '',
      }));
      toast.success('Scan saved to the draft; no stock moved yet.');
      return data;
    } catch (err) {
      if (err.response?.status === 404 && err.response.data?.status === 'new_product_required') {
        setMissingProduct({
          barcode: form.barcode,
          barcode_format: form.barcode_format,
          suggestion: err.response.data.suggestion || {},
        });
        setError('This barcode is not registered. Register it first; the draft has not changed.');
      } else {
        setError(apiError(err, 'Could not add that scan. Retry with the same details and key.'));
      }
      return null;
    } finally {
      setBusy(false);
    }
  };

  const acknowledgePostedScans = async (posted, remaining = scanEvents) => {
    const applicable = remaining.filter((row) => row.grn === posted.id);
    const failures = [];
    for (const row of applicable) {
      if (!row.product) {
        failures.push({ ...row, error: 'The product ID was not recovered; use the waiting-scan list to resolve it.' });
        continue;
      }
      try {
        await onAcknowledge(row.event, 'RECEIVED', row.product, 'receipt_posted');
      } catch (err) {
        failures.push({ ...row, error: apiError(err, 'Phone acknowledgement failed after stock posted.') });
      }
    }
    const failedIds = new Set(failures.map((row) => row.event.id));
    const completedIds = new Set(applicable.map((row) => row.event.id));
    setScanEvents((current) => current.filter((row) =>
      !completedIds.has(row.event.id) || failedIds.has(row.event.id)));
    return failures;
  };

  const confirm = async () => {
    if (!grn || grn.status !== 'DRAFT') return setError('Open a draft receipt before confirming.');
    if (!grn.lines?.length) return setError('Add at least one scanned line before confirming.');
    if (!window.confirm(`POST receipt ${grn.number} with ${grn.lines.length} lines and add every accepted base quantity to stock? Damaged/rejected units will not be stocked.`)) return undefined;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const { data } = await confirmReceipt({ grn: grn.id, client_key: confirmationKey.current });
      applyGrn(data);
      const failures = await acknowledgePostedScans(data);
      if (failures.length) {
        setError(`${data.number} posted, but ${failures.length} phone acknowledgement(s) need attention. Stock was not rolled back.`);
      } else {
        setNotice(`${data.number} posted. Accepted stock is now on hand; damaged/rejected units were excluded.`);
      }
      toast.success(`${data.number} posted through the shared stock ledger.`);
      return data;
    } catch (err) {
      setError(apiError(err, 'Could not confirm the receipt. Retry with the same confirmation key.'));
      return null;
    } finally {
      setBusy(false);
    }
  };

  const retryAcknowledgements = async () => {
    if (!grn) return;
    setBusy(true);
    const failures = await acknowledgePostedScans(grn);
    setError(failures.length ? `${failures.length} phone acknowledgement(s) still need attention.` : '');
    if (!failures.length) setNotice('All recovered phone scans are acknowledged.');
    setBusy(false);
  };

  const startNew = () => {
    setGrn(null);
    setDraftId('');
    setForm(emptyReceiving());
    setScanEvents([]);
    setLoadedEvent(null);
    setError('');
    setNotice('');
    setMissingProduct(null);
    scanKey.current = newClientEventId();
    confirmationKey.current = newClientEventId();
    confirmationFor.current = '';
    try { window.sessionStorage.removeItem(storageKey); } catch { /* ignore */ }
  };

  const selectedOrder = orders.find((row) => row.id === form.purchase_order);
  const pendingAcks = scanEvents.filter((row) => row.grn === grn?.id);
  const editable = !grn || grn.status === 'DRAFT';
  return (
    <section className="stock-card" aria-label="Scan to goods received note">
      <header className="stock-section-head"><div><h2><PackageCheck size={17} /> Scan receiving</h2>
        <p>Scans aggregate into a draft. Only confirmation posts accepted base units through the shared GRN service.</p></div>
        <span className="stock-state" data-status={grn?.status || 'DRAFT'}>{grn ? `${grn.number} · ${grn.status}` : 'NEW DRAFT'}</span></header>
      <div className="stock-form-body">
        <div className="stock-grid">
          <label><span className="stock-label">Branch *</span><span className="intel-staticValue intel-static-value">
            {branches.find((row) => row.id === branch)?.name || 'Choose a branch above'}</span></label>
          <label><span className="stock-label">Continue a draft</span><select className="stock-input" aria-label="Receiving draft"
            value={draftId} disabled={busy || Boolean(grn && grn.status === 'POSTED')} onChange={(e) => selectDraft(e.target.value)}>
            <option value="">New receipt</option>{drafts.map((row) => <option key={row.id} value={row.id}>{row.number} · {row.supplier_name || 'PO receipt'}</option>)}
          </select></label>
          <label><span className="stock-label">Purchase order (optional)</span><select className="stock-input" aria-label="Receiving purchase order"
            value={form.purchase_order} disabled={busy || !editable || Boolean(grn)} onChange={(e) => selectOrder(e.target.value)}>
            <option value="">Non-PO receiving</option>{orders.map((row) => <option key={row.id} value={row.id}>{row.number} · {row.supplier_name}</option>)}
          </select></label>
          <label><span className="stock-label">Supplier for non-PO *</span><select className="stock-input" aria-label="Receiving supplier"
            value={form.supplier} disabled={busy || !editable || Boolean(grn || form.purchase_order)}
            onChange={(e) => change('supplier', e.target.value)}><option value="">Choose supplier</option>
            {suppliers.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
        </div>
        {selectedOrder && <p className="intel-binding-note">Supplier is derived from {selectedOrder.number}: {selectedOrder.supplier_name}.</p>}
        {grn && <div className="intel-context"><strong>{grn.number}</strong> · {grn.branch_name} · {grn.supplier_name || selectedOrder?.supplier_name || 'Supplier derived from PO'}
          <Link className="intel-inline-link" to={grn.purchase_order ? `/goods-receiving?po=${grn.purchase_order}` : '/goods-receiving'}>Open legacy receiving screen</Link></div>}

        <form onSubmit={addScan} className="intel-scan-form">
          <div className="stock-grid intel-barcode-grid">
            <label><span className="stock-label">Product barcode *</span><input className="stock-input" aria-label="Receiving barcode"
              value={form.barcode} maxLength={64} disabled={busy || !editable} onChange={(e) => { change('barcode', e.target.value); setLoadedEvent(null); }} required /></label>
            <label><span className="stock-label">Symbology</span><select className="stock-input" aria-label="Receiving barcode format"
              value={form.barcode_format} disabled={busy || !editable} onChange={(e) => change('barcode_format', e.target.value)}>
              <option value="">Detect</option><option value="EAN_13">EAN-13</option><option value="EAN_8">EAN-8</option>
              <option value="UPC_A">UPC-A</option><option value="UPC_E">UPC-E</option><option value="CODE_128">Code 128</option>
              <option value="CODE_39">Code 39</option><option value="ITF">ITF</option></select></label>
            <label><span className="stock-label">Pack type</span><select className="stock-input" aria-label="Receiving pack type"
              value={form.pack_type} disabled={busy || !editable} onChange={(e) => {
                change('pack_type', e.target.value);
                if (e.target.value === 'UNIT') change('units_per_pack', '1');
              }}>
              <option value="UNIT">Unit</option><option value="PACK">Pack</option><option value="CARTON">Carton</option></select></label>
            <label><span className="stock-label">Scanned quantity *</span><input className="stock-input" aria-label="Scanned quantity"
              type="number" min="0.001" step="0.001" value={form.scanned_quantity} disabled={busy || !editable}
              onChange={(e) => change('scanned_quantity', e.target.value)} required /></label>
            <label><span className="stock-label">Units per pack/carton *</span><input className="stock-input" aria-label="Units per pack"
              type="number" min="0.001" step="0.001" value={form.units_per_pack} disabled={busy || !editable || form.pack_type === 'UNIT'}
              onChange={(e) => change('units_per_pack', e.target.value)} required={form.pack_type !== 'UNIT'} /></label>
            <label><span className="stock-label">Damaged (base units)</span><input className="stock-input" aria-label="Damaged quantity"
              type="number" min="0" step="0.001" value={form.quantity_damaged} disabled={busy || !editable}
              onChange={(e) => change('quantity_damaged', e.target.value)} /></label>
            <label><span className="stock-label">Rejected (base units)</span><input className="stock-input" aria-label="Rejected quantity"
              type="number" min="0" step="0.001" value={form.quantity_rejected} disabled={busy || !editable}
              onChange={(e) => change('quantity_rejected', e.target.value)} /></label>
            <label><span className="stock-label">Unit cost override (KES)</span><input className="stock-input" aria-label="Receiving unit cost"
              type="number" min="0" step="0.01" value={form.unit_cost} disabled={busy || !editable}
              onChange={(e) => change('unit_cost', e.target.value)} placeholder="PO/product cost if blank" /></label>
          </div>
          <div className="stock-grid">
            <label><span className="stock-label">Invoice reference</span><input className="stock-input" aria-label="Invoice reference"
              value={form.invoice_reference} maxLength={64} disabled={busy || !editable || Boolean(grn)} onChange={(e) => change('invoice_reference', e.target.value)} /></label>
            <label><span className="stock-label">Delivery note</span><input className="stock-input" aria-label="Delivery note"
              value={form.delivery_note} maxLength={64} disabled={busy || !editable || Boolean(grn)} onChange={(e) => change('delivery_note', e.target.value)} /></label>
            <label><span className="stock-label">Batch number</span><input className="stock-input" aria-label="Batch number"
              value={form.batch_number} maxLength={64} disabled={busy || !editable} onChange={(e) => change('batch_number', e.target.value)} /></label>
            <label><span className="stock-label">Expiry date</span><input className="stock-input" aria-label="Expiry date"
              type="date" value={form.expiry_date || ''} disabled={busy || !editable} onChange={(e) => change('expiry_date', e.target.value)} /></label>
          </div>
          <label><span className="stock-label">Receipt notes</span><textarea className="stock-input" aria-label="Receiving notes"
            value={form.notes} maxLength={2000} disabled={busy || !editable || Boolean(grn)} onChange={(e) => change('notes', e.target.value)} /></label>
          <div className="stock-actions"><button type="submit" className="stock-primary" disabled={busy || !editable || !branch}>
            <Plus size={15} /> {busy ? 'Saving…' : 'Add scan to draft'}</button>
            <span className="intel-binding-note">Accepted = scanned × units/pack − damaged − rejected.</span></div>
        </form>

        {missingProduct && <div className="stock-error" role="alert"><p>{error}</p>
          <button type="button" className="stock-button" onClick={() => onRegister({ ...missingProduct, event: null })}>Register this product</button></div>
        } else {error && <p className="stock-error" role="alert">{error}</p>}
        {notice && <p className="intel-success" role="status"><CheckCircle2 size={17} /> {notice}</p>}

        {grn && <div className="stock-table-scroll"><table className="stock-table">
          <thead><tr><th>Product</th><th>Barcode</th><th>Pack snapshot</th><th className="stock-num">Accepted base units</th>
            <th className="stock-num">Damaged</th><th className="stock-num">Rejected</th><th className="stock-num">Unit cost</th></tr></thead>
          <tbody>{(grn.lines || []).map((line) => <tr key={line.id}>
            <td><strong>{line.product_name}</strong><small>{line.product_sku || line.sku}</small></td><td className="stock-code">{line.source_barcode || line.product_barcodes?.[0] || '—'}</td>
            <td>{line.pack_type || 'UNIT'} · {quantity(line.scanned_quantity)} × {quantity(line.units_per_pack || 1)}</td>
            <td className="stock-num">{quantity(line.quantity_received)}</td><td className="stock-num">{quantity(line.quantity_damaged || 0)}</td>
            <td className="stock-num">{quantity(line.quantity_rejected || 0)}</td><td className="stock-num">KES {Number(line.unit_cost || 0).toFixed(2)}</td>
          </tr>)}{!grn.lines?.length && <tr><td colSpan={7} className="stock-empty">No lines yet. Add an operator-confirmed scan above.</td></tr>}</tbody>
        </table></div>}
      </div>
      <footer className="stock-bottom"><div className="stock-total">{grn?.status === 'POSTED' ? 'Stock posted. Draft retry returns the same GRN.' :
        `${grn?.lines?.length || 0} draft lines · ${pendingAcks.length} phone scan(s) awaiting posted acknowledgement`}</div>
        <div className="stock-actions">
          {grn?.status === 'POSTED' && pendingAcks.length > 0 && <button type="button" className="stock-button" disabled={busy} onClick={retryAcknowledgements}>Retry phone acknowledgements</button>}
          {grn?.status === 'POSTED' ? <button type="button" className="stock-button" onClick={startNew}><RotateCcw size={14} /> Start new receipt</button> :
            <button type="button" className="stock-primary" disabled={busy || !grn || grn.status !== 'DRAFT' || !grn.lines?.length} onClick={confirm}>
              <ScanBarcode size={15} /> Confirm & post receipt</button>}
        </div>
      </footer>
    </section>
  );
}
