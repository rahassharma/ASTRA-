'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const policy = require('../url-policy');

async function harness() {
  const ses = new EventEmitter();
  ses.setPermissionCheckHandler = fn => { ses.check = fn; };
  ses.setPermissionRequestHandler = fn => { ses.request = fn; };
  const app = new EventEmitter();
  app.whenReady = () => Promise.resolve();
  app.getPath = () => '/Users/example/Downloads';
  const calls = { external: [], dialogs: [] };
  class Window extends EventEmitter {
    static all = [];
    static getAllWindows() { return Window.all; }
    constructor(options) {
      super(); this.options=options; this.destroyed=false;
      const wc=this.webContents=new EventEmitter();
      wc.url=policy.ADMIN; wc.getURL=()=>wc.url;
      wc.navigationHistory={canGoBack:()=>false,canGoForward:()=>false};
      wc.setWindowOpenHandler=fn=>{wc.openHandler=fn;};
      Window.all.push(this); calls.window=this;
    }
    isDestroyed(){return this.destroyed;}
    show(){}
    loadURL(url){this.webContents.url=url; calls.loaded=url;return Promise.resolve();}
    loadFile(file){calls.offline=file;return Promise.resolve();}
  }
  const dialog = {
    showSaveDialogSync: (_win, options) => { calls.dialogs.push(options);return '/Users/example/Downloads/report.pdf'; },
    showMessageBox: async () => ({ response: 0 })
  };
  const electron={ app, BrowserWindow:Window, Menu:{buildFromTemplate:x=>x,setApplicationMenu(){}}, dialog, session:{defaultSession:ses}, shell:{openExternal: async url => {calls.external.push(url);} } };
  const src=fs.readFileSync(path.join(__dirname,'..','main.js'),'utf8');
  const context={require: name => name==='electron' ? electron : name==='./url-policy' ? policy : require(name), __dirname:path.join(__dirname,'..'), process, console, setTimeout, clearTimeout};
  vm.runInNewContext(src,context,{filename:'main.js'});
  await new Promise(resolve=>setImmediate(resolve));
  return {ses, calls, win:calls.window};
}

test('window opens admin with renderer isolation and origin-restricted permissions', async () => {
  const {ses,calls,win}=await harness();
  assert.equal(calls.loaded,policy.ADMIN);
  assert.equal(win.options.webPreferences.nodeIntegration,false);
  assert.equal(win.options.webPreferences.contextIsolation,true);
  assert.equal(win.options.webPreferences.sandbox,true);
  assert.equal(ses.check(null,'bluetooth',policy.ORIGIN),true);
  assert.equal(ses.check(null,'bluetooth','https://evil.test'),false);
  assert.equal(ses.check(null,'media',policy.ORIGIN),false);
});

test('same-origin links stay in app and external links open outside; unsafe schemes blocked', async () => {
  const {calls,win}=await harness();
  let prevented=false;
  win.webContents.emit('will-navigate',{preventDefault(){prevented=true;}}, `${policy.ORIGIN}/admin#research`);
  assert.equal(prevented,false);
  win.webContents.emit('will-navigate',{preventDefault(){prevented=true;}}, 'https://example.org/path');
  assert.equal(prevented,true);assert.deepEqual(calls.external,['https://example.org/path']);
  win.webContents.openHandler({url:'javascript:alert(1)'});
  assert.deepEqual(calls.external,['https://example.org/path']);
  assert.equal(win.webContents.openHandler({url:policy.HOME}).action,'deny');
  assert.equal(calls.loaded,policy.HOME);
});

test('download receives sanitized save path and untrusted source is blocked', async () => {
  const {ses,calls,win}=await harness();
  let saved, cancelled=false;
  const item=new EventEmitter();item.getFilename=()=> '../../report.pdf';item.setSavePath=p=>{saved=p;};item.cancel=()=>{cancelled=true;};
  ses.emit('will-download',{preventDefault(){throw Error('unexpected denial');}},item,win.webContents);
  assert.equal(saved,'/Users/example/Downloads/report.pdf');assert.equal(cancelled,false);
  assert.equal(calls.dialogs[0].defaultPath,'/Users/example/Downloads/report.pdf');
  let denied=false;
  ses.emit('will-download',{preventDefault(){denied=true;}},item,{getURL:()=> 'https://evil.test/'});
  assert.equal(denied,true);
});
