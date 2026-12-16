import React, { useCallback, useEffect, useState } from 'react';
import { RefreshCw, ShieldCheck, Users } from 'lucide-react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';

const unwrap = (data) => (Array.isArray(data) ? data : data?.results || []);

export default function AccessManagement() {
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get('/users/', { params: { page_size: 100 } });
      setUsers(unwrap(data));
    } catch (error) {
      toast.error(apiError(error, 'Could not load staff access.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const filteredUsers = users.filter((user) => {
    const value = query.trim().toLowerCase();
    return !value || [user.username, user.email, user.first_name, user.last_name, ...(user.roles || [])]
      .filter(Boolean).some((part) => String(part).toLowerCase().includes(value));
  });

  return (
    <div className="mx-auto min-h-screen max-w-7xl p-4 sm:p-6 lg:p-8">
      <div className="mb-8 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="mb-2 flex items-center gap-2 text-sm font-bold text-[#FF5938]"><ShieldCheck size={17} /> ACCESS CONTROL</div>
          <h1 className="text-3xl font-black tracking-tight text-[#171715]">Staff access</h1>
          <p className="mt-2 max-w-2xl text-sm text-slate-500">Review employee login accounts, assigned roles, and branch access.</p>
        </div>
        <Link className="btn-primary" to="/staff">Add employee / send invitation</Link>
      </div>

      <div className="mb-5 flex flex-wrap items-center gap-3">
        <div className="relative min-w-[220px] flex-1">
          <Users className="absolute left-4 top-1/2 -translate-y-1/2 text-slate-500" size={18} />
          <input className="input w-full pl-11" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search users, email, or role..." />
        </div>
        <button className="btn-secondary" onClick={load} disabled={loading}><RefreshCw size={15} className={loading ? 'animate-spin' : ''} /> Refresh</button>
      </div>

      <section className="panel overflow-hidden">
        <div className="panel-header">
          <div><h2 className="panel-title">Login accounts</h2><p className="panel-subtitle">New accounts are issued through employee invitations. Passwords are never set or shared by managers here.</p></div>
          <span className="rounded-full border border-slate-700 px-3 py-1 text-xs font-bold text-slate-400">{filteredUsers.length} users</span>
        </div>
        {loading ? (
          <div className="p-10 text-center text-sm text-slate-500">Loading staff accounts...</div>
        ) : filteredUsers.length === 0 ? (
          <div className="p-10 text-center"><Users className="mx-auto mb-3 text-slate-600" size={30} /><p className="font-bold text-slate-300">No accounts found</p><p className="mt-1 text-sm text-slate-500">Create an employee record and send a login invitation to give them access.</p></div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-sm">
              <thead className="bg-slate-900/70 text-[11px] uppercase tracking-wider text-slate-500">
                <tr><th className="px-5 py-3">Account</th><th className="px-5 py-3">Assigned roles</th><th className="px-5 py-3">Branch access</th><th className="px-5 py-3">Status</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {filteredUsers.map((user) => (
                  <tr key={user.id} className="hover:bg-slate-900/40">
                    <td className="px-5 py-4">
                      <div className="font-bold text-slate-200">{[user.first_name, user.last_name].filter(Boolean).join(' ') || user.username}</div>
                      <div className="mt-1 text-xs text-slate-500">@{user.username}{user.email ? ` · ${user.email}` : ''}</div>
                    </td>
                    <td className="px-5 py-4"><div className="flex flex-wrap gap-1.5">{(user.roles || []).length ? user.roles.map((role) => <span key={role} className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-300">{role}</span>) : <span className="text-xs text-amber-400">No role assigned</span>}</div></td>
                    <td className="px-5 py-4 text-slate-400">{(user.branch_ids || []).length ? `${user.branch_ids.length} branch(es)` : 'Organization-wide'}</td>
                    <td className="px-5 py-4"><span className={`rounded-full px-2.5 py-1 text-xs font-bold ${user.is_active ? 'bg-emerald-500/10 text-emerald-400' : 'bg-red-500/10 text-red-400'}`}>{user.is_active ? 'Active' : 'Inactive'}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

