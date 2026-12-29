import React, { useEffect, useRef, useState } from 'react';
import api, { apiError, logout } from '../services/api';
import { readStation, stationTills } from '../lib/station';
import { printerScope, printClosingSlip, resolveReceiptPrinter } from '../services/receiptPrinting';
import { tillText } from '../lib/tillReceipt';

export default function TillControl({ me, branch, current, blocked, cancel, select }) {
  const ref = useRef(null);
  const [rows, setRows] = useState(null);
  const [id, setId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [review, setReview] = useState(null);
  const [closed, setClosed] = useState(false);
  const [message, setMessage] = useState('');
  const submitting = useRef(false);
  const [cash, setCash] = useState('');
  const [cards, setCards] = useState('');
  const active = current?.open_session;
  const station = me.cashier_station || readStation(me);
  const startBranch = station?.branch || branch;
  const canStart = rows?.length === 0 && startBranch && !station?.till && !station?.invalid &&
    (!branch || branch === startBranch) && (me.is_superuser || me.permissions?.includes('cash.open'));
  const chosen = rows?.find(t => t.id === id);
  useEffect(() => {
    ref.current?.showModal();
    if (active) return;
    let live = true;
    async function load() {
      const tills = [];
      for (let page = 1; live; page++) {
        const { data } = await api.get('/tills/', { params: { page, page_size: 100 } });
        tills.push(...(data.results || data));
        if (!data.next) break;
      }
      if (!live) return;
      const available = stationTills(tills, me).filter(t => (!branch || t.branch === branch)
        && (!t.open_session || t.open_session.opened_by === me.username));
      const own = available.find(t => t.open_session);
      setRows(available);
      setId(own?.id || (available.length === 1 ? available[0].id : ''));
    }
    load().catch(e => { if (live) setError(apiError(e, 'Could not load tills.')); });
    return () => { live = false; };
  }, [active, branch, me]);
  const finish = async event => {
    event.preventDefault();
    if (submitting.current || busy || closed || (active && blocked)) return;
    submitting.current = true;
    setBusy(true);
    setError('');
    try {
      if (!active) {
        if (!chosen && !canStart) return;
        const till = chosen || (await api.post('/tills/start/', { branch: startBranch })).data;
        const session = till.open_session || (await api.post('/cash-sessions/open/', { till: till.id })).data;
        localStorage.setItem('pos.till', till.id);
        localStorage.setItem('pos.till.branch', till.branch);
        localStorage.setItem('pos.branch', till.branch);
        localStorage.setItem('pos.cashSession', session.id);
        select({ ...till, open_session: { ...session, opened_by: me.username } });
        return;
      }
      const scope = printerScope(me, current.branch, current.id);
      if (!review) {
        const { data } = await api.get('/cash-sessions/' + active.id + '/close-check/', { timeout: 12000 });
        const settings = await resolveReceiptPrinter(scope).catch(() => ({}));
        setReview({ unsettled: data.unsettled, printer: scope && settings.autoPrint && settings.printer });
        return;
      }
      const { data } = await api.post('/cash-sessions/' + active.id + '/close/', {
        counted_cash: cash, excludes_float: true, card_total: cards || '0.00', held_here: 0,
      });
      setClosed(true);
      setMessage('Sending closing receipt…');
      try {
        for (const key of ['pos.till', 'pos.till.branch', 'pos.cashSession']) localStorage.removeItem(key);
        if (!review.printer || !await printClosingSlip(scope, tillText(data.till_report))) {
          setMessage('Report saved. Automatic printing is unavailable. A manager can reprint from Daily cash closeout.');
          return;
        }
      } catch {
        setMessage('Report saved. Check the printer before asking a manager to reprint.');
        return;
      }
      setMessage('Receipt sent. Signing out…');
      await logout();
    } catch (e) {
      setReview(null);
      setError(apiError(e, 'Check the till status before retrying.'));
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };
  const amount = value => Number(value || 0).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return <dialog className="reg-dialog" ref={ref} aria-label="Till" onCancel={e => {
    e.preventDefault();
    if (!busy && !closed) cancel();
  }}>
    <h2>{closed ? 'Till closed' : review ? 'Confirm handover' : active ? 'Close till' : 'Open till'}</h2>
    {error && <p role="alert" className="my-3 text-red-700">{error}</p>}
    {closed ? <>
      <p className="my-4" role="status">{message}</p>
      <button className="btn-primary" onClick={() => logout()}>Sign out</button>
    </> : <form className="mt-4 space-y-4" onSubmit={finish}>
      {active && <p>{current.name} · {me.username}</p>}
      {active && blocked && <p role="alert" className="text-red-700">{blocked}</p>}
      {review ? <>
        <dl className="rounded-xl bg-stone-50 p-4 space-y-2">
          <div className="flex justify-between"><dt>Cash handed over</dt><dd className="font-bold">KES {amount(cash)}</dd></div>
          <div className="flex justify-between"><dt>Cards entered as cash</dt><dd>KES {amount(cards)}</dd></div>
        </dl>
        {review.unsettled > 0 && <p className="text-amber-800" role="alert">
          {review.unsettled} unsettled {review.unsettled === 1 ? 'sale' : 'sales'}. Check payments before closing. Unsettled sales are excluded from paid sales.
        </p>}
        {review.printer ? <p className="text-sm">One closing receipt will be sent to {review.printer} before sign-out.</p>
          : <p className="text-amber-800" role="alert">Automatic printing is unavailable. Closing will save the report for manager reprint.</p>}
      </> : active ? <>
        <label className="block">Cash handed over (KES)
          <input className="input" required type="number" min="0" step="0.01" value={cash} onChange={e => setCash(e.target.value)} />
        </label>
        <label className="block">Approved cards entered as cash (KES)
          <input className="input" type="number" min="0" step="0.01" placeholder="0.00" value={cards} onChange={e => setCards(e.target.value)} />
        </label>
      </> : <>
        {rows === null ? !error && <p>Loading tills…</p> : !rows.length ? <p>{canStart ? 'Start your shift with a separate drawer. ZenPOS will set up a till if needed.' : 'No available till at this branch.'}</p> :
          <select className="input" aria-label="Till" required value={id} onChange={e => setId(e.target.value)}>
            <option value="">Choose till</option>
            {rows.map(t => <option key={t.id} value={t.id}>{t.branch_name} · {t.name}</option>)}
          </select>}
      </>}
      <div className="flex justify-end gap-2">
        <button className="btn-secondary" type="button" disabled={busy} onClick={review ? () => setReview(null) : cancel}>{review ? 'Edit amounts' : 'Cancel'}</button>
        <button className="btn-primary" disabled={busy || (active ? Boolean(blocked) : !chosen && !canStart)}>
          {busy ? 'Please wait…' : review ? (review.printer ? 'Close till & sign out' : 'Close without printing') : active ? 'Review handover' : canStart ? 'Start selling' : chosen?.open_session ? 'Resume till' : 'Open till'}
        </button>
      </div>
    </form>}
  </dialog>;
}
