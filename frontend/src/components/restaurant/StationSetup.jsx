import React, { useEffect, useState } from 'react';
import api, { apiError } from '../../services/api';
import { readStation, saveStation } from '../../lib/station';
import { rowsOf } from './RestaurantWorkspace';

export default function StationSetup({ user, workspace, busy }) {
  const { branch, unit, units, branches } = workspace;
  const [saved, setSaved] = useState(() => readStation(user));
  const [rows, setRows] = useState([]);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let active = true;
    setRows([]);
    setSelected('');
    setError('');
    if (!branch || !unit) { setLoading(false); return; }
    setLoading(true);
    api.get('/tills/', { params: { branch, page_size: 100 }, timeout: 20000 })
      .then(({ data }) => {
        if (!active) return;
        setRows(rowsOf(data).filter(row => row.branch === branch && row.is_active));
      })
      .catch(err => { if (active) setError(apiError(err, 'Could not load tills.')); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [branch, unit, revision]);

  function apply(config) {
    try {
      saveStation(user, config);
      setSaved(config);
      setSelected('');
      setError('');
    } catch {
      setError('Could not change this browser. Check site storage and try again.');
    }
  }

  const till = rows.find(row => row.id === selected && row.branch === branch);
  return <section className="panel space-y-3 p-4">
    <h2 className="text-lg font-bold">This computer</h2>
    <p role="status" className="text-sm font-semibold">{saved
      ? saved.invalid ? 'Station settings need repair' : [saved.branchName, saved.unitName, saved.tillName].join(' · ')
      : 'Standard workspace'}</p>
    <p className="text-sm text-slate-600">On the restaurant PC, select its own till. This browser will open restaurant orders for authorised staff and use that till for shifts and billing. Leave the supermarket PC on the standard workspace.</p>
    <p className="text-sm text-slate-600">Close shifts before switching. Changing this setting does not close a drawer or change employee permissions.</p>
    {unit && <div className="flex flex-wrap items-end gap-3">
      <label className="min-w-0 flex-1 text-sm font-bold">Restaurant till
        <select className="input mt-1 w-full" disabled={loading || busy} value={selected} onChange={e => setSelected(e.target.value)}>
          <option value="">{loading ? 'Loading tills…' : 'Choose a dedicated till'}</option>
          {rows.map(row => <option key={row.id} value={row.id} disabled={!!row.open_session}>
            {row.name}{row.open_session ? ' (shift open)' : ''}
          </option>)}
        </select>
      </label>
      <button type="button" className="btn-primary" disabled={busy || loading || !till || !!till.open_session}
        onClick={() => apply({ branch, unit, till: till.id, tillName: till.name,
          branchName: branches.find(row => row.id === branch)?.name,
          unitName: units.find(row => row.id === unit)?.name })}>Use this restaurant till</button>
      <button type="button" className="btn-secondary" disabled={loading || busy} onClick={() => setRevision(n => n + 1)}>Refresh tills</button>
    </div>}
    {unit && !loading && !error && !rows.length && <p className="text-sm">Create an active restaurant till for this branch first.</p>}
    {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
    {saved && <button type="button" className="btn-secondary" disabled={busy}
      onClick={() => apply(null)}>Restore standard workspace</button>}
  </section>;
}
