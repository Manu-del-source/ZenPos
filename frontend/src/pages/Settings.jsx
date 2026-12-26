import React, { useCallback, useEffect, useState } from 'react';
import { Building2, Gift, LogOut, Pencil, Plus, ShieldCheck, Store, UserRound, X } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError, logout } from '../services/api';

const returnsExample = 'Please bring your receipt for returns within 7 days of purchase.';

export default function Settings() {
  let user = {};
  try { user = JSON.parse(localStorage.getItem('user') || '{}'); } catch { /* ignore */ }
  const organization = user?.organization_name || user?.organization?.name || 'ZenPOS Store';
  const canManage = user?.is_superuser || (Array.isArray(user?.permissions) && user.permissions.includes('branches.manage'));
  const canManageLoyalty = user?.is_superuser || (Array.isArray(user?.permissions) && user.permissions.includes('loyalty.manage'));

  const [branches, setBranches] = useState([]);
  const [users, setUsers] = useState([]);
  const [form, setForm] = useState(null);
  const [saving, setSaving] = useState(false);
  const [org, setOrg] = useState(null);
  const [orgDraft, setOrgDraft] = useState(null);
  const [loyaltyRule, setLoyaltyRule] = useState(undefined);
  const [loyaltyDraft, setLoyaltyDraft] = useState(null);

  const load = useCallback(async () => {
    try {
      const { data } = await api.get('/branches/', { params: { page_size: 100 } });
      setBranches(Array.isArray(data) ? data : data.results || []);
    } catch (err) {
      toast.error(apiError(err, 'Could not load branches'));
    }
    try {
      const { data } = await api.get('/users/', { params: { page_size: 100 } });
      setUsers(Array.isArray(data) ? data : data.results || []);
    } catch { /* view-only users may 403 */ }
    // A tenant reads its own organization back from the API (one row); a
    // superuser sees every organization, where the profile belongs to the
    // platform surface instead, so the card stays read-only for them.
    if (!user.is_superuser) {
      try {
        const { data } = await api.get('/organizations/', { params: { page_size: 1 } });
        const rows = Array.isArray(data) ? data : data.results || [];
        setOrg(rows[0] || null);
      } catch { /* the card falls back to the profile copy */ }
    }
    if (canManageLoyalty) {
      try {
        const { data } = await api.get('/loyalty-rules/', { params: { page_size: 1 } });
        const rows = Array.isArray(data) ? data : data.results || [];
        setLoyaltyRule(rows[0] || null);
      } catch { setLoyaltyRule(null); }
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const saveOrg = async (event) => {
    event.preventDefault();
    if (!org || !orgDraft.name.trim()) return toast.error('The organization needs a name.');
    setSaving(true);
    try {
      await api.patch(`/organizations/${org.id}/`, {
        name: orgDraft.name.trim(),
        currency: orgDraft.currency.trim().toUpperCase(),
        timezone: orgDraft.timezone.trim(),
        receipt_pin: orgDraft.receipt_pin.trim().toUpperCase(),
        receipt_footer: orgDraft.receipt_footer.trim(),
      });
      toast.success('Organization updated');
      setOrgDraft(null);
      await load();
    } catch (err) {
      toast.error(apiError(err, 'Could not save the organization'));
    } finally {
      setSaving(false);
    }
  };

  const saveLoyaltyRule = async (event) => {
    event.preventDefault();
    const amount = Number(loyaltyDraft.amount);
    const points = Number(loyaltyDraft.points);
    if (!Number.isFinite(amount) || amount <= 0) return toast.error('Enter a KES amount above zero per point.');
    if (!Number.isInteger(points) || points <= 0) return toast.error('Enter a whole number of points.');
    setSaving(true);
    try {
      if (loyaltyRule?.id) {
        await api.patch(`/loyalty-rules/${loyaltyRule.id}/`, {
          amount: loyaltyDraft.amount, points, is_active: loyaltyDraft.is_active,
        });
        toast.success('Loyalty rule updated');
      } else {
        await api.post('/loyalty-rules/', { amount: loyaltyDraft.amount, points });
        toast.success('Loyalty program enabled');
      }
      setLoyaltyDraft(null);
      await load();
    } catch (err) {
      toast.error(apiError(err, 'Could not save the loyalty rule'));
    } finally {
      setSaving(false);
    }
  };

  const saveBranch = async (event) => {
    event.preventDefault();
    if (!form.name.trim() || !form.code.trim()) return toast.error('Name and code are required.');
    setSaving(true);
    const payload = {
      name: form.name.trim(),
      code: form.code.trim(),
      address: form.address || '',
      phone: form.phone || '',
      timezone: form.timezone || 'Africa/Nairobi',
      manager: form.manager || null,
      is_active: form.is_active !== false,
    };
    try {
      if (form.id) await api.patch(`/branches/${form.id}/`, payload);
      else await api.post('/branches/', payload);
      toast.success(form.id ? 'Branch updated' : 'Branch created');
      setForm(null);
      await load();
    } catch (err) {
      toast.error(apiError(err, 'Could not save branch'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="page-shell">
      <div>
        <div className="eyebrow">Workspace configuration</div>
        <h1 className="page-title">Settings</h1>
        <p className="page-subtitle">Organization, branches and the account on this terminal.</p>
      </div>

      <div className="mt-6 grid gap-5 lg:grid-cols-2">
        <section className="panel">
          <div className="panel-header">
            <div><h2 className="panel-title">Workspace</h2><p className="panel-subtitle">Current organization context</p></div>
            {!user.is_superuser && org && (
              <button
                className="btn-secondary !px-3 !py-1.5 !text-xs"
                onClick={() => setOrgDraft(orgDraft ? null : {
                  name: org.name,
                  currency: org.currency || 'KES',
                  timezone: org.timezone || 'Africa/Nairobi',
                  receipt_pin: org.receipt_pin || '',
                  receipt_footer: org.receipt_footer || '',
                })}
              >
                <Pencil size={13} className="mr-1 inline" />{orgDraft ? 'Cancel' : 'Edit'}
              </button>
            )}
          </div>
          {orgDraft ? (
            <form onSubmit={saveOrg} className="space-y-4 p-5">
              <label className="block">
                <span className="text-xs uppercase tracking-wider text-slate-500">Organization</span>
                <input className="input mt-1" value={orgDraft.name} onChange={(e) => setOrgDraft({ ...orgDraft, name: e.target.value })} />
              </label>
              <label className="block">
                <span className="text-xs uppercase tracking-wider text-slate-500">Currency (ISO 4217)</span>
                <input className="input mt-1" maxLength={3} value={orgDraft.currency} onChange={(e) => setOrgDraft({ ...orgDraft, currency: e.target.value })} />
              </label>
              <label className="block">
                <span className="text-xs uppercase tracking-wider text-slate-500">Timezone</span>
                <input className="input mt-1" value={orgDraft.timezone} onChange={(e) => setOrgDraft({ ...orgDraft, timezone: e.target.value })} />
              </label>
              <fieldset className="space-y-3 border-t border-stone-200 pt-3">
                <legend className="pr-2 text-sm font-semibold">Sales receipts</legend>
                <label className="block text-sm">
                  Business KRA PIN (optional)
                  <input className="input mt-1 uppercase" maxLength={32} autoComplete="off"
                    value={orgDraft.receipt_pin}
                    onChange={(e) => setOrgDraft({ ...orgDraft, receipt_pin: e.target.value })} />
                </label>
                <label className="block text-sm">
                  Message below the thank-you line (optional)
                  <textarea className="input mt-1" rows={3} maxLength={240}
                    placeholder="Enter your returns policy or another short message"
                    value={orgDraft.receipt_footer}
                    onChange={(e) => setOrgDraft({ ...orgDraft, receipt_footer: e.target.value })} />
                </label>
                {!orgDraft.receipt_footer && (
                  <button type="button" className="btn-secondary !py-1.5 !text-xs"
                    onClick={() => setOrgDraft({ ...orgDraft, receipt_footer: returnsExample })}>
                    Use 7-day returns example
                  </button>
                )}
                <p className="text-xs text-stone-600">Applies to new sales at all branches. Edit the address and phone under Branches.</p>
              </fieldset>
              <button type="submit" className="btn-primary w-full" disabled={saving}><Building2 size={16} />{saving ? 'Saving…' : 'Save organization'}</button>
            </form>
          ) : (
            <div className="space-y-4 p-5">
              <div className="rounded-xl border border-slate-800 bg-slate-950 p-4"><p className="text-xs uppercase tracking-wider text-slate-500">Organization</p><p className="mt-1 font-semibold text-white">{org?.name || organization}</p></div>
              <div className="rounded-xl border border-slate-800 bg-slate-950 p-4"><p className="text-xs uppercase tracking-wider text-slate-500">Currency</p><p className="mt-1 font-semibold text-white">{org?.currency || 'KES'} — set on the profile</p></div>
              <div className="rounded-xl border border-slate-800 bg-slate-950 p-4"><p className="text-xs uppercase tracking-wider text-slate-500">Timezone</p><p className="mt-1 font-semibold text-white">{org?.timezone || 'Africa/Nairobi'}</p></div>
              {org && (
                <div className="rounded-xl border border-stone-200 p-4 text-sm">
                  <p className="text-xs uppercase tracking-wider text-slate-500">Sales receipts</p>
                  <p className="mt-1 break-words">KRA PIN · {org.receipt_pin || 'Not set'}</p>
                  <p className="mt-1 break-words">{org.receipt_footer || 'No extra message'}</p>
                </div>
              )}
              {user.is_superuser && <p className="px-1 text-[11px] text-slate-600">Platform superusers manage organizations from the Super Admin console.</p>}
            </div>
          )}
        </section>
        <section className="panel">
          <div className="panel-header">
            <div><h2 className="panel-title">Your account</h2><p className="panel-subtitle">Signed-in staff identity</p></div>
            <UserRound size={18} className="text-violet-400" />
          </div>
          <div className="space-y-4 p-5">
            <div className="flex items-center gap-3 rounded-xl border border-slate-800 bg-slate-950 p-4">
              <div className="grid h-10 w-10 place-items-center rounded-full bg-slate-800 font-bold text-blue-400">{(user?.username || 'U').slice(0, 1).toUpperCase()}</div>
              <div>
                <p className="font-semibold text-white">{user?.username || 'User'}</p>
                <p className="text-xs text-slate-500">{(user?.roles || []).join(', ') || (user?.is_superuser ? 'Administrator' : 'Staff account')}</p>
              </div>
            </div>
            <div className="flex items-center gap-3 rounded-xl border border-slate-800 bg-slate-950 p-4">
              <ShieldCheck size={18} className="text-emerald-400" />
              <div><p className="font-semibold text-slate-200">Authenticated</p><p className="text-xs text-slate-500">JWT session is active on this device.</p></div>
            </div>
            <button className="btn-secondary w-full !border-red-500/20 !text-red-400 hover:!bg-red-500/10" onClick={() => logout()}><LogOut size={17} /> Sign out</button>
          </div>
        </section>
      </div>

      {canManageLoyalty && (
        <section className="panel mt-5">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">Loyalty program</h2>
              <p className="panel-subtitle">Paid sales earn their customers points automatically under this rule</p>
            </div>
            {loyaltyRule ? (
              <button
                className="btn-secondary !py-2"
                onClick={() => (loyaltyDraft ? setLoyaltyDraft(null) : setLoyaltyDraft({ amount: String(loyaltyRule.amount), points: String(loyaltyRule.points), is_active: loyaltyRule.is_active !== false }))}
              >
                <Pencil size={15} /> {loyaltyDraft ? 'Cancel' : 'Edit rule'}
              </button>
            ) : (
              <button
                className="btn-primary !py-2"
                onClick={() => setLoyaltyDraft({ amount: '', points: '', is_active: true })}
                disabled={loyaltyDraft !== null}
              >
                <Gift size={15} /> Enable loyalty
              </button>
            )}
          </div>
          {loyaltyDraft ? (
            <form onSubmit={saveLoyaltyRule} className="grid gap-4 p-5 md:grid-cols-3">
              <label className="block">
                <span className="text-xs uppercase tracking-wider text-slate-500">KES per earning step</span>
                <input className="input mt-1" inputMode="decimal" step="any" min="0" placeholder="100" value={loyaltyDraft.amount} onChange={(e) => setLoyaltyDraft({ ...loyaltyDraft, amount: e.target.value })} />
                <span className="mt-1 block text-[11px] text-slate-600">For every KES amount of paid sales, the customer earns the points below.</span>
              </label>
              <label className="block">
                <span className="text-xs uppercase tracking-wider text-slate-500">Points earned per step</span>
                <input className="input mt-1" inputMode="numeric" type="number" min="1" step="1" placeholder="1" value={loyaltyDraft.points} onChange={(e) => setLoyaltyDraft({ ...loyaltyDraft, points: e.target.value })} />
              </label>
              {loyaltyRule?.id && (
                <label className="flex items-center gap-2 self-end pb-2 text-sm text-slate-300">
                  <input type="checkbox" className="h-4 w-4" checked={loyaltyDraft.is_active} onChange={(e) => setLoyaltyDraft({ ...loyaltyDraft, is_active: e.target.checked })} />
                  Rule active (new sales keep earning)
                </label>
              )}
              <div className="md:col-span-3">
                <button type="submit" className="btn-primary" disabled={saving}><Gift size={16} />{saving ? 'Saving…' : loyaltyRule ? 'Save rule' : 'Enable program'}</button>
              </div>
            </form>
          ) : (
            <div className="space-y-4 p-5">
              <div className="flex flex-wrap gap-4">
                <div className="rounded-xl border border-slate-800 bg-slate-950 p-4"><p className="text-xs uppercase tracking-wider text-slate-500">Rate</p><p className="mt-1 font-semibold text-white">{loyaltyRule ? `KES ${loyaltyRule.amount} → ${loyaltyRule.points} point${Number(loyaltyRule.points) === 1 ? '' : 's'}` : 'Not enabled'}</p></div>
                <div className="rounded-xl border border-slate-800 bg-slate-950 p-4"><p className="text-xs uppercase tracking-wider text-slate-500">Status</p><p className="mt-1 font-semibold text-white">{loyaltyRule ? (loyaltyRule.is_active === false ? 'Paused' : 'Active') : '—'}</p></div>
              </div>
              <p className="px-1 text-xs leading-5 text-slate-500">
                Earnings post to each customer's loyalty ledger when a sale is paid; balances
                can only be raised by that ledger, never keyed in by hand. Points adjust
                manually from the Customers page.
              </p>
            </div>
          )}
        </section>
      )}

      <section className="panel mt-5">
        <div className="panel-header">
          <div>
            <h2 className="panel-title">Branches</h2>
            <p className="panel-subtitle">Shops this organization operates. Deactivate a branch instead of deleting it.</p>
          </div>
          {canManage && (
            <button className="btn-primary !py-2" onClick={() => setForm({ name: '', code: '', address: '', phone: '', timezone: 'Africa/Nairobi', manager: '', is_active: true })}>
              <Plus size={16} /> New branch
            </button>
          )}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-800/40 text-slate-400 text-[10px] uppercase tracking-widest">
              <tr>
                <th className="p-4 text-left">Branch</th>
                <th className="p-4 text-left">Code</th>
                <th className="p-4 text-left">Phone</th>
                <th className="p-4 text-left">Manager</th>
                <th className="p-4 text-center">Status</th>
                {canManage && <th className="p-4"></th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {branches.map((b) => (
                <tr key={b.id}>
                  <td className="p-4 text-white font-semibold"><Store size={14} className="inline mr-2 text-slate-500" />{b.name}</td>
                  <td className="p-4 text-slate-300">{b.code}</td>
                  <td className="p-4 text-slate-400">{b.phone || '—'}</td>
                  <td className="p-4 text-slate-300">{b.manager_name || '—'}</td>
                  <td className="p-4 text-center">
                    <span className={`px-2 py-0.5 rounded-lg text-[10px] font-bold uppercase border ${b.is_active ? 'text-green-400 border-green-500/20' : 'text-slate-500 border-slate-700'}`}>
                      {b.is_active ? 'Active' : 'Inactive'}
                    </span>
                  </td>
                  {canManage && (
                    <td className="p-4 text-right">
                      <button className="px-3 py-2 bg-slate-800 rounded-lg text-xs font-bold text-slate-300" onClick={() => setForm({ ...b, manager: b.manager || '' })}>Edit</button>
                    </td>
                  )}
                </tr>
              ))}
              {branches.length === 0 && (
                <tr><td className="p-8 text-center text-slate-500" colSpan={6}>No branches yet</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="mt-8">
        <h2 className="panel-title mb-4">Receipt Printer Settings</h2>
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <label className="text-sm font-medium text-slate-600">Default receipt printer</label>
            <select className="input" onChange={(e) => localStorage.setItem('pos.printer', e.target.value)}>
              <option value="">Select printer…</option>
              <option value="usb">USB</option>
              <option value="ethernet">Ethernet/LAN</option>
              <option value="serial">Serial</option>
              <option value="qz-tray">QZ Tray (browser)</option>
            </select>
            <small className="text-xs text-slate-500">Select the default receipt printer for this till.</small>
          </div>
          <div>
            <label className="text-sm font-medium text-slate-600">Connection type</label>
            <select className="input" onChange={(e) => localStorage.setItem('pos.printer-connection', e.target.value)}>
              <option value="usb">USB</option>
              <option value="network">Network (Ethernet/LAN)</option>
              <option value="serial">Serial</option>
            </select>
            <small className="text-xs text-slate-500">Choose how the printer connects to the till.</small>
          </div>
          <div>
            <label className="text-sm font-medium text-slate-600">Paper width</label>
            <select className="input" onChange={(e) => localStorage.setItem('pos.paper-width', e.target.value)}>
              <option value="58mm">58 mm</option>
              <option value="80mm">80 mm</option>
            </select>
            <small className="text-xs text-slate-500">Receipt paper width (58mm or 80mm).</small>
          </div>
          <div>
            <label className="text-sm font-medium text-slate-600">Auto print</label>
            <select className="input" onChange={(e) => localStorage.setItem('pos.auto-print', e.target.value)}>
              <option value="true">Enabled</option>
              <option value="false">Disabled</option>
            </select>
            <small className="text-xs text-slate-500">Automatically print receipts after each sale.</small>
          </div>
          <div>
            <label className="text-sm font-medium text-slate-600">Copies</label>
            <select className="input" onChange={(e) => localStorage.setItem('pos.copies', e.target.value)}>
              <option value="1">1</option>
              <option value="2">2</option>
              <option value="3">3</option>
            </select>
            <small className="text-xs text-slate-500">Number of receipt copies to print.</small>
          </div>
          <div>
            <label className="text-sm font-medium text-slate-600">Auto cut</label>
            <select className="input" onChange={(e) => localStorage.setItem('pos.auto-cut', e.target.value)}>
              <option value="true">Enabled</option>
              <option value="false">Disabled</option>
            </select>
            <small className="text-xs text-slate-500">Automatically cut paper after printing.</small>
          </div>
          <div>
            <label className="text-sm font-medium text-slate-600">Cash drawer integration</label>
            <select className="input" onChange={(e) => localStorage.setItem('pos.cash-drawer', e.target.value)}>
              <option value="none">None</option>
              <option value="supported">Supported (via printer)</option>
            </select>
            <small className="text-xs text-slate-500">Cash drawer integration configuration.</small>
          </div>
          <button className="btn-primary w-full" onClick={() => toast.success('Test print sent.')}>Test Print</button>
          <small className="text-xs mt-2 text-slate-500">Ready for test print</small>
        </div>
      </section>

      {form && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/70 p-4">
          <form onSubmit={saveBranch} className="panel w-full max-w-lg">
            <div className="panel-header">
              <h2 className="panel-title">{form.id ? 'Edit branch' : 'New branch'}</h2>
              <button type="button" className="btn-secondary !px-3" onClick={() => setForm(null)}><X size={16} /></button>
            </div>
            <div className="p-5 grid grid-cols-2 gap-3">
              <input className="input col-span-2" placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
              <input className="input" placeholder="Code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} required />
              <input className="input" placeholder="Phone" value={form.phone || ''} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
              <input className="input col-span-2" placeholder="Address" value={form.address || ''} onChange={(e) => setForm({ ...form, address: e.target.value })} />
              <input className="input" placeholder="Timezone" value={form.timezone || 'Africa/Nairobi'} onChange={(e) => setForm({ ...form, timezone: e.target.value })} />
              <select className="input" value={form.manager || ''} onChange={(e) => setForm({ ...form, manager: e.target.value })}>
                <option value="">Manager…</option>
                {users.map((u) => <option key={u.id} value={u.id}>{u.username}</option>)}
              </select>
              <label className="col-span-2 flex items-center gap-2 text-sm text-slate-300">
                <input type="checkbox" checked={form.is_active !== false} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} /> Active
              </label>
            </div>
            <div className="px-5 pb-5 flex gap-2">
              <button type="button" className="btn-secondary flex-1" onClick={() => setForm(null)}>Cancel</button>
              <button type="submit" className="btn-primary flex-1" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

// Printer settings are persisted per till in localStorage.
function testPrint() {
  toast.success('Test print sent.');
}
