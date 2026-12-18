"""Reattempt batch identity and explicit, revision-bound Wi-Fi exceptions."""
import unittest
from test_mixed_ota_batch import MixedOtaTests

class RetryWifiTests(MixedOtaTests):
    def fail_one(self):
        batch = self.fx.fleet.admin(self.payload())['batch']
        jobs = self.fx.fleet.snapshot()['jobs']
        one = next(j for j in jobs if j['device'] == 'one')
        with self.fx.fleet.connect() as db:
            db.execute("UPDATE jobs SET status='Failed' WHERE id=?", (one['id'],))
        return batch, one

    def test_retry_same_batch_latest_attempt_in_unfrozen_report(self):
        batch, one = self.fail_one()
        result = self.fx.fleet.admin(dict(action='retry_ota',job=one['id'],confirm='INSTALL'))
        self.assertEqual(result['batch'],batch)
        jobs = self.fx.fleet.snapshot()['jobs']
        self.assertEqual(len(jobs),3)
        self.assertTrue(all(j['batch']==batch for j in jobs))
        for job in jobs:
            if job['status']=='Queued': self.fx.fleet.admin(dict(action='cancel',job=job['id']))
        report=self.fx.fleet.admin(dict(action='ota_report',batch=batch))['report']
        self.assertEqual(len(report['devices']),2)
        self.assertEqual(next(d for d in report['devices'] if d['device']=='one')['status'],'Cancelled')

    def test_retry_does_not_rewrite_already_frozen_report(self):
        batch, one = self.fail_one()
        other=next(j for j in self.fx.fleet.snapshot()['jobs'] if j['device']=='two')
        self.fx.fleet.admin(dict(action='cancel',job=other['id']))
        before=self.fx.fleet.admin(dict(action='ota_report',batch=batch))['report']
        result=self.fx.fleet.admin(dict(action='retry_ota',job=one['id'],confirm='INSTALL'))
        self.assertEqual(result['batch'],batch)
        self.assertEqual(self.fx.fleet.admin(dict(action='ota_report',batch=batch))['report'],before)

    def test_wifi_revision_changes_after_offer_block_download(self):
        entry=self.entries[0]
        with self.fx.fleet.connect() as db:
            db.execute('INSERT INTO ota_build_bindings VALUES(?,?,?,?)',(entry['device'],entry['target'],entry['digest'],1))
            db.execute('INSERT INTO wifi_credential_vault VALUES(?,?,?,?)',('one',2,b'n',b'c'))
        self.fx.fleet.admin(dict(self.payload([entry]),wifi_overrides={'one':2}))
        offer=self.fx.beat('one')
        self.assertIn('ticket',offer)
        with self.fx.fleet.connect() as db:
            db.execute("UPDATE wifi_credential_vault SET revision=3 WHERE device='one'")
        with self.assertRaises(PermissionError): self.fx.fleet.download(offer['ticket'])
        job=self.fx.fleet.snapshot()['jobs'][0]
        self.assertEqual((job['status'],job['ota_error']),('Failed','OTA_CREDENTIALS_CHANGED'))
        with self.assertRaisesRegex(ValueError,r'WIFI_CHANGED\|one\|3'):
            self.fx.fleet.admin(dict(action='retry_ota',job=job['id'],confirm='INSTALL'))
        result=self.fx.fleet.admin(dict(action='retry_ota',job=job['id'],confirm='INSTALL',wifi_overrides={'one':3}))
        self.assertEqual(result['batch'],job['batch'])

    def test_wifi_override_requires_current_revision_and_rechecks_on_offer(self):
        entry=self.entries[0]
        with self.fx.fleet.connect() as db:
            db.execute('INSERT INTO ota_build_bindings VALUES(?,?,?,?)',(entry['device'],entry['target'],entry['digest'],1))
            db.execute('INSERT INTO wifi_credential_vault VALUES(?,?,?,?)',('one',2,b'n',b'c'))
        payload=self.payload([entry])
        with self.assertRaisesRegex(ValueError,r'WIFI_CHANGED\|one\|2'): self.fx.fleet.admin(payload)
        with self.assertRaisesRegex(ValueError,r'WIFI_CHANGED\|one\|2'): self.fx.fleet.admin(dict(payload,wifi_overrides={'one':1}))
        batch=self.fx.fleet.admin(dict(payload,wifi_overrides={'one':2}))['batch']
        with self.fx.fleet.connect() as db:
            self.assertTrue(db.execute("SELECT 1 FROM audit WHERE event='OTA stale Wi-Fi override' AND subject='one'").fetchone())
            db.execute("UPDATE wifi_credential_vault SET revision=3 WHERE device='one'")
        self.assertEqual(self.fx.beat('one'),{})
        job=next(j for j in self.fx.fleet.snapshot()['jobs'] if j['batch']==batch)
        self.assertEqual(job['status'],'Failed')
        self.assertEqual(job['ota_error'],'OTA_CREDENTIALS_CHANGED')

if __name__=='__main__': unittest.main()
