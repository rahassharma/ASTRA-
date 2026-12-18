'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const src = fs.readFileSync(require('node:path').join(__dirname, '../fleet.js'), 'utf8');
const renderSource = src.slice(src.indexOf('function otaTransfer(j)'), src.indexOf('\nfunction showDeliveryDetails', src.indexOf('function otaTransfer(j)')));
const context = { esc: s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])) };
vm.createContext(context);
vm.runInContext(renderSource, context);
const render = context.otaTransfer;

test('reports measured bytes and does not imply installation', () => {
  const html = render({kind:'OTA', ota_size:1000, ota_bytes:250, ota_phase:'progress', ota_ms:3000});
  assert.match(html, /25%/); assert.match(html, /value="250"/); assert.match(html, /not a live counter/);
  assert.match(html, /does not confirm an update/);
});
test('missing or inconsistent counters never become false percentages', () => {
  for (const bytes of [null, -1, 1001, '250']) {
    const html = render({kind:'OTA', ota_size:1000, ota_bytes:bytes});
    assert.match(html, /progress unavailable/); assert.doesNotMatch(html, /<progress/);
  }
});
test('full transfer remains distinct from firmware confirmation', () => {
  const html=render({kind:'OTA',status:'Received',ota_size:1000,ota_bytes:1000,ota_phase:'install'});
  assert.match(html,/100%/); assert.match(html,/waiting for target-version check-in/);
});
