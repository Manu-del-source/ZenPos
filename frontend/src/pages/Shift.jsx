import { printTill } from '../lib/tillReceipt';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Clock3, Wallet, RefreshCw, CheckCircle2, AlertTriangle, Store } from 'lucide-react';
import toast from 'react-hot-toast';
import api, { apiError } from '../services/api';
import { readStation, stationTills } from '../lib/station';
import { saveCsv } from '../lib/csvDownload';

const money = (value) => Number(value || 0).toLocaleString('en-KE', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export default function Shift({ user = {} }) {
  const station = readStation(user);
  const stationId = user.cashier_station?.till ?? station?.till;
  const stationBranch = user.cashier_station?.branch ?? station?.branch;
  const assignedCashier = Boolean(user.cashier_station);
  const canManageTills = !assignedCashier && (user.is_superuser || user.permissions?.includes('tills.manage'));
  const canStart = !stationId && !station?.invalid && (user.is_superuser || user.permissions?.includes('cash.open'));
  const [startBranches, setStartBranches] = useState([]);
  const [startBranch, setStartBranch] = useState('');
  const [tills, setTills] = useState([]);
  const [selectedTillId, setSelectedTillId] = useState(() => localStorage.getItem('pos.till') || '');
  const [cardTotal, setCardTotal] = useState('');
  const [countedCash, setCountedCash] = useState('');
  const [closeNotes, setCloseNotes] = useState('');
  const [lastClosed, setLastClosed] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [registering, setRegistering] = useState(false);
  const [registerBranches, setRegisterBranches] = useState([]);
  const [registerBranch, setRegisterBranch] = useState('');
  const [registerName, setRegisterName] = useState('');
  const [registerLoading, setRegisterLoading] = useState(false);

  const selectedTill = useMemo(
    () => tills.find((till) => String(till.id) === String(selectedTillId)) || null,
    [tills, selectedTillId],
  );
  const openSession = selectedTill?.open_session || null;
  const ownOpenSession = openSession && openSession.opened_by === user.username ? openSession : null;
  const occupiedByOther = openSession && openSession.opened_by !== user.username;

  useEffect(() => {
    setCardTotal('');
    setCountedCash('');
    setCloseNotes('');
  }, [ownOpenSession?.id]);

  const loadTills = useCallback(async (preferredId) => {
    setLoading(true);
    setLoadError('');
    try {
      const { data } = await api.get('/tills/', { params: { page_size: 100 }, timeout: 20000 });
      const available = stationTills(data?.results || (Array.isArray(data) ? data : []), user);
      setTills(available);
      const preferred = preferredId || localStorage.getItem('pos.till') || '';
      if (canStart && !stationBranch && available.every(row => row.open_session && row.open_session.opened_by !== user.username)) {
        const { data: branches } = await api.get('/branches/', { params: { page_size: 100 } });
        const active = (branches.results || branches).filter(row => row.is_active);
        setStartBranches(active);
        setStartBranch(active.length === 1 ? active[0].id : '');
      }
      const own = available.find(till => till.open_session?.opened_by === user.username);
      if (own) {
        setSelectedTillId(String(own.id));
      } else if (preferred && available.some((till) => String(till.id) === String(preferred))) {
        setSelectedTillId(String(preferred));
      } else if (available.length === 1) {
        setSelectedTillId(String(available[0].id));
      } else {
        setSelectedTillId('');
      }
    } catch (error) {
      setLoadError(error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT' ? 'The till request timed out. Retry when the server is available.' : apiError(error, 'Could not load tills. Ask an administrator to check your branch access.'));
      setTills([]);
    } finally {
      setLoading(false);
    }
  }, [stationId, stationBranch, user.id, user.username, canStart]);

  useEffect(() => { loadTills(); }, [loadTills]);

  const chooseTill = (id) => {
    setSelectedTillId(id);
    setLastClosed(null);
    const till = tills.find((item) => String(item.id) === String(id));
    if (till) localStorage.setItem('pos.branch', String(till.branch));
  };

  // A single till can be auto-selected without triggering the select's onChange.
  useEffect(() => {
    if (loading || loadError) return;
    if (selectedTill && ownOpenSession) {
      localStorage.setItem('pos.till', String(selectedTill.id));
      localStorage.setItem('pos.till.branch', String(selectedTill.branch));
      localStorage.setItem('pos.branch', String(selectedTill.branch));
      localStorage.setItem('pos.cashSession', String(ownOpenSession.id));
    } else {
      localStorage.removeItem('pos.till');
      localStorage.removeItem('pos.till.branch');
      localStorage.removeItem('pos.cashSession');
    }
  }, [loading, loadError, selectedTill, ownOpenSession]);

  const startSelling = async () => {
    const branch = stationBranch || startBranch;
    if (!branch || submitting || !canStart) return;
    setSubmitting(true);
    try {
      const { data } = await api.post('/tills/start/', { branch });
      setTills(rows => [data, ...rows.filter(row => row.id !== data.id)]);
      setSelectedTillId(String(data.id));
      setLastClosed(null);
      toast.success('Shift open. You can start selling.');
    } catch (error) {
      toast.error(apiError(error, 'Could not start selling. Refresh and try again.'));
    } finally {
      setSubmitting(false);
    }
  };

  const openShift = async (event) => {
    event.preventDefault();
    if (selectedTill && !stationTills([selectedTill], user).length) return toast.error('The assigned till changed. Reload this page.');
    if (!selectedTill) return toast.error('Select a till first.');
    setSubmitting(true);
    try {
      const { data } = await api.post('/cash-sessions/open/', {
        till: selectedTill.id,
      });
      localStorage.setItem('pos.till', String(selectedTill.id));
      localStorage.setItem('pos.till.branch', String(selectedTill.branch));
      localStorage.setItem('pos.branch', String(selectedTill.branch));
      setLastClosed(null);
      toast.success('Shift opened. This till is now selected for POS sales.');
      await loadTills(selectedTill.id);
      setCountedCash('');
      setCardTotal('');
      setCloseNotes('');
      if (data?.id) localStorage.setItem('pos.cashSession', String(data.id));
    } catch (error) {
      toast.error(apiError(error, 'Could not open this shift.'));
      await loadTills(selectedTill.id);
    } finally {
      setSubmitting(false);
    }
  };

  const closeShift = async (event) => {
    event.preventDefault();
    if (!ownOpenSession) return toast.error('You can only close your own open shift.');
    setSubmitting(true);
    try {
      const { data } = await api.post(`/cash-sessions/${ownOpenSession.id}/close/`, {
        counted_cash: countedCash,
        excludes_float: true,
        card_total: cardTotal || '0.00',
        notes: closeNotes.trim(),
      });
      setLastClosed(data);
      localStorage.removeItem('pos.till');
      localStorage.removeItem('pos.till.branch');
      localStorage.removeItem('pos.cashSession');
      toast.success('Shift closed. Review the cash variance below.');
      await loadTills(selectedTill.id);
      setCountedCash('');
      setCloseNotes('');
    } catch (error) {
      toast.error(error.response?.data?.card_total?.[0] || apiError(error, 'Could not close this shift.'));
      await loadTills(selectedTill.id);
    } finally {
      setSubmitting(false);
    }
  };

  const showRegister = async () => {
    setRegistering(true);
    setRegisterLoading(true);
    try {
      const { data } = await api.get('/branches/', { params: { page_size: 100 } });
      const rows = (Array.isArray(data) ? data : data.results || []).filter(branch => branch.is_active);
      setRegisterBranches(rows);
      setRegisterBranch(rows.length === 1 ? rows[0].id : '');
    } catch (error) {
      toast.error(apiError(error, 'Could not load branches.'));
      setRegistering(false);
    } finally {
      setRegisterLoading(false);
    }
  };

  const registerTill = async event => {
    event.preventDefault();
    if (!canManageTills || !registerBranch || !registerName.trim() || registerLoading) return;
    setRegisterLoading(true);
    try {
      const { data } = await api.post('/tills/', {
        branch: registerBranch, name: registerName.trim(), is_active: true,
      });
      setRegistering(false);
      setRegisterName('');
      toast.success('Till registered.');
      await loadTills(data.id);
    } catch (error) {
      toast.error(apiError(error, 'Could not register till.'));
    } finally {
      setRegisterLoading(false);
    }
  };

  const exportShift = async () => {
    if (!lastClosed || downloading) return;
    setDownloading(true);
    try {
      const { data } = await api.get(`/cash-sessions/${lastClosed.id}/own-closeout/`, { responseType: 'blob' });
      saveCsv(data, `zenpos-shift-${lastClosed.id}.csv`);
    } catch (error) {
      toast.error(apiError(error, 'Could not download the closed shift.'));
    } finally { setDownloading(false); }
  };

  return (
    <div className="mx-auto min-h-screen max-w-5xl space-y-6 p-4 text-[#171715] sm:p-6 lg:p-8">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="mb-2 text-xs font-bold uppercase tracking-[0.2em] text-[#FF5938]">Cash control</p>
          <h1 className="text-3xl font-black tracking-tight text-[#171715]">My Shift</h1>
          {station && <p className="mt-2 font-bold">Restaurant · {station.tillName || 'Any available till'}</p>}
          <p className="mt-2 max-w-2xl text-sm text-slate-600">Start your own shift to sell. At closing, enter the cash you are handing over.</p>
        </div>
        <button type="button" onClick={() => loadTills(selectedTillId)} disabled={loading || submitting} className="btn-secondary flex items-center gap-2">
          <RefreshCw size={16} className={loading ? 'animate-spin' : ''} /> Refresh
        </button>
      </header>

      <section className="panel space-y-5 p-5 sm:p-6">
        <div className="flex items-center gap-3">
          <div className="grid h-11 w-11 place-items-center rounded-xl bg-slate-100 text-[#FF5938]"><Store size={21} /></div>
          <div>
            <h2 className="font-bold text-[#171715]">Register</h2>
            <p className="text-sm text-slate-600">Use an available till or start a new register when none is free.</p>
          </div>
        </div>
        {canManageTills && !registering &&
          <button type="button" className="btn-secondary" onClick={showRegister}>Register a till</button>}
        {canManageTills && registering && (
          <form onSubmit={registerTill} className="space-y-3 rounded-xl border border-slate-200 p-4">
            <h3 className="font-bold">Register a new till</h3>
            <label className="block">Branch
              <select className="input mt-1" value={registerBranch} required disabled={registerLoading}
                onChange={event => setRegisterBranch(event.target.value)}>
                <option value="">Select branch…</option>
                {registerBranches.map(branch => <option key={branch.id} value={branch.id}>{branch.name}</option>)}
              </select>
            </label>
            <label className="block">Till name
              <input className="input mt-1" value={registerName} required maxLength={100}
                disabled={registerLoading} placeholder="Till 01" onChange={event => setRegisterName(event.target.value)} />
            </label>
            <div className="flex gap-2">
              <button type="submit" className="btn-primary" disabled={registerLoading || !registerBranch || !registerName.trim()}>Save till</button>
              <button type="button" className="btn-secondary" disabled={registerLoading} onClick={() => setRegistering(false)}>Cancel</button>
            </div>
          </form>
        )}
        {loading && <p className="text-sm text-slate-600">Loading your tills…</p>}
        {!loading && loadError && (
          <div role="alert" className="rounded-xl border border-red-800 p-4 text-sm text-red-800">
            {loadError} <button type="button" className="underline" onClick={() => loadTills(selectedTillId)}>Retry</button>
          </div>
        )}
        {!loading && !loadError && !registering && canStart &&
          tills.every(row => row.open_session && row.open_session.opened_by !== user.username) && (
          <div className="space-y-3 rounded-xl border border-slate-200 p-4">
            <p>ZenPOS will open your shift and set up a till if needed. Use a separate cash drawer for each open shift.</p>
            {!stationBranch && (startBranches.length ? <label className="block">Selling branch
              <select className="input mt-1" value={startBranch} disabled={submitting}
                onChange={event => setStartBranch(event.target.value)}>
                <option value="">Choose branch</option>
                {startBranches.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
              </select>
            </label> : <p>No active branch is available. Create or enable a branch first.</p>)}
            <button type="button" className="btn-primary" disabled={submitting || !(stationBranch || startBranch)}
              onClick={startSelling}>{submitting ? 'Starting…' : 'Start selling'}</button>
          </div>
        )}
        {!loading && !loadError && !tills.length && !canStart && !registering &&
          <p role="alert">{stationId || station ? 'Your assigned till is unavailable. Check the station assignment.' :
            canManageTills ? 'Register a till above to begin.' : 'Check your branch access and shift permissions.'}</p>}
        {tills.length > 0 && (
          <label className="block max-w-xl">
            <span className="mb-2 block text-xs font-bold uppercase tracking-wider text-slate-600">Till</span>
            <select className="input" disabled={loading || submitting || Boolean(assignedCashier && ownOpenSession)} value={selectedTillId} onChange={(event) => chooseTill(event.target.value)}>
              <option value="">Select a till…</option>
              {tills.map((till) => (
                <option key={till.id} value={till.id}>
                  {till.branch_name} — {till.name}{till.open_session ? ` (open by ${till.open_session.opened_by})` : ''}
                </option>
              ))}
            </select>
          </label>
        )}
      </section>

      {selectedTill && ownOpenSession && (
        <section className="panel space-y-5 p-5 sm:p-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="mb-2 inline-flex items-center gap-2 rounded-full border border-emerald-800 bg-emerald-500/10 px-3 py-1 text-xs font-bold text-emerald-800">
                <CheckCircle2 size={14} /> Shift open
              </div>
              <h2 className="text-xl font-bold text-[#171715]">{selectedTill.branch_name} · {selectedTill.name}</h2>
              <p className="mt-1 text-sm text-slate-600">Opened {ownOpenSession.opened_at ? new Date(ownOpenSession.opened_at).toLocaleString() : ''}</p>
            </div>
            <div className="flex flex-wrap gap-3">
              <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3">
                <p className="text-xs text-slate-600">M-Pesa received (not drawer cash)</p>
                <p className="mt-1 text-xl font-black text-emerald-800">KES {money(ownOpenSession.mpesa_total)}</p>
              </div>
            </div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700">
            Your POS sales will be assigned to this till while it remains selected. Cash sales and refunds are recorded in the drawer ledger automatically; M-Pesa does not increase the cash drawer.
          </div>
          {!station && <a href="/pos" className="btn-primary inline-flex">Go to checkout</a>}
          {station && user.permissions?.includes('restaurant.orders.view') &&
            <a href="/restaurant-orders" className="btn-primary inline-flex">Go to restaurant orders</a>}
          <form onSubmit={closeShift} className="space-y-4 border-t border-slate-200 pt-5">
            <h3 className="font-bold text-[#171715]">Close shift</h3>
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
              <label className="block max-w-sm">
                <span className="mb-2 block text-xs font-bold uppercase tracking-wider text-slate-600">Card payments entered as cash (KES)</span>
                <input aria-label="Card payments entered as cash (KES)" aria-describedby="card-help"
                  className="input" type="number" inputMode="decimal" min="0" step="0.01" placeholder="0.00"
                  value={cardTotal} disabled={submitting} onChange={event => setCardTotal(event.target.value)} />
              </label>
              <p id="card-help" className="mt-2 text-sm text-slate-600">Use the approved card slips for this till and shift only. Leave blank if none. Exclude M-Pesa, declined and voided payments.</p>
              {Number(cardTotal) > 0 && <label className="mt-3 flex items-start gap-2 text-sm font-semibold">
                <input key={cardTotal} type="checkbox" required className="mt-1" />
                I checked KES {money(cardTotal)} against the terminal. Deduct it once from expected cash.
              </label>}
            </div>
            <label className="block max-w-sm">
              <span className="mb-2 block text-xs font-bold uppercase tracking-wider text-slate-600">Cash handed over (KES)</span>
              <input className="input" type="number" min="0" step="0.01" required value={countedCash} onChange={(event) => setCountedCash(event.target.value)} placeholder="e.g. 12500.00" />
            </label>
            <label className="block">
              <span className="mb-2 block text-xs font-bold uppercase tracking-wider text-slate-600">Notes (optional)</span>
              <textarea className="input min-h-24" maxLength={255} value={closeNotes} onChange={(event) => setCloseNotes(event.target.value)} placeholder="Explain any count discrepancy or handover note." />
            </label>
            <button type="submit" disabled={submitting || countedCash === ''} className="btn-primary flex items-center gap-2 !bg-[#FF5938] hover:!bg-[#E94A2B]">
              <Wallet size={17} /> {submitting ? 'Closing shift…' : 'Close shift and reconcile'}
            </button>
          </form>
        </section>
      )}

      {selectedTill && occupiedByOther && (
        <section className="panel flex items-start gap-3 border-amber-800/60 p-5 text-amber-900">
          <AlertTriangle size={20} className="mt-0.5 shrink-0" />
          <div><h2 className="font-bold">Till currently in use</h2><p className="mt-1 text-sm text-amber-900">An open shift belongs to {openSession.opened_by}. Use a separate available register or wait for handover.</p></div>
        </section>
      )}

      {selectedTill && !openSession && (
        <section className="panel space-y-5 p-5 sm:p-6">
          <div>
            <h2 className="text-xl font-bold text-[#171715]">Open a shift</h2>
          </div>
          <form onSubmit={openShift} className="space-y-4">
            <button type="submit" disabled={submitting || !selectedTillId} className="btn-primary flex items-center gap-2 !bg-[#FF5938] hover:!bg-[#E94A2B]">
              <Clock3 size={17} /> {submitting ? 'Opening shift…' : 'Open shift'}
            </button>
          </form>
        </section>
      )}

      {lastClosed && (
        <section id="shift-receipt" className="panel space-y-4 border-slate-200 p-5 sm:p-6" aria-live="polite">
          <style>{`@media print {
            body * { visibility: hidden; }
            #shift-receipt, #shift-receipt * { visibility: visible; }
            #shift-receipt { position: absolute; inset: 0 auto auto 0; width: 100%; }
            #shift-receipt button { display: none; }
          }`}</style>
          <div className="flex items-center gap-3"><CheckCircle2 size={22} className="text-emerald-800" /><h2 className="text-xl font-bold text-[#171715]">Shift reconciliation</h2></div>
          <p className="text-sm">{lastClosed.branch_name} · {lastClosed.till_name} · {lastClosed.opened_by_name} · {new Date(lastClosed.closed_at).toLocaleString('en-KE')}</p>
          <p className="font-semibold">Card payments declared · KES {money(lastClosed.card_total)}</p>
          <p className="font-semibold text-emerald-800">M-Pesa received (not drawer cash) · KES {money(lastClosed.mpesa_total)}</p>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-xl bg-slate-50 p-4"><p className="text-xs text-slate-600">Expected cash</p><p className="mt-1 text-lg font-bold text-[#171715]">KES {money(lastClosed.till_report?.expected ?? lastClosed.expected_cash)}</p></div>
            <div className="rounded-xl bg-slate-50 p-4"><p className="text-xs text-slate-600">Counted cash</p><p className="mt-1 text-lg font-bold text-[#171715]">KES {money(lastClosed.till_report?.actual ?? lastClosed.counted_cash)}</p></div>
            <div className="rounded-xl bg-slate-50 p-4"><p className="text-xs text-slate-600">Variance</p><p className={`mt-1 text-lg font-black ${Number(lastClosed.cash_variance) < 0 ? 'text-red-700' : Number(lastClosed.cash_variance) > 0 ? 'text-amber-800' : 'text-emerald-800'}`}>KES {money(lastClosed.cash_variance)}</p></div>
          </div>
          <button type="button" className="btn-secondary mr-2" onClick={() => lastClosed.till_report ? printTill(lastClosed.till_report) : window.print()}>Print closing receipt</button>
          <button type="button" className="btn-secondary" disabled={downloading} onClick={exportShift}>Download shift CSV</button>
          <p className="text-sm text-slate-600">{Number(lastClosed.cash_variance) < 0 ? 'The drawer is short. Notify your supervisor and explain the difference.' : Number(lastClosed.cash_variance) > 0 ? 'The drawer is over. Notify your supervisor and explain the difference.' : 'The physical count matches the expected drawer balance.'}</p>
        </section>
      )}
    </div>
  );
}

