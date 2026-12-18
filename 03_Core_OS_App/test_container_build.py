"""Host controls and failure modes with a fake Docker client; no real secrets."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import container_build


class ContainerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        docker=Path(self.tmp)/'docker'
        docker.write_text('''#!/usr/bin/env python3
import sys,os,json
if sys.argv[1]=='rm': sys.exit(0)
required=['--pull=never','--network=none','--read-only','--user=65532:65532','--cap-drop=ALL','--security-opt=no-new-privileges','--pids-limit=128','--memory=1024m','--cpus=1']
assert all(flag in sys.argv for flag in required)
assert 'private-wifi' not in ' '.join(sys.argv)
args=json.load(sys.stdin)
assert args['password']=='private-wifi'
mode=os.getenv('FAKE_DOCKER_MODE','valid')
if mode=='fail':
    print('private-wifi',file=sys.stderr);sys.exit(1)
if mode=='flood':
    sys.stdout.buffer.write(b'x'*300000);sys.exit(0)
image=bytearray(256)
image[:4]=(0x20007000).to_bytes(4,'little')
image[4:8]=(0x4009 if mode=='valid' else 0).to_bytes(4,'little')
sys.stdout.buffer.write(image)
''')
        docker.chmod(0o700)
        self.enterContext(patch.dict(os.environ, {'PATH':self.tmp+':'+os.environ.get('PATH',''),
                         'ASTRA_WORKER_IMAGE':'sha256:'+'a'*64}))
        self.args=dict(device='node',token='x'*43,ssid='test',password='private-wifi',version='3.0.5',
                       ca_pem='synthetic',source_sha256='b'*64,bundle_sha256='c'*64,ping_host=None,timeout=1)
    def test_restricted_invocation_and_no_secrets_in_arguments(self):
        self.assertEqual(len(container_build.build_one(**self.args)),256)
    def test_failure_invalid_binary_and_flood_fail_closed(self):
        for mode in ('fail','bad','flood'):
            with self.subTest(mode=mode),patch.dict(os.environ,{'FAKE_DOCKER_MODE':mode}):
                with self.assertRaises(RuntimeError) as error:container_build.build_one(**self.args)
                self.assertNotIn('private-wifi',str(error.exception))
    def test_requires_digest_and_valid_request(self):
        with patch.dict(os.environ,{'ASTRA_WORKER_IMAGE':'mutable:latest'}):
            with self.assertRaises(ValueError):container_build.build_one(**self.args)
        with self.assertRaises(ValueError):container_build.build_one(**dict(self.args,timeout=True))
    def test_managed_builder_mode_never_falls_back(self):
        import managed_build
        manager=managed_build.ManagedBuilds()
        with patch.dict(os.environ,{'ASTRA_MANAGED_BUILDER_MODE':'container','ASTRA_WORKER_IMAGE':'bad'}):
            self.assertIsNone(manager.selected_builder())
        with patch.dict(os.environ,{'ASTRA_MANAGED_BUILDER_MODE':'container','ASTRA_WORKER_IMAGE':'sha256:'+'a'*64}):
            self.assertIs(manager.selected_builder(),container_build.build_one)
        with patch.dict(os.environ,{'ASTRA_MANAGED_BUILDER_MODE':'unknown'}):
            self.assertIsNone(manager.selected_builder())

if __name__=='__main__':unittest.main()
