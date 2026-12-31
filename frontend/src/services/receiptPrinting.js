import qz from 'qz-tray';
import api from './api';

// Settings and print attempts belong to a particular till on this browser.
// A submitted job means accepted by the local bridge, not proof of paper output.
export function printerScope(user, branch, till) {
  const org = user?.organization?.id ?? user?.organization_id ?? (typeof user?.organization === 'string' || typeof user?.organization === 'number' ? user.organization : null);
  return org && branch && till ? [org, branch, till].map(encodeURIComponent).join(':') : null;
}
const configKey = scope => 'zenpos.receipt.config:' + scope;
const jobKey = (scope, saleId) => 'zenpos.receipt.job:' + scope + ':' + encodeURIComponent(saleId);
export function readPrinterSettings(scope) {
  const defaults = { printer: '', paper: '80mm', autoPrint: true, copies: 1 };
  if (!scope) return defaults;
  try { return { ...defaults, ...JSON.parse(localStorage.getItem(configKey(scope)) || '{}') }; }
  catch { return { ...defaults, autoPrint: false }; }
}
export function savePrinterSettings(scope, settings) {
  if (!scope) throw new Error('Select a branch and till first.');
  localStorage.setItem(configKey(scope), JSON.stringify(settings));
}
function canDetect(settings) {
  return !settings.printer && (!settings.mode || settings.mode === 'usb') &&
    typeof globalThis.zenposThermal?.detect === 'function';
}

export async function detectReceiptPrinter() {
  const matches = await globalThis.zenposThermal.detect();
  if (matches.length > 1) throw new Error('Multiple USB receipt printers found. Select one in Receipt printer settings.');
  if (!matches.length) throw new Error('No recognized USB receipt printer. Check the cable, driver and Receipt printer settings.');
  if (!matches[0].ready) throw new Error('Receipt printer unavailable. Check power, paper and the Windows queue.');
  const { printer, paper } = matches[0];
  return { printer, paper, mode: 'usb' };
}

export async function resolveReceiptPrinter(scope, settings = readPrinterSettings(scope)) {
  if (!scope || !settings.autoPrint || !canDetect(settings)) return settings;
  const found = await detectReceiptPrinter();
  // Another sale or an operator could have configured the till during discovery.
  const current = readPrinterSettings(scope);
  if (!current.autoPrint || !canDetect(current)) return current;
  const resolved = { ...current, ...found };
  savePrinterSettings(scope, resolved);
  return resolved;
}

async function usb(settings, text, copies = 1) {
  if (globalThis.zenposThermal) {
    if (!settings.printer) throw new Error('Select your USB printer.');
    return text === undefined
      ? globalThis.zenposThermal.check(settings.printer)
      : globalThis.zenposThermal.print(settings.printer, text, copies);
  }
  if (!settings.usbKey || !settings.printer) throw new Error('Enter the USB printer name and pairing key.');
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch('http://127.0.0.1:17843/' + (text === undefined ? 'check' : 'print'), {
      method: 'POST', credentials: 'omit', redirect: 'error', signal: controller.signal,
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + settings.usbKey },
      body: JSON.stringify({ printer: settings.printer, text, copies }),
    });
    if (response.status === 401) throw new Error('Check the USB pairing key.');
    if (response.status === 409) throw new Error('Printer name differs from the local USB configuration.');
    if (response.status !== 204) throw new Error('USB print submission failed. Check the printer queue.');
  } finally { clearTimeout(timer); }
}
let connecting;
async function connect() {
  if (qz.websocket.isActive()) return;
  if (!connecting) connecting = Promise.resolve().then(() => qz.websocket.connect()).finally(() => { connecting = null; });
  return connecting;
}
export async function discoverPrinters() {
  await connect();
  const names = await qz.printers.find();
  return Array.isArray(names) ? names : names ? [names] : [];
}
function printConfig(settings) {
  if (!settings.printer) throw new Error('No receipt printer configured for this till.');
  return qz.configs.create(settings.printer, {
    units: 'mm', size: { width: settings.paper === '58mm' ? 58 : 80, height: 200 },
    margins: 0, copies: Math.max(1, Math.min(3, Number(settings.copies) || 1)),
  });
}
export async function testReceiptPrinter(settings) {
  if (settings.mode === 'usb') return usb(settings, 'ZenPOS\nUSB receipt printer test\n' + settings.paper);
  await connect();
  await qz.print(printConfig(settings), [{ type: 'pixel', format: 'html', flavor: 'plain',
    data: '<html><body><h3>ZenPOS</h3><p>Receipt printer test</p></body></html>' }]);
}
export function receiptJobs(scope) {
  if (!scope) return [];
  const prefix = 'zenpos.receipt.job:' + scope + ':';
  const jobs = [];
  for (let i = 0; i < localStorage.length; i += 1) {
    const key = localStorage.key(i);
    if (!key?.startsWith(prefix)) continue;
    try { jobs.push(JSON.parse(localStorage.getItem(key))); } catch { /* ignore corrupt record */ }
  }
  return jobs.sort((a, b) => b.at - a.at);
}
const active = new Set();
export async function printSaleReceipt(scope, saleId, { retry = false } = {}) {
  if (!scope || !saleId) return { status: 'skipped' };
  let settings = readPrinterSettings(scope);
  if (!retry && (!settings.autoPrint || (!settings.printer && !canDetect(settings)))) return { status: 'skipped' };
  const key = jobKey(scope, saleId);
  const execute = async () => {
    if (active.has(key)) return { status: 'duplicate' };
    active.add(key);
    let sending = false;
    let job;
    const write = (status, error = '') => {
      job = { saleId, status, error, at: Date.now() };
      localStorage.setItem(key, JSON.stringify(job));
      return job;
    };
    try {
      let previous;
      try { previous = JSON.parse(localStorage.getItem(key) || 'null'); }
      catch { return { status: 'unknown', error: 'Print record is unreadable; check physical receipt before reprinting.' }; }
      // Never repeat an uncertain job. A persisted pending/sending attempt
      // may have reached the bridge before the browser crashed.
      if (previous && !(retry && previous.status === 'failed')) return { status: 'duplicate' };
      write('pending');
      if (canDetect(settings)) settings = await resolveReceiptPrinter(scope, settings);
      if (!settings.printer) throw new Error('Select a receipt printer for this till.');
      const { data } = await api.get('/sales/' + encodeURIComponent(saleId) + '/receipt/', {
        params: settings.mode === 'usb' ? { output: 'thermal', width: settings.paper === '58mm' ? '58' : '80' } : { paper: settings.paper }, responseType: 'text',
      });
      if (typeof data !== 'string' || !data.trim()) throw new Error('Empty receipt returned by server.');
      if (settings.mode === 'usb') {
        await usb(settings);
        write('sending');
        sending = true;
        await usb(settings, data, settings.copies);
        return write('submitted');
      }
      await connect();
      const config = printConfig(settings);
      write('sending');
      sending = true;
      await qz.print(config, [{type: 'pixel', format: 'html', flavor: 'plain', data}]);
      return write('submitted');
    } catch (error) {
      const status = sending ? 'unknown' : 'failed';
      const message = error?.message || 'Receipt printer unavailable.';
      // If storage failed before recording intent, do not send a print.
      try { return write(status, message); } catch { return { status, error: message }; }
    } finally { active.delete(key); }
  };
  // Chromium and modern browsers can serialize the same job across tabs.
  if (typeof navigator !== 'undefined' && navigator.locks?.request) {
    return navigator.locks.request(key, execute);
  }
  return execute();
}

export async function printClosingSlip(scope, text) {
  const settings = await resolveReceiptPrinter(scope);
  if (!scope || !settings.printer || !settings.autoPrint) return false;
  if (settings.mode === 'usb') {
    await usb(settings, text);
    return true;
  }
  return printThermalText(settings, text);
}

async function printThermalText(settings, text) {
  const pre = document.createElement('pre');
  pre.style.cssText = 'font:9pt/1.3 monospace;white-space:pre-wrap;overflow-wrap:anywhere';
  pre.textContent = text;
  const width = settings.paper === '58mm' ? 58 : 80;
  const rows = text.split('\n').reduce((n, line) => n + Math.max(1, Math.ceil(line.length / 30)), 0);
  await connect();
  const config = qz.configs.create(settings.printer, {
    units: 'mm', size: { width, height: rows * 5 + 20 }, margins: 0, copies: 1,
  });
  await qz.print(config, [{ type: 'pixel', format: 'html', flavor: 'plain',
    data: '<html><body style="margin:2mm">' + pre.outerHTML + '</body></html>' }]);
  return true;
}

export async function reprintReceipt(scope, saleId) {
  if (!scope || !saleId) throw Error('Select a till before reprinting.');
  let settings = readPrinterSettings(scope);
  if (canDetect(settings)) settings = { ...settings, ...await detectReceiptPrinter() };
  if (!settings.printer) throw Error('Select a receipt printer in Settings.');
  if (settings.mode === 'usb') await usb(settings);
  else await connect();
  const width = settings.paper === '58mm' ? '58' : '80';
  const { data } = await api.post('/sales/' + encodeURIComponent(saleId) + '/reprint/',
    { width }, { timeout: 15000 });
  if (!data?.text?.startsWith('DUPLICATE RECEIPT\n')) throw Error('Invalid duplicate receipt.');
  try {
    if (settings.mode === 'usb') await usb(settings, data.text, 1);
    else await printThermalText(settings, data.text);
  } catch {
    throw Error('Print unconfirmed. Check the paper and printer queue before trying again.');
  }
}
