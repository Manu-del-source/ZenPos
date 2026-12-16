import React, { useEffect, useState } from 'react';
import api, { apiError } from '../services/api';
import { saveCsv } from '../lib/csvDownload';

function todayDate() {
  // A date picker is initialized using the browser's business-day clock.
  // The backend interprets the explicitly selected date in the org timezone.
  const now = new Date();
  return [now.getFullYear(), String(now.getMonth() + 1).padStart(2, '0'), String(now.getDate()).padStart(2, '0')].join('-');
}

const money = (value, currency) => value === '' || value == null
  ? 'Not recorded'
  : `${currency} ${Number(value).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const totalsFields = [
  ['opening_cash', 'Opening floats'], ['cash_sales', 'Cash sales'],
  ['cash_refunds', 'Cash refunds'], ['manual_in', 'Other cash in'],
  ['manual_out', 'Other cash out'], ['cash_drops', 'Cash drops'],
  ['expected_cash', 'Expected cash'], ['counted_cash', 'Counted cash'],
  ['cash_variance', 'Variance'],
];

export default function DailyCloseout() {
  const [branches, setBranches] = useState([]);
  const [branch, setBranch] = useState('');
  const [date, setDate] = useState(todayDate);
  const [report, setReport] = useState(null);
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState(null);
  const [loading, setLoading] = useState(false);
  const [branchLoading, setBranchLoading] = useState(true);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    async function loadBranches() {
      try {
        let nextPage = 1;
        let more = true;
        const rows = [];
        while (more && !cancelled) {
          const { data } = await api.get('/branches/', { params: { page: nextPage++, page_size: 100 } });
          rows.push(...(Array.isArray(data) ? data : data.results || []));
          more = Boolean(data?.next);
        }
        if (!cancelled) { setBranches(rows); setBranch(rows[0]?.id || ''); }
      } catch (err) {
        if (!cancelled) setError(apiError(err, 'Could not load branches.'));
      } finally { if (!cancelled) setBranchLoading(false); }
    }
    loadBranches();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!query) return undefined;
    let cancelled = false;
    setLoading(true); setReport(null); setError('');
    api.get('/cash-sessions/daily-closeout/', { params: { ...query, page, page_size: 50 } })
      .then(({ data }) => { if (!cancelled) setReport(data); })
      .catch((err) => { if (!cancelled) setError(apiError(err, 'Could not load shift closeout.')); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [query, page]);

  function run(event) {
    event.preventDefault();
    if (!branch || !date) return;
    setPage(1); setQuery({ branch, date });
  }

  async function download() {
    if (!query || !report || exporting) return;
    setExporting(true); setError('');
    try {
      const { data } = await api.get('/cash-sessions/daily-closeout/', {
        params: { ...query, download: 'csv' }, responseType: 'blob',
      });
      saveCsv(data, `zenpos-closeout-${query.date}.csv`);
    } catch (err) { setError(apiError(err, 'Could not download the report.')); }
    finally { setExporting(false); }
  }

  return (
    <section className="mb-6 space-y-4 rounded-2xl border border-[#E4DED3] bg-white p-5 text-[#171715]">
      <div><h2 className="text-lg font-bold">Daily cash closeout</h2><p className="text-sm text-slate-600">Review closed tills by business date. This operational drawer report is not a statutory fiscal Z report or total sales report.</p></div>
      <form className="flex flex-wrap items-end gap-3" onSubmit={run}>
        <label className="text-sm font-medium">Branch
          <select aria-label="Closeout branch" className="input mt-1 block" value={branch} onChange={(event) => setBranch(event.target.value)} required disabled={branchLoading || loading}>
            <option value="">Select branch</option>
            {branches.map((row) => <option value={row.id} key={row.id}>{row.name}</option>)}
          </select>
        </label>
        <label className="text-sm font-medium">Business date
          <input aria-label="Closeout date" className="input mt-1 block" type="date" value={date} onChange={(event) => setDate(event.target.value)} required disabled={loading} />
        </label>
        <button className="btn-primary" type="submit" disabled={loading || !branch || !date}>Run closeout</button>
        <button className="btn-secondary" type="button" disabled={!report || exporting || loading} onClick={download}>Download closeout CSV</button>
      </form>
      {error && <p role="alert" className="text-red-700">{error}</p>}
      {loading && <p role="status">Loading closed shifts…</p>}
      {report && <>
        <p className="font-semibold">{report.branch} · {report.date} ({report.timezone}) · {report.count} closed shifts</p>
        {report.incomplete_sessions > 0 && <p role="alert" className="text-amber-700">{report.incomplete_sessions} closed shifts have missing cash snapshots. Totals exclude missing values; investigate before reconciling.</p>}
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
          {totalsFields.map(([key, label]) => <div className="rounded-lg border border-[#E4DED3] p-3" key={key}><div className="text-xs text-slate-600">{label}</div><div className="font-bold">{money(report.totals[key], report.currency)}</div></div>)}
        </div>
        <div className="overflow-x-auto"><table className="w-full whitespace-nowrap text-left text-sm">
          <thead><tr>{['Till', 'Cashier', 'Closed at', 'Expected', 'Counted', 'Variance', 'Reviewed'].map((head) => <th className="p-2" key={head}>{head}</th>)}</tr></thead>
          <tbody>{report.results.map((row) => <tr key={row.session_id} className="border-t">
            <td className="p-2">{row.till}</td><td className="p-2">{row.opened_by}</td>
            <td className="p-2">{row.closed_at.slice(0, 16).replace('T', ' ')}</td>
            <td className="p-2">{money(row.expected_cash, row.currency)}</td><td className="p-2">{money(row.counted_cash, row.currency)}</td>
            <td className="p-2">{money(row.cash_variance, row.currency)}</td><td className="p-2">{row.reviewed_by || 'Not reviewed'}</td>
          </tr>)}</tbody>
        </table></div>
        <div className="flex items-center justify-between">
          <button className="btn-secondary" disabled={!report.previous} onClick={() => setPage(page - 1)}>Previous shifts</button>
          <span>Page {page}</span>
          <button className="btn-secondary" disabled={!report.next} onClick={() => setPage(page + 1)}>Next shifts</button>
        </div>
      </>}
      <p className="text-xs text-slate-500">Shifts are counted on the date they closed, including overnight shifts. Opening float and manual movements are not revenue. Open shifts are excluded.</p>
    </section>
  );
}
