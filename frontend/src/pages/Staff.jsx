import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Contact, Plus, Search, X } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { restaurantEnabled, restaurantRole } from '../lib/restaurantAccess';

const STATUS_STYLES = {
  ACTIVE: 'bg-green-500/10 text-green-800 border-green-500/20',
  INACTIVE: 'bg-slate-500/10 text-slate-400 border-slate-500/20',
  SUSPENDED: 'bg-amber-500/10 text-amber-800 border-amber-500/20',
  TERMINATED: 'bg-red-500/10 text-red-800 border-red-500/20',
};

const emptyForm = {
  assigned_unit: '', assigned_till: '',
  username: '', password: '', confirmPassword: '',
  first_name: '', last_name: '', phone: '', email: '', branch: '', role: '', status: 'ACTIVE', start_date: '', notes: '', create_login: false,
};

export default function Staff({ user }) {
  const { state } = useLocation();
  const navigate = useNavigate();
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [searchTerm, setSearchTerm] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [page, setPage] = useState(1);
  const [hasNext, setHasNext] = useState(false);
  const [branches, setBranches] = useState([]);
  const [roles, setRoles] = useState([]);
  const [form, setForm] = useState(null);
  const [editing, setEditing] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (state?.createLogin) {
      setForm({ ...emptyForm, create_login: true });
      navigate('/staff', { replace: true, state: null });
    }
  }, [state, navigate]);

  const request = useRef(0);
  const [loadError, setLoadError] = useState('');
  const load = useCallback(async () => {
    const current = ++request.current;
    setLoadError('');
    setRows([]);
    setLoading(true);
    try {
      const { data } = await api.get('/employees/', {
        params: { page, search: searchTerm || undefined, status: statusFilter || undefined },
      });
      if (current !== request.current) return;
      setHasNext(Boolean(data.next));
      setRows(Array.isArray(data) ? data : data.results || []);
    } catch (err) {
      if (current === request.current) setLoadError(apiError(err, 'Failed to load staff'));
    } finally {
      if (current === request.current) setLoading(false);
    }
  }, [page, searchTerm, statusFilter]);

  useEffect(() => { load(); return () => { request.current += 1; }; }, [load]);
  useEffect(() => {
    Promise.all([
      api.get('/branches/', { params: { page_size: 100 } }).catch(() => ({ data: { results: [] } })),
      api.get('/roles/', { params: { page_size: 50 } }).catch(() => ({ data: { results: [] } })),
    ]).then(([b, r]) => {
      const available = (Array.isArray(b.data) ? b.data : b.data.results || []).filter((b) => b.is_active !== false);
      setBranches(available);
      if (available.length === 1) {
        setForm((current) => current?.create_login && !current.branch ? { ...current, branch: available[0].id } : current);
      }
      setRoles(Array.isArray(r.data) ? r.data : r.data.results || []);
    });
  }, []);

  const cashier = roles.some((role) => role.id === form?.role && role.name === 'CASHIER');
  const branchId = form?.branch;
  const [choices, setChoices] = useState(null);
  useEffect(() => {
    let active = true;
    setChoices(null);
    if (!cashier || !branchId) return;
    async function options(path) {
      const rows = [];
      for (let page = 1; active; page += 1) {
        const { data } = await api.get(path, { params: { branch: branchId, page_size: 100, page } });
        rows.push(...(Array.isArray(data) ? data : data.results));
        if (!data.next) break;
      }
      return rows.filter((row) => row.is_active && row.branch === branchId);
    }
    Promise.all([options('/business-units/'), options('/tills/').catch(() => [])])
      .then(([units, tills]) => { if (active) setChoices({ units, tills }); })
      .catch(() => { if (active) setChoices({ error: true }); });
    return () => { active = false; };
  }, [cashier, branchId]);

  const save = async (event) => {
    event.preventDefault();
    if (!form.first_name.trim() || !form.last_name.trim()) return toast.error('First and last name are required.');
    const login = !editing && form.create_login;
    if (login && (!form.branch || !form.role || !form.username.trim() || !form.password.trim())) {
      return toast.error('Choose a branch and role, then enter a username and password.');
    }
    if (login && form.password !== form.confirmPassword) return toast.error('Passwords do not match.');
    if (login && form.status !== 'ACTIVE') return toast.error('Only active employees can receive a login.');
    if (cashier && ((login && user.business_type === 'HYBRID') || form.assigned_till || editing?.assigned_unit)
        && !form.assigned_unit) {
      return toast.error('Select a department.');
    }
    setSaving(true);
    const payload = {
      first_name: form.first_name.trim(), last_name: form.last_name.trim(),
      phone: form.phone, email: form.email, notes: form.notes, status: form.status,
      branch: form.branch || null, role: form.role || null, start_date: form.start_date || null,
      ...(cashier && {
        assigned_unit: form.assigned_unit || null, assigned_till: form.assigned_till || null,
      }),
      ...(login && { create_login: true, username: form.username.trim(), password: form.password }),
    };
    try {
      if (editing) {
        await api.patch(`/employees/${editing.id}/`, payload);
        toast.success('Staff record updated');
      } else {
        await api.post('/employees/', payload);
        toast.success(login ? 'Employee created. They can sign in now.' : 'Staff record created');
      }
      setForm(null);
      setEditing(null);
      await load();
    } catch (err) {
      toast.error(err.response?.data?.assigned_till?.[0] || err.response?.data?.non_field_errors?.[0]
        || apiError(err, 'Could not save staff record'));
    } finally {
      setSaving(false);
    }
  };

  const setStatus = async (row, status) => {
    try {
      await api.patch(`/employees/${row.id}/`, { status });
      toast.success(`Marked ${status.toLowerCase()}`);
      await load();
    } catch (err) {
      toast.error(apiError(err, 'Could not change status'));
    }
  };

  return (
    <div className="mx-auto min-h-screen max-w-7xl p-4 sm:p-6 lg:p-8">
      <div className="flex justify-between items-center mb-8 gap-4 flex-wrap">
        <div>
          <h1 className="text-3xl font-black tracking-tight text-[#171715]">Staff</h1>
          <p className="text-slate-500 text-sm">Manage employee records and sign-in access.</p>
        </div>
        <button className="btn-primary" onClick={() => { setEditing(null); setForm({ ...emptyForm, branch: branches.length === 1 ? branches[0].id : '' }); }}>
          <Plus size={16} /> New employee
        </button>
      </div>

      <div className="mb-6 flex gap-3 flex-wrap">
        <div className="relative flex-1 min-w-[240px]">
          <Search className="absolute left-4 top-1/2 -translate-y-1/2 text-slate-500" size={18} />
          <input className="w-full bg-slate-900 border border-slate-800 p-4 pl-12 rounded-2xl text-white outline-none focus:border-blue-500" placeholder="Search name or employee #…" value={searchTerm} onChange={(e) => { setPage(1); setSearchTerm(e.target.value); }} />
        </div>
        <select className="bg-slate-900 border border-slate-800 p-4 rounded-2xl text-white" value={statusFilter} onChange={(e) => { setPage(1); setStatusFilter(e.target.value); }}>
          <option value="">All statuses</option>
          {Object.keys(STATUS_STYLES).map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </div>

      <div className="bg-slate-900 rounded-3xl border border-slate-800 overflow-x-auto">
        <table className="w-full text-sm text-left">
          <thead className="bg-[#F1EDE4]">
            <tr className="text-slate-700 text-[10px] font-black uppercase tracking-[0.18em]">
              <th className="p-4">Employee #</th>
              <th className="p-4">Name</th>
              <th className="p-4">Branch</th>
              <th className="p-4">Role</th>
              <th className="p-4 text-center">Status</th>
              <th className="p-4 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800">
            {rows.map((row) => (
              <tr key={row.id} className="hover:bg-slate-800/30">
                <td className="p-4 font-bold text-white">{row.employee_number}</td>
                <td className="p-4 text-slate-200">{row.full_name}{row.user_username && <div className="text-xs text-stone-600">@{row.user_username}</div>}<div className="text-xs text-slate-500">{row.phone}</div></td>
                <td className="p-4 text-slate-300">{row.branch_name || '—'}</td>
                <td className="p-4 text-slate-300">{row.role_name || '—'}
                  {row.role_name === 'CASHIER' && <div className="mt-1 text-xs font-semibold">
                    {row.assigned_unit ? [row.assigned_unit_name, row.assigned_till_name || 'Any available till'].join(' · ') : 'Any available till'}
                  </div>}</td>
                <td className="p-4 text-center">
                  <span className={`px-3 py-1 rounded-lg text-[10px] font-black uppercase tracking-widest border ${STATUS_STYLES[row.status] || ''}`}>{row.status}</span>
                </td>
                <td className="p-4 text-right whitespace-nowrap">
                  <button className="px-3 py-2 bg-slate-800 rounded-lg text-xs font-bold text-slate-300" onClick={() => { setEditing(row); setForm({ ...emptyForm, ...row, branch: row.branch || '', role: row.role || '' }); }}>Edit</button>
                  {row.status === 'ACTIVE' && <button className="ml-2 px-3 py-2 bg-slate-800 rounded-lg text-xs font-bold text-amber-800" onClick={() => setStatus(row, 'SUSPENDED')}>Suspend</button>}
                  {row.status !== 'ACTIVE' && row.status !== 'TERMINATED' && <button className="ml-2 px-3 py-2 bg-slate-800 rounded-lg text-xs font-bold text-green-800" onClick={() => setStatus(row, 'ACTIVE')}>Activate</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {loading && <div className="p-16 text-center text-slate-500 text-sm font-bold uppercase tracking-widest">Loading staff…</div>}
        {loadError && <p role="alert" className="p-4 text-red-700">{loadError} <button type="button" className="btn-secondary" onClick={load}>Retry</button></p>}
        {!loading && !loadError && rows.length === 0 && (
          <div className="p-20 text-center flex flex-col items-center">
            <Contact size={56} className="text-slate-800 mb-4" />
            <p className="text-slate-500 font-bold uppercase tracking-widest text-sm">{searchTerm || statusFilter ? 'No matching employees' : 'No employees yet'}</p>
          </div>
        )}
      </div>

      {(hasNext || page > 1) && <nav aria-label="Staff pages" className="mt-3 flex flex-wrap items-center justify-between gap-2">
        <button className="btn-secondary" disabled={loading || page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
        <span>Page {page}</span>
        <button className="btn-secondary" disabled={loading || !hasNext || Boolean(loadError)} onClick={() => setPage(page + 1)}>Next</button>
      </nav>}

      {form && (
        <div className="fixed inset-0 z-[100] grid place-items-center bg-black/50 p-3">
          <form onSubmit={save} role="dialog" aria-modal="true" aria-labelledby="employee-title"
            className="panel max-h-[calc(100dvh-1.5rem)] w-full max-w-xl overflow-y-auto p-4 sm:p-5 sm:[&_.input]:py-2.5">
            <div className="mb-4 flex items-center justify-between gap-2">
              <div>
                <h2 id="employee-title" className="text-xl font-black">{editing ? 'Edit employee' : 'New employee'}</h2>
                <p className="text-xs text-stone-600">{editing ? editing.employee_number : 'Employee ID is assigned when you save.'}</p>
              </div>
              <button type="button" aria-label="Close" disabled={saving} onClick={() => setForm(null)} className="p-2"><X size={18} /></button>
            </div>
            <div className="grid gap-3 text-sm font-semibold sm:grid-cols-2">
              <label>First name
                <input className="input mt-1" value={form.first_name} onChange={(e) => setForm({ ...form, first_name: e.target.value })} required />
              </label>
              <label>Last name
                <input className="input mt-1" value={form.last_name} onChange={(e) => setForm({ ...form, last_name: e.target.value })} required />
              </label>
              <label>Assigned branch
                <select className="input mt-1" required={form.create_login} value={form.branch} disabled={Boolean(editing?.assigned_unit)} onChange={(e) => setForm({ ...form, branch: e.target.value, assigned_unit: '', assigned_till: '' })}>
                  <option value="">Select branch…</option>
                  {branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
                </select>
              </label>
              <label>Employee role
                <select className="input mt-1" required={form.create_login} value={form.role} disabled={Boolean(editing?.assigned_unit)} onChange={(e) => setForm({ ...form, role: e.target.value, assigned_unit: '', assigned_till: '' })}>
                  <option value="">Select role…</option>
                  {roles.filter((role) => role.name !== 'SUPER_ADMIN')
                    .filter((role) => !restaurantRole(role.name) || restaurantEnabled(user))
                    .map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                </select>
              </label>
              {cashier && <>
                <label>Assigned department
                  <select className="input mt-1" value={form.assigned_unit || ''} disabled={!choices?.units}
                    onChange={(e) => setForm({ ...form, assigned_unit: e.target.value })}>
                    <option value="">Select department…</option>
                    {choices?.units?.map((unit) => <option key={unit.id} value={unit.id}>{unit.name}</option>)}
                  </select>
                </label>
                <label>Assigned till (optional)
                  <select className="input mt-1" value={form.assigned_till || ''} disabled={!form.assigned_unit || !choices?.tills}
                    onChange={(e) => setForm({ ...form, assigned_till: e.target.value })}>
                    <option value="">Any available till</option>
                    {choices?.tills?.map((till) => <option key={till.id} value={till.id}>{till.name}</option>)}
                  </select>
                </label>
                {branchId && <p className="sm:col-span-2 text-sm text-stone-700">
                  {!choices ? 'Loading departments and tills…' : choices.error ? 'Unable to load assignments. Reopen the form to retry.'
                    : !choices.units.length ? 'This branch needs an active department.'
                      : 'Cashiers choose an available till in My Shift. Close any open shift before changing assignments.'}
                </p>}
              </>}
              <label>Employment status
                <select className="input mt-1" value={form.status} onChange={(e) => setForm({
                  ...form, status: e.target.value,
                  ...(e.target.value !== 'ACTIVE' && { create_login: false, password: '', confirmPassword: '' }),
                })}>
                  {Object.keys(STATUS_STYLES).map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </label>
              <label>Start date (optional)
                <input type="date" className="input mt-1" value={form.start_date || ''} onChange={(e) => setForm({ ...form, start_date: e.target.value })} />
              </label>
            </div>

            {!editing && (
              <div className="mt-4 rounded-xl border border-stone-200 bg-stone-50 p-3 text-sm">
                <label className="flex items-center gap-2 font-bold">
                  <input type="checkbox" className="h-4 w-4 accent-orange-700" checked={form.create_login}
                    disabled={form.status !== 'ACTIVE'} onChange={(event) => setForm({
                      ...form, create_login: event.target.checked, password: '', confirmPassword: '',
                    })} />
                  Create login
                </label>
                {form.create_login ? (
                  <div className="mt-3 grid gap-3 font-semibold sm:grid-cols-2">
                    <label className="sm:col-span-2">Username
                      <input className="input mt-1" value={form.username} autoComplete="off" autoCapitalize="none" maxLength={150}
                        onChange={(e) => setForm({ ...form, username: e.target.value })} required />
                    </label>
                    <label>Permanent password
                      <input type="password" className="input mt-1" autoComplete="new-password" minLength={10} maxLength={256}
                        value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required />
                    </label>
                    <label>Confirm password
                      <input type="password" className="input mt-1" autoComplete="new-password" minLength={10} maxLength={256}
                        value={form.confirmPassword} onChange={(e) => setForm({ ...form, confirmPassword: e.target.value })} required />
                    </label>
                    <p className="text-xs font-normal text-stone-600 sm:col-span-2">Use at least 10 characters. The employee can sign in immediately without email.</p>
                  </div>
                ) : <p className="mt-1 text-xs text-stone-600">This employee record will have no login. Only active employees can receive one.</p>}
              </div>
            )}
            <details className="mt-4 text-sm" open={Boolean(editing)}>
              <summary className="cursor-pointer font-semibold">Contact details and notes (optional)</summary>
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                <label>Phone
                  <input type="tel" className="input mt-1" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
                </label>
                <label>Contact email
                  <input type="email" className="input mt-1" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
                </label>
                <label className="sm:col-span-2">Notes
                  <textarea className="input mt-1" rows={2} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
                </label>
              </div>
            </details>
            <div className="mt-5 flex justify-end gap-3">
              <button type="button" disabled={saving} className="btn-secondary" onClick={() => setForm(null)}>Cancel</button>
              <button type="submit" disabled={saving} className="btn-primary">{saving ? 'Saving…' : editing ? 'Save changes' : form.create_login ? 'Create employee and login' : 'Save employee'}</button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
