import React, { useEffect, useState } from 'react';
import api, { apiError } from '../../services/api';
import { readStation, saveStation } from '../../lib/station';
import { rowsOf } from './RestaurantWorkspace';

export default function StationSetup({ user, workspace, busy }) {
  const { branch, unit, units, branches } = workspace;
  const [saved, setSaved] = useState(() => readStation(user));
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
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

  async function createTill(event) {
    event.preventDefault();
    if (busy || loading || creating || !name.trim() || !user.permissions?.includes('tills.manage')) return;
    setCreating(true);
    setError('');
    try {
      const { data } = await api.post('/tills/', { branch, name: name.trim(), is_active: true });
      if (data.branch !== branch || !data.id || !data.is_active) {
        setError('Refresh tills to confirm the new register before selecting it.');
        return;
      }
      setRows(current => [...current.filter(row => row.id !== data.id), data]);
      setSelected(data.id);
      setName('');
    } catch (err) {
      setError(apiError(err, 'Could not confirm the new till. Refresh tills before retrying.'));
    } finally {
      setCreating(false);
    }
  }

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
        <select aria-label="Restaurant till" className="input mt-1 w-full" disabled={loading || busy || creating} value={selected} onChange={e => setSelected(e.target.value)}>
          <option value="">{loading ? 'Loading tills…' : 'Choose a dedicated till'}</option>
          {rows.map(row => <option key={row.id} value={row.id} disabled={!!row.open_session}>
            {row.name}{row.open_session ? ' (shift open)' : ''}
          </option>)}
        </select>
      </label>
      <button type="button" className="btn-primary" disabled={busy || loading || creating || !till || !!till.open_session}
        onClick={() => apply({ branch, unit, till: till.id, tillName: till.name,
          branchName: branches.find(row => row.id === branch)?.name,
          unitName: units.find(row => row.id === unit)?.name })}>Use this restaurant till</button>
      <button type="button" className="btn-secondary" disabled={loading || busy || creating} onClick={() => setRevision(n => n + 1)}>Refresh tills</button>
    </div>}
    {unit && !loading && !error && !rows.length && <p className="text-sm">Create an active restaurant till for this branch first.</p>}
    {unit && user.permissions?.includes('tills.manage') && <details>
      <summary className="cursor-pointer text-sm font-bold">Register a new till</summary>
      <form className="mt-3 flex flex-wrap items-end gap-3" onSubmit={createTill}>
        <label className="text-sm">New till name
          <input aria-label="New till name" className="input mt-1 w-full" maxLength={64} required
            placeholder="Restaurant 01" disabled={creating} value={name} onChange={e => setName(e.target.value)} />
        </label>
        <button className="btn-secondary" disabled={creating || busy || loading || !name.trim()} type="submit">
          {creating ? 'Registering…' : 'Create till'}
        </button>
      </form>
      <p className="mt-2 text-sm">This creates a shared branch register. Choose Use this restaurant till to assign it to this browser.</p>
    </details>}
    {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
    {saved && <button type="button" className="btn-secondary" disabled={busy}
      onClick={() => apply(null)}>Restore standard workspace</button>}
  </section>;
}
