import React, { useEffect, useState } from 'react';
import api, { apiError } from '../services/api';
import toast from 'react-hot-toast';

const TEMPLATE = 'name,sku,barcode,price,cost_price,unit_abbreviation,low_stock_threshold,track_inventory,is_active,sale_by_weight,weighted_barcode_code,product_type,specifications,pages,size,variant,pack_size\r\n';
const MAX_FILE_BYTES = 500000;

function downloadCsv(content, name) {
  const blob = new Blob([content], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function CatalogueImport({ canExport, onImported }) {
  const [fileName, setFileName] = useState('');
  const [source, setSource] = useState('');
  const [report, setReport] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function selectFile(event) {
    const file = event.target.files?.[0];
    setSource(''); setReport(null); setFileName(''); setError('');
    if (!file) return;
    if (file.size > MAX_FILE_BYTES) {
      setError('Choose a CSV file under 500 KB with at most 500 products.');
      return;
    }
    setBusy(true);
    try {
      setSource(await file.text());
      setFileName(file.name);
    } catch {
      setError('Unable to read this file.');
    } finally { setBusy(false); }
  }

  async function submit(dryRun) {
    if (!source || busy || (!dryRun && (!report?.dry_run || report.errors.length))) return;
    setBusy(true); setError(''); setReport(null);
    try {
      const { data } = await api.post('/products/import-csv/', { csv: source, dry_run: dryRun });
      setReport(data);
      if (!dryRun && data.created > 0) {
        setSource('');
        toast.success(`${data.created} products created.`);
        onImported();
      }
    } catch (err) {
      if (Array.isArray(err.response?.data?.errors)) setReport(err.response.data);
      else setError(apiError(err, 'Catalogue operation failed. Validate again before retrying.'));
    } finally { setBusy(false); }
  }

  async function exportCatalogue() {
    setBusy(true); setError('');
    try {
      const { data } = await api.get('/products/export-csv/', { responseType: 'blob' });
      downloadCsv(data, 'zenpos-catalogue.csv');
    } catch (err) { setError(apiError(err, 'Could not export the catalogue.')); }
    finally { setBusy(false); }
  }

  return (
    <section className="mb-6 space-y-3 rounded-2xl border border-[#E4DED3] bg-white p-4">
      <h2 className="text-lg font-bold">Bulk catalogue import</h2>
      <p className="text-sm text-slate-600">Import products exported from an existing supermarket system. Save Excel files as CSV UTF-8 and match the downloadable template headers. Validate up to 500 new products per file before creating them; existing products and stock balances are never overwritten. Existing SKU codes are preserved; blank SKUs are generated automatically.</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn-secondary" disabled={busy} onClick={() => downloadCsv(TEMPLATE, 'zenpos-product-template.csv')}>Download template</button>
        {canExport && <button type="button" className="btn-secondary" disabled={busy} onClick={exportCatalogue}>Export catalogue</button>}
      </div>
      <label className="block text-sm font-medium">Product CSV
        <input aria-label="Product CSV" className="mt-2 block max-w-full" type="file" accept=".csv,text/csv" disabled={busy} onChange={selectFile} />
      </label>
      {fileName && <p className="text-sm text-slate-600">{fileName}</p>}
      <div className="flex flex-wrap gap-2">
        <button className="btn-secondary" disabled={busy || !source} onClick={() => submit(true)}>Validate CSV</button>
        <button className="btn-primary" disabled={busy || !source || !report?.dry_run || report.errors.length > 0} onClick={() => submit(false)}>Create products</button>
      </div>
      {busy && <p role="status">Working…</p>}
      {error && <p role="alert" className="text-red-700">{error}</p>}
      {report && <div aria-live="polite" className="space-y-2 text-sm">
        <p>{report.valid} valid rows, {report.errors.length} invalid rows. {report.created} created.</p>
        {report.errors.length > 0 && <ul className="max-h-60 list-disc overflow-y-auto pl-5 text-red-700">
          {report.errors.map(({ row, errors }) => <li key={row}>Row {row}: {Object.entries(errors).map(([field, messages]) => `${field}: ${[].concat(messages).join(', ')}`).join('; ')}</li>)}
        </ul>}
      </div>}
      <p className="text-xs text-slate-500">For weighed goods assign an existing stock unit using its abbreviation. Start stock separately through receiving or stock count. Export is a catalogue report, not a stock backup.</p>
    </section>
  );
}

export function LowStockAlerts() {
  const [branches, setBranches] = useState([]);
  const [branch, setBranch] = useState('');
  const [page, setPage] = useState(1);
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        let more = true;
        let nextPage = 1;
        const rows = [];
        while (more && !cancelled) {
          const { data } = await api.get('/branches/', { params: { page: nextPage++, page_size: 100 } });
          rows.push(...(Array.isArray(data) ? data : data.results || []));
          more = Boolean(data?.next);
        }
        if (!cancelled) {
          const active = rows.filter((row) => row.is_active !== false);
          setBranches(active);
          setBranch(active[0]?.id || '');
        }
      } catch (err) {
        if (!cancelled) setError(apiError(err, 'Could not load branches.'));
      }
    }
    load();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!branch) return undefined;
    let cancelled = false;
    setLoading(true); setReport(null); setError('');
    api.get('/products/low-stock/', { params: { branch, page, page_size: 50 } })
      .then(({ data }) => { if (!cancelled) setReport(data); })
      .catch((err) => { if (!cancelled) setError(apiError(err, 'Could not load low stock alerts.')); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [branch, page, refresh]);

  return (
    <section className="mb-6 space-y-3 rounded-2xl border border-[#E4DED3] bg-white p-4">
      <h2 className="text-lg font-bold">Low-stock alerts</h2>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm font-medium">Branch
          <select aria-label="Low-stock branch" className="input mt-1 block" value={branch} onChange={(event) => { setPage(1); setBranch(event.target.value); }}>
            <option value="">Select a branch</option>
            {branches.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select>
        </label>
        <button className="btn-secondary" disabled={!branch || loading} onClick={() => setRefresh((value) => value + 1)}>Refresh alerts</button>
      </div>
      {loading && <p role="status">Loading branch stock…</p>}
      {error && <p role="alert" className="text-red-700">{error}</p>}
      {report && <>
        <p className="text-sm font-medium">{report.count} products at or below their reorder threshold.</p>
        {report.results.length > 0 && <div className="overflow-x-auto"><table className="w-full text-left text-sm">
          <thead><tr><th className="p-2">Product</th><th className="p-2">Branch stock</th><th className="p-2">Reorder at</th></tr></thead>
          <tbody>{report.results.map((row) => <tr key={row.id} className="border-t">
            <td className="p-2">{row.name}<span className="block text-xs text-slate-500">{row.sku}</span></td>
            <td className="p-2 text-amber-700">{row.has_branch_balance ? `${row.branch_quantity} ${row.unit_abbreviation}` : 'No branch balance recorded'}</td>
            <td className="p-2">{row.low_stock_threshold} {row.unit_abbreviation}</td>
          </tr>)}</tbody>
        </table></div>}
        <div className="flex items-center justify-between">
          <button className="btn-secondary" disabled={!report.previous} onClick={() => setPage(page - 1)}>Previous alerts</button>
          <span>Page {page}</span>
          <button className="btn-secondary" disabled={!report.next} onClick={() => setPage(page + 1)}>Next alerts</button>
        </div>
      </>}
      <p className="text-xs text-slate-500">A missing branch balance is flagged for verification, not treated as a confirmed physical stock count.</p>
    </section>
  );
}

export function WeightedBarcodeSettings() {
  const [format, setFormat] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    api.get('/products/weighted-barcode-format/')
      .then(({ data }) => {
        if (!cancelled) setFormat(data || {
          name: 'Default scale label', barcode_length: 13, prefix: '',
          product_code_start: 2, product_code_length: 5,
          quantity_start: 7, quantity_length: 5, quantity_decimal_places: 3,
          verify_ean13_check_digit: false, is_active: true,
        });
      })
      .catch((err) => { if (!cancelled) setError(apiError(err, 'Could not load the scale barcode format.')); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, []);

  async function save(event) {
    event.preventDefault();
    if (!format || saving) return;
    setSaving(true); setError('');
    try {
      const { data } = await api.put('/products/weighted-barcode-format/', format);
      setFormat(data);
      toast.success('Weighted barcode format saved');
    } catch (err) { setError(apiError(err, 'Could not save the scale barcode format.')); }
    finally { setSaving(false); }
  }

  if (loading) return <p role="status" className="text-sm text-slate-600">Loading scale barcode settings…</p>;
  if (!format) return error ? <p role="alert" className="text-sm text-red-700">{error}</p> : null;
  const numberFields = [
    ['barcode_length', 'Barcode length'], ['product_code_start', 'Product code start index'],
    ['product_code_length', 'Product code digits'], ['quantity_start', 'Quantity start index'],
    ['quantity_length', 'Quantity digits'], ['quantity_decimal_places', 'Quantity decimal places'],
  ];
  return <form onSubmit={save} className="space-y-3 rounded-xl border border-[#E4DED3] bg-white p-4">
    <h3 className="font-bold">Weighted barcode format</h3>
    <p className="text-xs text-slate-600">Match the scale label settings. Positions start at zero; product codes must match each weighted product’s scale code. This parser does not infer or guess other barcode layouts.</p>
    <label className="block text-sm">Format name<input className="input mt-1 w-full" value={format.name} maxLength={80} onChange={(e) => setFormat({ ...format, name: e.target.value })} /></label>
    <label className="block text-sm">Required prefix<input className="input mt-1 w-full" value={format.prefix} maxLength={8} onChange={(e) => setFormat({ ...format, prefix: e.target.value })} /></label>
    <div className="grid gap-3 sm:grid-cols-2">{numberFields.map(([key, label]) => <label key={key} className="block text-sm">{label}<input className="input mt-1 w-full" type="number" min={key.endsWith('_start') || key === 'quantity_decimal_places' ? 0 : 1} max={key === 'quantity_decimal_places' ? 3 : undefined} value={format[key]} onChange={(e) => setFormat({ ...format, [key]: Number(e.target.value) })} /></label>)}</div>
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={format.verify_ean13_check_digit} onChange={(e) => setFormat({ ...format, verify_ean13_check_digit: e.target.checked })} /> Verify EAN-13 check digit</label>
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={format.is_active} onChange={(e) => setFormat({ ...format, is_active: e.target.checked })} /> Enable weighted barcode parsing</label>
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    <button className="btn-primary" disabled={saving}>{saving ? 'Saving…' : 'Save barcode format'}</button>
  </form>;
}

export default function CatalogueTools({ user, canCreate, canUpdate, onImported, importRequest = 0 }) {
  const [panel, setPanel] = useState('');
  useEffect(() => { if (importRequest && canCreate) setPanel('import'); }, [importRequest, canCreate]);
  const permissions = user.permissions || [];
  const canSeeAlerts = user.is_superuser || ['products.view', 'inventory.view', 'branches.view'].every((code) => permissions.includes(code));
  return (
    <>
      <div className="mb-4 flex flex-wrap gap-2">
        {canCreate && <button className="btn-secondary" onClick={() => setPanel(panel === 'import' ? '' : 'import')}>Import / export catalogue</button>}
        {canSeeAlerts && <button className="btn-secondary" onClick={() => setPanel(panel === 'alerts' ? '' : 'alerts')}>Low-stock alerts</button>}
        {canUpdate && <button className="btn-secondary" onClick={() => setPanel(panel === 'weighted' ? '' : 'weighted')}>Weighted barcode format</button>}
      </div>
      {panel === 'import' && <CatalogueImport canExport={canUpdate} onImported={onImported} />}
      {panel === 'alerts' && <LowStockAlerts />}
      {panel === 'weighted' && canUpdate && <WeightedBarcodeSettings />}
    </>
  );
}
