import React, { useEffect, useState } from 'react';
import api, { apiError } from '../services/api';

/** Read existing balances only; earning rules remain entirely server-owned. */
export default function Loyalty() {
  const [accounts, setAccounts] = useState([]);
  const [page, setPage] = useState(1);
  const [next, setNext] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    api.get('/loyalty-accounts/', { params: { page } })
      .then(({ data }) => {
        if (!active) return;
        setAccounts(data.results || []);
        setNext(Boolean(data.next));
      })
      .catch((err) => { if (active) setError(apiError(err, 'Could not load loyalty balances.')); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [page]);
  return (
    <div className="page-shell">
      <h1 className="page-title">Loyalty points</h1>
      <p className="page-subtitle">Existing customer balances. Points follow the configured business rules.</p>
      {error && <p role="alert" className="text-red-300">{error}</p>}
      {loading ? <p role="status">Loading balances…</p> : <section className="panel mt-5 overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead><tr><th className="p-4">Customer</th><th className="p-4 text-right">Points balance</th></tr></thead>
          <tbody>{accounts.map((account) => <tr key={account.id} className="border-t border-slate-700"><td className="p-4">{account.customer_name}</td><td className="p-4 text-right font-bold">{account.points_balance}</td></tr>)}</tbody>
        </table>
        {!accounts.length && <p className="p-4">No loyalty accounts.</p>}
      </section>}
      <div className="mt-4 flex gap-2">
        <button className="btn-secondary" disabled={loading || page === 1} onClick={() => setPage((value) => value - 1)}>Previous</button>
        <button className="btn-secondary" disabled={loading || !next} onClick={() => setPage((value) => value + 1)}>Next</button>
      </div>
    </div>
  );
}
