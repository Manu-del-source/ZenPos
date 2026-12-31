import React, { useEffect, useRef, useState } from 'react';
import { Search, ScanBarcode, History, ArrowUpRight, X } from 'lucide-react';
import { apiError } from '../services/api';
import { lookupProduct } from '../services/productIntelApi';

export default function IntelLookupPanel({ branch, active, onRegister, onReceive }) {
  const input = useRef(null);
  const [barcode, setBarcode] = useState('');
  const [format, setFormat] = useState('');
  const [result, setResult] = useState(null);
  const [recent, setRecent] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (active && !busy) {
      input.current?.focus();
      input.current?.select();
    }
  }, [active, busy]);

  const runLookup = async (raw, type) => {
    const value = raw.trim();
    if (busy || !value) return;
    setBusy(true);
    setBarcode(value);
    setFormat(type);
    setError('');
    setResult(null);
    try {
      const { data } = await lookupProduct({ barcode: value, barcode_format: type, branch: branch || null });
      setResult(data);
      const name = data.product?.name || data.suggestion?.name || 'Unknown product';
      setRecent(rows => [{ value, type, name, existing: data.status === 'existing' },
        ...rows.filter(row => row.value !== value)].slice(0, 6));
    } catch (err) {
      setError(apiError(err, 'Could not look up this barcode. Try again.'));
    } finally {
      setBusy(false);
    }
  };
  const product = result?.product;
  const suggestion = result?.suggestion || {};
  const seed = { barcode, barcode_format: format };
  return (
    <section className="stock-card scan-lookup" aria-label="Barcode lookup">
      <div className="scan-title">
        <h2>Find a product</h2>
        <span className={focused ? 'scan-ready' : ''} role="status">
          {busy ? 'Searching…' : focused ? 'Ready to scan' : 'Select the barcode field to scan'}
        </span>
      </div>
      <form onSubmit={e => { e.preventDefault(); runLookup(barcode, format); }}>
        <div className="scan-entry">
          <div className="scan-field">
            <ScanBarcode size={26} />
            <input ref={input} aria-label="Lookup barcode" value={barcode} maxLength={64}
              placeholder="Scan or type a barcode" autoComplete="off" spellCheck={false}
              readOnly={busy} onFocus={() => setFocused(true)} onBlur={() => setFocused(false)}
              onChange={e => { setBarcode(e.target.value); setResult(null); setError(''); }} />
            {barcode && <button type="button" disabled={busy} aria-label="Clear barcode"
              onClick={() => { setBarcode(''); setResult(null); setError(''); input.current.focus(); }}><X size={18} /></button>}
          </div>
          <button type="submit" className="stock-primary" disabled={busy || !barcode.trim()}><Search size={18} /> Look up</button>
        </div>
        <div className="scan-help">
          <span>Use a USB scanner or type the code and press <kbd>Enter</kbd>. Looking up an item leaves stock unchanged.</span>
          <details><summary>Barcode format{format ? ' · ' + format.replace('_', '-') : ''}</summary>
            <select className="stock-input" aria-label="Lookup barcode format" value={format} disabled={busy}
              onChange={e => { setFormat(e.target.value); setResult(null); }}>
              <option value="">Detect automatically</option>
                <option value="EAN_13">EAN-13</option><option value="EAN_8">EAN-8</option>
                <option value="UPC_A">UPC-A</option><option value="UPC_E">UPC-E</option>
                <option value="CODE_128">Code 128</option><option value="CODE_39">Code 39</option>
                <option value="ITF">ITF</option>
            </select>
          </details>
        </div>
      </form>
      {error && <p className="stock-error" role="alert">{error}</p>}
      {result?.status === 'existing' && product && <div className="intel-result">
          <div className="intel-result-head"><div><span className="intel-kicker">IN INVENTORY</span>
            <h3>{product.name}</h3><p>Barcode {barcode} · SKU {product.sku}</p></div>
            <span className="stock-state" data-status="POSTED">REGISTERED</span></div>
          <dl className="intel-facts">
            <div><dt>Selling price</dt><dd>KES {Number(product.price).toFixed(2)}</dd></div>
            <div><dt>On hand{branch ? ' at branch' : ''}</dt><dd>{product.branch_stock}</dd></div>
            <div><dt>Available</dt><dd>{product.available_stock}</dd></div>
            <div><dt>Stock unit</dt><dd>{product.unit_abbreviation || '—'}</dd></div>
            {product.cost_price != null && <div><dt>Cost price</dt><dd>KES {Number(product.cost_price).toFixed(2)}</dd></div>}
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
          
          {onReceive && <div className="stock-actions"><button type="button" className="stock-primary"
            onClick={() => onReceive(seed)}>Receive stock <ArrowUpRight size={16} /></button></div>}
        </div>}
        {result?.status === 'new' && <div className="intel-result">
          <div className="intel-result-head"><div><span className="intel-kicker">NEW BARCODE · {barcode}</span>
            <h3>{suggestion.name || 'Unknown product'}</h3><p>Source: {result.source || 'none'}{result.provider ? ` · ${result.provider}` : ''}</p></div>
            <span className="stock-state" data-status="DRAFT">NOT IN INVENTORY</span></div>
          {result.image_path && <img className="intel-product-image" src={result.image_path} alt="Suggested product" />}
          <dl className="intel-facts">
            <div><dt>Brand</dt><dd>{suggestion.brand || 'Not supplied'}</dd></div>
            <div><dt>Category</dt><dd>{suggestion.category || 'Not supplied'}</dd></div>
            <div><dt>Pack size</dt><dd>{suggestion.pack_size || 'Not supplied'}</dd></div>
            <div><dt>Price / cost / opening stock</dt><dd>Must be entered and confirmed</dd></div>
          </dl>
          {result.attribution && <p className="intel-binding-note">Attribution: {result.attribution}{result.source_url ? ` · ${result.source_url}` : ''}</p>}
          {!!result.warnings?.length && <ul className="intel-warnings">{result.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>}

          {onRegister && <div className="stock-actions"><button type="button" className="stock-primary"
            onClick={() => onRegister({ ...seed, suggestion: result })}>Register product <ArrowUpRight size={16} /></button></div>}
        </div>}
      <div className="scan-history">
        <h3><History size={17} /> Recent lookups</h3>
        {!recent.length && <p>Products you look up at this branch will appear here.</p>}
        {recent.map(row => <button type="button" key={row.value} disabled={busy}
          onClick={() => runLookup(row.value, row.type)}>
          <strong>{row.name}</strong><code>{row.value}</code><span>{row.existing ? 'In inventory' : 'New barcode'}</span><ArrowUpRight size={16} />
        </button>)}
      </div>
    </section>
  );
}
