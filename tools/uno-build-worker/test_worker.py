import base64
import datetime
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

spec = importlib.util.spec_from_file_location('worker', Path(__file__).with_name('worker.py'))
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

class WorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'test.invalid')])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(1)
                .not_valid_before(datetime.datetime(2020, 1, 1))
                .not_valid_after(datetime.datetime(2030, 1, 1))
                .sign(key, hashes.SHA256()))
        cls.ca = cert.public_bytes(serialization.Encoding.PEM).decode()
        cls.approved = hashlib.sha256(worker.SKETCH.read_bytes()).hexdigest()
        cls.bundle = worker.bundle_digest()

    def values(self):
        return dict(device='board_1', token='a'*43, ssid='Farm "WiFi"',
                    password='no-log\nsecret', version='3.0.5', ca_pem=self.ca)

    def test_header_is_escaped_and_sensitive_values_never_in_errors(self):
        header = worker.make_header(**self.values()).decode()
        self.assertNotIn('no-log', header)
        self.assertNotIn('Farm', header)
        self.assertIn('#define ASTRA_ENABLE_OTA 1', header)
        self.assertIn('#define ASTRA_ENABLE_CREDENTIAL_SYNC 1', header)
        self.assertIn('#define ASTRA_ENABLE_WIFI_PROVISIONING 1', header)
        self.assertIn('static const char ASTRA_ROOT_CA[]', header)
        firebase = worker.make_header(**self.values(), ping_host='asia-test.cloudfunctions.net').decode()
        self.assertIn('#define ASTRA_FIREBASE_PING_HOST', firebase)
        with self.assertRaises(ValueError): worker.make_header(**self.values(), ping_host='invalid/evil')
        for key, value in [('device', 'bad/id'), ('token', 'shortSECRET'),
                           ('ssid', 'x'*33), ('password', 'secret\0password'),
                           ('version', '3.0.5\n#define BAD 1'), ('ca_pem', 'privateSECRET')]:
            args=self.values(); args[key]=value
            with self.subTest(key=key), self.assertRaises(ValueError) as error:
                worker.make_header(**args)
            self.assertNotIn(str(value), str(error.exception))

    def test_editable_non_secret_header_is_validated_and_generated(self):
        overrides=('#define ASTRA_MOISTURE_AIR_RAW 15000\n'
                   '#define ASTRA_MOISTURE_WATER_RAW 7000\n'
                   '#define ASTRA_RELAY_ACTIVE_LOW 0\n')
        header=worker.make_header(**self.values(),header_overrides=overrides).decode()
        self.assertIn('#define ASTRA_MOISTURE_AIR_RAW 15000',header)
        self.assertIn('#define ASTRA_MOISTURE_WATER_RAW 7000',header)
        self.assertIn('#define ASTRA_RELAY_ACTIVE_LOW 0',header)
        for bad in (overrides+'#define SECRET_SSID evil\n',overrides+'#include "x"',
                    overrides.replace('15000','7000'),overrides.replace('LOW 0','LOW 2'),
                    overrides.replace('15000','15000 // trailing')):
            with self.assertRaises(ValueError): worker.validate_header_overrides(bad)

    def test_fake_compiler_separate_credentials_and_cleaned_workspaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            cli=Path(tmp)/'fake-cli'
            log=Path(tmp)/'paths'
            cli.write_text('''#!/usr/bin/env python3
import pathlib, sys, os
assert 'SUPABASE_SERVICE_ROLE_KEY' not in os.environ
assert 'ASTRA_CREDENTIAL_VAULT_KEY' not in os.environ
assert pathlib.Path(os.environ['TMPDIR']).is_dir()
args=sys.argv
sketch=pathlib.Path(args[-1]); out=pathlib.Path(args[args.index('--output-dir')+1])
assert (sketch/'arduino_secrets.h').stat().st_mode & 0o777 == 0o600
header=(sketch/'arduino_secrets.h').read_bytes()
with open('''+repr(str(log))+''','a') as f: f.write(str(sketch.parent)+'\\n')
image=bytearray(256);image[:4]=(0x20007000).to_bytes(4,'little');image[4:8]=(0x4009).to_bytes(4,'little')
import hashlib
image[32:64]=hashlib.sha256(header).digest()
(out/(sketch.name+'.ino.bin')).write_bytes(image)
''')
            cli.chmod(0o700)
            args=self.values()
            with patch.dict(os.environ, {'SUPABASE_SERVICE_ROLE_KEY':'example-private-key', 'ASTRA_CREDENTIAL_VAULT_KEY':'example-vault-key'}):
                one=worker.build_one(**args,source_sha256=self.approved,bundle_sha256=self.bundle,arduino_cli=str(cli))
            args.update(device='board_2',token='b'*43)
            two=worker.build_one(**args,source_sha256=self.approved,bundle_sha256=self.bundle,arduino_cli=str(cli))
            self.assertNotEqual(one,two)
            self.assertEqual(len(log.read_text().splitlines()),2)
            for path in log.read_text().splitlines(): self.assertFalse(Path(path).exists())
            with self.assertRaisesRegex(ValueError,'digest'):
                worker.build_one(**args,source_sha256='0'*64,bundle_sha256=self.bundle,arduino_cli=str(cli))

    def test_uploaded_sketch_is_hash_checked_and_sent_to_compiler(self):
        source=b'// synthetic uploaded sketch\nvoid setup(){}\nvoid loop(){}\n'
        digest=hashlib.sha256(source).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            cli=Path(tmp)/'fake-cli'
            cli.write_text("""#!/usr/bin/env python3
import pathlib,sys,hashlib
args=sys.argv;sketch=pathlib.Path(args[-1]);out=pathlib.Path(args[args.index('--output-dir')+1])
source=(sketch/(sketch.name+'.ino')).read_bytes()
assert hashlib.sha256(source).hexdigest()=="""+repr(digest)+"""
image=bytearray(256);image[:4]=(0x20007000).to_bytes(4,'little');image[4:8]=(0x4009).to_bytes(4,'little')
(out/(sketch.name+'.ino.bin')).write_bytes(image)
""")
            cli.chmod(0o700)
            encoded=base64.b64encode(source).decode()
            image=worker.build_one(**self.values(),source_sha256=digest,bundle_sha256=self.bundle,source_b64=encoded,arduino_cli=str(cli))
            self.assertEqual(len(image),256)
            with self.assertRaisesRegex(ValueError,'digest'):
                worker.build_one(**self.values(),source_sha256='0'*64,bundle_sha256=self.bundle,source_b64=encoded,arduino_cli=str(cli))

    def test_bundle_digest_includes_all_fixed_headers_and_rejects_tampering(self):
        original=worker.read_bundle()
        for name in worker.IMPLEMENTATION_FILES:
            changed=dict(original);changed[name]=changed[name]+b'\n# modified'
            self.assertNotEqual(worker.bundle_digest(changed),self.bundle)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in worker.SOURCE_FILES:
                (root/name).write_bytes((worker.SKETCH.parent/name).read_bytes())
            with patch.object(worker,'SKETCH',root/worker.SKETCH.name):
                before=worker.bundle_digest()
                self.assertEqual(before,self.bundle)
                (root/'wifi_ble.h').write_bytes(b'changed synthetic header')
                self.assertNotEqual(worker.bundle_digest(),before)
                with self.assertRaisesRegex(ValueError,'bundle'):
                    worker.build_one(**self.values(),source_sha256=self.approved,bundle_sha256=before,arduino_cli='not-run')

    def test_validated_bundle_bytes_are_the_ones_compiled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in worker.SOURCE_FILES:
                (root/name).write_bytes((worker.SKETCH.parent/name).read_bytes())
            expected=hashlib.sha256((root/'wifi_ble.h').read_bytes()).hexdigest()
            cli=root/'fake-cli'
            cli.write_text("""#!/usr/bin/env python3
import sys,pathlib,hashlib
args=sys.argv
sketch=pathlib.Path(args[-1])
assert hashlib.sha256((sketch/'wifi_ble.h').read_bytes()).hexdigest()==%r
out=pathlib.Path(args[args.index('--output-dir')+1])
image=bytearray(256);image[:4]=(0x20007000).to_bytes(4,'little');image[4:8]=(0x4009).to_bytes(4,'little')
(out/(sketch.name+'.ino.bin')).write_bytes(image)
""" % expected)
            cli.chmod(0o700)
            with patch.object(worker,'SKETCH',root/worker.SKETCH.name):
                real_read=worker.read_bundle
                def change_after_read():
                    result=real_read()
                    (root/'wifi_ble.h').write_bytes(b'changed after validation read')
                    return result
                with patch.object(worker,'read_bundle',side_effect=change_after_read):
                    image=worker.build_one(**self.values(),source_sha256=self.approved,
                                           bundle_sha256=self.bundle,arduino_cli=str(cli))
                self.assertEqual(len(image),256)

    def test_failure_and_timeout_do_not_return_compiler_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            cli=Path(tmp)/'fail';cli.write_text('#!/bin/sh\necho secret-compiler-output >&2\nexit 1\n');cli.chmod(0o700)
            with self.assertRaises(RuntimeError) as error:
                worker.build_one(**self.values(),source_sha256=self.approved,bundle_sha256=self.bundle,arduino_cli=str(cli))
            self.assertNotIn('secret-compiler-output',str(error.exception))
            cli.write_text('#!/bin/sh\nsleep 10\n')
            with self.assertRaisesRegex(RuntimeError,'timed out'):
                worker.build_one(**self.values(),source_sha256=self.approved,bundle_sha256=self.bundle,arduino_cli=str(cli),timeout=1)

if __name__ == '__main__': unittest.main()
