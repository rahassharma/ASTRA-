"""Admin OTA packager and persistent browser-key interoperability tests."""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class AdminOtaTests(unittest.TestCase):
    def test_admin_serves_integrated_packager(self):
        import http.client
        import threading
        import astra_backend as backend
        server = backend.ReusableHTTPServer(("127.0.0.1", 0), backend.MasterASTRABackendHandler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            conn.request("GET", "/admin/ota.js")
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b"checkEmbeddedUnoId", response.read())
        finally:
            conn.close()
        self.assertIn('/admin/ota.js', (ROOT / 'admin_portal.html').read_text())

    def test_packaging_signing_and_persistent_nonextractable_key(self):
        js = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const {webcrypto} = require('crypto');
global.crypto = webcrypto;
let saved;
global.indexedDB = {open() {
  const req = {};
  const db = {
    close() {}, createObjectStore() {},
    transaction(_name, mode) {
      const tx = {objectStore() {return {
        get() {const r={}; setImmediate(() => {r.result=saved; r.onsuccess(); tx.oncomplete()}); return r},
        put(value) {const r={}; setImmediate(() => {saved=value; r.onsuccess(); tx.oncomplete()}); return r},
        delete() {const r={}; setImmediate(() => {saved=undefined; r.onsuccess(); tx.oncomplete()}); return r}
      }}};
      return tx;
    }
  };
  setImmediate(() => {req.result=db; req.onsuccess()}); return req;
}};
vm.runInThisContext(fs.readFileSync(process.argv[1], 'utf8') + '\nglobalThis.ota = AstraOta;');
(async () => {
  const p = await crypto.subtle.generateKey('Ed25519', true, ['sign','verify']);
  const der = Buffer.from(await crypto.subtle.exportKey('pkcs8', p.privateKey));
  const raw = Buffer.from(await crypto.subtle.exportKey('raw', p.publicKey));
  const id = Buffer.from(await crypto.subtle.digest('SHA-256', raw)).toString('hex').slice(0,16);
  const pem = `-----BEGIN PRIVATE KEY-----\n${der.toString('base64')}\n-----END PRIVATE KEY-----`;
  const file = {size:pem.length, text: async () => pem};
  await assert.rejects(ota.importPem(file, '0000000000000000'), /does not match/);
  assert.strictEqual(saved, undefined);
  const key = await ota.importPem(file, id);
  assert.strictEqual(key.privateKey.extractable, false);
  const restored = await ota.getKey(id);
  assert.strictEqual(restored.id, id);
  await assert.rejects(ota.getKey('bad'), /Import/);
  const bin = new Uint8Array(2048); const v = new DataView(bin.buffer);
  v.setUint32(0, 0x20007000, true); v.setUint32(4, 0x4009, true);
  for (let i=8;i<bin.length;i++) bin[i] = i % 23;
  bin.set(new TextEncoder().encode('node1\0'), 300);
  assert.throws(() => ota.checkSharedUno('app.bin', bin), /tagged/);
  const common = bin.slice(); common.set(new TextEncoder().encode('ASTRA-COMMON-IDENTITY-V1:CORE\0'), 500);
  ota.checkSharedUno('app.bin', common);
  const commonOta = ota.packageImage('UNO R4 WiFi', 'app.bin', common);
  ota.checkSharedUno('app.ota', commonOta);
  ota.checkEmbeddedUnoId('app.bin', bin, 'node1');
  assert.throws(() => ota.checkEmbeddedUnoId('app.bin', bin, 'node2'), /not found/);
  const image = ota.packageImage('UNO R4 WiFi', 'app.bin', bin);
  assert.deepStrictEqual(ota.packageImage('UNO R4 WiFi', 'app.ota', image), image);
  ota.checkEmbeddedUnoId('app.ota', image, 'node1');
  assert.throws(() => ota.checkEmbeddedUnoId('app.ota', image, 'node2'), /not found/);
  const bad = image.slice(); bad[bad.length-1] ^= 1;
  assert.throws(() => ota.packageImage('UNO R4 WiFi', 'app.ota', bad), /CRC/);
  assert.throws(() => ota.packageImage('UNO R4 WiFi', 'app.bin', new Uint8Array(64)), /vector/);
  const result = await ota.sign(restored, 'node1', 'UNO R4 WiFi', '3.0.5', image);
  const msg = new TextEncoder().encode(`ASTRA/1\nnode1\nUNO R4 WiFi\n3.0.5\n${result.digest}\n`);
  assert(await crypto.subtle.verify('Ed25519', p.publicKey, result.signature, msg));
  const other = new TextEncoder().encode(`ASTRA/1\nnode2\nUNO R4 WiFi\n3.0.5\n${result.digest}\n`);
  assert(!(await crypto.subtle.verify('Ed25519', p.publicKey, result.signature, other)));
  await ota.forgetKey();
  await assert.rejects(ota.getKey(id), /Import/);
})().catch(e => {console.error(e); process.exitCode=1});
'''
        subprocess.run(["node", "-e", js, str(ROOT / "admin/ota.js")], check=True, timeout=15)


if __name__ == "__main__":
    unittest.main()
