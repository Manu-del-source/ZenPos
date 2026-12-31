import React, { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';

const fields = ['sales', 'collected', 'returns', 'refunded', 'net'];
const today = () => new Date(Date.now() + 10800000).toISOString().slice(0, 10);
const local = date => new Date(date).toLocaleString('en-KE', { timeZone: 'Africa/Nairobi' });

function Verification({ value }) {
  const [image, setImage] = useState('');
  async function show() {
    if (image) return setImage('');
    try {
      const qr = await import('qrcode');
      setImage(await qr.default.toDataURL(value, { width: 200 }));
    } catch { toast.error('Cannot display the supplied QR data.'); }
  }
  return <><button className="underline" onClick={show}>{image ? 'Hide' : 'Show QR'}</button>
    {image && <img alt="Invoice verification" src={image} />}</>;
}

function Profile({ data }) {
  const [busy, setBusy] = useState(false);
  async function save(event) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const status = form.get('vat');
    setBusy(true);
    try {
      await api.post('/analytics/tax_profile/', {
        tax_pin: form.get('pin').trim().toUpperCase(),
        vat_registered: status === '' ? null : status === 'yes',
      });
      toast.success('Business tax settings saved.');
    } catch (err) { toast.error(apiError(err, 'Could not save tax settings. Check the PIN.')); }
    finally { setBusy(false); }
  }
  const profile = data.profile;
  return <details className="py-3 border-t">
    <summary className="font-bold cursor-pointer">Business tax settings</summary>
    <p className="my-2 text-sm">For back-office records only. These details leave checkout and receipts unchanged.</p>
    <form onSubmit={save}>
      <fieldset disabled={!data.editable || busy} className="flex gap-3 flex-wrap items-end">
        <label>KRA PIN<input className="input uppercase" name="pin" maxLength={11} pattern="[A-Za-z][0-9]{9}[A-Za-z]" defaultValue={profile.tax_pin} /></label>
        <label>VAT registration<select className="input" name="vat"
          defaultValue={profile.vat_registered == null ? '' : profile.vat_registered ? 'yes' : 'no'}>
          <option value="">Unconfirmed</option><option value="yes">Registered</option><option value="no">Unregistered</option>
        </select></label>
        {data.editable && <button className="btn-primary">{busy ? 'Saving…' : 'Save settings'}</button>}
      </fieldset>
    </form>
    <p className="mt-3 text-sm">Current tax bands · {data.rates.map(r => r.name + ' ' + r.rate + '% ' + (r.is_inclusive ? 'inclusive' : 'exclusive')).join(' · ') || 'None configured'}</p>
  </details>;
}

export default function VatReport() {
  const [query, setQuery] = useState(() => ({ date: today(), interval: 'day', branch: '', page: 1 }));
  const [result, setResult] = useState(null);
  const [branches, setBranches] = useState([]);
  const [error, setError] = useState('');
  const data = result?.query === query && result.data;
  const change = patch => { setError(''); setQuery({ ...query, page: 1, ...patch }); };
  const params = { ...query, branch: query.branch || undefined };
  useEffect(() => {
    let live = true;
    if (query.date) api.get('/analytics/vat/', { params }).then(({ data }) => {
      if (!live) return;
      setBranches(data.branches);
      setResult({ query, data });
    }).catch(err => { if (live) setError(apiError(err, 'VAT report unavailable.')); });
    return () => { live = false; };
  }, [query]);

  async function download(kind) {
    try {
      const response = await api.get('/analytics/vat/', { params: { ...params, export: kind }, responseType: 'blob' });
      const link = document.createElement('a');
      link.href = URL.createObjectURL(response.data);
      link.download = 'VAT-' + query.interval + '-' + query.date + '.' + kind;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    } catch { toast.error('Could not download the VAT report.'); }
  }
  const money = value => Number(value).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const total = (key, category) => data.rows.reduce((sum, r) =>
    !category || r.category === category ? sum + Math.round(Number(r[key]) * 100) : sum, 0) / 100;
  const taxable = () => total('sales', 'Standard-rated') + total('sales', 'Zero-rated');
  return <section className="panel mb-6 p-5 space-y-4">
    <div className="flex flex-wrap items-center gap-3">
      <h2 className="text-xl font-bold mr-auto">VAT &amp; eTIMS</h2>
      <select aria-label="VAT period" className="input !w-auto" value={query.interval}
        onChange={e => change({ interval: e.target.value, date: query.date || today() })}>
        <option value="day">Daily</option><option value="month">Monthly</option>
      </select>
      <input aria-label="VAT date" className="input !w-auto" type={query.interval === 'month' ? 'month' : 'date'}
        value={query.interval === 'month' ? query.date.slice(0,7) : query.date}
        onChange={e => change({ date: e.target.value && e.target.value + (query.interval === 'month' ? '-01' : '') })} />
      <select aria-label="VAT branch" className="input !w-auto" value={query.branch} onChange={e => change({ branch: e.target.value })}>
        <option value="">All accessible branches</option>
        {branches.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
      </select>
      <button className="btn-secondary" onClick={() => change({})}>Refresh VAT</button>
    </div>
    {error ? <p role="alert">{error}</p> : !data ? <p role="status">{query.date ? 'Loading VAT…' : 'Choose a period.'}</p> : <>
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
        {[['Taxable sales', taxable()], ['Exempt sales', total('sales','Exempt')], ['VAT collected', total('collected')],
          ['VAT refunded', total('refunded')], ['Net VAT', total('net')]].map(([label,value]) =>
          <div key={label} className="rounded-xl bg-stone-100 p-3"><small>{label}</small>
            <strong className="block tabular-nums">{data.currency} {money(value)}</strong></div>)}
      </div>
      <p className="text-sm">Nairobi time · Paid sales before VAT and returns. Taxable sales include zero-rated items. Refunds use the completion date. Net VAT excludes input tax.</p>
      {data.rows.some(r => r.category === 'Unclassified') && <p className="text-amber-800">Review unclassified bands before using these totals.</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-sm whitespace-nowrap text-right">
          <thead><tr>{['Branch','Category','Tax band','Sales','VAT collected','Returns','VAT refunded','Net VAT'].map(h => <th className="p-2" key={h}>{h}</th>)}</tr></thead>
          <tbody>{data.rows.map((r,i) => <tr key={i} className="border-t">
            <td>{r.branch}</td><td>{r.category}</td><td>{r.band} {r.rate != null && r.rate + '%'}</td>
            {fields.map(f => <td className="p-2 tabular-nums" key={f}>{money(r[f])}</td>)}</tr>)}</tbody>
        </table>
        {!data.rows.length && <p className="py-3">No settled sales or completed returns for this period.</p>}
      </div>
      <div className="flex gap-2">
        <button className="btn-secondary" onClick={() => download('xlsx')}>Excel</button>
        <button className="btn-secondary" onClick={() => download('csv')}>CSV</button>
      </div>
      <Profile data={data} />
      <div className="border-t pt-3">
        <h3 className="font-bold">eTIMS submission tracking</h3>
        <p className="text-sm mb-2">Local records only. This screen does not transmit invoices to KRA.</p>
        <div className="overflow-x-auto">
          <table className="text-sm w-full text-left whitespace-nowrap">
            <thead><tr>{['Sale','Invoice status','Submission','Submitted','Fiscal number (UIN)','Verification'].map(h => <th className="p-2" key={h}>{h}</th>)}</tr></thead>
            <tbody>{data.documents.map(doc => <tr key={doc.sale_number} className="border-t">
              <td className="p-2">{doc.sale_number}<small className="block">{local(doc.created_at)}</small></td>
              <td>{doc.status || 'No invoice'}</td><td>{doc.submission_status || '—'}</td>
              <td>{doc.submitted_at ? local(doc.submitted_at) : '—'}</td><td>{doc.uin || '—'}</td>
              <td>{doc.verification_qr && doc.uin && doc.status === 'ISSUED' && doc.submission_status === 'ACCEPTED'
                ? <Verification value={doc.verification_qr} /> : '—'}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {!data.documents.length && <p>No paid sales in this period.</p>}
        {(data.more || query.page > 1) && <div className="flex items-center justify-end gap-3">
          <button className="btn-secondary" disabled={query.page === 1} onClick={() => change({page:query.page-1})}>Previous</button>
          {query.page}<button className="btn-secondary" disabled={!data.more} onClick={() => change({page:query.page+1})}>Next</button>
        </div>}
      </div>
    </>}
  </section>;
}
