"""Managed jobs must bind the approved container and fixed source bundle."""
import os
import unittest
from unittest.mock import patch
import durable_build
import managed_build

class Queue:
    def build_wifi(self,job):return None
    def __init__(self,job):self.job=job;self.finished=[]
    def claim(self,source,ca):return dict(self.job)
    def finish(self,job,image=None,error_code='build_failed'):self.finished.append((image,error_code));return True

class Fleet:
    def managed_build_config(self,device,target,allow_missing_wifi=False):
        return {'revision':1,'ping_host':None,'ssid':'test-only','password':'test-only','token':'x'*43}

class DurableProfileTests(unittest.TestCase):
    def test_queue_closes_connection_even_if_commit_fails(self):
        import psycopg
        import sqlite3
        class CommitFails:
            closed=False
            def __enter__(self):return self
            def __exit__(self,*args):raise psycopg.OperationalError('private connection detail')
            def close(self):self.closed=True
        connection=CommitFails()
        with patch.dict(os.environ,{'ASTRA_BUILD_DATABASE_URL':'unused'}):
            queue=durable_build.Queue(connector=lambda url:connection)
            with self.assertRaisesRegex(sqlite3.OperationalError,'commit unconfirmed'):
                with queue.transaction():pass
        self.assertTrue(connection.closed)

    def test_profile_rejects_unpinned_values_and_binds_image_and_source(self):
        profile=durable_build.source_profile_pin('a'*64,'sha256:'+'b'*64)
        self.assertNotEqual(profile,durable_build.source_profile_pin('c'*64,'sha256:'+'b'*64))
        self.assertNotEqual(profile,durable_build.source_profile_pin('a'*64,'sha256:'+'d'*64))
        for bundle,image in (('bad','sha256:'+'b'*64),('a'*64,'latest'),('a'*64,None)):
            with self.assertRaises(ValueError):durable_build.source_profile_pin(bundle,image)

    def test_automatic_signer_requires_the_existing_key(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key=Ed25519PrivateKey.generate();seed=key.private_bytes_raw().hex();public=key.public_key().public_bytes_raw().hex()
        with patch.dict(os.environ,{'ASTRA_MANAGED_AUTO_STAGE':'1','ASTRA_OTA_SIGNING_SEED':seed,'ASTRA_OTA_PUBLIC_KEY':public}):
            signer=durable_build.load_auto_signer()
            self.assertEqual(signer.public_key().public_bytes_raw(),bytes.fromhex(public))
        with patch.dict(os.environ,{'ASTRA_MANAGED_AUTO_STAGE':'1','ASTRA_OTA_SIGNING_SEED':seed,'ASTRA_OTA_PUBLIC_KEY':'0'*64}):
            with self.assertRaisesRegex(ValueError,'does not match'):durable_build.load_auto_signer()
        with patch.dict(os.environ,{'ASTRA_MANAGED_AUTO_STAGE':'1','ASTRA_OTA_SIGNING_SEED':'not a key','ASTRA_OTA_PUBLIC_KEY':public}):
            with self.assertRaises(ValueError) as error:durable_build.load_auto_signer()
            self.assertNotIn('not a key',str(error.exception))
        base=durable_build.source_profile_pin('a'*64,'sha256:'+'b'*64)
        self.assertNotEqual(base,durable_build.source_profile_pin('a'*64,'sha256:'+'b'*64,True))

    def test_automatic_staging_defers_without_exposing_errors(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from releases import signed_message
        key=Ed25519PrivateKey.generate()
        class AutoQueue:
            def __init__(self,fail=False):self.fail=fail;self.deferred=[];self.staged=[]
            def auto_candidate(self,source,ca):return {'job':'1'*32,'device':'node','target':'3.0.5','digest':'a'*64}
            def stage(self,fleet,job,signature,pins):
                key.public_key().verify(bytes.fromhex(signature),signed_message('node','UNO R4 WiFi','3.0.5','a'*64))
                if self.fail:raise ValueError('private test secret')
                self.staged.append((job,pins))
            def defer_auto_stage(self,job,error_code):self.deferred.append((job,error_code))
        q=AutoQueue();self.assertTrue(durable_build.auto_stage_one(q,object(),key,'source','ca'))
        self.assertEqual(q.staged,[('1'*32,('source','ca'))]);self.assertFalse(q.deferred)
        q=AutoQueue(True);self.assertTrue(durable_build.auto_stage_one(q,object(),key,'source','ca'))
        self.assertEqual(q.deferred,[('1'*32,'unknown')]);self.assertNotIn('secret',repr(q.deferred))

    def test_safe_staging_error_classification(self):
        import sqlite3
        from releases import ReleaseVerificationError
        samples = [
            (ValueError('Wi-Fi settings changed during the build. Build again.'), 'settings_changed'),
            (ValueError('Upload verified, but this version already contains different firmware. Build a newer version.'), 'version_occupied'),
            (ValueError('Supabase Storage HTTP 403. Check the private OTA bucket, object and server permissions.'), 'storage_access'),
            (ReleaseVerificationError('private signature'), 'signature'),
            (sqlite3.OperationalError('private database password'), 'database'),
            (ValueError('secret SSID and token'), 'unknown'),
        ]
        for error, expected in samples:
            with self.subTest(expected=expected):
                code = durable_build.staging_error_code(error)
                self.assertEqual(code, expected)
                text = durable_build.STAGING_ERRORS[code]
                self.assertNotIn('secret SSID', text)
                self.assertNotIn('private database password', text)

    def test_auto_stage_records_specific_safe_failure(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        class Queue:
            def auto_candidate(self, source, ca): return {'job':'1'*32,'device':'node','target':'4.1.0','digest':'a'*64}
            def stage(self, *args): raise ValueError('Wi-Fi settings changed during the build. Build again.')
            def defer_auto_stage(self, job, code): self.result = (job, code)
        queue = Queue()
        self.assertTrue(durable_build.auto_stage_one(queue, object(), Ed25519PrivateKey.generate(), 'source', 'ca'))
        self.assertEqual(queue.result, ('1'*32, 'settings_changed'))

    def test_worker_checks_profile_before_compiling(self):
        image='sha256:'+'b'*64
        manager=managed_build.ManagedBuilds()
        bundle=manager.bundle_digest()
        source=durable_build.source_profile_pin(bundle,image)
        job={'id':'1'*32,'device':'node','target':'3.0.5','revision':1,'ping_host':None,'source_digest':source}
        calls=[]
        def builder(**kwargs):
            calls.append(kwargs)
            self.assertEqual(kwargs['bundle_sha256'],bundle)
            raw=bytearray(256);raw[:4]=(0x20007000).to_bytes(4,'little');raw[4:8]=(0x4009).to_bytes(4,'little')
            return bytes(raw)
        with patch.dict(os.environ,{'ASTRA_WORKER_IMAGE':image,'ASTRA_APPROVED_WORKER_IMAGE':image}):
            queue=Queue(job)
            self.assertTrue(durable_build.run_one(queue,Fleet(),builder,source,'c'*64,'test-ca'))
            self.assertEqual(len(calls),1);self.assertIsNotNone(queue.finished[0][0])
        with patch.dict(os.environ,{'ASTRA_WORKER_IMAGE':image,'ASTRA_APPROVED_WORKER_IMAGE':'sha256:'+'d'*64}):
            queue=Queue(job)
            self.assertTrue(durable_build.run_one(queue,Fleet(),builder,source,'c'*64,'test-ca'))
            self.assertEqual(len(calls),1);self.assertEqual(queue.finished,[(None,'profile_changed')])

    def test_worker_uses_private_build_wifi_override(self):
        image='sha256:'+'b'*64
        manager=managed_build.ManagedBuilds();bundle=manager.bundle_digest()
        profile=durable_build.source_profile_pin(bundle,image)
        job={'id':'1'*32,'device':'node','target':'3.0.5','revision':1,'ping_host':None,'source_digest':profile}
        queue=Queue(job);queue.build_wifi=lambda job: {'ssid':'new-network','password':'new-password'}
        seen=[]
        def builder(**kwargs):
            seen.append((kwargs['ssid'],kwargs['password']))
            raw=bytearray(256);raw[:4]=(0x20007000).to_bytes(4,'little');raw[4:8]=(0x4009).to_bytes(4,'little')
            return bytes(raw)
        with patch.dict(os.environ,{'ASTRA_WORKER_IMAGE':image,'ASTRA_APPROVED_WORKER_IMAGE':image}):
            durable_build.run_one(queue,Fleet(),builder,profile,'c'*64,'test-ca')
        self.assertEqual(seen,[('new-network','new-password')])
        self.assertIsNotNone(queue.finished[0][0])

    def test_worker_passes_uploaded_source_and_digest(self):
        import base64,hashlib
        image='sha256:'+'b'*64
        manager=managed_build.ManagedBuilds();bundle=manager.bundle_digest()
        profile=durable_build.source_profile_pin(bundle,image)
        sketch=b'void setup() {}\nvoid loop() {}\n';digest=hashlib.sha256(sketch).hexdigest()
        job={'id':'1'*32,'device':'node','target':'3.0.5','revision':1,'ping_host':None,
             'source_digest':profile,'source_ref':digest}
        q=Queue(job);q.get_source=lambda ref: sketch if ref==digest else None
        def builder(**kwargs):
            self.assertEqual(kwargs['source_sha256'],digest)
            self.assertEqual(base64.b64decode(kwargs['source_b64']),sketch)
            raw=bytearray(256);raw[:4]=(0x20007000).to_bytes(4,'little');raw[4:8]=(0x4009).to_bytes(4,'little')
            return bytes(raw)
        with patch.dict(os.environ,{'ASTRA_WORKER_IMAGE':image,'ASTRA_APPROVED_WORKER_IMAGE':image}):
            durable_build.run_one(q,Fleet(),builder,profile,'c'*64,'test-ca')
        self.assertIsNotNone(q.finished[0][0])

    def test_worker_records_only_safe_error_codes(self):
        image='sha256:'+'b'*64
        manager=managed_build.ManagedBuilds()
        source=durable_build.source_profile_pin(manager.bundle_digest(),image)
        job={'id':'1'*32,'device':'node','target':'3.0.5','revision':1,'ping_host':None,'source_digest':source}
        class Missing:
            def managed_build_config(self,*args,**kwargs):raise ValueError('secret test-only password')
        def fail(**kwargs):raise RuntimeError('secret test-only compiler output')
        with patch.dict(os.environ,{'ASTRA_WORKER_IMAGE':image,'ASTRA_APPROVED_WORKER_IMAGE':image}):
            queue=Queue(job);durable_build.run_one(queue,Missing(),fail,source,'c'*64,'test-ca')
            self.assertEqual(queue.finished,[(None,'settings_unavailable')])
            queue=Queue(job);durable_build.run_one(queue,Fleet(),fail,source,'c'*64,'test-ca')
            self.assertEqual(queue.finished,[(None,'build_failed')])
            self.assertNotIn('secret',repr(queue.finished))

class SourceUploadHttpTests(unittest.TestCase):
    def test_upload_requires_admin_session(self):
        import test_live
        fixture=test_live.LiveTests(methodName='runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        class Manager:
            def __init__(self): self.calls=[]
            def upload_source(self,encoded):self.calls.append(encoded);return {'source_digest':'a'*64}
        manager=Manager()
        with patch('managed_build.MANAGED_BUILDS',manager):
            fixture.post('admin/fleet',{'action':'build_upload_source','source_b64':'YWJj'},expected=401)
            self.assertEqual(manager.calls,[])
            result=fixture.post('admin/fleet',{'action':'build_upload_source','source_b64':'YWJj'},fixture.admin)
            self.assertEqual(result['source_digest'],'a'*64)
            self.assertEqual(manager.calls,['YWJj'])

class ConcurrentWorkerTests(unittest.TestCase):
    def test_builds_run_concurrently_and_staging_is_not_blocked(self):
        import threading
        stop=threading.Event(); started=threading.Barrier(3); release=threading.Event(); staged=threading.Event()
        calls=[]; lock=threading.Lock()
        def fake_build(*args):
            with lock: calls.append(1)
            started.wait(timeout=5)
            release.wait(5)
            return True
        def fake_stage(*args):
            staged.set(); stop.wait(.01); return False
        class Heartbeat:
            def heartbeat(self,*args): pass
        with patch('durable_build.run_one',side_effect=fake_build), patch('durable_build.auto_stage_one',side_effect=fake_stage):
            thread=threading.Thread(target=durable_build.serve,args=(Heartbeat(),None,None,'source','ca','pem',stop),
                                    kwargs={'concurrency':2,'poll_seconds':.01,'auto_signer':object()})
            thread.start()
            try:
                started.wait(timeout=5)
                self.assertTrue(staged.wait(2), 'staging must run while builds are blocked')
                self.assertEqual(len(calls),2)
            finally:
                stop.set();release.set();thread.join(5)
            self.assertFalse(thread.is_alive())
    def test_concurrency_must_be_bounded(self):
        import threading
        for value in (0,9,True,'2'):
            with self.assertRaises(ValueError):
                durable_build.serve(None,None,None,'','','',threading.Event(),concurrency=value)

if __name__=='__main__':unittest.main()
