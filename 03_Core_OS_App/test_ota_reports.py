"""OTA report timing, immutability, PDF and authenticated HTTP tests."""
import http.client
import json
import os
import threading
import time
import unittest
from unittest.mock import patch
import test_common_ota
import test_common_ota_http
from ota_report_pdf import render
from fleet import ota_diagnostic

class ReportTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_common_ota.CommonOtaTests(methodName='runTest'); self.fx.setUp(); self.addCleanup(self.fx.doCleanups)
        self.enterContext(patch.dict(os.environ, {'ASTRA_EXPERIMENTAL_SHARED_OTA':'1'}))
        self.clock=self.enterContext(patch('fleet.time.time',return_value=100000))
        for name in self.fx.tokens:
            self.fx.beat(name)
            self.fx.fleet.upload(name,'3.0.5',self.fx.image,self.fx.sign(name),shared=True)
    def queue(self, **extra):
        p=dict(action='update',kind='OTA',devices=list(self.fx.tokens),target='3.0.5',confirm='INSTALL',shared=True,digest=self.fx.digest,report_after_seconds=3600)
        p.update(extra)
        return self.fx.fleet.admin(p)['batch']
    def report(self,batch):
        return self.fx.fleet.admin(dict(action='ota_report',batch=batch))
    def test_finalized_once_after_last_terminal_job(self):
        batch=self.queue(); self.assertFalse(self.report(batch)['ready'])
        jobs=self.fx.fleet.snapshot()['jobs']
        self.fx.fleet.admin(dict(action='cancel',job=jobs[0]['id']))
        self.assertFalse(self.report(batch)['ready'])
        self.clock.return_value=100005
        self.fx.fleet.admin(dict(action='cancel',job=jobs[1]['id']))
        report=self.report(batch)['report']
        self.assertEqual(report['reason'],'final');self.assertEqual(report['finished'],100005)
        self.assertEqual([d['status'] for d in report['devices']],['Cancelled','Cancelled'])
        self.assertEqual([d['before']['presence'] for d in report['devices']],['Online','Online'])
        for secret in self.fx.tokens.values(): self.assertNotIn(secret,json.dumps(report))
        self.assertTrue(render(report).startswith(b'%PDF-'))
        self.clock.return_value=200000
        self.fx.beat('one')
        self.assertEqual(self.report(batch)['report'],report)
    def test_frozen_report_uses_read_only_transaction(self):
        batch=self.queue()
        for job in self.fx.fleet.snapshot()['jobs']:
            self.fx.fleet.admin(dict(action='cancel', job=job['id']))
        original=self.fx.fleet.connect
        with patch.object(self.fx.fleet, 'connect', wraps=original) as connect:
            self.assertTrue(self.report(batch)['ready'])
            self.assertEqual(connect.call_count, 1)
            self.assertEqual(connect.call_args.args, (False,))

    def test_pending_report_still_freezes_at_deadline(self):
        batch=self.queue()
        self.clock.return_value=103600
        original=self.fx.fleet.connect
        with patch.object(self.fx.fleet, 'connect', wraps=original) as connect:
            result=self.report(batch)
            self.assertTrue(result['ready'])
            self.assertEqual(result['report']['reason'], 'deadline')
            self.assertEqual([call.args for call in connect.call_args_list], [(False,), ()])

    def test_deadline_freezes_before_later_activity_with_pending_not_failed(self):
        batch=self.queue();self.clock.return_value=103600
        self.fx.beat('one')
        report=self.report(batch)['report'];self.assertEqual(report['reason'],'deadline')
        self.assertEqual(report['finished'],103600)
        self.assertTrue(all(d['status']=='Queued' for d in report['devices']))
        self.assertTrue(all(d['after']['presence']=='Offline' for d in report['devices']))
        self.assertEqual(self.report(batch)['report'],report)
    def test_scheduler_freezes_without_user_request_and_stops(self):
        from ota_reports import scheduler
        batch=self.queue()
        self.clock.return_value=103600
        stopped=threading.Event()
        thread=threading.Thread(target=scheduler,args=(self.fx.fleet,stopped),kwargs={'interval':0.01})
        thread.start()
        try:
            # Inspect the file directly: opening Fleet.connect would itself freeze the report.
            import sqlite3
            deadline=time.monotonic()+3
            report=None
            while time.monotonic()<deadline:
                with sqlite3.connect(self.fx.fleet.path) as db:
                    report=db.execute('SELECT report FROM ota_report_batches WHERE batch=?',(batch,)).fetchone()[0]
                if report: break
                stopped.wait(0.01)
            self.assertIsNotNone(report)
            payload=json.loads(report)
            self.assertEqual(payload['reason'],'deadline')
            self.assertTrue(all(d['status']=='Queued' for d in payload['devices']))
        finally:
            stopped.set();thread.join(3)
        self.assertFalse(thread.is_alive())
    def test_scheduler_retries_without_exposing_exception(self):
        from ota_reports import scheduler
        from contextlib import contextmanager
        stopped=threading.Event(); failures=[]
        class Flaky:
            calls=0
            @contextmanager
            def connect(self):
                self.calls+=1
                if self.calls==1: raise RuntimeError('private secret')
                stopped.set()
                yield
        fleet=Flaky()
        scheduler(fleet,stopped,interval=0.001,on_error=failures.append)
        self.assertEqual(fleet.calls,2)
        self.assertEqual(failures,['RuntimeError'])
    def test_transaction_crossing_deadline_is_honestly_marked_delayed(self):
        batch=self.queue()
        self.clock.return_value=103590
        with self.fx.fleet.connect() as db:
            self.clock.return_value=103610
            db.execute("UPDATE devices SET seen=? WHERE id='one'",(103605,))
        report=self.report(batch)['report']
        self.assertEqual((report['reason'],report['finished']),('deadline-delayed',103610))
        self.assertEqual(report['devices'][0]['after']['presence'],'Online')
    def test_in_app_notice_automatically_sent_once_to_affected_owner(self):
        batch=self.queue()
        with self.assertRaisesRegex(ValueError,'SEND'):
            self.fx.fleet.admin(dict(action='ota_report_notify',batch=batch))
        with self.assertRaisesRegex(ValueError,'completed'):
            self.fx.fleet.admin(dict(action='ota_report_notify',batch=batch,confirm='SEND'))
        with self.fx.fleet.connect() as db:
            job=db.execute("SELECT * FROM jobs WHERE device='one' AND batch=?",(batch,)).fetchone()
            db.execute("UPDATE jobs SET status='Failed',updated=? WHERE id=?",(100005,job['id']))
            ota_diagnostic(db,job,'OTA_DOWNLOAD_FAILED','Device',-1)
            db.execute("UPDATE jobs SET status='Cancelled',updated=? WHERE device='two' AND batch=?",(100005,batch))
        inbox=self.fx.fleet.member('alice',{'action':'inbox'})['support']
        self.assertEqual(len(inbox),1)  # Created on freeze, before an admin request.
        result=self.fx.fleet.admin(dict(action='ota_report_notify',batch=batch,confirm='SEND'))
        self.assertEqual((result['sent'],result['already_sent'],result['push_sent']),(0,1,False))
        self.assertEqual(self.fx.fleet.admin(dict(action='ota_report_notify',batch=batch,confirm='SEND'))['already_sent'],1)
        inbox=self.fx.fleet.member('alice',{'action':'inbox'})['support']
        self.assertEqual(len(inbox),1);self.assertIn('Priority',inbox[0]['topic'])
        self.assertIn('one',inbox[0]['message']);self.assertNotIn('two',inbox[0]['message'])
        self.assertEqual(self.fx.fleet.member('bob',{'action':'inbox'})['support'],[])
        report=self.report(batch)['report']
        self.assertEqual(report['devices'][0]['error']['code'],'OTA_DOWNLOAD_FAILED')
        self.assertEqual(report['devices'][0]['errors'][0]['code'],'OTA_DOWNLOAD_FAILED')
    def test_notification_failure_rolls_back_snapshot_and_retries(self):
        batch=self.queue()
        with self.fx.fleet.connect() as db:
            db.execute("UPDATE jobs SET status='Failed' WHERE batch=? AND device='one'",(batch,))
        self.clock.return_value=103600
        with patch('push_notifications.enqueue',side_effect=RuntimeError('outbox unavailable')):
            with self.assertRaises(RuntimeError):
                with self.fx.fleet.connect(): pass
        # Inspect without triggering a new write transaction and freeze.
        with self.fx.fleet.connect(False) as db:
            self.assertIsNone(db.execute('SELECT report FROM ota_report_batches WHERE batch=?',(batch,)).fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ota_report_notices WHERE batch=?',(batch,)).fetchone()[0],0)
        self.assertTrue(self.report(batch)['ready'])
        self.assertEqual(len(self.fx.fleet.member('alice',{'action':'inbox'})['support']),1)

    def test_notice_skips_reassigned_device(self):
        batch=self.queue()
        self.fx.fleet.member('bob',dict(action='sync',name='East'))
        with self.fx.fleet.connect() as db:
            db.execute("UPDATE devices SET farm='workflow-bob' WHERE id='one'")
            db.execute("UPDATE jobs SET status='Failed',updated=? WHERE batch=?",(100005,batch))
        # Both report entries belonged to Alice; only the still-assigned board is mentioned.
        result=self.fx.fleet.admin(dict(action='ota_report_notify',batch=batch,confirm='SEND'))
        self.assertEqual((result['sent'],result['already_sent']),(0,1))
        inbox=self.fx.fleet.member('alice',{'action':'inbox'})['support']
        self.assertIn('two',inbox[0]['message']);self.assertNotIn('one',inbox[0]['message'])
        self.assertEqual(self.fx.fleet.member('bob',{'action':'inbox'})['support'],[])
    def test_bad_deadline_rejects_atomically(self):
        for n in (0, 3599, 604801, True, '3600'):
            with self.assertRaises(ValueError): self.queue(report_after_seconds=n)
        self.assertEqual(self.fx.fleet.snapshot()['jobs'],[])

class ReportHttpTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_common_ota_http.CommonOtaHttpTests(methodName='runTest');self.fx.setUp();self.addCleanup(self.fx.doCleanups)
    def pdf(self,batch,admin):
        conn=http.client.HTTPConnection('127.0.0.1',self.fx.fixture.port,timeout=5)
        headers={'Content-Type':'application/json'}
        if admin:headers.update(self.fx.fixture.admin)
        try:
            conn.request('POST','/api/admin/ota-report-pdf',json.dumps({'batch':batch}),headers)
            res=conn.getresponse();return res.status,res.getheader('Content-Type'),res.read()
        finally:conn.close()
    def test_http_requires_admin_and_ready_report(self):
        self.fx.fixture.post('fleet/check-in',{'device':'node','firmware':'3.0.4','mode':'Autonomous','ota':True,'identity_ready':True},self.fx.device)
        self.fx.upload('shared',200)
        batch=self.fx.fixture.post('admin/fleet',dict(action='update',kind='OTA',devices=['node'],target='3.0.5',confirm='INSTALL',shared=True,digest=self.fx.digest),self.fx.fixture.admin)['batch']
        self.assertEqual(self.pdf(batch,False)[0],401)
        self.assertEqual(self.pdf(batch,True)[0],409)
        job=self.fx.fixture.fleet.snapshot()['jobs'][0]['id']
        self.fx.fixture.post('admin/fleet',dict(action='cancel',job=job),self.fx.fixture.admin)
        status,kind,data=self.pdf(batch,True)
        self.assertEqual((status,kind),(200,'application/pdf'));self.assertTrue(data.startswith(b'%PDF-'))

if __name__=='__main__':unittest.main()
