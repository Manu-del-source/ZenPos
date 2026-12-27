import React, { useEffect, useRef, useState } from 'react';
import api, { apiError, logout } from '../services/api';
import { stationTills } from '../lib/station';
import { printTill, tillText } from '../lib/tillReceipt';

export default function TillControl({ me, branch, current, blocked, cancel, select }) {
  const ref = useRef(null);
  const [rows, setRows] = useState(null);
  const [id, setId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [report, setReport] = useState(null);
  const [cash, setCash] = useState('');
  const [fullDrawer, setFullDrawer] = useState(false);
  const [cards, setCards] = useState('');
  const active = current?.open_session;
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
    if (busy || report || (active && blocked)) return;
    setBusy(true);
    setError('');
    try {
      if (!active) {
        if (!chosen) return;
        const session = chosen.open_session || (await api.post('/cash-sessions/open/', { till: chosen.id })).data;
        localStorage.setItem('pos.till', chosen.id);
        localStorage.setItem('pos.till.branch', chosen.branch);
        localStorage.setItem('pos.branch', chosen.branch);
        localStorage.setItem('pos.cashSession', session.id);
        select({ ...chosen, open_session: { ...session, opened_by: me.username } });
        return;
      }
      const { data } = await api.post('/cash-sessions/' + active.id + '/close/', {
        counted_cash: cash, excludes_float: !fullDrawer, card_total: cards || '0.00', held_here: 0,
      });
      setReport(data.till_report);
      for (const key of ['pos.till', 'pos.till.branch', 'pos.cashSession']) localStorage.removeItem(key);
      try {
        const { printClosingSlip, printerScope } = await import('../services/receiptPrinting');
        if (!await printClosingSlip(printerScope(me, current.branch, current.id), tillText(data.till_report))) {
          printTill(data.till_report);
        }
      }
      catch { setError('Till closed. Check the printer before reprinting.'); }
    } catch (e) {
      setError(apiError(e, 'Check the till status before retrying.'));
    } finally { setBusy(false); }
  };
  return <dialog className="reg-dialog" ref={ref} aria-label="Till" onCancel={e => {
    e.preventDefault();
    if (!busy && !report) cancel();
  }}>
    <h2>{report ? 'Till closed' : active ? 'Close till' : 'Open till'}</h2>
    {error && <p role="alert" className="my-3 text-red-700">{error}</p>}
    {report ? <>
      <pre className="my-4 whitespace-pre-wrap break-words text-sm">{tillText(report)}</pre>
      <div className="flex gap-2">
        <button className="btn-secondary" disabled={busy} onClick={() => printTill(report)}>Print again</button>
        <button className="btn-primary" disabled={busy} onClick={() => logout()}>Sign out</button>
      </div>
    </> : <form className="mt-4 space-y-4" onSubmit={finish}>
      {active ? <>
        <p>{current.name} · Opening float KES {active.opening_cash}</p>
        {Number(active.opening_cash) > 0 && <label className="flex items-center gap-2">
          <input type="checkbox" checked={fullDrawer} onChange={e => { setFullDrawer(e.target.checked); setCash(''); }} />
          Count the whole drawer if you cannot set aside the full float
        </label>}
        {blocked && <p role="alert" className="text-red-700">{blocked}</p>}
        <label className="block">{fullDrawer ? 'Whole drawer including remaining float (KES)' : 'Cash after removing float (KES)'}
          <input className="input" required type="number" min="0" step="0.01" value={cash} onChange={e => setCash(e.target.value)} />
        </label>
        <label className="block">Approved cards entered as cash (KES)
          <input className="input" type="number" min="0" step="0.01" placeholder="0.00" value={cards} onChange={e => setCards(e.target.value)} />
        </label>
      </> : <>
        {rows === null ? !error && <p>Loading tills…</p> : !rows.length ? <p>No available till at this branch.</p> :
          <select className="input" aria-label="Till" required value={id} onChange={e => setId(e.target.value)}>
            <option value="">Choose till</option>
            {rows.map(t => <option key={t.id} value={t.id}>{t.branch_name} · {t.name}</option>)}
          </select>}
        {chosen && !chosen.open_session && <p>Opening float KES {chosen.fixed_float ?? '0.00'}. Contact a manager if this differs from your drawer.</p>}
      </>}
      <div className="flex justify-end gap-2">
        <button className="btn-secondary" type="button" disabled={busy} onClick={cancel}>Cancel</button>
        <button className="btn-primary" disabled={busy || (active ? Boolean(blocked) : !chosen)}>
          {active ? 'Close till & print' : chosen?.open_session ? 'Resume till' : 'Open till'}
        </button>
      </div>
    </form>}
  </dialog>;
}
