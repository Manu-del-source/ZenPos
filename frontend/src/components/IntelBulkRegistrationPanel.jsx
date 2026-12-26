import React, { useEffect, useRef, useState } from 'react';
import { Download, FileUp, Layers3, RotateCcw, Save } from 'lucide-react';
import toast from 'react-hot-toast';
import { apiError } from '../services/api';
import {
  confirmRegistrationBatch,
  createRegistrationBatch,
  getRegistrationBatch,
  upsertRegistrationBatchItem,
} from '../services/productIntelApi';
import { downloadCsv, parseCsv } from '../lib/csv';
import { newClientEventId } from '../lib/mobileScanner';
import { emptyRegistration, isPositiveNumber, registrationPayload } from '../lib/intelligentScan';

const TEMPLATE_HEADERS = [
  'barcode', 'barcode_format', 'name', 'sku', 'price', 'cost_price', 'pack_size',
  'opening_quantity', 'low_stock_threshold', 'track_inventory', 'is_active',
];
const EXPORT_HEADERS = [...TEMPLATE_HEADERS, 'status', 'product', 'product_name', 'assigned_sku', 'error', 'warnings'];
const boolValue = (value, fallback = true) => {
  if (value === '') return fallback;
  return ['1', 'true', 'yes', 'y'].includes(String(value).toLowerCase());
};
const readDraft = (key) => {
  try { return JSON.parse(window.sessionStorage.getItem(key) || 'null'); } catch { return null; }
};
const rowFromItem = (item) => ({
  id: item.id,
  clientItemId: item.client_item_id,
  barcode: item.barcode,
  form: { ...emptyRegistration(), ...(item.payload || {}) },
  metadata: item.payload?.metadata || {},
  status: item.status,
  error: item.error || '',
  warnings: item.warnings || [],
  product: item.product || '',
  productName: item.product_name || '',
  sku: item.sku || '',
});

export default function IntelBulkRegistrationPanel({ branch, branches }) {
  const storageKey = `zenpos.intel.bulk.${branch || 'none'}`;
  const [restored] = useState(() => readDraft(storageKey));
  const [batch, setBatch] = useState(null);
  const [batchId, setBatchId] = useState(restored?.batchId || '');
  const [rows, setRows] = useState(restored?.rows || []);
  const [notes, setNotes] = useState(restored?.notes || '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const clientKey = useRef(restored?.clientKey || newClientEventId());
  const fileRef = useRef(null);

  const mergeBatch = (data) => {
    setBatch(data);
    setBatchId(data.id);
    const serverRows = (data.items || []).map(rowFromItem);
    setRows((current) => {
      const local = new Map(current.map((row) => [row.clientItemId, row]));
      const merged = serverRows.map((row) => ({ ...(local.get(row.clientItemId) || {}), ...row }));
      const serverIds = new Set(serverRows.map((row) => row.clientItemId));
      return [...merged, ...current.filter((row) => !serverIds.has(row.clientItemId))];
    });
  };

  useEffect(() => {
    if (!restored?.batchId) return;
    let live = true;
    getRegistrationBatch(restored.batchId).then(({ data }) => {
      if (live) mergeBatch(data);
    }).catch((err) => { if (live) setError(apiError(err, 'Could not recover this registration draft.')); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    try {
      window.sessionStorage.setItem(storageKey, JSON.stringify({
        batchId: batch?.id || batchId,
        clientKey: clientKey.current,
        rows,
        notes,
      }));
    } catch { /* Server-side client keys remain authoritative if storage is blocked. */ }
  }, [batch, batchId, notes, rows, storageKey]);

  const ensureBatch = async () => {
    if (batch?.id) return batch;
    if (batchId) {
      const { data } = await getRegistrationBatch(batchId);
      mergeBatch(data);
      return data;
    }
    const { data } = await createRegistrationBatch({
      client_key: clientKey.current,
      branch: branch || null,
      notes,
    });
    mergeBatch(data);
    return data;
  };

  const importFile = async (file) => {
    if (!file) return;
    setError('');
    setNotice('');
    try {
      const records = parseCsv(await file.text());
      if (!records.length) throw new Error('The CSV has a header but no product rows.');
      const headers = Object.keys(records[0]);
      const missing = ['barcode', 'name', 'price'].filter((key) => !headers.includes(key));
      if (missing.length) throw new Error(`Missing required CSV columns: ${missing.join(', ')}.`);
      const seen = new Set();
      const imported = records.map((record, index) => {
        const line = index + 2;
        if (!record.barcode || !record.name.trim()) throw new Error(`CSV row ${line}: barcode and name are required.`);
        if (seen.has(record.barcode)) throw new Error(`CSV row ${line}: duplicate barcode ${record.barcode}.`);
        seen.add(record.barcode);
        if (!isPositiveNumber(record.price)) throw new Error(`CSV row ${line}: price must be greater than zero.`);
        if (!isPositiveNumber(record.cost_price || '0', { allowZero: true })) throw new Error(`CSV row ${line}: invalid cost price.`);
        if (!isPositiveNumber(record.opening_quantity || '0', { allowZero: true })) throw new Error(`CSV row ${line}: invalid opening quantity.`);
        if (Number(record.opening_quantity || 0) > 0 && !branch) throw new Error(`CSV row ${line}: opening stock requires a branch.`);
        return {
          clientItemId: newClientEventId(),
          barcode: record.barcode,
          form: {
            ...emptyRegistration(),
            name: record.name,
            sku: record.sku || '',
            price: record.price,
            cost_price: record.cost_price || '0',
            pack_size: record.pack_size || '',
            opening_quantity: record.opening_quantity || '0',
            low_stock_threshold: record.low_stock_threshold || '10',
            track_inventory: boolValue(record.track_inventory),
            is_active: boolValue(record.is_active),
          },
          barcodeFormat: record.barcode_format || '',
          metadata: {},
          status: 'IMPORTED',
          error: '',
          warnings: [],
          product: '',
          productName: '',
          sku: '',
        };
      });
      setRows(imported);
      setNotice(`${imported.length} rows imported locally. Review them, then save the draft; nothing is registered yet.`);
    } catch (err) {
      setError(err.message || 'Could not read that CSV.');
    } finally {
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const updateRow = (id, key, value) => setRows((current) => current.map((row) => {
    if (row.clientItemId !== id || row.status === 'REGISTERED') return row;
    if (key === 'barcode') return { ...row, barcode: value, status: 'EDITED', error: '' };
    return { ...row, form: { ...row.form, [key]: value }, status: 'EDITED', error: '' };
  }));

  const saveRows = async () => {
    setError('');
    setNotice('');
    if (!rows.length) return setError('Import or add at least one CSV row first.');
    setBusy(true);
    try {
      const currentBatch = await ensureBatch();
      for (const row of rows) {
        if (row.status === 'REGISTERED') continue;
        if (!isPositiveNumber(row.form.price) || !isPositiveNumber(row.form.cost_price || '0', { allowZero: true })) {
          throw new Error(`${row.form.name || row.barcode}: check selling and cost prices before saving.`);
        }
        setRows((current) => current.map((item) => item.clientItemId === row.clientItemId ? { ...item, status: 'SAVING', error: '' } : item));
        const payload = registrationPayload(row.form, row.barcode, null, null, row.metadata || {});
        payload.barcode_format = row.barcodeFormat || row.form.barcode_format || '';
        payload.source = 'csv_import';
        delete payload.client_key;
        try {
          const { data } = await upsertRegistrationBatchItem(currentBatch.id, {
            client_item_id: row.clientItemId,
            barcode: row.barcode,
            payload,
          });
          const saved = rowFromItem(data);
          setRows((current) => current.map((item) => item.clientItemId === row.clientItemId ? {
            ...item,
            ...saved,
            form: item.form,
            barcodeFormat: item.barcodeFormat,
            metadata: item.metadata,
          } : item));
        } catch (err) {
          const message = apiError(err, 'Could not save this row.');
          setRows((current) => current.map((item) => item.clientItemId === row.clientItemId ? { ...item, status: 'ERROR', error: message } : item));
          throw err;
        }
      }
      setNotice('All rows are saved in the server draft. Review warnings, then confirm the batch.');
      toast.success('Registration draft rows saved; no products confirmed yet.');
    } catch (err) {
      setError(apiError(err, 'Draft saving stopped. Fix the row and retry; saved rows will not be duplicated.'));
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    if (!batch?.id || batch.status !== 'DRAFT') return setError('Save a server draft before confirming.');
    if (!rows.every((row) => ['PENDING', 'REGISTERED'].includes(row.status))) {
      return setError('Save every edited/imported row and resolve row errors before confirming.');
    }
    const hasOpening = rows.some((row) => Number(row.form.opening_quantity || 0) > 0);
    if (!window.confirm(`Confirm ${rows.length} product registrations${hasOpening ? ' and POST the entered opening stock' : ''}? The batch is all-or-nothing.`)) return undefined;
    setBusy(true);
    setError('');
    try {
      const { data } = await confirmRegistrationBatch(batch.id);
      mergeBatch(data);
      setNotice(`Batch confirmed: ${data.items.filter((row) => row.status === 'REGISTERED').length} products registered. Export the result for your records.`);
      toast.success('Registration batch confirmed.');
    } catch (err) {
      setError(apiError(err, 'Batch was not confirmed. The service rolls back the whole batch; fix the identified row and retry.'));
      try { mergeBatch((await getRegistrationBatch(batch.id)).data); } catch { /* Keep the visible local rows. */ }
    } finally {
      setBusy(false);
    }
  };

  const startNew = () => {
    setBatch(null);
    setBatchId('');
    setRows([]);
    setNotes('');
    setError('');
    setNotice('');
    clientKey.current = newClientEventId();
    try { window.sessionStorage.removeItem(storageKey); } catch { /* ignore */ }
  };

  const exportRows = () => downloadCsv(`zenpos-registration-${batch?.id || 'draft'}.csv`, EXPORT_HEADERS,
    rows.map((row) => [
      row.barcode, row.barcodeFormat || row.form.barcode_format || '', row.form.name, row.form.sku,
      row.form.price, row.form.cost_price, row.form.pack_size, row.form.opening_quantity,
      row.form.low_stock_threshold, row.form.track_inventory, row.form.is_active,
      row.status, row.product, row.productName, row.sku, row.error, (row.warnings || []).join(' | '),
    ]));

  const confirmed = batch?.status === 'CONFIRMED';
  const rowsSaved = rows.length > 0 && rows.every((row) => ['PENDING', 'REGISTERED'].includes(row.status));
  return (
    <section className="stock-card" aria-label="Bulk product registration drafts">
      <header className="stock-section-head"><div><h2><Layers3 size={17} /> Bulk registration draft</h2>
        <p>CSV import/export with recoverable row keys. Saving a draft and confirming products are separate actions.</p></div>
        <span className="stock-state" data-status={confirmed ? 'POSTED' : 'DRAFT'}>{confirmed ? 'CONFIRMED' : batchId ? 'SERVER DRAFT' : 'LOCAL IMPORT'}</span></header>
      <div className="stock-form-body">
        <div className="stock-grid">
          <label><span className="stock-label">Branch for any opening stock</span><span className="intel-static-value">
            {branches.find((row) => row.id === branch)?.name || 'No branch — opening quantity must be zero'}</span></label>
          <label><span className="stock-label">Draft notes</span><input className="stock-input" aria-label="Registration batch notes"
            value={notes} maxLength={2000} disabled={busy || Boolean(batchId)} onChange={(e) => setNotes(e.target.value)} /></label>
        </div>
        <div className="stock-actions">
          <button type="button" className="stock-button" onClick={() => downloadCsv('zenpos-product-registration-template.csv', TEMPLATE_HEADERS, [[
            '4006381333931', 'EAN_13', 'Example product — replace me', '', '100.00', '70.00', '1 L', '0', '10', 'true', 'true',
          ]])}><Download size={14} /> Download template</button>
          <label className="stock-button intel-file-button"><FileUp size={14} /> Choose CSV
            <input ref={fileRef} type="file" accept=".csv,text/csv" aria-label="Registration CSV file"
              disabled={busy || confirmed || rows.length > 0} onChange={(e) => importFile(e.target.files?.[0])} hidden /></label>
          {!!rows.length && <button type="button" className="stock-button" disabled={busy} onClick={exportRows}><Download size={14} /> Export rows/results</button>}
        </div>
        {error && <p className="stock-error" role="alert">{error}</p>}
        {notice && <p className="intel-success" role="status">{notice}</p>}
        <div className="stock-table-scroll"><table className="stock-table">
          <thead><tr><th>Barcode / format</th><th>Name / SKU</th><th className="stock-num">Price</th><th className="stock-num">Cost</th>
            <th>Pack</th><th className="stock-num">Opening</th><th>Status / warnings</th></tr></thead>
          <tbody>{rows.map((row) => <tr key={row.clientItemId}>
            <td><input className="stock-input" aria-label={`Bulk barcode ${row.clientItemId}`} value={row.barcode} disabled={busy || confirmed || row.status === 'REGISTERED'}
              onChange={(e) => updateRow(row.clientItemId, 'barcode', e.target.value)} />
              <input className="stock-input" aria-label={`Bulk format ${row.clientItemId}`} value={row.barcodeFormat || ''} placeholder="Format (optional)" disabled={busy || confirmed || row.status === 'REGISTERED'}
                onChange={(e) => setRows((current) => current.map((item) => item.clientItemId === row.clientItemId ? { ...item, barcodeFormat: e.target.value, status: 'EDITED' } : item))} /></td>
            <td><input className="stock-input" aria-label={`Bulk name ${row.clientItemId}`} value={row.form.name} disabled={busy || confirmed || row.status === 'REGISTERED'}
              onChange={(e) => updateRow(row.clientItemId, 'name', e.target.value)} />
              <input className="stock-input" aria-label={`Bulk SKU ${row.clientItemId}`} value={row.form.sku} placeholder="SKU (blank = allocate)" disabled={busy || confirmed || row.status === 'REGISTERED'}
                onChange={(e) => updateRow(row.clientItemId, 'sku', e.target.value)} /></td>
            <td><input className="stock-input stock-qty" aria-label={`Bulk price ${row.clientItemId}`} type="number" min="0.01" step="0.01" value={row.form.price} disabled={busy || confirmed || row.status === 'REGISTERED'}
              onChange={(e) => updateRow(row.clientItemId, 'price', e.target.value)} /></td>
            <td><input className="stock-input stock-qty" aria-label={`Bulk cost ${row.clientItemId}`} type="number" min="0" step="0.01" value={row.form.cost_price} disabled={busy || confirmed || row.status === 'REGISTERED'}
              onChange={(e) => updateRow(row.clientItemId, 'cost_price', e.target.value)} /></td>
            <td><input className="stock-input" aria-label={`Bulk pack ${row.clientItemId}`} value={row.form.pack_size} disabled={busy || confirmed || row.status === 'REGISTERED'}
              onChange={(e) => updateRow(row.clientItemId, 'pack_size', e.target.value)} /></td>
            <td><input className="stock-input stock-qty" aria-label={`Bulk opening ${row.clientItemId}`} type="number" min="0" step="0.001" value={row.form.opening_quantity} disabled={busy || confirmed || row.status === 'REGISTERED'}
              onChange={(e) => updateRow(row.clientItemId, 'opening_quantity', e.target.value)} /></td>
            <td><strong>{row.status}</strong>{row.productName && <small>{row.productName} · {row.sku}</small>}
              {row.error && <small className="stock-error">{row.error}</small>}{!!row.warnings?.length && <small>{row.warnings.join(' | ')}</small>}</td>
          </tr>)}{!rows.length && <tr><td colSpan={7} className="stock-empty">Download the template, replace the example, and choose the completed CSV.</td></tr>}</tbody>
        </table></div>
      </div>
      <footer className="stock-bottom"><div className="stock-total">{rows.length} rows · {rows.filter((row) => row.status === 'REGISTERED').length} registered · confirmation is atomic</div>
        <div className="stock-actions">
          {(confirmed || (!batchId && !busy)) && <button type="button" className="stock-button" onClick={startNew}><RotateCcw size={14} /> Start new batch</button>}
          {!confirmed && <><button type="button" className="stock-button" disabled={busy || !rows.length} onClick={saveRows}><Save size={14} /> {busy ? 'Saving…' : 'Save / retry draft rows'}</button>
            <button type="button" className="stock-primary" disabled={busy || !batchId || batch?.status !== 'DRAFT' || !rowsSaved} onClick={confirm}>Confirm batch</button></>}
        </div>
      </footer>
    </section>
  );
}
