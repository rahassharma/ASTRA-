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
        self.assertEqual(self.q.status(job)['status'],'staged')
        self.assertEqual(self.q.recent()['jobs'][0]['status'],'staged')
        with self.connect(URL) as db:
            self.assertEqual(db.execute('SELECT state,image,nonce FROM astra_private.uno_build_jobs WHERE id=%s',(job,)).fetchone(),('staged',None,None))
    def test_automatic_staging_recovers_ready_jobs_and_retains_failed_images(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from releases import signed_message
        key=Ed25519PrivateKey.generate();job=self.enqueue();claim=self.q.claim(self.source,self.ca)
        image=b'synthetic test image';self.assertTrue(self.q.finish(claim,image))
        digest=self.q.status(job)['digest']
        self.assertIsNone(self.q.auto_candidate(self.source,self.ca))
        with self.assertRaises(ValueError):self.q.authorize_signatures([{'job':job,'digest':'0'*64}],(self.source,self.ca))
        self.assertEqual(self.q.authorize_signatures([{'job':job,'digest':digest}],(self.source,self.ca))['authorized'],1)
        with self.connect(URL) as db:
            db.execute("UPDATE astra_private.uno_build_jobs SET updated_at=now()-interval '10 seconds' WHERE id=%s",(job,))
        class Fleet:
            def __init__(self):self.fail=True;self.calls=0
            def upload(self,device,target,data,signature,**kwargs):
                key.public_key().verify(signature,signed_message(device,'UNO R4 WiFi',target,__import__('hashlib').sha256(data).hexdigest()))
                self.calls+=1
                if self.fail:raise ValueError('private test secret')
                return {'digest':__import__('hashlib').sha256(data).hexdigest()}
        fleet=Fleet()
        self.assertTrue(durable.auto_stage_one(self.q,fleet,key,self.source,self.ca))
        status=self.q.status(job);self.assertEqual(status['status'],'ready')
        self.assertIn('deferred',status['error']);self.assertNotIn('secret',status['error'])
        self.assertIsNone(self.q.auto_candidate(self.source,self.ca))
        with self.connect(URL) as db:
            db.execute("UPDATE astra_private.uno_build_jobs SET updated_at=now()-interval '10 seconds' WHERE id=%s",(job,))
        fleet.fail=False
        self.assertTrue(durable.auto_stage_one(self.q,fleet,key,self.source,self.ca))
        self.assertEqual(self.q.status(job)['status'],'staged')
        with self.connect(URL) as db:
            self.assertEqual(db.execute('SELECT image,nonce,error FROM astra_private.uno_build_jobs WHERE id=%s',(job,)).fetchone(),(None,None,None))
        self.assertFalse(durable.auto_stage_one(self.q,fleet,key,self.source,self.ca))

    def test_signature_authorization_is_atomic_and_requires_reviewed_digest(self):
        one=self.enqueue('one');two=self.enqueue('two')
        for _ in (one,two):
            claim=self.q.claim(self.source,self.ca);self.assertTrue(self.q.finish(claim,b'fixture '+claim['device'].encode()))
        entries=[{'job':j,'digest':self.q.status(j)['digest']} for j in (one,two)]
        with self.assertRaises(ValueError):
            self.q.authorize_signatures([entries[0],dict(entries[1],digest='0'*64)],(self.source,self.ca))
        with self.connect(URL) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM astra_private.uno_build_jobs WHERE sign_digest IS NOT NULL').fetchone()[0],0)
        self.assertEqual(self.q.authorize_signatures(entries,(self.source,self.ca))['authorized'],2)
        with self.assertRaises(ValueError):self.q.authorize_signatures([entries[0],entries[0]],(self.source,self.ca))

    def test_two_automatic_signers_stage_a_ready_job_once(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key=Ed25519PrivateKey.generate();job=self.enqueue();claim=self.q.claim(self.source,self.ca)
        self.assertTrue(self.q.finish(claim,b'synthetic'))
        self.q.authorize_signatures([{'job':job,'digest':self.q.status(job)['digest']}],(self.source,self.ca))
        with self.connect(URL) as db:
            db.execute("UPDATE astra_private.uno_build_jobs SET updated_at=now()-interval '10 seconds' WHERE id=%s",(job,))
        barrier=threading.Barrier(2);errors=[];staged=[]
        class Fleet:
            def upload(self,device,target,data,signature,**kwargs):
                staged.append(device);return {'digest':'test'}
        class ConcurrentQueue:
            def auto_candidate(inner,source,ca):
                candidate=self.q.auto_candidate(source,ca);barrier.wait(timeout=5);return candidate
            def stage(inner,*args):return self.q.stage(*args)
            def defer_auto_stage(inner,*args):return self.q.defer_auto_stage(*args)
        def run():
            try:durable.auto_stage_one(ConcurrentQueue(),Fleet(),key,self.source,self.ca)
            except Exception as error:errors.append(error)
        threads=[threading.Thread(target=run) for _ in range(2)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(10)
        self.assertFalse(errors);self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(staged,['node']);self.assertEqual(self.q.status(job)['status'],'staged')

    def test_uploaded_source_is_encrypted_and_jobs_bind_its_digest(self):
        import hashlib
        raw=b'// private sketch fixture\nvoid setup(){}\nvoid loop(){}\n'
        digest=hashlib.sha256(raw).hexdigest()
        self.assertEqual(self.q.put_source(base64.b64encode(raw).decode())['source_digest'],digest)
        self.assertEqual(self.q.get_source(digest),raw)
        with self.connect(URL) as db:
            nonce,cipher=db.execute('SELECT nonce,source FROM astra_private.uno_build_sources WHERE digest=%s',(digest,)).fetchone()
            self.assertNotIn(raw,bytes(cipher))
        job=self.q.enqueue('board','3.0.5',self.source,1,None,self.ca,digest)
        claim=self.q.claim(self.source,self.ca)
        self.assertEqual((claim['id'],claim['source_ref']),(job,digest))
        with patch.dict(os.environ,{'ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(os.urandom(32)).decode()}):
            with self.assertRaisesRegex(ValueError,'decrypt'): self.q.get_source(digest)
        for bad in ('invalid!',base64.b64encode(b'\0').decode(),base64.b64encode(b'\xff').decode()):
            with self.assertRaises(ValueError):self.q.put_source(bad)

    def test_wifi_override_is_encrypted_job_bound_and_erased(self):
        entry=dict(device='board',revision=1,ping_host=None,ca_fingerprint=self.ca,
                   wifi_override={'ssid':'fixture-network','password':'fixture-password'})
        job=self.q.enqueue_batch('4.0.0',self.source,[entry])[0]['job']
        with self.connect(URL) as db:
            row=db.execute('SELECT wifi_nonce,wifi_override FROM astra_private.uno_build_jobs WHERE id=%s',(job,)).fetchone()
            self.assertNotIn(b'fixture-password',bytes(row[1]))
            self.assertNotIn(b'fixture-network',bytes(row[1]))
        claim=self.q.claim(self.source,self.ca)
        self.assertEqual(self.q.build_wifi(claim),entry['wifi_override'])
        with self.assertRaises(ValueError):self.q.build_wifi(dict(claim,device='different'))
        self.assertTrue(self.q.finish(claim,b'fixture image'))
        with self.connect(URL) as db:
            self.assertEqual(db.execute('SELECT wifi_nonce,wifi_override FROM astra_private.uno_build_jobs WHERE id=%s',(job,)).fetchone(),(None,None))
        second=self.q.enqueue_batch('4.0.0',self.source,[entry])[0]['job']
        self.q.discard(second)
        with self.connect(URL) as db:
            self.assertEqual(db.execute('SELECT wifi_nonce,wifi_override FROM astra_private.uno_build_jobs WHERE id=%s',(second,)).fetchone(),(None,None))

    def test_batch_status_and_reviewed_header_settings_are_persisted(self):
        overrides='#define ASTRA_MOISTURE_AIR_RAW 15000\n#define ASTRA_MOISTURE_WATER_RAW 7000\n#define ASTRA_RELAY_ACTIVE_LOW 0\n'
        entries=[dict(device='board',revision=1,ping_host=None,ca_fingerprint=self.ca,header_overrides=overrides)]
        job=self.q.enqueue_batch('4.0.0',self.source,entries)[0]['job']
        self.assertEqual(self.q.status_batch([job])['jobs'][0]['status'],'queued')
        claim=self.q.claim(self.source,self.ca)
        self.assertEqual(claim['header_overrides'],overrides)
        self.assertTrue(self.q.finish(claim,b'build'))
        row=self.q.status_batch([job])['jobs'][0]
        self.assertEqual((row['status'],row['device']),('ready','board'))
        with self.assertRaises(ValueError):self.q.status_batch([job,job])
        with self.assertRaises(ValueError):self.q.status_batch(['bad'])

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
            def managed_build_reader(self,target,allow_missing_wifi=False):
                yield lambda device: {'revision':1,'ping_host':None}
        fleet=Fleet()
        class Base:
            def bundle_digest(self):return 'a'*64
            def source_digest(self):return 'a'*64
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
            def managed_build_config(self,device,target,allow_missing_wifi=False):
                return {'revision':2,'ping_host':None,'ssid':'secret','password':'secret','token':'x'*43}
        self.assertTrue(durable.run_one(self.q,Fleet(),lambda **kw: self.fail('must not build'),self.source,self.ca,'fixture'))
        status=self.q.status(job);self.assertEqual(status['status'],'failed');self.assertIn('changed',status['error']);self.assertNotIn('secret',str(status))

if __name__=='__main__':unittest.main()
