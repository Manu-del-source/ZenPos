import { printTill } from '../lib/tillReceipt';
import React, { useEffect, useState } from 'react';
import api, { apiError } from '../services/api';
import { saveCsv } from '../lib/csvDownload';
import toast from 'react-hot-toast';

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
  ['opening_cash', 'Opening floats'], ['cash_sales', 'Cash sales after cards'],
  ['card_total', 'Card payments declared'], ['mpesa_total', 'M-Pesa received (not drawer cash)'],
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
  const [xReport, setXReport] = useState(null);
  const [zReport, setZReport] = useState(null);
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
    setPage(1); setXReport(null); setZReport(null); setQuery({ branch, date });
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

  async function loadXReport() {
    if (!query || loading) return;
    setError(''); setXReport(null); setZReport(null);
    try {
      try {
        const { data } = await api.get('/cash-sessions/z-report/', { params: query });
        setZReport(data);
      } catch (zError) {
        if (zError.response?.status !== 404) throw zError;
        const { data } = await api.get('/cash-sessions/x-report/', { params: query });
        setXReport(data);
      }
    } catch (err) { setError(apiError(err, 'Could not load the live X report.')); }
  }

  async function finalizeZReport() {
    if (!query || !xReport || exporting) return;
    if (!window.confirm('Finalize this branch business day? This creates the permanent Z report and prevents further sales or till openings for this date.')) return;
    setExporting(true); setError('');
    try {
      const { data } = await api.post('/cash-sessions/z-report/', query);
      setZReport(data); setXReport(null);
      toast.success('Z report finalized');
    } catch (err) { setError(apiError(err, 'Could not finalize the Z report.')); }
    finally { setExporting(false); }
  }

  async function downloadZReport() {
    if (!query || !zReport || exporting) return;
    setExporting(true); setError('');
    try {
      const { data } = await api.get('/cash-sessions/z-report/', {
        params: { ...query, download: 'csv' }, responseType: 'blob',
      });
      saveCsv(data, `zenpos-z-report-${query.date}.csv`);
    } catch (err) { setError(apiError(err, 'Could not download the Z report.')); }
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
        <button className="btn-secondary" type="button" disabled={!report || loading} onClick={loadXReport}>Run X report</button>
        {xReport && <button className="btn-primary" type="button" disabled={exporting} onClick={finalizeZReport}>{exporting ? 'Finalizing…' : 'Finalize Z report'}</button>}
        {zReport && <>
          <button className="btn-secondary" type="button" disabled={exporting} onClick={downloadZReport}>Download Z report CSV</button>
          <button className="btn-secondary" type="button" onClick={() => window.print()}>Print / Save PDF</button>
        </>}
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
          <thead><tr>{['Till', 'Cashier', 'Closed at', 'Card', 'M-Pesa (not cash)', 'Expected', 'Counted', 'Variance', 'Reviewed', 'Receipt'].map((head) => <th className="p-2" key={head}>{head}</th>)}</tr></thead>
          <tbody>{report.results.map((row) => <tr key={row.session_id} className="border-t">
            <td className="p-2">{row.till}</td><td className="p-2">{row.opened_by}</td>
            <td className="p-2">{row.closed_at.slice(0, 16).replace('T', ' ')}</td>
            <td className="p-2">{money(row.card_total, row.currency)}</td>
            <td className="p-2">{money(row.mpesa_total, row.currency)}</td>
            <td className="p-2">{money(row.expected_cash, row.currency)}</td><td className="p-2">{money(row.counted_cash, row.currency)}</td>
            <td className="p-2">{money(row.cash_variance, row.currency)}</td><td className="p-2">{row.reviewed_by || 'Not reviewed'}</td>
            <td><button className="btn-secondary" onClick={async () => {
              try {
                const { data } = await api.get('/cash-sessions/' + row.session_id + '/');
                if (!data.till_report) return toast.error('No saved receipt for this older session.');
                printTill(data.till_report);
              } catch (error) { toast.error(apiError(error, 'Could not print till receipt.')); }
            }}>Reprint</button></td>
          </tr>)}</tbody>
        </table></div>
        <div className="flex items-center justify-between">
          <button className="btn-secondary" disabled={!report.previous} onClick={() => setPage(page - 1)}>Previous shifts</button>
          <span>Page {page}</span>
          <button className="btn-secondary" disabled={!report.next} onClick={() => setPage(page + 1)}>Next shifts</button>
        </div>
      </>}
      {(xReport || zReport) && (() => {
        const snapshot = zReport?.snapshot || xReport;
        return <section className="space-y-3 rounded-xl border border-slate-300 bg-slate-50 p-4" aria-label={`${snapshot.report_type} business report`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div><h3 className="font-bold">{snapshot.report_type} report · {snapshot.branch} · {snapshot.business_date}</h3>
              <p className="text-xs text-slate-600">{snapshot.report_type === 'Z' ? `Finalized ${zReport.finalized_at} by ${zReport.finalized_by} · SHA-256 ${zReport.checksum}` : 'Live preview; values can still change until finalized.'}</p></div>
          </div>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            {[
              ['Sales', snapshot.sales.total], ['Cash entered (includes cards)', snapshot.sales.cash], ['M-Pesa', snapshot.sales.mpesa],
              ['Mixed payments', snapshot.sales.mixed], ['Discounts', snapshot.sales.discounts],
              ['Returns', snapshot.returns.total], ['Expenses', snapshot.expenses],
              ...(snapshot.cash.card_total != null ? [
                ['Card declared at close', snapshot.cash.card_total],
                ['Till cash sales after cards', snapshot.cash.cash_sales],
              ] : []),
              ['Expected cash', snapshot.cash.expected_closing], ['Actual cash', snapshot.cash.actual_closing],
              ['Shortage', snapshot.cash.shortage], ['Overage', snapshot.cash.overage],
            ].map(([label, value]) => <div className="rounded-lg border border-slate-200 bg-white p-3" key={label}><div className="text-xs text-slate-600">{label}</div><div className="font-bold">{value === '' ? 'Open session' : money(value, snapshot.currency)}</div></div>)}
          </div>
          <div className="overflow-x-auto"><table className="w-full whitespace-nowrap text-left text-sm">
            <thead><tr>{['Till', 'Cashier', 'Opened', 'Closed', 'Opening cash', 'Card', 'M-Pesa (not cash)', 'Expected', 'Counted', 'Variance'].map((label) => <th className="p-2" key={label}>{label}</th>)}</tr></thead>
            <tbody>{snapshot.sessions.map((session) => <tr className="border-t border-slate-200" key={session.session_id}>
              <td className="p-2">{session.till}</td><td className="p-2">{session.opened_by}</td><td className="p-2">{session.opened_at}</td><td className="p-2">{session.closed_at}</td>
              {[session.opening_cash, session.card_total ?? '', session.mpesa_total, session.expected_cash, session.counted_cash, session.cash_variance].map((value, index) => <td className="p-2" key={index}>{value === '' ? '—' : money(value, session.currency)}</td>)}
            </tr>)}</tbody>
          </table></div>
          <div><h4 className="font-semibold">Tax breakdown</h4><ul className="text-sm">{snapshot.tax_breakdown.map((row) => <li key={`${row.name}-${row.rate}`}>{row.name} {row.rate ? `${row.rate}%` : ''}: taxable {money(row.taxable_sales, snapshot.currency)}, tax {money(row.tax, snapshot.currency)}</li>)}</ul></div>
        </section>;
      })()}
      <p className="text-xs text-slate-500">Shifts are counted on the date they closed, including overnight shifts. Opening float and manual movements are not revenue. Open shifts are excluded.</p>
    </section>
  );
}
