'use strict';
const { contextBridge, ipcRenderer } = require('electron');

if (process.isMainFrame) {
  contextBridge.exposeInMainWorld('zenposThermal', {
    list: () => ipcRenderer.invoke('thermal', 'list'),
    check: printer => ipcRenderer.invoke('thermal', 'check', printer),
    print: (printer, text, copies) => ipcRenderer.invoke('thermal', 'print', printer, text, copies),
  });
}
