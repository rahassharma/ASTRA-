"""Run against an isolated PostgreSQL CI service, never against a real fleet."""
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import psycopg
import postgres_fleet
from fleet import Fleet, SCHEMA
from ota_reports import freeze_due

TEST_URL = os.getenv('ASTRA_TEST_POSTGRES_URL')


@unittest.skipUnless(TEST_URL, 'requires isolated PostgreSQL test service')
class PostgresFleetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The test service is a disposable localhost container, never Supabase.
        assert TEST_URL.startswith('postgresql://postgres:postgres@localhost:5432/')
        with psycopg.connect(TEST_URL, sslmode='disable') as pg:
            pg.execute('CREATE SCHEMA IF NOT EXISTS astra_private')
            pg.execute('''CREATE TABLE IF NOT EXISTS astra_private.fleet_image (
                singleton boolean PRIMARY KEY CHECK(singleton), image bytea NOT NULL,
                updated_at timestamptz NOT NULL DEFAULT now())''')

    def connect(self, url):
        return psycopg.connect(url, sslmode='disable', connect_timeout=5)

    def setUp(self):
        with self.connect(TEST_URL) as pg:
            pg.execute('DELETE FROM astra_private.fleet_image')
        postgres_fleet.initialize(TEST_URL, SCHEMA, connector=self.connect)
        self.enterContext(patch.dict(os.environ, {'ASTRA_FLEET_POSTGRES_URL':TEST_URL}))
        real = postgres_fleet.transaction
        self.real_transaction = real
        @contextmanager
        def injected(url, schema, freeze, write=True):
            with real(url, schema, freeze, write, connector=self.connect) as db:
                yield db
        self.enterContext(patch('postgres_fleet.transaction', injected))
        self.fleet = Fleet()

    def test_persists_across_fleet_instances_and_rolls_back(self):
        self.fleet.member('alice', {'action':'sync','name':'Test'})
        other = Fleet()
        with other.connect(False) as db:
            self.assertEqual(db.execute('SELECT name FROM farms WHERE owner=?',('alice',)).fetchone()[0],'Test')
        with self.assertRaisesRegex(ValueError, 'abort'):
            with self.fleet.connect() as db:
                db.execute("UPDATE farms SET name='bad' WHERE owner='alice'")
                raise ValueError('abort')
        with other.connect(False) as db:
            self.assertEqual(db.execute('SELECT name FROM farms WHERE owner=?',('alice',)).fetchone()[0],'Test')
        with self.assertRaisesRegex(ValueError, 'already initialized'):
            postgres_fleet.initialize(TEST_URL, SCHEMA, connector=self.connect)

    def test_concurrent_transactions_do_not_lose_updates(self):
        self.fleet.member('alice', {'action':'sync','name':'Test'})
        errors=[]
        def increment():
            try:
                for _ in range(8):
                    with Fleet().connect() as db:
                        db.execute("UPDATE farms SET updated=updated+1 WHERE owner='alice'")
            except Exception as exc:
                errors.append(exc)
        with self.fleet.connect(False) as db:
            before=db.execute("SELECT updated FROM farms WHERE owner='alice'").fetchone()[0]
        threads=[threading.Thread(target=increment) for _ in range(4)]
        for t in threads: t.start()
        for t in threads: t.join(30)
        self.assertFalse(errors)
        self.assertTrue(all(not t.is_alive() for t in threads))
        with self.fleet.connect(False) as db:
            self.assertEqual(db.execute("SELECT updated FROM farms WHERE owner='alice'").fetchone()[0],before+32)

    def test_reader_does_not_wait_for_inflight_writer_and_sees_committed_data(self):
        self.fleet.member('alice', {'action':'sync','name':'Before'})
        entered=threading.Event();release=threading.Event();errors=[]
        def writer():
            try:
                with Fleet().connect() as db:
                    db.execute("UPDATE farms SET name='After' WHERE owner='alice'")
                    entered.set()
                    if not release.wait(10):raise AssertionError('writer timed out')
            except Exception as exc:errors.append(exc)
        t=threading.Thread(target=writer);t.start()
        try:
            self.assertTrue(entered.wait(10))
            # PostgreSQL MVCC returns the last committed image, not uncommitted data.
            with Fleet().connect(False) as db:
                self.assertEqual(db.execute("SELECT name FROM farms WHERE owner='alice'").fetchone()[0],'Before')
        finally:
            release.set();t.join(15)
        self.assertFalse(t.is_alive());self.assertFalse(errors)
        with Fleet().connect(False) as db:
            self.assertEqual(db.execute("SELECT name FROM farms WHERE owner='alice'").fetchone()[0],'After')

    def test_empty_or_unavailable_never_falls_back_to_local(self):
        with self.connect(TEST_URL) as pg:
            pg.execute('DELETE FROM astra_private.fleet_image')
        with self.assertRaisesRegex(sqlite3.OperationalError, 'not initialized'):
            self.fleet.snapshot()
        with self.assertRaisesRegex(sqlite3.OperationalError, 'unavailable'):
            with self.real_transaction('invalid',SCHEMA,freeze_due,connector=lambda _: (_ for _ in ()).throw(RuntimeError('secret'))):
                pass

    def test_synthetic_thousand_board_checkins(self):
        # A correctness smoke test on a local disposable PostgreSQL service,
        # not a throughput SLA or a Render/Supabase network load test.
        import concurrent.futures
        import hashlib
        import time
        self.fleet.member('alice', {'action':'sync','name':'Load test'})
        devices=[(f'node_{i:04d}',f'synthetic-token-{i:04d}') for i in range(1000)]
        with self.fleet.connect() as db:
            db.executemany('INSERT INTO devices(id,farm,model,credential,enrolled,firmware) VALUES(?,?,?,?,?,?)',
                [(device,'workflow-alice','UNO R4 WiFi',hashlib.sha256(token.encode()).hexdigest(),1,'3.0.4')
                 for device,token in devices])
        def check_in(pair):
            device,token=pair
            return Fleet().heartbeat(token,{'device':device,'firmware':'3.0.4','mode':'Auto','ota':True})
        start=time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(check_in,devices))
        self.assertEqual(results,[{}]*1000)
        with self.fleet.connect(False) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM devices WHERE seen IS NOT NULL').fetchone()[0],1000)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM samples').fetchone()[0],1000)
        prefix='::notice::' if os.getenv('GITHUB_ACTIONS') == 'true' else ''
        print(f'{prefix}1,000 synthetic check-ins, 8 workers, local disposable PostgreSQL: {time.monotonic()-start:.1f}s',flush=True)

    def test_signed_ota_grant_survives_restart_and_is_single_use(self):
        import hashlib
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from releases import signed_message
        from test_common_ota import ota
        with tempfile.TemporaryDirectory() as directory:
            key=Ed25519PrivateKey.generate()
            env={'ASTRA_OTA_DIR':directory,
                 'ASTRA_OTA_PUBLIC_KEY':key.public_key().public_bytes_raw().hex(),
                 'ASTRA_EXPERIMENTAL_SHARED_OTA':'1', 'ASTRA_OTA_BUCKET':''}
            with patch.dict(os.environ,env):
                self.fleet.member('alice', {'action':'sync','name':'Test'})
                token=self.fleet.admin({'action':'enroll','farm':'workflow-alice','device':'one'})['credential']
                beat={'device':'one','firmware':'3.0.4','mode':'Autonomous','ota':True,'identity_ready':True}
                self.fleet.heartbeat(token,beat)
                image=ota();digest=hashlib.sha256(image).hexdigest()
                signature=key.sign(signed_message('one','UNO R4 WiFi','3.0.5',digest))
                self.fleet.upload('one','3.0.5',image,signature,shared=True)
                self.fleet.admin(dict(action='update',kind='OTA',devices=['one'],target='3.0.5',
                                      confirm='INSTALL',shared=True,digest=digest))
                offer=Fleet().heartbeat(token,beat)
                self.assertEqual(Fleet().download(offer['ticket']),image)
                with self.assertRaises(PermissionError): Fleet().download(offer['ticket'])
                self.assertEqual(Fleet().snapshot()['jobs'][0]['status'],'Received')

    def test_import_existing_file_preserves_data_and_refuses_overwrite(self):
        with self.connect(TEST_URL) as pg:
            pg.execute('DELETE FROM astra_private.fleet_image')
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'old #fleet.sqlite'
            # Explicit path only, with the PostgreSQL setting temporarily disabled.
            with patch.dict(os.environ, {'ASTRA_FLEET_POSTGRES_URL':''}):
                local=Fleet(path)
                local.member('alice', {'action':'sync','name':'Existing'})
            postgres_fleet.initialize(TEST_URL,SCHEMA,path,connector=self.connect)
        with self.fleet.connect(False) as db:
            self.assertEqual(db.execute("SELECT name FROM farms WHERE owner='alice'").fetchone()[0],'Existing')
        with self.assertRaisesRegex(ValueError, 'already initialized'):
            postgres_fleet.initialize(TEST_URL,SCHEMA,connector=self.connect)

if __name__ == '__main__': unittest.main()
