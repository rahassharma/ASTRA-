'use strict';

const { app, BrowserWindow, Menu, dialog, session, shell } = require('electron');
const path = require('node:path');
const { HOME, ADMIN, trustedUrl, externalWebUrl, safeFilename } = require('./url-policy');

let mainWindow;
let bluetoothPromptOpen = false;
let bluetoothDiscoveryTimeout = null;

function navigate(url) {
  if (mainWindow && !mainWindow.isDestroyed()) void mainWindow.loadURL(url).catch(() => {});
}

function createMenu() {
  const mac = process.platform === 'darwin';
  const template = [
    ...(mac ? [{ role: 'appMenu' }] : []),
    { label: 'ASTRA', submenu: [
      { label: 'Open Core', click: () => navigate(HOME) },
      { label: 'Open Admin', click: () => navigate(ADMIN) },
      { type: 'separator' },
      { role: 'close' }
    ] },
    { label: 'Edit', submenu: [ { role: 'undo' }, { role: 'redo' }, { type: 'separator' },
      { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' } ] },
    { label: 'View', submenu: [
      { label: 'Back', accelerator: 'CmdOrCtrl+Left', click: () => { if (mainWindow?.webContents.navigationHistory.canGoBack()) mainWindow.webContents.navigationHistory.goBack(); } },
      { label: 'Forward', accelerator: 'CmdOrCtrl+Right', click: () => { if (mainWindow?.webContents.navigationHistory.canGoForward()) mainWindow.webContents.navigationHistory.goForward(); } },
      { role: 'reload' }, { role: 'forceReload' }, { type: 'separator' },
      { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { role: 'togglefullscreen' }
    ] },
    { role: 'windowMenu' }
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function installPermissions(ses) {
  // No broad automatic OS/device permission for remote content or embedded frames.
  const permitted = (origin, permission) => trustedUrl(origin) && ['bluetooth', 'bluetoothScanning', 'notifications', 'clipboard-sanitized-write', 'fullscreen', 'persistent-storage'].includes(permission);
  ses.setPermissionCheckHandler((_wc, permission, origin) => permitted(origin, permission));
  ses.setPermissionRequestHandler((wc, permission, callback, details) => {
    callback(permitted(details.requestingUrl || wc?.getURL() || '', permission));
  });
}

function installDownloads(ses) {
  ses.on('will-download', (event, item, wc) => {
    if (!mainWindow || wc !== mainWindow.webContents || !trustedUrl(wc.getURL())) {
      event.preventDefault();
      return;
    }
    const savePath = dialog.showSaveDialogSync(mainWindow, {
      title: 'Save ASTRA download',
      defaultPath: path.join(app.getPath('downloads'), safeFilename(item.getFilename())),
      properties: ['createDirectory', 'showOverwriteConfirmation']
    });
    if (!savePath) { item.cancel(); return; }
    item.setSavePath(savePath);
    item.once('done', (_e, state) => {
      if (state === 'interrupted' && mainWindow && !mainWindow.isDestroyed()) {
        void dialog.showMessageBox(mainWindow, { type: 'warning', message: 'The download was interrupted.', detail: 'Check your connection and try downloading again.', buttons: ['OK'] });
      }
    });
  });
}

function installBluetooth(win) {
  win.webContents.on('select-bluetooth-device', (event, devices, callback) => {
    event.preventDefault();
    if (!trustedUrl(win.webContents.getURL())) { callback(''); return; }
    // Chromium emits updates as discovery progresses. Wait until at least one
    // named device is found; no automatic pairing with an arbitrary device.
    if (bluetoothPromptOpen) return;
    if (!devices.length) {
      if (!bluetoothDiscoveryTimeout) {
        bluetoothDiscoveryTimeout = setTimeout(() => {
          bluetoothDiscoveryTimeout = null;
          callback('');
          if (!win.isDestroyed()) void dialog.showMessageBox(win, { type: 'info', message: 'No Bluetooth device found.', detail: 'Check that the sensor is powered on, then retry from ASTRA.', buttons: ['OK'] });
        }, 15000);
      }
      return;
    }
    clearTimeout(bluetoothDiscoveryTimeout);
    bluetoothDiscoveryTimeout = null;
    bluetoothPromptOpen = true;
    const options = devices.slice(0, 8);
    const buttons = options.map(d => String(d.deviceName || 'Unnamed Bluetooth device').slice(0, 80));
    buttons.push('Cancel');
    void dialog.showMessageBox(win, {
      type: 'question', title: 'Choose a Bluetooth device',
      message: 'Choose the sensor you want to connect.',
      detail: 'Only choose a device you recognize. Cancel and retry if your sensor is not listed.',
      buttons, cancelId: buttons.length - 1, noLink: true
    }).then(({ response }) => callback(response < options.length ? options[response].deviceId : ''))
      .catch(() => callback('')).finally(() => { bluetoothPromptOpen = false; });
  });
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440, height: 960, minWidth: 900, minHeight: 620,
    title: 'ASTRA', backgroundColor: '#111817', show: false,
    webPreferences: { nodeIntegration: false, contextIsolation: true, sandbox: true, webSecurity: true }
  });
  const win = mainWindow;
  win.once('ready-to-show', () => { if (!win.isDestroyed()) win.show(); });
  win.on('closed', () => { if (mainWindow === win) mainWindow = null; });
  win.webContents.on('will-navigate', (event, url) => {
    if (trustedUrl(url)) return;
    event.preventDefault();
    if (externalWebUrl(url)) void shell.openExternal(url).catch(() => {});
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (trustedUrl(url)) navigate(url);
    else if (externalWebUrl(url)) void shell.openExternal(url).catch(() => {});
    return { action: 'deny' };
  });
  win.webContents.on('did-fail-load', (_event, code, _description, failedUrl, isMainFrame) => {
    if (isMainFrame && code !== -3 && trustedUrl(failedUrl) && !win.isDestroyed()) {
      void win.loadFile(path.join(__dirname, 'offline.html')).catch(() => {});
    }
  });
  installBluetooth(win);
  navigate(ADMIN);
}

app.whenReady().then(() => {
  installPermissions(session.defaultSession);
  installDownloads(session.defaultSession);
  createMenu();
  createWindow();
  app.on('activate', () => { if (!BrowserWindow.getAllWindows().length) createWindow(); });
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
