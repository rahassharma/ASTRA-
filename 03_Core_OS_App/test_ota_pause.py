"""Pause/resume applies only before an OTA offer; all data is synthetic."""
import os
import unittest
from unittest.mock import patch
from test_common_ota import CommonOtaTests

class OtaPauseTests(unittest.TestCase):
    def setUp(self):
        self.fx=CommonOtaTests(methodName='runTest');self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.enterContext(patch.dict(os.environ, {'ASTRA_EXPERIMENTAL_SHARED_OTA':'1'}))
        self.fx.beat('one');self.fx.fleet.upload('one','3.0.5',self.fx.image,self.fx.sign('one'),shared=True)
        self.fx.fleet.admin(dict(action='update',kind='OTA',devices=['one'],target='3.0.5',confirm='INSTALL',shared=True,digest=self.fx.digest))
        self.job=self.fx.fleet.snapshot()['jobs'][0]['id']

    def action(self,name):return self.fx.fleet.admin(dict(action=name,job=self.job))
    def status(self):return self.fx.fleet.snapshot()['jobs'][0]['status']

    def test_paused_blocks_offer_duplicate_and_can_resume(self):
        self.assertEqual(self.action('pause_ota')['status'],'Paused')
        self.assertEqual(self.fx.beat('one'),{})
        self.assertEqual(self.status(),'Paused')
        with self.assertRaisesRegex(ValueError,'pending'):
            self.fx.fleet.admin(dict(action='update',kind='OTA',devices=['one'],target='3.0.5',confirm='INSTALL',shared=True,digest=self.fx.digest))
        with self.assertRaises(ValueError): self.action('pause_ota')
        self.assertEqual(self.action('resume_ota')['status'],'Queued')
        self.assertEqual(self.fx.beat('one')['target'],'3.0.5')
        self.assertEqual(self.status(),'Offered')
        with self.assertRaisesRegex(ValueError,'queued OTA'):
            self.action('pause_ota')

    def test_cancel_paused_and_no_future_offer(self):
        self.action('pause_ota'); self.action('cancel')
        self.assertEqual(self.status(),'Cancelled')
        self.assertEqual(self.fx.beat('one'),{})
        with self.assertRaises(ValueError): self.action('resume_ota')

    def test_reports_include_paused_at_deadline(self):
        from ota_report_pdf import render
        self.action('pause_ota')
        batch=self.fx.fleet.snapshot()['jobs'][0]['batch']
        with self.fx.fleet.connect() as db:
            db.execute('UPDATE ota_report_batches SET deadline=0 WHERE batch=?',(batch,))
        report=self.fx.fleet.admin(dict(action='ota_report',batch=batch))['report']
        self.assertEqual(report['devices'][0]['status'],'Paused')
        self.assertTrue(render(report).startswith(b'%PDF-'))

if __name__=='__main__':unittest.main()
