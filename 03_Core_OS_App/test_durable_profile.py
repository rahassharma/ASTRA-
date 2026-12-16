"""Managed jobs must bind the approved container and fixed source bundle."""
import os
import unittest
from unittest.mock import patch
import durable_build
import managed_build

class Queue:
    def __init__(self,job):self.job=job;self.finished=[]
    def claim(self,source,ca):return dict(self.job)
    def finish(self,job,image=None):self.finished.append(image);return True

class Fleet:
    def managed_build_config(self,device,target):
        return {'revision':1,'ping_host':None,'ssid':'test-only','password':'test-only','token':'x'*43}

class DurableProfileTests(unittest.TestCase):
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
            self.assertEqual(len(calls),1);self.assertIsNotNone(queue.finished[0])
        with patch.dict(os.environ,{'ASTRA_WORKER_IMAGE':image,'ASTRA_APPROVED_WORKER_IMAGE':'sha256:'+'d'*64}):
            queue=Queue(job)
            self.assertTrue(durable_build.run_one(queue,Fleet(),builder,source,'c'*64,'test-ca'))
            self.assertEqual(len(calls),1);self.assertEqual(queue.finished,[None])

if __name__=='__main__':unittest.main()
