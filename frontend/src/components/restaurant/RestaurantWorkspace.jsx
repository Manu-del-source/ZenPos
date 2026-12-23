import React, { useEffect, useState } from 'react';
import { readStation } from '../../lib/station';
import api, { apiError } from '../../services/api';

export const restaurantUnits = (rows) =>
  rows.filter((unit) => unit.is_active && ['RESTAURANT', 'CAFE'].includes(unit.unit_type));

export const rowsOf = (data) => Array.isArray(data) ? data : (data?.results || []);
export const money = (value) => new Intl.NumberFormat('en-KE', {
  style: 'currency', currency: 'KES',
}).format(Number(value || 0));
export const statusText = {
  OPEN: 'Open', SENT: 'Sent to kitchen', READY: 'Ready', SERVED: 'Served', CANCELLED: 'Cancelled',
};

export function useRestaurantWorkspace(user, configuring = false) {
  const station = configuring ? null : readStation(user);
  const fixedBranch = station ? station.branch || 'invalid' : '';
  const fixedUnit = station ? station.unit || 'invalid' : '';
  const [branches, setBranches] = useState([]);
  const [units, setUnits] = useState([]);
  const [branch, setBranch] = useState('');
  const [unit, setUnit] = useState('');
  const [error, setError] = useState('');
  const [loadingBranches, setLoadingBranches] = useState(true);
  const [loadingUnits, setLoadingUnits] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoadingBranches(true);
    setError('');
    api.get('/branches/', { params: { page_size: 100 } }).then(({ data }) => {
      if (cancelled) return;
      const list = rowsOf(data).filter((row) => row.is_active !== false);
      setBranches(list);
      const preferred = list.find((row) => row.id === user?.default_branch);
      if (fixedBranch && !list.some(row => row.id === fixedBranch)) {
        setBranch('');
        setError('The assigned restaurant branch is unavailable. Ask a manager to check this computer.');
      } else setBranch(fixedBranch || preferred?.id || list[0]?.id || '');
    }).catch((err) => {
      if (!cancelled) setError(apiError(err, 'Could not load branches.'));
    }).finally(() => { if (!cancelled) setLoadingBranches(false); });
    return () => { cancelled = true; };
  }, [user?.id, user?.default_branch, fixedBranch]);

  useEffect(() => {
    let cancelled = false;
    setUnits([]);
    setUnit('');
    if (!branch) {
      setLoadingUnits(false);
      return () => { cancelled = true; };
    }
    setLoadingUnits(true);
    setError('');
    api.get('/business-units/', { params: { branch, page_size: 100 } }).then(({ data }) => {
      if (cancelled) return;
      const list = restaurantUnits(rowsOf(data)).filter((row) => row.branch === branch);
      setUnits(list);
      if (fixedUnit && !list.some(row => row.id === fixedUnit)) {
        setError('The assigned restaurant department is unavailable. Ask a manager to check this computer.');
      } else setUnit(fixedUnit || list[0]?.id || '');
    }).catch((err) => {
      if (!cancelled) setError(apiError(err, 'Could not load restaurant departments.'));
    }).finally(() => { if (!cancelled) setLoadingUnits(false); });
    return () => { cancelled = true; };
  }, [branch, fixedUnit]);

  const changeBranch = (value) => {
    setUnit('');
    setUnits([]);
    setBranch(value);
  };

  return { station, branches, units, branch, unit, changeBranch, setUnit, error,
    loading: loadingBranches || loadingUnits };
}

export function WorkspacePicker({ workspace, locked = false }) {
  const { branches, units, branch, unit, changeBranch, setUnit, error, loading } = workspace;
  return (
    <section className="panel p-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-xs font-bold text-slate-500">
          Branch
          <select className="input mt-1 w-full" value={branch} disabled={!!workspace.station || locked || loading}
            onChange={(event) => changeBranch(event.target.value)}>
            <option value="">Choose branch</option>
            {branches.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select>
        </label>
        <label className="text-xs font-bold text-slate-500">
          Department
          <select className="input mt-1 w-full" value={unit} disabled={!!workspace.station || locked || loading || !branch}
            onChange={(event) => setUnit(event.target.value)}>
            <option value="">Choose restaurant</option>
            {units.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select>
        </label>
      </div>
      {workspace.station && <p className="mt-3 text-sm font-bold">Restaurant till · {workspace.station.tillName || 'Choose in My Shift'}</p>}
      {error && <p role="alert" className="mt-3 text-sm text-red-500">{error}</p>}
      {!loading && !error && !unit && <p className="mt-3 text-sm text-slate-500">No active restaurant or café department at this branch.</p>}
      {locked && <p className="mt-3 text-xs text-slate-500">Finish or clear the current order before changing departments.</p>}
    </section>
  );
}

// Poll the active scope, ignore obsolete responses, and retain last successful
// tickets with an error indicator if the connection temporarily fails.
export function useRestaurantFeed({ endpoint, unit, status = '', orderNumber = '', live = false, page = 1, revision = 0, interval = 10000 }) {
  const scope = JSON.stringify([endpoint, unit, status, orderNumber, live, page]);
  const [state, setState] = useState({ rows: [], count: 0, error: '', loading: true, scope });
  useEffect(() => {
    let disposed = false;
    let inFlight = false;
    setState({ rows: [], count: 0, error: '', loading: true, scope });
    async function poll() {
      if (disposed || inFlight || !unit) return;
      inFlight = true;
      try {
        const { data } = await api.get(endpoint, { params: {
          business_unit: unit, page, page_size: 24, ...(status ? { status } : {}),
          ...(live ? { live: 1 } : {}), ...(orderNumber ? { order_number: orderNumber } : {}),
        } });
        if (!disposed) setState({ rows: rowsOf(data), statusCounts: data?.status_counts, count: data?.count ?? rowsOf(data).length, error: '', loading: false, scope });
      } catch (err) {
        if (!disposed) setState((prev) => ({ ...prev, error: apiError(err, 'Could not refresh orders.'), loading: false }));
      } finally { inFlight = false; }
    }
    poll();
    const timer = setInterval(poll, interval);
    return () => { disposed = true; clearInterval(timer); };
  }, [endpoint, unit, status, orderNumber, live, page, revision, interval, scope]);
  // Never offer the previous page's bill while a different query is loading.
  return state.scope === scope ? state : { rows: [], count: 0, error: '', loading: true };
}

export function OrderPager({ page, count, onChange }) {
  const pages = Math.max(1, Math.ceil(count / 24));
  return (
    <div className="flex items-center justify-between gap-3 text-sm text-slate-500">
      <button type="button" className="btn-secondary" disabled={page <= 1} onClick={() => onChange(page - 1)}>Previous</button>
      <span>Page {page} of {pages}</span>
      <button type="button" className="btn-secondary" disabled={page >= pages} onClick={() => onChange(page + 1)}>Next</button>
    </div>
  );
}
