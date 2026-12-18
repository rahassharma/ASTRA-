'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { ORIGIN, HOME, ADMIN, trustedUrl, externalWebUrl, safeFilename } = require('../url-policy');

test('same-origin HTTPS routes including APIs are allowed', () => {
  for (const value of [HOME, ADMIN, `${ORIGIN}/admin#research`, `${ORIGIN}/api/admin/fleet`, `${ORIGIN}/any/new/route?x=1`]) assert.equal(trustedUrl(value), true);
});
test('lookalike domains, non-HTTPS and credentials are not trusted', () => {
  for (const value of ['http://ui.soilsense.kesug.com/admin', 'https://ui.soilsense.kesug.com.evil.test/', 'https://evil.test@ui.soilsense.kesug.com/', 'file:///etc/passwd', 'javascript:alert(1)', 'not-a-url']) assert.equal(trustedUrl(value), false);
});
test('only credential-free HTTP(S) URLs may open externally', () => {
  assert.equal(externalWebUrl('https://example.org/'), true);
  for (const value of ['file:///etc/passwd', 'javascript:alert(1)', 'https://user:pass@example.org/', 'mailto:x@example.org']) assert.equal(externalWebUrl(value), false);
});
test('server-suggested download names cannot escape Downloads', () => {
  assert.equal(safeFilename('../../report.pdf'), 'report.pdf');
  assert.equal(safeFilename('..\\..\\report.pdf'), 'report.pdf');
  assert.equal(safeFilename('../'), 'ASTRA-download');
  assert.equal(safeFilename('bad\0name.pdf'), 'bad_name.pdf');
});
