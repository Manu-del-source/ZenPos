import React, { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import api from '../services/api';
import { printerScope, readPrinterSettings, savePrinterSettings, discoverPrinters, detectReceiptPrinter,
  testReceiptPrinter, receiptJobs, printSaleReceipt } from '../services/receiptPrinting';

export default function ReceiptPrinterSettings({ user, branches }) {
  const native = globalThis.zenposThermal;
  const [branch, setBranch] = useState(() => localStorage.getItem('pos.branch') || user.default_branch || '');
  const [till, setTill] = useState('');
  const [tills, setTills] = useState([]);
  const [printers, setPrinters] = useState([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const scope = printerScope(user, branch, till);
  const [settings, setSettings] = useState(() => readPrinterSettings(null));
  const [jobs, setJobs] = useState([]);
  useEffect(() => {
    let live = true;
    setTills([]); setTill('');
    if (branch) api.get('/tills/', { params: { branch, page_size: 100 } }).then(({ data }) => {
      if (!live) return;
      const rows = (Array.isArray(data) ? data : data?.results || []).filter(row => row.branch === branch && row.is_active);
      setTills(rows);
      const previous = localStorage.getItem('pos.till');
      setTill(rows.some(row => row.id === previous) ? previous : rows.length === 1 ? rows[0].id : '');
    }).catch(() => { if (live) setMessage('Could not load tills.'); });
    return () => { live = false; };
  }, [branch]);
  useEffect(() => {
    setMessage('');
    setPrinters([]);
    const saved = readPrinterSettings(scope);
    setSettings(native && !saved.mode && !saved.printer ? { ...saved, mode: 'usb' } : saved);
    setJobs(receiptJobs(scope));
  }, [scope, native]);
  useEffect(() => {
    if (!scope || !native?.detect || settings.mode !== 'usb' || settings.printer) return;
    let live = true;
    detectReceiptPrinter().then(found => {
      if (!live) return;
      setSettings(previous => ({ ...previous, ...found }));
      setMessage('Detected ' + found.printer + '. Check the paper width and test print.');
    }).catch(error => { if (live) setMessage(error.message); });
    return () => { live = false; };
  }, [scope, native, settings.mode, settings.printer]);
  const update = (key, value) => setSettings(current => ({ ...current, [key]: value }));
  async function run(action) {
    setBusy(true); setMessage('');
    try { await action(); }
    catch (error) { setMessage(error?.message || 'Printer operation failed.'); }
    finally { setBusy(false); setJobs(receiptJobs(scope)); }
  }
  return <section className="panel mt-8 p-5" aria-label="Receipt printer settings">
    <h2 className="panel-title mb-4">Receipt printer settings</h2>
    <p className="text-sm text-slate-600 mb-3">Configure the installed printer on this workstation for each till. Choose USB for a local ESC/POS thermal printer.</p>
    <div className="grid gap-4 md:grid-cols-2">
      <label>Branch<select className="input" value={branch} disabled={busy} onChange={e => setBranch(e.target.value)}>
        <option value="">Select branch</option>{branches.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
      </select></label>
      <label>Till<select className="input" value={till} disabled={busy} onChange={e => setTill(e.target.value)}>
        <option value="">Select till</option>{tills.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
      </select></label>
      <label>Connection<select className="input" value={settings.mode || 'qz'} disabled={!scope || busy}
        onChange={e => setSettings({ ...settings, mode: e.target.value, printer: '', usbKey: '' })}>
        <option value="usb">USB thermal printer (ZenPOS)</option>
        <option value="qz">QZ Tray</option>
      </select></label>
      {settings.mode === 'usb' && !native ? <>
        <label>Installed printer name<input className="input" disabled={!scope || busy} value={settings.printer}
          onChange={e => update('printer', e.target.value)} /></label>
        <label>Local pairing key<input type="password" autoComplete="off" className="input" disabled={!scope || busy}
          value={settings.usbKey || ''} onChange={e => update('usbKey', e.target.value.trim())} /></label>
        <p className="text-sm">Run zenpos_usb.py on this computer with the same printer name and origin {window.location.origin}. Test before saving.</p>
      </> : <>
      <label>Receipt printer<select className="input" value={settings.printer} disabled={!scope || busy} onChange={e => update('printer', e.target.value)}>
        <option value="">Select installed printer</option>{[...new Set([...printers, settings.printer].filter(Boolean))].map(name => <option key={name} value={name}>{name}</option>)}
      </select></label>
      <button type="button" className="btn-secondary" disabled={!scope || busy} onClick={() => run(async () => {
        const names = settings.mode === 'usb' && native ? await native.list() : await discoverPrinters(); setPrinters(names);
        setMessage(names.length ? 'Select your installed printer.' : 'No installed printers found.');
      })}>Find printers</button>
      </>}
      <label>Paper width<select className="input" value={settings.paper} disabled={!scope || busy} onChange={e => update('paper', e.target.value)}>
        <option value="58mm">58 mm</option><option value="80mm">80 mm</option>
      </select></label>
      <label>Copies<select className="input" value={settings.copies} disabled={!scope || busy} onChange={e => update('copies', Number(e.target.value))}>
        {[1,2,3].map(n => <option key={n} value={n}>{n}</option>)}
      </select></label>
      <label><input type="checkbox" checked={settings.autoPrint} disabled={!scope || busy} onChange={e => update('autoPrint', e.target.checked)} /> Automatic receipt printing</label>
    </div>
    <div className="flex gap-2 mt-4">
      <button type="button" className="btn-primary" disabled={!scope || busy} onClick={() => run(async () => {
        if (settings.mode === 'usb' && settings.autoPrint && (!settings.printer.trim() || (!native && !settings.usbKey))) throw new Error(native ? 'Select your USB printer.' : 'Enter the printer name and pairing key.');
        savePrinterSettings(scope, settings); toast.success('Printer settings saved.');
      })}>Save printer settings</button>
      <button type="button" className="btn-secondary" disabled={!scope || busy || !settings.printer} onClick={() => run(async () => {
        await testReceiptPrinter(settings); setMessage('Test receipt submitted to printer.');
      })}>Test print</button>
    </div>
    {message && <p role="status" className="mt-3 text-sm">{message}</p>}
    {jobs.length > 0 && <div className="mt-4">
      <h3 className="font-semibold">Recent print attempts</h3>
      <ul>{jobs.slice(0, 30).map(job => <li key={job.saleId} className="flex flex-wrap gap-2 items-center py-2 text-sm">
        <span>{job.saleId} · {job.status === 'sending' || job.status === 'pending' ? 'Outcome uncertain' : job.status}</span>
        {job.error && <span>{job.error}</span>}
        {job.status === 'failed' && <button type="button" className="btn-secondary" disabled={busy} onClick={() => run(async () => {
          const result = await printSaleReceipt(scope, job.saleId, { retry: true });
          setMessage(result.status === 'submitted' ? 'Receipt submitted.' : result.error || result.status);
        })}>Retry</button>}
      </li>)}</ul>
      <p className="text-xs text-slate-600">For uncertain outcomes, check the paper and use sales history only if a reprint is needed.</p>
    </div>}
  </section>;
}
