import React, { useEffect, useState } from 'react';
import { Search, ScanBarcode } from 'lucide-react';
import { apiError } from '../services/api';
import { lookupProduct } from '../services/productIntelApi';

export default function IntelLookupPanel({
  branch,
  branches,
  seed,
  mode,
  onSeedConsumed,
  onRegister,
  onAcknowledge,
}) {
  const [barcode, setBarcode] = useState('');
  const [format, setFormat] = useState('');
  const [result, setResult] = useState(null);
  const [event, setEvent] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [ackError, setAckError] = useState('');

  const runLookup = async (value = barcode, barcodeFormat = format, scanEvent = null) => {
    if (!String(value).trim()) {
      setError('Enter or scan a barcode first.');
      return null;
    }
    setBusy(true);
    setError('');
    setAckError('');
    setResult(null);
    setEvent(scanEvent);
    try {
      const { data } = await lookupProduct({
        barcode: value,
        barcode_format: barcodeFormat,
        branch: branch || null,
      });
      setBarcode(value);
      setFormat(barcodeFormat || '');
      setResult(data);
      return data;
    } catch (err) {
      setError(apiError(err, 'Could not look up that barcode.'));
      return null;
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!seed?.barcode) return;
    setBarcode(seed.barcode);
    setFormat(seed.barcode_format || '');
    setEvent(seed.event || null);
    onSeedConsumed?.();
    runLookup(seed.barcode, seed.barcode_format || '', seed.event || null);
    // A loaded phone scan is one explicit lookup request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed]);

  const acknowledge = async (outcome, product = null, reason = '') => {
    if (!event) return;
    setBusy(true);
    setAckError('');
    try {
      await onAcknowledge(event, outcome, product, reason);
      setEvent(null);
    } catch (err) {
      setAckError(apiError(err, 'The lookup completed, but the phone was not acknowledged.'));
    } finally {
      setBusy(false);
    }
  };

  const product = result?.product;
  const suggestion = result?.suggestion || {};
  return (
    <section className="stock-card" aria-label="Intelligent product lookup">
      <header className="stock-section-head"><div><h2><ScanBarcode size={17} /> Barcode lookup</h2>
        <p>Tenant catalogue first, then opt-in cached/shared/external metadata. Lookup never changes stock.</p></div>
        <span className="stock-state" data-status="DRAFT">PREVIEW ONLY</span></header>
      <div className="stock-form-body">
        <form onSubmit={(e) => { e.preventDefault(); setEvent(null); runLookup(); }}>
          <div className="stock-grid intel-barcode-grid">
            <label><span className="stock-label">Barcode *</span>
              <input className="stock-input" aria-label="Lookup barcode" value={barcode} maxLength={64}
                onChange={(e) => setBarcode(e.target.value)} placeholder="Scan or type a retail/internal code" autoFocus />
            </label>
            <label><span className="stock-label">Symbology (optional)</span>
              <select className="stock-input" aria-label="Lookup barcode format" value={format}
                onChange={(e) => setFormat(e.target.value)}>
                <option value="">Detect automatically</option>
                <option value="EAN_13">EAN-13</option><option value="EAN_8">EAN-8</option>
                <option value="UPC_A">UPC-A</option><option value="UPC_E">UPC-E</option>
                <option value="CODE_128">Code 128</option><option value="CODE_39">Code 39</option>
                <option value="ITF">ITF</option>
              </select>
            </label>
            <label><span className="stock-label">Branch</span>
              <span className="intel-static-value">{branches.find((row) => row.id === branch)?.name || 'All accessible stock'}</span>
            </label>
            <button type="submit" className="stock-primary" disabled={busy}><Search size={15} /> {busy ? 'Looking up…' : 'Look up'}</button>
          </div>
        </form>
        {error && <p className="stock-error" role="alert">{error}</p>}
        {ackError && <div className="stock-error" role="alert"><p>{ackError}</p>
          <button type="button" className="stock-button" disabled={busy}
            onClick={() => acknowledge(product ? 'LOOKED_UP' : 'NOT_FOUND', product?.id || null, product ? 'lookup_completed' : 'lookup_not_found')}>
            Retry phone acknowledgement
          </button></div>}

        {result?.status === 'existing' && product && <div className="intel-result">
          <div className="intel-result-head"><div><span className="intel-kicker">EXISTING TENANT PRODUCT</span>
            <h3>{product.name}</h3><p>{product.sku} · {product.barcodes?.join(', ')}</p></div>
            <span className="stock-state" data-status="POSTED">NO STOCK CHANGE</span></div>
          <dl className="intel-facts">
            <div><dt>Selling price</dt><dd>KES {Number(product.price).toFixed(2)}</dd></div>
            <div><dt>On hand{branch ? ' at branch' : ''}</dt><dd>{product.branch_stock}</dd></div>
            <div><dt>Available</dt><dd>{product.available_stock}</dd></div>
            <div><dt>Stock unit</dt><dd>{product.unit_abbreviation || '—'}</dd></div>
            {product.cost_price !== undefined && <div><dt>Cost price</dt><dd>KES {Number(product.cost_price).toFixed(2)}</dd></div>}
            <div><dt>Low-stock threshold</dt><dd>{product.low_stock_threshold}</dd></div>
          </dl>
          {!!result.receiving?.open_purchase_orders?.length && <div className="intel-context">
            <h4>Open purchase orders</h4>{result.receiving.open_purchase_orders.map((order) =>
              <p key={order.id}>{order.number} · {order.supplier_name} · {order.outstanding_quantity} outstanding</p>)}
          </div>}
          {!!result.receiving?.pending_receipts?.length && <div className="intel-context">
            <h4>Pending receipt drafts — not yet stock</h4>{result.receiving.pending_receipts.map((row) =>
              <p key={`${row.grn}-${row.quantity_received}`}>{row.grn_number} · {row.quantity_received} accepted units · {row.grn_status}</p>)}
          </div>}
          {event && <div className="stock-actions">
            <button type="button" className="stock-primary" disabled={busy}
              onClick={() => acknowledge('LOOKED_UP', product.id, 'lookup_completed')}>Confirm looked up</button>
            <button type="button" className="stock-button" disabled={busy}
              onClick={() => acknowledge('REJECTED', null, 'dismissed')}>Dismiss scan</button>
          </div>}
        </div>}

        {result?.status === 'new' && <div className="intel-result">
          <div className="intel-result-head"><div><span className="intel-kicker">NO TENANT PRODUCT — METADATA ONLY</span>
            <h3>{suggestion.name || 'Unknown product'}</h3><p>Source: {result.source || 'none'}{result.provider ? ` · ${result.provider}` : ''}</p></div>
            <span className="stock-state" data-status="DRAFT">REGISTRATION REQUIRED</span></div>
          {result.image_path && <img className="intel-product-image" src={result.image_path} alt="Suggested product" />}
          <dl className="intel-facts">
            <div><dt>Brand</dt><dd>{suggestion.brand || 'Not supplied'}</dd></div>
            <div><dt>Category</dt><dd>{suggestion.category || 'Not supplied'}</dd></div>
            <div><dt>Pack size</dt><dd>{suggestion.pack_size || 'Not supplied'}</dd></div>
            <div><dt>Price / cost / opening stock</dt><dd>Must be entered and confirmed</dd></div>
          </dl>
          {result.attribution && <p className="intel-binding-note">Attribution: {result.attribution}{result.source_url ? ` · ${result.source_url}` : ''}</p>}
          {!!result.warnings?.length && <ul className="intel-warnings">{result.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>}
          <div className="stock-actions">
            <button type="button" className="stock-primary" onClick={() => onRegister({ barcode, barcode_format: format, suggestion: result, event })}>Review registration</button>
            {event && <button type="button" className="stock-button" disabled={busy}
              onClick={() => acknowledge('NOT_FOUND', null, 'lookup_not_found')}>Confirm not found</button>}
          </div>
        </div>}
        {!result && !error && <p className="intel-empty">Commercial values are never invented from a barcode or provider.</p>}
      </div>
    </section>
  );
}
