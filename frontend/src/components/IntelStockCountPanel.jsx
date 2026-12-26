import React, { useEffect, useRef, useState } from 'react';
import { ClipboardCheck, Printer, RotateCcw, X } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { lookupProduct } from '../services/productIntelApi';
import { newClientEventId } from '../lib/mobileScanner';
import { isPositiveNumber } from '../lib/intelligentScan';
import StockProductPicker from './StockProductPicker';
import { postedStockCount, quantity, stockCountWorksheet } from '../lib/stockDocuments';

const readDraft = (key) => {
  try { return JSON.parse(window.sessionStorage.getItem(key) || 'null'); } catch { return null; }
};
const lineFromProduct = (product) => ({
  product: product.id,
  name: product.name,
  sku: product.sku,
  barcodes: product.barcodes || product.product_barcodes || [],
  unit_abbreviation: product.unit_abbreviation || product.product_unit || '',
  book_quantity: String(product.branch_stock ?? product.stock_level ?? product.book_quantity ?? 0),
  counted_quantity: '',
  variance_reason: '',
});

export default function IntelStockCountPanel({
  branch,
  branches,
  seed,
  onSeedConsumed,
  onRegister,
  onAcknowledge,
  onPrint,
}) {
  const storageKey = `zenpos.intel.count.${branch || 'none'}`;
  const [restored] = useState(() => readDraft(storageKey));
  const [lines, setLines] = useState(restored?.lines || []);
  const [notes, setNotes] = useState(restored?.notes || '');
  const [scanEvents, setScanEvents] = useState(restored?.scanEvents || []);
  const [posted, setPosted] = useState(null);
  const [postedId, setPostedId] = useState(restored?.postedId || '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [unknown, setUnknown] = useState(null);
  const clientKey = useRef(restored?.clientKey || newClientEventId());
  const postAttempted = useRef(Boolean(restored?.postAttempted));

  useEffect(() => {
    if (!restored?.postedId) return;
    let live = true;
    api.get(`/stock-counts/${restored.postedId}/`).then(({ data }) => {
      if (live) setPosted(data);
    }).catch((err) => { if (live) setError(apiError(err, 'Could not recover the posted count.')); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    try {
      if (posted && scanEvents.length === 0) window.sessionStorage.removeItem(storageKey);
      else window.sessionStorage.setItem(storageKey, JSON.stringify({
        lines, notes, scanEvents, clientKey: clientKey.current,
        postedId: posted?.id || postedId, postAttempted: postAttempted.current,
      }));
    } catch { /* The API retry key still protects a submission if storage is blocked. */ }
  }, [busy, lines, notes, posted, postedId, scanEvents, storageKey]);

  const addProduct = (product, event = null) => {
    if (!product?.id) return;
    setUnknown(null);
    setError('');
    if (lines.some((line) => line.product === product.id)) {
      setNotice(`${product.name} is already on this count; enter its physical quantity in the existing row.`);
    } else {
      setLines((current) => current.some((line) => line.product === product.id)
        ? current : [...current, lineFromProduct(product)]);
    }
    if (event) setScanEvents((rows) => [...rows.filter((row) => row.event.id !== event.id), { event, product: product.id }]);
  };

  useEffect(() => {
    if (!seed?.barcode || posted) return;
    let live = true;
    setBusy(true);
    setError('');
    setUnknown(null);
    lookupProduct({ barcode: seed.barcode, barcode_format: seed.barcode_format || '', branch })
      .then(({ data }) => {
        if (!live) return;
        if (data.status === 'existing') {
          addProduct(data.product, seed.event || null);
          setNotice('Product added to the count. Enter the verified shelf quantity; nothing is posted yet.');
        } else {
          setUnknown({ ...seed, suggestion: data.suggestion || {} });
        }
        onSeedConsumed?.();
      })
      .catch((err) => { if (live) setError(apiError(err, 'Could not add that scan to the count.')); })
      .finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed]);

  const updateLine = (id, key, value) => setLines((current) => current.map((line) =>
    line.product === id ? { ...line, [key]: value } : line));
  const removeLine = async (id) => {
    const linked = scanEvents.filter((row) => row.product === id);
    if (linked.length && !window.confirm('Remove this row and dismiss its linked phone scan as rejected?')) return;
    setBusy(true);
    setError('');
    try {
      for (const row of linked) {
        await onAcknowledge(row.event, 'REJECTED', null, 'removed_from_count');
      }
      setLines((current) => current.filter((line) => line.product !== id));
      setScanEvents((current) => current.filter((row) => row.product !== id));
    } catch (err) {
      setError(apiError(err, 'The phone scan could not be dismissed; the count row was kept.'));
    } finally {
      setBusy(false);
    }
  };

  const acknowledgePosted = async (count, remaining = scanEvents) => {
    const failures = [];
    for (const row of remaining) {
      try {
        await onAcknowledge(row.event, 'COUNTED', row.product, 'stock_count_posted');
      } catch (err) {
        failures.push({ ...row, error: apiError(err, 'Phone acknowledgement failed after the count posted.') });
      }
    }
    const failedIds = new Set(failures.map((row) => row.event.id));
    const completedIds = new Set(remaining.map((row) => row.event.id));
    setScanEvents((current) => current.filter((row) =>
      !completedIds.has(row.event.id) || failedIds.has(row.event.id)));
    return failures;
  };

  const post = async () => {
    setError('');
    setNotice('');
    if (!branch) return setError('Choose a branch for this count.');
    if (!lines.length) return setError('Add at least one product to the count.');
    if (lines.some((line) => !isPositiveNumber(line.counted_quantity, { allowZero: true }))) {
      return setError('Enter a verified physical quantity, including zero, for every row.');
    }
    const missingReason = lines.find((line) =>
      Number(line.counted_quantity) !== Number(line.book_quantity) && !line.variance_reason.trim());
    if (missingReason) return setError(`Explain the variance for ${missingReason.name} before posting.`);
    if (!window.confirm(`POST this physical count at ${branches.find((row) => row.id === branch)?.name}? Stock corrections cannot be edited; a correction requires a new count.`)) return undefined;

    postAttempted.current = true;
    setBusy(true);
    try {
      const { data } = await api.post('/stock-counts/', {
        branch,
        notes,
        client_key: clientKey.current,
        counts: lines.map((line) => ({
          product: line.product,
          counted_quantity: String(line.counted_quantity),
          variance_reason: line.variance_reason.trim(),
        })),
      });
      setPosted(data);
      setPostedId(data.id);
      const failures = await acknowledgePosted(data);
      if (failures.length) setError(`${data.number} posted, but ${failures.length} phone acknowledgement(s) need attention. Stock was not rolled back.`);
      else setNotice(`${data.number} posted. The recap below contains the authoritative book quantities and variances.`);
      toast.success(`${data.number} posted through the stock ledger.`);
      return data;
    } catch (err) {
      setError(apiError(err, 'Could not post the count. Retry with the same rows and key; do not create a new key until the outcome is known.'));
      return null;
    } finally {
      setBusy(false);
    }
  };

  const retryAcknowledgements = async () => {
    if (!posted) return;
    setBusy(true);
    const failures = await acknowledgePosted(posted);
    setError(failures.length ? `${failures.length} phone acknowledgement(s) still need attention.` : '');
    if (!failures.length) setNotice('All phone scans for this posted count are acknowledged.');
    setBusy(false);
  };

  const startNew = () => {
    if (postAttempted.current && !posted && !window.confirm('Clear this unconfirmed count draft? If its posting outcome is unknown, keep the same key and retry instead.')) return;
    setLines([]);
    setNotes('');
    setScanEvents([]);
    setPosted(null);
    setPostedId('');
    setError('');
    setNotice('');
    setUnknown(null);
    clientKey.current = newClientEventId();
    postAttempted.current = false;
    try { window.sessionStorage.removeItem(storageKey); } catch { /* ignore */ }
  };

  const selectedBranch = branches.find((row) => row.id === branch);
  const estimatedCorrections = lines.filter((line) => line.counted_quantity !== '' &&
    Number(line.counted_quantity) !== Number(line.book_quantity)).length;
  return (
    <section className="stock-card" aria-label="Scanner assisted stock count">
      <header className="stock-section-head"><div><h2><ClipboardCheck size={17} /> Scanner-assisted count</h2>
        <p>Book values are previews until posting. The service snapshots authoritative balances and writes one atomic correction.</p></div>
        <span className="stock-state" data-status={posted ? 'POSTED' : 'DRAFT'}>{posted ? `${posted.number} · POSTED` : 'UNPOSTED COUNT'}</span></header>
      <div className="stock-form-body">
        {!posted && <>
          <StockProductPicker branch={selectedBranch} disabled={busy} onPick={(product) => addProduct(product)} />
          <p className="intel-binding-note">Branch: {selectedBranch?.name || 'choose above'}. Loading a phone scan looks up the product but does not enter a quantity or post stock.</p>
        </>}
        {unknown && <div className="stock-error" role="alert"><p>No tenant product matches {unknown.barcode}.</p>
          <div className="stock-actions"><button type="button" className="stock-button" onClick={() => onRegister({ ...unknown, event: null })}>Register product</button>
            {unknown.event && <button type="button" className="stock-button" disabled={busy} onClick={async () => {
              try { await onAcknowledge(unknown.event, 'NOT_FOUND', null, 'count_product_not_found'); setUnknown(null); }
              catch (err) { setError(apiError(err, 'Could not acknowledge the unknown scan.')); }
            }}>Confirm not found</button>}</div></div>}
        {error && <p className="stock-error" role="alert">{error}</p>}
        {notice && <p className="intel-success" role="status">{notice}</p>}

        {!posted ? <>
          <div className="stock-table-scroll"><table className="stock-table">
            <thead><tr><th>Product</th><th>Unit</th><th className="stock-num">Book preview</th><th className="stock-num">Physical count *</th>
              <th className="stock-num">Estimated variance</th><th>Variance reason *</th><th>Remove</th></tr></thead>
            <tbody>{lines.map((line) => {
              const variance = line.counted_quantity === '' ? '' : Number(line.counted_quantity) - Number(line.book_quantity);
              return <tr key={line.product}><td><strong>{line.name}</strong><small>{line.sku}</small></td><td>{line.unit_abbreviation || '—'}</td>
                <td className="stock-num">{quantity(line.book_quantity)}</td><td className="stock-num"><input className="stock-input stock-qty" type="number" min="0" step="0.001"
                  aria-label={`Physical count for ${line.name}`} value={line.counted_quantity} disabled={busy}
                  onChange={(e) => updateLine(line.product, 'counted_quantity', e.target.value)} required /></td>
                <td className="stock-num">{quantity(variance)}</td><td><input className="stock-input" aria-label={`Variance reason for ${line.name}`}
                  value={line.variance_reason} maxLength={255} disabled={busy} placeholder={variance ? 'Required for this estimated variance' : 'Optional if book agrees'}
                  onChange={(e) => updateLine(line.product, 'variance_reason', e.target.value)} /></td>
                <td><button type="button" className="stock-button" aria-label={`Remove ${line.name}`} disabled={busy} onClick={() => removeLine(line.product)}><X size={14} /></button></td></tr>;
            })}{!lines.length && <tr><td colSpan={7} className="stock-empty">Search the catalogue or load a paired-phone scan.</td></tr>}</tbody>
          </table></div>
          <label><span className="stock-label">Count notes / area / shelf</span><textarea className="stock-input" aria-label="Stock count notes"
            value={notes} maxLength={1000} disabled={busy} onChange={(e) => setNotes(e.target.value)} /></label>
        </> : <div className="stock-table-scroll"><table className="stock-table">
          <thead><tr><th>Product</th><th className="stock-num">Authoritative book</th><th className="stock-num">Counted</th>
            <th className="stock-num">Variance</th><th>Reason</th><th className="stock-num">Variance value</th></tr></thead>
          <tbody>{(posted.lines || []).map((line) => <tr key={line.id}><td><strong>{line.product_name}</strong><small>{line.product_sku}</small></td>
            <td className="stock-num">{quantity(line.book_quantity)}</td><td className="stock-num">{quantity(line.counted_quantity)}</td>
            <td className="stock-num">{quantity(line.variance)}</td><td>{line.variance_reason || '—'}</td>
            <td className="stock-num">KES {Number(line.variance_cost || 0).toFixed(2)}</td></tr>)}</tbody>
        </table></div>}
      </div>
      <footer className="stock-bottom"><div className="stock-total">{posted ? `${posted.lines?.length || 0} posted lines · ${scanEvents.length} phone ack(s) pending` :
        `${lines.length} lines · ${estimatedCorrections} estimated corrections · no stock moved`}</div>
        <div className="stock-actions">
          <button type="button" className="stock-button" disabled={busy} onClick={() => onPrint(posted ? postedStockCount(posted) : stockCountWorksheet({
            branchName: selectedBranch?.name, organizationName: selectedBranch?.organization_name, lines, notes,
          }))}><Printer size={14} /> {posted ? 'Print recap & sign-off' : 'Print blind worksheet'}</button>
          {posted && scanEvents.length > 0 && <button type="button" className="stock-button" disabled={busy} onClick={retryAcknowledgements}>Retry phone acknowledgements</button>}
          {(posted || (!postAttempted.current && lines.length > 0)) && <button type="button" className="stock-button" disabled={busy} onClick={startNew}><RotateCcw size={14} /> Start new count</button>}
          {!posted && <button type="button" className="stock-primary" disabled={busy || !lines.length} onClick={post}>
            <ClipboardCheck size={15} /> {busy ? 'Posting…' : postAttempted.current ? 'Retry same count' : 'Review & post count'}</button>}
        </div>
      </footer>
    </section>
  );
}
