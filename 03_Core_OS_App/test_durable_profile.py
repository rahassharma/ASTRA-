"""Managed jobs must bind the approved container and fixed source bundle."""
import os
import unittest
from unittest.mock import patch
import durable_build
import managed_build

class Queue:
    def __init__(self,job):self.job=job;self.finished=[]
    def claim(self,source,ca):return dict(self.job)
    def finish(self,job,image=None,error_code='build_failed'):self.finished.append((image,error_code));return True

class Fleet:
    def managed_build_config(self,device,target):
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

    def test_worker_records_only_safe_error_codes(self):
        image='sha256:'+'b'*64
        manager=managed_build.ManagedBuilds()
        source=durable_build.source_profile_pin(manager.bundle_digest(),image)
        job={'id':'1'*32,'device':'node','target':'3.0.5','revision':1,'ping_host':None,'source_digest':source}
        class Missing:
            def managed_build_config(self,*args):raise ValueError('secret test-only password')
        def fail(**kwargs):raise RuntimeError('secret test-only compiler output')
        with patch.dict(os.environ,{'ASTRA_WORKER_IMAGE':image,'ASTRA_APPROVED_WORKER_IMAGE':image}):
            queue=Queue(job);durable_build.run_one(queue,Missing(),fail,source,'c'*64,'test-ca')
            self.assertEqual(queue.finished,[(None,'settings_unavailable')])
            queue=Queue(job);durable_build.run_one(queue,Fleet(),fail,source,'c'*64,'test-ca')
            self.assertEqual(queue.finished,[(None,'build_failed')])
            self.assertNotIn('secret',repr(queue.finished))

if __name__=='__main__':unittest.main()
