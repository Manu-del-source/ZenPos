import React, { useEffect, useRef, useState } from 'react';
import { ScanBarcode, Search } from 'lucide-react';
import api, { apiError } from '../services/api';
import { codeFor, eligibleProduct, matchesCode, unitFor, unwrap } from '../lib/stockDocuments';

// Enter is consumed here, never by the surrounding order/count form. A scan
// picks only an exact barcode/SKU; name searches require a deliberate click.
export default function StockProductPicker({ branch, onPick, disabled = false }) {
  const [query, setQuery] = useState('');
  const [matches, setMatches] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const generation = useRef(0);
  const timerRef = useRef(null);
  const branchId = branch?.id;
  const lookup = async (code, exact = false) => {
    const id = ++generation.current;
    setError('');
    setBusy(true);
    try {
      const { data } = await api.get('/products/', { params: { search: code, page_size: 100 } });
      if (id !== generation.current) return;
      const rows = unwrap(data).filter(product => eligibleProduct(product, branch));
      if (exact) {
        const selected = rows.filter(product => matchesCode(product, code));
        // A paginated search could contain another matching SKU; do not guess.
        if (selected.length === 1 && !data?.next) {
          pick(selected[0]);
          return;
        }
        setError(selected.length > 1 ? 'More than one match. Select the correct product.' : 'Choose a product from the search results.');
      }
      setMatches(rows.slice(0, 20));
    } catch (err) {
      if (id === generation.current) { setError(apiError(err, 'Could not find products')); setMatches([]); }
    } finally {
      if (id === generation.current) setBusy(false);
    }
  };
  const pick = product => {
    ++generation.current;
    setQuery('');
    setMatches([]);
    setError('');
    setBusy(false);
    onPick(product);
  };
  useEffect(() => {
    generation.current++;
    setMatches([]);
    setError('');
    if (!query.trim() || disabled || !branchId) { setBusy(false); return undefined; }
    timerRef.current = setTimeout(() => lookup(query.trim()), 250);
    return () => { clearTimeout(timerRef.current); generation.current++; };
  }, [query, branchId, disabled]);
  const runScan = () => { clearTimeout(timerRef.current); if (query.trim() && !disabled && branchId) lookup(query.trim(), true); };
  return (
    <div className="stock-picker">
      <label className="stock-label" htmlFor="stock-product-search">Scan barcode / find product</label>
      <div className="stock-scan-row">
        <ScanBarcode size={20} aria-hidden="true" />
        <input id="stock-product-search" autoComplete="off" className="stock-input" disabled={disabled || !branchId}
          placeholder="Scan barcode or type a product name / SKU" value={query}
          onChange={event => setQuery(event.target.value)}
          onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); runScan(); } }} />
        <button type="button" className="stock-button" disabled={!query.trim() || disabled || !branchId} onClick={runScan}><Search size={15} /> Find</button>
      </div>
      {busy && <small role="status">Finding products…</small>}
      {error && <small role="status" className="stock-error">{error}</small>}
      {matches.length > 0 && <ul className="stock-matches">
        {matches.map(product => <li key={product.id}><button type="button" onClick={() => pick(product)}>
          <strong>{product.name}</strong><span>{codeFor(product)} · {unitFor(product)}</span>
        </button></li>)}
      </ul>}
    </div>
  );
}
