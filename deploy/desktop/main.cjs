'use strict';
const { app, BrowserWindow, Menu, dialog, shell, session, ipcMain } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');

const windows = process.platform === 'win32';
// Optional workaround for outdated graphics drivers; keep Chromium sandbox enabled.
if (windows && process.argv.includes('--software-rendering')) app.disableHardwareAcceleration();
const data = windows
  ? path.join(process.env.LOCALAPPDATA, 'ZenPOS-Desktop')
  : path.join(process.env.XDG_DATA_HOME || path.join(app.getPath('home'), '.local', 'share'), 'zenpos-desktop');
fs.mkdirSync(data, { recursive: true, mode: 0o700 });
app.setPath('userData', path.join(data, 'browser'));
const resources = process.resourcesPath;
const python = path.join(resources, 'runtime', windows ? 'python.exe' : 'bin/python3');
const runner = path.join(resources, 'server', 'runtime.py');
let child;
let win;
let localOrigin;
let quitting = false;
let released = false;

if (windows) {
  ipcMain.handle('thermal', (event, action, printer, text, copies) => {
    if (!win || win.isDestroyed() || event.sender !== win.webContents ||
        event.senderFrame !== win.webContents.mainFrame || !allowed(event.senderFrame.url) ||
        !['list', 'detect', 'check', 'print'].includes(action) ||
        (!['list', 'detect'].includes(action) && (typeof printer !== 'string' || !printer || printer.length > 256)) ||
        (action === 'print' && (typeof text !== 'string' || text.length > 65536 || ![1, 2, 3].includes(copies)))) {
      throw new Error('Invalid thermal printer request.');
    }
    return new Promise((resolve, reject) => {
      const job = spawn(python, ['-I', '-B', path.join(resources, 'usb', 'print_job.py')], {
        windowsHide: true, timeout: 15000, stdio: ['pipe', 'pipe', 'ignore'],
      });
      const fail = () => reject(new Error('Check the Windows USB printer and its queue before retrying.'));
      let output = '';
      job.stdout.on('data', chunk => { output += chunk; });
      job.on('error', fail);
      job.stdin.on('error', fail);
      job.on('close', code => {
        if (code !== 0) return fail();
        try { resolve(JSON.parse(output)); } catch { fail(); }
      });
      job.stdin.end(JSON.stringify({ action, printer, text, copies }));
    });
  });
}

function windowHtml(message) {
  const safe = message.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
  return 'data:text/html;charset=utf-8,' + encodeURIComponent(
    '<!doctype html><meta charset="utf-8"><title>ZenPOS</title>' +
    '<style>body{font:16px system-ui;background:#f6f3ec;color:#25221f;display:grid;place-items:center;height:100vh;margin:0}' +
    'main{width:min(440px,85vw);background:white;border:1px solid #e5ddd1;border-radius:18px;padding:28px}' +
    'b{display:inline-block;background:#ff5937;color:white;padding:10px 14px;border-radius:12px;font-size:22px}h1{font-size:24px;margin:18px 0 8px}p{line-height:1.55;color:#555}</style>' +
    '<main><b>Z</b><h1>ZenPOS Desktop</h1><p>' + safe + '</p></main>');
}
function startServer() {
  const logs = path.join(data, 'logs');
  fs.mkdirSync(logs, { recursive: true, mode: 0o700 });
  const log = fs.createWriteStream(path.join(logs, 'desktop.log'), { flags: 'a', mode: 0o600 });
  child = spawn(python, ['-I', '-B', '-u', runner, '--data', data, 'serve'], {
    cwd: resources, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
  });
  const stages = new Map([
    ['database', 'Starting the local database…'],
    ['backup', 'Backing up your database before the update…'],
    ['migrations', 'Preparing database tables. This can take several minutes on a new installation.'],
    ['permissions', 'Configuring database access…'],
    ['assets', 'Preparing application files…'],
    ['server', 'Starting ZenPOS and checking the database connection…'],
  ]);
  let buffer = '';
  child.stdout.on('data', chunk => {
    log.write(chunk);
    buffer += chunk.toString();
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop().slice(-8192);
    for (const line of lines) {
      const stage = stages.get(line.match(/^ZENPOS_STAGE ([a-z]+)$/)?.[1]);
      if (stage && !localOrigin && !quitting && !win.isDestroyed()) {
        win.loadURL(windowHtml(stage)).catch(() => {}); // A faster stage may supersede this one.
      }
      const match = line.match(/^ZENPOS_READY (http:\/\/127\.0\.0\.1:\d{4,5})$/);
      if (match && !localOrigin && !quitting) {
        localOrigin = match[1];
        win.loadURL(localOrigin).catch(() => win.loadURL(windowHtml('The local server could not be opened. See Diagnostics.')));
      }
    }
  });
  child.stderr.on('data', chunk => log.write(chunk));
  child.stdin.on('error', () => {});
  child.on('error', error => {
    log.end(String(error));
    released = true;
    if (!quitting) win.loadURL(windowHtml('The bundled runtime could not start. Open Diagnostics for the log. On Windows, run the verified installer again to repair program files.'));
    else app.quit();
  });
  child.on('close', () => {
    log.end();
    released = true;
    if (quitting) app.quit();
    else if (win && !win.isDestroyed()) win.loadURL(windowHtml('The local server stopped. Open Diagnostics for the log. If Windows reports damaged or missing program files, close ZenPOS and run the verified installer again.'));
  });
}
function allowed(url) {
  try { return !!localOrigin && new URL(url).origin === localOrigin; } catch { return false; }
}
function openFolder(folder) {
  shell.openPath(folder).then(error => { if (error) dialog.showErrorBox('Could not open folder', error); });
}
function createWindow() {
  win = new BrowserWindow({
    width: 1280, height: 850, minWidth: 800, minHeight: 550, title: 'ZenPOS Desktop',
    webPreferences: { ...(windows ? { preload: path.join(resources, 'app', 'preload.cjs') } : {}), sandbox: true, contextIsolation: true, nodeIntegration: false, webSecurity: true },
  });
  win.webContents.on('will-navigate', (event, url) => { if (!allowed(url)) event.preventDefault(); });
  win.webContents.on('will-redirect', (event, url) => { if (!allowed(url)) event.preventDefault(); });
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-attach-webview', e => e.preventDefault());
  win.loadURL(windowHtml('Starting ZenPOS…')).catch(() => {});
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: 'ZenPOS', submenu: [
      ...(windows ? [{ label: 'Operator console', click: async () => {
        if (!localOrigin || released) {
          dialog.showMessageBox(win, { message: 'Wait for the login screen before opening the operator console.' });
          return;
        }
        const error = await shell.openPath(path.join(path.dirname(resources), 'Operator-ZenPOS.bat'));
        if (error) dialog.showErrorBox('Could not open ZenPOS Operator', error);
      } }] : []),
      { label: 'Workspace', click: () => { if (localOrigin) win.loadURL(localOrigin); } },
      { label: 'Reload', accelerator: 'CmdOrCtrl+R', click: () => { if (localOrigin) win.reload(); } },
      { type: 'separator' },
      { role: 'quit' },
    ] },
    { label: 'Diagnostics', submenu: [
      { label: 'Open logs', click: () => openFolder(path.join(data, 'logs')) },
      { label: 'Application information', click: () => dialog.showMessageBox(win, {
        type: 'info', title: 'ZenPOS Desktop', message: 'ZenPOS Desktop',
        detail: 'Local server: ' + (localOrigin || 'Starting or unavailable') + '\nInstall data: ' + data +
          '\nUse the separate operator console to configure the installation and manage backups.',
      }) },
    ] },
  ]));
}
if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
  app.whenReady().then(() => {
    session.defaultSession.setPermissionRequestHandler((_wc, _permission, cb) => cb(false));
    session.defaultSession.setPermissionCheckHandler(() => false);
    // No external requests are necessary for standalone checkout. Keep
    // external pages out of this privileged application window.
    session.defaultSession.webRequest.onBeforeRequest((details, cb) => {
      const url = details.url;
      cb({ cancel: !allowed(url) && !/^(data:|blob:|about:)/.test(url) });
    });
    createWindow();
    startServer();
  });
  app.on('window-all-closed', () => app.quit());
  app.on('before-quit', event => {
    if (!released && child) {
      event.preventDefault();
      if (!quitting) {
        quitting = true;
        child.stdin.end('q');
      }
    }
  });
}

