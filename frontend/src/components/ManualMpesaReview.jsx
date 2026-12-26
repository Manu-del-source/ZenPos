import React, { useCallback, useEffect, useState } from 'react';
import api, { apiError } from '../services/api';

export default function ManualMpesaReview() {
  const [page, setPage] = useState(1);
  const [data, setData] = useState({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState(null);
  const [receipt, setReceipt] = useState('');
  const [amount, setAmount] = useState('');
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const response = await api.get('/payments/manual-review/', { params: { page } });
      setData(response.data || {});
    } catch (err) {
      setError(apiError(err, 'Could not load pending statement reviews.'));
    } finally {
      setLoading(false);
    }
  }, [page]);
  useEffect(() => { load(); }, [load]);

  const choose = (row) => {
    setSelected(row); setReceipt(''); setAmount(''); setChecked(false); setError('');
  };
  async function submit(event) {
    event.preventDefault();
    if (!selected || busy || !checked || !amount || (selected.provider_reference && !receipt)) return;
    setBusy(true);
    setError('');
    try {
      await api.post(`/payments/${selected.id}/manual-reconcile/`, { ...(receipt ? { receipt } : {}), amount, confirmed: true });
      choose(null);
      if (page !== 1) setPage(1);
      else await load();
    } catch (err) {
      setError(apiError(err, 'Review could not be recorded.'));
    } finally { setBusy(false); }
  }
  const rows = Array.isArray(data.results) ? data.results : [];
  return (
    <section className="panel mb-5 p-5 space-y-3">
      <div className="flex justify-between gap-2">
        <h2 className="font-bold">Manual M-Pesa statement review</h2>
        <button type="button" className="btn-secondary" disabled={busy || loading} onClick={load}>Refresh</button>
      </div>
      <p className="text-sm text-slate-500">Match staff-confirmed payments against the business's merchant statement. If a receipt does not match, leave it pending and investigate. Review must be done by someone other than the recording cashier.</p>
      {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
      {loading ? <p>Loading…</p> : rows.length === 0 ? <p className="text-sm">No pending reviews on this page.</p> :
        <div className="overflow-x-auto"><table className="w-full text-sm">
          <thead><tr><th className="text-left">Sale / branch</th><th>Merchant / receipt</th><th>Amount (KES)</th><th>Cashier</th><th>Recorded</th><th>Review</th></tr></thead>
          <tbody>{rows.map((row) => <tr key={row.id} className="border-t border-slate-700">
            <td className="py-2">{row.sale_number} · {row.branch_name}</td>
            <td className="text-center">{row.manual_shortcode || 'No merchant account'} · {row.provider_reference || 'No reference'}</td>
            <td className="text-right">{row.amount}</td><td>{row.received_by_name}</td>
            <td>{new Date(row.created_at).toLocaleString('en-KE', { timeZone: 'Africa/Nairobi' })}</td>
            <td><button type="button" className="btn-secondary" disabled={busy} onClick={() => choose(row)}>Match</button></td>
          </tr>)}</tbody>
        </table></div>}
      <div className="flex gap-2">
        <button type="button" className="btn-secondary" disabled={page <= 1 || loading || busy} onClick={() => { choose(null); setPage(page - 1); }}>Previous</button>
        <button type="button" className="btn-secondary" disabled={!data.next || loading || busy} onClick={() => { choose(null); setPage(page + 1); }}>Next</button>
      </div>
      {selected && <form className="space-y-2 rounded-xl border border-slate-600 p-4" onSubmit={submit}>
        <h3 className="font-semibold">Match sale {selected.sale_number}{selected.manual_shortcode ? ` · merchant ${selected.manual_shortcode}` : ''}</h3>
        <label className="block text-sm">Receipt from merchant statement{selected.provider_reference ? '' : ' (optional)'}
          <input className="input w-full" required={Boolean(selected.provider_reference)} maxLength={20} value={receipt} disabled={busy}
            onChange={(event) => { setReceipt(event.target.value.toUpperCase()); setChecked(false); }} />
        </label>
        <label className="block text-sm">Amount from statement (KES)
          <input className="input w-full" type="number" required min="0.01" step="0.01" value={amount} disabled={busy}
            onChange={(event) => { setAmount(event.target.value); setChecked(false); }} />
        </label>
        <label className="flex gap-2 items-start text-sm"><input type="checkbox" checked={checked} disabled={busy}
          onChange={(event) => setChecked(event.target.checked)} />I matched the actual merchant statement, not a customer message.</label>
        <div className="flex gap-2">
          <button type="submit" className="btn-primary" disabled={busy || !checked || !amount || (selected.provider_reference && !receipt)}>Record statement review</button>
          <button type="button" className="btn-secondary" disabled={busy} onClick={() => choose(null)}>Cancel</button>
        </div>
      </form>}
    </section>
  );
}
