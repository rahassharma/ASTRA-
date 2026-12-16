"""Durable build queue integration tests. Only a disposable localhost database."""
import base64
import os
import sqlite3
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
import psycopg
import durable_build as durable

URL=os.getenv('ASTRA_TEST_POSTGRES_URL')

@unittest.skipUnless(URL,'requires disposable PostgreSQL test service')
class DurableQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not URL.startswith('postgresql://postgres:postgres@localhost:5432/'):
            raise RuntimeError('Refusing to run destructive tests outside disposable localhost PostgreSQL.')
        with psycopg.connect(URL,sslmode='disable') as db:
            sql=Path(__file__).with_name('supabase_build_queue.sql').read_text()
            sql='\n'.join(line for line in sql.splitlines() if not line.startswith('REVOKE ALL'))
            db.execute(sql)
    @staticmethod
    def connect(url):return psycopg.connect(url,sslmode='disable',connect_timeout=5)
    def setUp(self):
        self.key=os.urandom(32)
        self.enterContext(patch.dict(os.environ,{'ASTRA_BUILD_DATABASE_URL':URL,
            'ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(self.key).decode()}))
        with self.connect(URL) as db:
            db.execute('DELETE FROM astra_private.uno_build_jobs')
            db.execute('DELETE FROM astra_private.uno_build_workers')
        self.q=durable.Queue(self.connect)
        self.source='a'*64;self.ca='b'*64
    def enqueue(self, device='node'):
        return self.q.enqueue(device,'3.0.5',self.source,1,None,self.ca)
    def test_restart_safe_claim_encrypt_stage_and_cleanup(self):
        job=self.enqueue()
        self.assertEqual(self.q.status(job)['status'],'building')
        claim=self.q.claim(self.source,self.ca)
        self.assertEqual(claim['id'],job)
        image=b'synthetic BIN with private test credential'
        self.assertTrue(self.q.finish(claim,image))
        self.assertEqual(durable.Queue(self.connect).status(job)['status'],'ready')
        listed=durable.Queue(self.connect).recent()['jobs']
        self.assertEqual((listed[0]['job'],listed[0]['status']),(job,'ready'))
        self.assertNotIn('private test credential',str(listed))
        with self.connect(URL) as db:
            ciphertext=db.execute('SELECT image FROM astra_private.uno_build_jobs WHERE id=%s',(job,)).fetchone()[0]
            self.assertNotIn(b'private test credential',bytes(ciphertext))
        seen={}
        class Fleet:
            def upload(self,device,target,data,signature,expected_revision,expected_ping_host,expected_ca):
                seen.update(device=device,target=target,data=data,revision=expected_revision,signature=signature)
                return {'digest':'ok'}
        self.assertEqual(self.q.stage(Fleet(),job,'ab'*64,(self.source,self.ca)),{'digest':'ok'})
        self.assertEqual(seen['data'],image);self.assertEqual(seen['revision'],1)
        with self.assertRaises(ValueError):self.q.status(job)
        with self.connect(URL) as db:
            self.assertEqual(db.execute('SELECT state,image,nonce FROM astra_private.uno_build_jobs WHERE id=%s',(job,)).fetchone(),('staged',None,None))
    def test_concurrent_claims_are_unique_and_leases_are_fenced(self):
        jobs={self.enqueue(f'node{i}') for i in range(30)};claimed=[];errors=[];lock=threading.Lock()
        def worker():
            try:
                while True:
                    job=self.q.claim(self.source,self.ca)
                    if not job:break
                    with lock:claimed.append(job)
            except Exception as exc:errors.append(str(exc))
        ts=[threading.Thread(target=worker) for _ in range(6)]
        for t in ts:t.start()
        for t in ts:t.join(20)
        self.assertFalse(errors);self.assertEqual({j['id'] for j in claimed},jobs);self.assertEqual(len(claimed),len(jobs))
        old=claimed[0]
        with self.connect(URL) as db:db.execute("UPDATE astra_private.uno_build_jobs SET lease_until=now()-interval '1 second' WHERE id=%s",(old['id'],))
        new=self.q.claim(self.source,self.ca);self.assertEqual(new['id'],old['id'])
        self.assertFalse(self.q.finish(old,b'old'))
        self.assertTrue(self.q.finish(new,b'new'))
    def test_batch_enqueue_is_atomic_and_recoverable(self):
        entries=[dict(device='node'+str(i),revision=1,ping_host=None,ca_fingerprint=self.ca) for i in range(5)]
        jobs=self.q.enqueue_batch('3.0.5',self.source,entries)
        self.assertEqual(len(jobs),5);self.assertEqual(len(self.q.recent()['jobs']),5)
        bad=entries+[dict(device='invalid space',revision=1,ping_host=None,ca_fingerprint=self.ca)]
        with self.assertRaises(sqlite3.OperationalError):self.q.enqueue_batch('3.0.5',self.source,bad)
        self.assertEqual(len(self.q.recent()['jobs']),5)

    def test_batch_review_rechecks_before_all_or_nothing_enqueue(self):
        from contextlib import contextmanager
        class Fleet:
            @contextmanager
            def managed_build_reader(self,target):
                yield lambda device: {'revision':1,'ping_host':None}
        fleet=Fleet()
        class Base:
            def bundle_digest(self):return 'a'*64
        manager=durable.DurableBuilds(Base(),self.q)
        manager.validate_request=lambda target,source: (None,self.ca)
        manager._pins=lambda: (self.source,self.ca)
        source=self.source
        entry=dict(device='node',revision=1,ping_host=None,ca_fingerprint=self.ca)
        with self.assertRaisesRegex(ValueError,'distinct'):
            manager.start_batch(fleet,'3.0.5',source,[entry,entry])
        self.assertEqual(self.q.recent()['jobs'],[])
        with self.assertRaisesRegex(ValueError,'changed'):
            manager.start_batch(fleet,'3.0.5',source,[dict(entry,revision=999)])
        self.assertEqual(self.q.recent()['jobs'],[])
        result=manager.start_batch(fleet,'3.0.5',source,[entry])
        self.assertEqual(result['jobs'][0]['device'],'node')
        self.assertEqual(len(self.q.recent()['jobs']),1)

    def test_recovery_pagination_is_stable_for_equal_timestamps_and_concurrent_deletes(self):
        entries=[dict(device='node'+str(i),revision=1,ping_host=None,ca_fingerprint=self.ca) for i in range(215)]
        jobs=self.q.enqueue_batch('3.0.5',self.source,entries)
        with self.connect(URL) as db:
            db.execute("UPDATE astra_private.uno_build_jobs SET created_at='2026-01-01 00:00:00+00'")
        first=self.q.recent()
        self.assertEqual(len(first['jobs']),200);self.assertIsNotNone(first['next_cursor'])
        ids={j['job'] for j in first['jobs']}
        self.q.discard(first['jobs'][0]['job'])
        second=self.q.recent(first['next_cursor'])
        self.assertEqual(len(second['jobs']),15);self.assertIsNone(second['next_cursor'])
        self.assertFalse(ids.intersection(j['job'] for j in second['jobs']))
        self.assertEqual(ids | {j['job'] for j in second['jobs']},{j['job'] for j in jobs})
        for invalid in ({'created':'invalid','job':'a'*32},{'created':'2026-02-30T00:00:00.000000Z','job':'a'*32},
                        {'created':'2026-01-01T00:00:00.000000Z','job':'x'*32},'bad'):
            with self.assertRaisesRegex(ValueError,'cursor'):self.q.recent(invalid)

    def test_wrong_key_cancel_and_worker_liveness(self):
        self.assertFalse(self.q.online(self.source,self.ca));self.q.heartbeat('worker',self.source,self.ca)
        self.assertTrue(self.q.online(self.source,self.ca));self.assertFalse(self.q.online('c'*64,self.ca))
        job=self.enqueue();claim=self.q.claim(self.source,self.ca);self.q.discard(job)
        self.assertFalse(self.q.finish(claim,b'data'))
        job=self.enqueue();claim=self.q.claim(self.source,self.ca);self.q.finish(claim,b'data')
        class Fleet:
            def upload(self,*args,**kw):raise AssertionError('must not upload')
        with patch.dict(os.environ,{'ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(os.urandom(32)).decode()}):
            with self.assertRaisesRegex(ValueError,'cannot be decrypted'):self.q.stage(Fleet(),job,'aa'*64,(self.source,self.ca))
        self.assertEqual(self.q.status(job)['status'],'ready')
    def test_staging_rejects_changed_approved_pins_without_losing_image(self):
        job=self.enqueue();claim=self.q.claim(self.source,self.ca);self.assertTrue(self.q.finish(claim,b'test image'))
        class Fleet:
            def upload(self,*args,**kwargs):raise AssertionError('must not stage changed build')
        for pins in (('c'*64,self.ca),(self.source,'d'*64)):
            with self.assertRaisesRegex(ValueError,'changed'):
                self.q.stage(Fleet(),job,'ab'*64,pins)
            self.assertEqual(self.q.status(job)['status'],'ready')

    def test_discard_reports_races_and_clears_encrypted_image(self):
        job=self.enqueue();claim=self.q.claim(self.source,self.ca)
        self.assertTrue(self.q.finish(claim,b'synthetic private image'))
        self.assertEqual(self.q.discard(job),{'discarded':True})
        self.assertEqual(self.q.discard(job),{'discarded':False})
        with self.connect(URL) as db:
            self.assertEqual(db.execute('SELECT state,image,nonce FROM astra_private.uno_build_jobs WHERE id=%s',(job,)).fetchone(),('discarded',None,None))
        job=self.enqueue();claim=self.q.claim(self.source,self.ca)
        self.assertEqual(self.q.discard(job),{'discarded':True})
        self.assertFalse(self.q.finish(claim,b'late image'))

    def test_worker_rechecks_revision_and_does_not_expose_credentials(self):
        job=self.enqueue()
        class Fleet:
            def managed_build_config(self,device,target):
                return {'revision':2,'ping_host':None,'ssid':'secret','password':'secret','token':'x'*43}
        self.assertTrue(durable.run_one(self.q,Fleet(),lambda **kw: self.fail('must not build'),self.source,self.ca,'fixture'))
        status=self.q.status(job);self.assertEqual(status['status'],'failed');self.assertIn('changed',status['error']);self.assertNotIn('secret',str(status))

if __name__=='__main__':unittest.main()
