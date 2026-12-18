"""Mixed-version OTA batches keep each device and reviewed signature bound."""
import hashlib
import unittest
from test_common_ota import CommonOtaTests, ota
from releases import signed_message

class MixedOtaTests(unittest.TestCase):
    def setUp(self):
        self.fx=CommonOtaTests(methodName='runTest');self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.image=ota(False);self.digest=hashlib.sha256(self.image).hexdigest();self.entries=[]
        for device,target in [('one','3.0.5'),('two','3.0.6')]:
            self.fx.beat(device)
            signature=self.fx.key.sign(signed_message(device,'UNO R4 WiFi',target,self.digest))
            self.fx.fleet.upload(device,target,self.image,signature)
            self.entries.append(dict(device=device,target=target,digest=self.digest))
    def payload(self, entries=None):
        return dict(action='update',kind='OTA',entries=self.entries if entries is None else entries,confirm='INSTALL',report_after_seconds=3600)
    def test_one_atomic_batch_with_device_targets_and_frozen_report(self):
        batch=self.fx.fleet.admin(self.payload())['batch']
        jobs=self.fx.fleet.snapshot()['jobs']
        self.assertEqual({(j['device'],j['target'],j['batch']) for j in jobs},{('one','3.0.5',batch),('two','3.0.6',batch)})
        self.assertEqual(self.fx.beat('one')['target'],'3.0.5')
        self.assertEqual(self.fx.beat('two')['target'],'3.0.6')
        for j in jobs:self.fx.fleet.admin(dict(action='cancel',job=j['id']))
        report=self.fx.fleet.admin(dict(action='ota_report',batch=batch))['report']
        self.assertEqual(report['target'],'Multiple versions')
        self.assertEqual({(d['device'],d['target']) for d in report['devices']},{('one','3.0.5'),('two','3.0.6')})
        from ota_report_pdf import render
        self.assertTrue(render(report).startswith(b'%PDF-'))
    def test_digest_or_duplicate_mismatch_rejects_whole_batch(self):
        cases=[self.entries+[self.entries[0]], [self.entries[0],dict(self.entries[1],digest='0'*64)],
               [self.entries[0],dict(self.entries[1],target='3.0.5')]]
        for entries in cases:
            with self.subTest(entries=entries), self.assertRaises(ValueError):self.fx.fleet.admin(self.payload(entries))
            self.assertEqual(self.fx.fleet.snapshot()['jobs'],[])
        with self.assertRaises(ValueError):self.fx.fleet.admin(dict(self.payload(),devices=['one']))
        with self.assertRaises(ValueError):self.fx.fleet.admin(dict(self.payload(),shared=True))

if __name__=='__main__':unittest.main()
