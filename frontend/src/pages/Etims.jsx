import React, { useCallback, useEffect, useState } from 'react';
import { FileText, RefreshCw } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';

const unwrap = (data) => (Array.isArray(data) ? data : data?.results || []);

const fmtMoney = (value) => {
  const n = Number(value);
  if (value === null || value === undefined || !Number.isFinite(n)) return '—';
  return `KES ${n.toFixed(2)}`;
};

export default function Etims() {
  const [invoices, setInvoices] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [expanded, setExpanded] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get('/etims/invoices/', { params: { page_size: 100 } });
      setInvoices(unwrap(data));
      setError('');
    } catch (err) {
      setError(apiError(err, 'Could not load eTIMS invoices'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  return (
    <div className="page-shell space-y-5">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="eyebrow">Tax document records</div>
          <h1 className="page-title">Local invoice records</h1>
          <p className="page-subtitle">
            These records are local snapshots of sales. The current adapter does not submit
            invoices to KRA, receive KRA validation or assign a KRA UIN. They are not
            compliant fiscal invoices and do not replace the client's existing eTIMS
            process. Use the client's approved eTIMS solution for fiscal invoicing.
          </p>
        </div>
        <button className="btn-secondary" onClick={load} disabled={loading}>
          <RefreshCw size={16} className={loading ? 'animate-spin' : ''} /> Refresh
        </button>
      </div>

      <section className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-4 text-sm text-amber-100" role="alert">
        <strong className="block">Not a KRA fiscal invoice</strong>
        <p className="mt-1 leading-6">
          This ledger is local record-keeping only. ZenPOS does not currently transmit these
          records to eTIMS or receive a KRA acknowledgement. Continue using the client's
          existing approved eTIMS solution until a certified integration is configured and
          verified.
        </p>
      </section>

      {error && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-200">{error}</div>
      )}

      <section className="panel">
        <div className="panel-header">
          <div><h2 className="panel-title">Invoice ledger</h2><p className="panel-subtitle">One document per sale, narrowed to your branches</p></div>
          <span className="rounded-lg border border-slate-700 px-3 py-1 text-xs text-slate-400">{invoices.length} loaded</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-800/40 text-[10px] uppercase tracking-widest text-slate-400">
              <tr>
                <th className="p-4 text-left">Sale</th>
                <th className="p-4 text-left">Branch</th>
                <th className="p-4 text-left">KRA UIN</th>
                <th className="p-4 text-left">Status</th>
                <th className="p-4 text-right">Total</th>
                <th className="p-4 text-left">Issued</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {invoices.map((inv) => {
                const isOpen = expanded === inv.id;
                return [
                  <tr
                    key={inv.id}
                    className="cursor-pointer hover:bg-slate-900/60"
                    onClick={() => setExpanded(isOpen ? null : inv.id)}
                  >
                    <td className="p-4 font-bold text-white">{inv.sale_number || `#${inv.sale}`}</td>
                    <td className="p-4 text-slate-300">{inv.branch_name || '—'}</td>
                    <td className="p-4 font-mono text-xs text-slate-400">{inv.uin || 'Not submitted'}</td>
                    <td className="p-4">
                      <span className={`rounded-md border px-2 py-1 text-xs ${inv.status === 'ISSUED' ? 'border-emerald-500/20 text-emerald-300' : 'border-red-500/30 text-red-300'}`}>
                        {inv.status === 'ISSUED' ? 'Recorded locally' : 'Cancelled locally'}
                      </span>
                    </td>
                    <td className="p-4 text-right text-slate-200">{fmtMoney(inv.total_amount)}</td>
                    <td className="p-4 text-slate-400">{inv.issued_at ? new Date(inv.issued_at).toLocaleString() : '—'}</td>
                  </tr>,
                  isOpen && (
                    <tr key={`${inv.id}-detail`}>
                      <td colSpan={6} className="bg-slate-950/60 p-4">
                        <div className="grid gap-4 lg:grid-cols-2">
                          <div>
                            <p className="mb-2 text-[10px] font-bold uppercase tracking-widest text-slate-500">Lines</p>
                            <table className="w-full text-xs">
                              <tbody className="divide-y divide-slate-800/70">
                                {(inv.line_items || []).map((line, i) => (
                                  <tr key={i}>
                                    <td className="p-2 text-slate-200">
                                      {line.name || '—'}
                                      <span className="block text-[10px] text-slate-500">
                                        {line.quantity ?? ''} × {fmtMoney(line.unit_price)}
                                        {line.tax_rate_percent ? ` · ${line.tax_rate_name} ${line.tax_rate_percent}%` : ''}
                                      </span>
                                    </td>
                                    <td className="p-2 text-right text-slate-200">{fmtMoney(line.line_total)}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                            <p className="mt-2 text-right text-xs text-slate-500">
                              Subtotal {fmtMoney(inv.subtotal)} · Tax {fmtMoney(inv.tax_amount)}
                            </p>
                          </div>
                          <div>
                            <p className="mb-2 text-[10px] font-bold uppercase tracking-widest text-slate-500">Tax breakdown</p>
                            <table className="w-full text-xs">
                              <tbody className="divide-y divide-slate-800/70">
                                {(inv.tax_breakdown || []).map((group, i) => (
                                  <tr key={i}>
                                    <td className="p-2 text-slate-200">{group.name}</td>
                                    <td className="p-2 text-right text-slate-400">{group.rate !== null ? `${group.rate}%` : 'exempt'}</td>
                                    <td className="p-2 text-right text-slate-400">{fmtMoney(group.net)}</td>
                                    <td className="p-2 text-right text-slate-200">{fmtMoney(group.tax)}</td>
                                  </tr>
                                ))}
                                {(inv.tax_breakdown || []).length === 0 && (
                                  <tr><td className="p-2 text-slate-500">No taxed lines on this document.</td></tr>
                                )}
                              </tbody>
                            </table>
                            {inv.status === 'CANCELLED' && (
                              <p className="mt-3 rounded-lg border border-red-500/20 bg-red-500/5 p-3 text-xs text-red-300">
                                Cancelled {inv.cancelled_at ? new Date(inv.cancelled_at).toLocaleString() : ''}
                                {inv.cancellation_reason ? ` — “${inv.cancellation_reason}”` : ''}
                              </p>
                            )}
                          </div>
                        </div>
                      </td>
                    </tr>
                  ),
                ];
              })}
              {!loading && invoices.length === 0 && (
                <tr><td colSpan={6} className="p-8 text-center text-slate-500">No local tax-document records have been created in your branches.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel p-5">
        <div className="flex items-start gap-3">
          <div className="rounded-lg bg-blue-500/10 p-2 text-blue-300"><FileText size={19} /></div>
          <div>
            <h2 className="panel-title">Local recording only</h2>
            <p className="mt-2 text-sm leading-6 text-slate-400">
              ZenPOS stores one immutable local snapshot per sale and retains its cancellation
              history. The current adapter makes no network request to KRA and cannot
              establish fiscal validity. A KRA UIN, fiscal receipt or approval must
              only be displayed after a certified integration receives and stores the
              actual response from KRA.
            </p>
          </div>
        </div>
      </section>
    </div>
  );
}
