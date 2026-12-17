"""Selected existing HTTP contracts through the test-only native SQL probe."""
import os
from pathlib import Path
import unittest

URL=os.getenv('ASTRA_TEST_POSTGRES_URL')

@unittest.skipUnless(URL and os.getenv('ASTRA_TEST_NATIVE_HTTP')=='1','requires disposable PostgreSQL HTTP test service')
class NativeHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not URL.startswith('postgresql://postgres:postgres@localhost:5432/'):
            raise RuntimeError('Requires disposable localhost PostgreSQL.')
        import psycopg
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute('DROP SCHEMA IF EXISTS astra_fleet_v1 CASCADE')
            db.execute(Path(__file__).with_name('native_fleet_schema.sql').read_text())

    @classmethod
    def tearDownClass(cls):
        import psycopg
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute('DROP SCHEMA IF EXISTS astra_fleet_v1 CASCADE')

    def test_existing_http_contracts(self):
        import psycopg
        from unittest.mock import patch
        from native_fleet_import import TABLES
        from test_live import LiveTests
        # One SQLite-specific test assumes each new Fleet(path) creates a fresh
        # database; the native adapter intentionally shares its database.
        excluded={'test_core_design_preview_is_separate_from_original',
                  'test_core_auth_when_full_registry_sync_fails'}
        cases=tuple(name for name in dir(LiveTests) if name.startswith('test_') and name not in excluded)
        for case in cases:
            with self.subTest(case=case):
                with psycopg.connect(URL,sslmode='disable') as db:
                    db.execute('TRUNCATE '+','.join('astra_fleet_v1.'+t for t in TABLES)+' RESTART IDENTITY CASCADE')
                fixture=LiveTests(methodName=case)
                try:
                    with patch('native_fleet.open_postgres',lambda _:psycopg.connect(URL,sslmode='disable')), \
                             patch.dict(os.environ,{'ASTRA_FLEET_POSTGRES_URL':URL,'ASTRA_EXPERIMENTAL_NATIVE_FLEET':'1'}):
                        fixture.setUp()
                        getattr(fixture,case)()
                finally:
                    fixture.doCleanups()

    def test_managed_build_credential_report_and_push_contracts(self):
        import psycopg
        from unittest.mock import patch
        from native_fleet_import import TABLES
        from test_managed_build import ManagedBuildTests
        from test_ota_reports import ReportTests
        from test_push_notifications import PushTests
        from test_credential_sync import CredentialSyncTests, FirebaseCredentialSyncTests
        # These tests inspect a SQLite file directly; native storage has none.
        excluded={'test_scheduler_freezes_without_user_request_and_stops',
                  'test_authentication_revision_and_encrypted_storage',
                  'test_token_saved_encrypted_at_enrollment_before_wifi_sync'}
        for cls in (ManagedBuildTests,ReportTests,PushTests,CredentialSyncTests,FirebaseCredentialSyncTests):
            for case in (name for name in dir(cls) if name.startswith('test_') and name not in excluded):
                with self.subTest(cls=cls.__name__,case=case):
                    with psycopg.connect(URL,sslmode='disable') as db:
                        db.execute('TRUNCATE '+','.join('astra_fleet_v1.'+t for t in TABLES)+' RESTART IDENTITY CASCADE')
                    fixture=cls(methodName=case)
                    try:
                        with patch('native_fleet.open_postgres',lambda _:psycopg.connect(URL,sslmode='disable')), \
                             patch.dict(os.environ,{'ASTRA_FLEET_POSTGRES_URL':URL,'ASTRA_EXPERIMENTAL_NATIVE_FLEET':'1'}):
                            fixture.setUp()
                            getattr(fixture,case)()
                    finally:
                        fixture.doCleanups()


    def test_native_durable_worker_sign_and_ota_roundtrip(self):
        # Synthetic worker build; the real container remains a separate CI test.
        import base64
        import datetime
        import hashlib
        import tempfile
        from unittest.mock import patch
        import psycopg
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.x509.oid import NameOID
        import durable_build, managed_build
        from fleet import Fleet
        from native_fleet_import import TABLES
        from test_worker_preflight import worker
        connect=lambda _:psycopg.connect(URL,sslmode='disable',connect_timeout=5)
        with connect(URL) as db:
            sql=Path(__file__).with_name('supabase_build_queue.sql').read_text()
            db.execute('\n'.join(line for line in sql.splitlines() if not line.startswith('REVOKE ALL')))
            db.execute('DELETE FROM astra_private.uno_build_jobs')
            db.execute('DELETE FROM astra_private.uno_build_workers')
            db.execute('TRUNCATE '+','.join('astra_fleet_v1.'+t for t in TABLES)+' RESTART IDENTITY CASCADE')
        ca_key=Ed25519PrivateKey.generate();name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'test.invalid')])
        cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key()).serial_number(1)
              .not_valid_before(datetime.datetime(2020,1,1)).not_valid_after(datetime.datetime(2030,1,1))
              .sign(ca_key,None)).public_bytes(serialization.Encoding.PEM).decode()
        signing=Ed25519PrivateKey.generate();image_id='sha256:'+'a'*64
        with tempfile.TemporaryDirectory() as tmp,patch('native_fleet.open_postgres',connect),patch.dict(os.environ,{
            'ASTRA_FLEET_POSTGRES_URL':URL,'ASTRA_EXPERIMENTAL_NATIVE_FLEET':'1','ASTRA_BUILD_DATABASE_URL':URL,
            'ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(os.urandom(32)).decode(),
            'ASTRA_MANAGED_BUILDER':'1','ASTRA_MANAGED_BUILDER_MODE':'durable','ASTRA_OTA_CA_PEM':cert,
            'ASTRA_WORKER_IMAGE':image_id,'ASTRA_APPROVED_WORKER_IMAGE':image_id,
            'ASTRA_MANAGED_AUTO_STAGE':'1','ASTRA_OTA_SIGNING_SEED':signing.private_bytes_raw().hex(),
            'ASTRA_OTA_DIR':tmp,'ASTRA_OTA_BUCKET':'','ASTRA_OTA_PUBLIC_KEY':signing.public_key().public_bytes_raw().hex()}):
            fleet=Fleet();fleet.member('alice',{'action':'sync','name':'Synthetic'})
            token=fleet.admin({'action':'enroll','device':'synthetic','farm':'workflow-alice'})['credential']
            beat={'device':'synthetic','firmware':'3.0.4','mode':'Auto','ota':True}
            fleet.heartbeat(token,beat)
            queue=durable_build.Queue(connect);worker.check_databases(queue,URL,connect_fleet=connect)
            manager=durable_build.DurableBuilds(managed_build.ManagedBuilds(),queue)
            source,ca=manager._pins();queue.heartbeat('synthetic',source,ca)
            sketch_bytes=b'// synthetic uploaded source\nvoid setup(){}\nvoid loop(){}\n'
            sketch=manager.upload_source(base64.b64encode(sketch_bytes).decode())['source_digest']
            review=manager.preview(fleet,['synthetic'],'3.0.5',sketch)['devices'][0]
            self.assertTrue(review['wifi_required']);self.assertEqual(review['revision'],0)
            entry={k:review[k] for k in ('device','revision','ping_host','ca_fingerprint')}
            with self.assertRaisesRegex(ValueError,'enter Wi-Fi'):
                manager.start_batch(fleet,'3.0.5',sketch,[entry])
            entry['wifi_override']={'ssid':'fixture','password':'test password'}
            job=manager.start_batch(fleet,'3.0.5',sketch,[entry])['jobs'][0]['job']
            def build(**kwargs):
                self.assertEqual((kwargs['token'],kwargs['ssid']),(token,'fixture'))
                self.assertEqual(base64.b64decode(kwargs['source_b64']),sketch_bytes)
                self.assertEqual(kwargs['source_sha256'],sketch)
                raw=bytearray(256);raw[:4]=(0x20007000).to_bytes(4,'little');raw[4:8]=(0x4009).to_bytes(4,'little')
                return bytes(raw)
            self.assertTrue(durable_build.run_one(queue,fleet,build,source,ca,cert))
            status=manager.status(job);self.assertEqual(status['status'],'ready')
            manager.authorize_signatures([{'job':job,'digest':status['digest']}], 'SIGN')
            with connect(URL) as db:
                db.execute("UPDATE astra_private.uno_build_jobs SET updated_at=now()-interval '10 seconds' WHERE id=%s",(job,))
            self.assertTrue(durable_build.auto_stage_one(queue,fleet,durable_build.load_auto_signer(),source,ca))
            self.assertEqual(manager.status(job)['status'],'staged')
            fleet.admin({'action':'update','kind':'OTA','devices':['synthetic'],'target':'3.0.5',
                         'digest':status['digest'],'confirm':'INSTALL'})
            offer=fleet.heartbeat(token,beat)
            self.assertEqual(hashlib.sha256(fleet.download(offer['ticket'])).hexdigest(),status['digest'])
            with self.assertRaises(PermissionError):fleet.download(offer['ticket'])


if __name__=='__main__':unittest.main()
