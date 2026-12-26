import React, { useEffect, useRef, useState } from 'react';
import { ImagePlus, PackagePlus, RotateCcw, Save, Share2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { apiError } from '../services/api';
import {
  recognizeProductImage,
  registerProduct,
  submitSharedCatalogEntry,
} from '../services/productIntelApi';
import { newClientEventId } from '../lib/mobileScanner';
import {
  emptyRegistration,
  isPositiveNumber,
  registrationPayload,
} from '../lib/intelligentScan';

const metadataOf = (seed) => seed?.suggestion?.suggestion || seed?.suggestion || seed?.metadata || {};

export default function IntelRegistrationPanel({
  branch,
  branches,
  references,
  seed,
  onSeedConsumed,
  onAcknowledge,
  onRegistered,
}) {
  const [form, setForm] = useState(emptyRegistration);
  const [barcode, setBarcode] = useState('');
  const [format, setFormat] = useState('');
  const [metadata, setMetadata] = useState({});
  const [event, setEvent] = useState(null);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [ackError, setAckError] = useState('');
  const [recognition, setRecognition] = useState(null);
  const [sharedStatus, setSharedStatus] = useState('');
  const clientKey = useRef(newClientEventId());
  const fileRef = useRef(null);

  const change = (key, value) => setForm((current) => ({ ...current, [key]: value }));
  const applyMetadata = (values) => {
    const clean = values || {};
    setMetadata(clean);
    setForm((current) => ({
      ...current,
      name: clean.name || current.name,
      pack_size: clean.pack_size || current.pack_size,
      // Provider brand/category strings are deliberately not resolved to a
      // tenant UUID implicitly. The operator chooses the local row below.
    }));
  };

  useEffect(() => {
    if (!seed?.barcode) return;
    setBarcode(seed.barcode);
    setFormat(seed.barcode_format || '');
    setEvent(seed.event || null);
    setResult(null);
    setError('');
    setAckError('');
    setSharedStatus('');
    setRecognition(null);
    setForm({ ...emptyRegistration(), name: metadataOf(seed).name || '', pack_size: metadataOf(seed).pack_size || '' });
    setMetadata(metadataOf(seed));
    clientKey.current = newClientEventId();
    onSeedConsumed?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed]);

  const startAnother = () => {
    setForm(emptyRegistration());
    setBarcode('');
    setFormat('');
    setMetadata({});
    setEvent(null);
    setResult(null);
    setError('');
    setAckError('');
    setRecognition(null);
    setSharedStatus('');
    clientKey.current = newClientEventId();
  };

  const acknowledge = async () => {
    if (!event || !result?.id) return;
    setBusy(true);
    setAckError('');
    try {
      const existing = Boolean(result.existing);
      await onAcknowledge(
        event,
        existing ? 'PROCESSED' : 'REGISTERED',
        existing ? null : result.id,
        existing ? 'already_registered' : 'registration_confirmed',
      );
      setEvent(null);
      toast.success(existing ? 'Phone scan acknowledged as already processed.' : 'Phone scan acknowledged as registered.');
    } catch (err) {
      setAckError(apiError(err, 'The product is saved, but the phone was not acknowledged.'));
    } finally {
      setBusy(false);
    }
  };

  const lossCents = Math.round(Number(form.cost_price) * 100) - Math.round(Number(form.price) * 100);
  const lossWarning = Number(form.price) > 0 && lossCents > 0
    ? `Selling price is KES ${(lossCents / 100).toFixed(2)} below cost per unit.`
    : '';

  const submit = async (e) => {
    e.preventDefault();
    setError('');
    setAckError('');
    if (!barcode.trim()) return setError('Enter or scan a barcode.');
    if (!form.name.trim()) return setError('Enter the operator-verified product name.');
    if (!isPositiveNumber(form.price)) return setError('Enter a selling price greater than zero.');
    if (!isPositiveNumber(form.cost_price, { allowZero: true })) return setError('Enter a valid cost price (zero or more).');
    if (!isPositiveNumber(form.opening_quantity, { allowZero: true })) return setError('Opening quantity must be zero or more.');
    if (Number(form.opening_quantity) > 0 && !branch) return setError('Choose a branch before confirming opening stock.');
    if (Number(form.opening_quantity) > 0 && !form.track_inventory) return setError('Opening stock requires inventory tracking.');
    if (form.sale_by_weight && !form.weighted_barcode_code.trim()) return setError('Enter the weighted product code.');
    if (form.supplier && form.supplier_name.trim()) return setError('Choose an existing supplier or enter a new supplier name, not both.');
    if (lossWarning && !window.confirm(`${lossWarning} Register at this price anyway?`)) return undefined;
    if (Number(form.opening_quantity) > 0 && !window.confirm(
      `Register ${form.name} and POST ${form.opening_quantity} opening units at this branch? This creates a stock movement.`,
    )) return undefined;

    setBusy(true);
    try {
      const payload = registrationPayload(form, barcode, branch, clientKey.current, metadata);
      payload.barcode_format = format;
      const { data } = await registerProduct(payload);
      setResult(data);
      onRegistered?.(data);
      toast.success(data.idempotent ? 'Registration retry returned the existing product.' : `${data.name} registered.`);
      if (event && data.id) {
        try {
          await onAcknowledge(event, 'REGISTERED', data.id, 'registration_confirmed');
          setEvent(null);
        } catch (err) {
          setAckError(apiError(err, 'The product is saved, but the phone was not acknowledged. Retry acknowledgement below; do not register it again.'));
        }
      }
      return data;
    } catch (err) {
      const data = err.response?.data;
      if (err.response?.status === 409 && data?.product?.id) {
        const existing = { ...data.product, stock_changed: false, idempotent: true, existing: true };
        setResult(existing);
        setError('This barcode already belongs to a tenant product. Review the returned product; this request created nothing and posted no stock.');
        if (event) setAckError('The product already existed. After verifying it, explicitly acknowledge the phone as processed; do not submit registration again.');
        return existing;
      }
      setError(apiError(err, 'Could not register the product. No stock change was confirmed.'));
      return null;
    } finally {
      setBusy(false);
    }
  };

  const recognize = async (file) => {
    if (!file) return;
    if (file.size > 2_000_000) return setError('Choose an image smaller than 2 MB.');
    setBusy(true);
    setError('');
    try {
      const { data } = await recognizeProductImage(file);
      setRecognition(data);
      if (!data.suggestions?.length) setError('No confident suggestion was returned. Enter the product manually.');
    } catch (err) {
      setRecognition(null);
      setError(apiError(err, 'Recognition is unavailable. Manual registration is still available.'));
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = '';
    }
    return undefined;
  };

  const share = async () => {
    if (!result?.id || result.existing) return;
    setBusy(true);
    setSharedStatus('');
    try {
      const selectedBrand = references.brands.find((row) => row.id === form.brand);
      const selectedCategory = references.categories.find((row) => row.id === form.category);
      const { data } = await submitSharedCatalogEntry({
        barcode,
        barcode_format: format,
        name: form.name.trim(),
        brand: metadata.brand || selectedBrand?.name || '',
        category: metadata.category || selectedCategory?.name || '',
        pack_size: form.pack_size.trim(),
        image_url: metadata.image_url || '',
        source_url: metadata.source_url || '',
        attribution: metadata.attribution || 'ZenPOS contributors',
      });
      setSharedStatus(data.status || 'PENDING');
      toast.success('Shared catalogue submission sent for platform moderation.');
    } catch (err) {
      setSharedStatus(apiError(err, 'Could not submit to the shared catalogue.'));
    } finally {
      setBusy(false);
    }
  };

  const selectedUnit = references.units.find((row) => row.id === form.unit);
  return (
    <section className="stock-card" aria-label="Confirmed product registration">
      <header className="stock-section-head"><div><h2><PackagePlus size={17} /> Product registration</h2>
        <p>Review every commercial value. Suggestions never create a product or opening stock.</p></div>
        <span className="stock-state" data-status={result ? 'POSTED' : 'DRAFT'}>{result ? (result.existing ? 'EXISTING PRODUCT' : 'REGISTERED') : 'OPERATOR CONFIRMATION'}</span></header>
      <form onSubmit={submit}>
        <div className="stock-form-body">
          <div className="stock-grid intel-barcode-grid">
            <label><span className="stock-label">Barcode *</span><input className="stock-input" aria-label="Registration barcode"
              value={barcode} maxLength={64} disabled={busy || Boolean(result)} onChange={(e) => setBarcode(e.target.value)} required /></label>
            <label><span className="stock-label">Symbology</span><select className="stock-input" aria-label="Registration barcode format"
              value={format} disabled={busy || Boolean(result)} onChange={(e) => setFormat(e.target.value)}>
              <option value="">Detect automatically</option><option value="EAN_13">EAN-13</option>
              <option value="EAN_8">EAN-8</option><option value="UPC_A">UPC-A</option>
              <option value="UPC_E">UPC-E</option><option value="CODE_128">Code 128</option>
              <option value="CODE_39">Code 39</option><option value="ITF">ITF</option></select></label>
            <label><span className="stock-label">SKU (leave blank to auto-generate)</span><input className="stock-input" aria-label="Registration SKU"
              value={form.sku} maxLength={64} disabled={busy || Boolean(result)} onChange={(e) => change('sku', e.target.value)} /></label>
            <label><span className="stock-label">Branch for opening stock</span><span className="intel-static-value">
              {branches.find((row) => row.id === branch)?.name || 'No opening stock branch selected'}</span></label>
          </div>
          {!result && (metadata.brand || metadata.category || metadata.pack_size) && <p className="intel-binding-note">
            Unverified suggestion: {metadata.brand || 'no brand'} · {metadata.category || 'no category'} · {metadata.pack_size || 'no pack size'}.
            Choose the matching tenant category/brand below; text is never implicitly converted into a tenant UUID.
          </p>}

          <div className="stock-grid">
            <label className="intel-span-2"><span className="stock-label">Verified product name *</span><input className="stock-input"
              aria-label="Verified product name" value={form.name} maxLength={255} disabled={busy || Boolean(result)}
              onChange={(e) => change('name', e.target.value)} required /></label>
            <label><span className="stock-label">Selling price (KES) *</span><input className="stock-input" aria-label="Selling price"
              type="number" min="0.01" step="0.01" value={form.price} disabled={busy || Boolean(result)}
              onChange={(e) => change('price', e.target.value)} required /></label>
            <label><span className="stock-label">Cost price (KES) *</span><input className="stock-input" aria-label="Cost price"
              type="number" min="0" step="0.01" value={form.cost_price} disabled={busy || Boolean(result)}
              onChange={(e) => change('cost_price', e.target.value)} required /></label>
            <label><span className="stock-label">Pack size</span><input className="stock-input" aria-label="Pack size"
              value={form.pack_size} maxLength={64} disabled={busy || Boolean(result)} onChange={(e) => change('pack_size', e.target.value)} /></label>
            <label><span className="stock-label">Low-stock alert level (units)</span><input className="stock-input" aria-label="Low stock threshold"
              type="number" min="0" step="1" value={form.low_stock_threshold} disabled={busy || Boolean(result)}
              onChange={(e) => change('low_stock_threshold', e.target.value)} /></label>
          </div>

          {!result && lossWarning && <p role="alert" className="stock-error">{lossWarning}</p>}
          <div className="stock-grid intel-reference-grid">
            <ReferenceSelect label="Category" value={form.category} rows={references.categories} disabled={busy || Boolean(result)}
              onChange={(value) => change('category', value)} />
            <ReferenceSelect label="Brand" value={form.brand} rows={references.brands} disabled={busy || Boolean(result)}
              onChange={(value) => change('brand', value)} />
            <ReferenceSelect label="Stock unit" value={form.unit} rows={references.units} disabled={busy || Boolean(result)}
              onChange={(value) => change('unit', value)} optionLabel={(row) => `${row.name} (${row.abbreviation})`} />
            <ReferenceSelect label="Tax rate" value={form.tax_rate || ''} rows={references.taxRates} disabled={busy || Boolean(result)}
              onChange={(value) => change('tax_rate', value)} optionLabel={(row) => `${row.name} (${row.rate}%)`} />
          </div>
          {form.sale_by_weight && selectedUnit && !selectedUnit.allows_fraction && <p className="stock-error" role="alert">
            The selected unit does not allow fractional quantities. Choose a weighing unit.</p>}

          <div className="stock-grid">
            <label><span className="stock-label">Existing supplier</span><select className="stock-input" aria-label="Product supplier"
              value={form.supplier} disabled={busy || Boolean(result) || Boolean(form.supplier_name.trim())}
              onChange={(e) => change('supplier', e.target.value)}><option value="">None</option>
              {references.suppliers.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
            <label><span className="stock-label">Or new supplier name</span><input className="stock-input" aria-label="New supplier name"
              value={form.supplier_name} maxLength={255} disabled={busy || Boolean(result) || Boolean(form.supplier)}
              onChange={(e) => change('supplier_name', e.target.value)} placeholder="Requires purchases.create" /></label>
            <label><span className="stock-label">Opening stock (base units)</span><input className="stock-input" aria-label="Opening quantity"
              type="number" min="0" step={selectedUnit?.allows_fraction ? '0.001' : '1'} value={form.opening_quantity}
              disabled={busy || Boolean(result) || !form.track_inventory} onChange={(e) => change('opening_quantity', e.target.value)} /></label>
            <label><span className="stock-label">Weighted product code</span><input className="stock-input" aria-label="Weighted product code"
              value={form.weighted_barcode_code} maxLength={16} inputMode="numeric" disabled={busy || Boolean(result) || !form.sale_by_weight}
              onChange={(e) => change('weighted_barcode_code', e.target.value.replace(/\D/g, ''))} /></label>
          </div>
          <div className="intel-checks">
            <label><input type="checkbox" checked={form.track_inventory} disabled={busy || Boolean(result)}
              onChange={(e) => change('track_inventory', e.target.checked)} /> Track inventory</label>
            <label><input type="checkbox" checked={form.is_active} disabled={busy || Boolean(result)}
              onChange={(e) => change('is_active', e.target.checked)} /> Active for sale</label>
            <label><input type="checkbox" checked={form.sale_by_weight} disabled={busy || Boolean(result)}
              onChange={(e) => change('sale_by_weight', e.target.checked)} /> Sold by weight</label>
          </div>

          {!result && <div className="intel-ai-box">
            <div><ImagePlus size={17} /><span><strong>Optional image recognition</strong><small>Disabled unless configured. Suggestions still require manual confirmation.</small></span></div>
            <input ref={fileRef} type="file" accept="image/*" aria-label="Product recognition image" disabled={busy}
              onChange={(e) => recognize(e.target.files?.[0])} />
            {!!recognition?.suggestions?.length && <div className="intel-suggestions">{recognition.suggestions.map((suggestion, index) =>
              <button type="button" className="stock-button" key={`${suggestion.name}-${index}`} onClick={() => applyMetadata(suggestion)}>
                Use suggestion: {suggestion.name}</button>)}</div>}
          </div>}

          {error && <p className="stock-error" role="alert">{error}</p>}
          {ackError && <div className="stock-error" role="alert"><p>{ackError}</p>
            <button type="button" className="stock-button" disabled={busy} onClick={acknowledge}>Retry phone acknowledgement</button></div>}
          {result && <div className="intel-success" role="status"><Save size={18} /><div>
            <strong>{result.name} · {result.sku}</strong>
            <p>Product ID {result.id}. {result.existing ? 'Existing product returned; this request changed no stock.' : result.idempotent ? 'Registration retry returned the existing product; no additional stock was posted.' : result.stock_changed ? 'Opening stock was posted.' : 'No opening stock was posted.'}</p>
            {!!result.warnings?.length && <ul>{result.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>}
          </div></div>}
        </div>
        <footer className="stock-bottom"><div className="stock-total">{result ? 'Save complete; review phone/shared actions.' : 'No product or stock is written until you submit.'}</div>
          <div className="stock-actions">
            {result ? <>
              {event && <button type="button" className="stock-primary" disabled={busy} onClick={acknowledge}>
                {result.existing ? 'Confirm phone processed' : 'Confirm phone registered'}</button>}
              {!result.existing && <button type="button" className="stock-button" disabled={busy || Boolean(sharedStatus === 'PENDING')} onClick={share}><Share2 size={14} /> Submit shared metadata</button>}
              <button type="button" className="stock-button" disabled={busy} onClick={startAnother}><RotateCcw size={14} /> Start another</button>
            </> : <button type="submit" className="stock-primary" disabled={busy}><PackagePlus size={15} /> {busy ? 'Registering…' : 'Register product'}</button>}
          </div>
        </footer>
      </form>
      {sharedStatus && <p className="intel-binding-note" role="status">Shared catalogue: {sharedStatus}</p>}
    </section>
  );
}

function ReferenceSelect({ label, value, rows, onChange, disabled, optionLabel }) {
  return <label><span className="stock-label">{label}</span><select className="stock-input" aria-label={label}
    value={value || ''} onChange={(e) => onChange(e.target.value || null)} disabled={disabled}>
    <option value="">Not selected</option>{rows.map((row) => <option key={row.id} value={row.id}>
      {optionLabel ? optionLabel(row) : row.name}</option>)}</select></label>;
}
