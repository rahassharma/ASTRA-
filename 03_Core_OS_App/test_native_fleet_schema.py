"""Native schema experiments: strictly disposable localhost PostgreSQL only."""
import os
from pathlib import Path
import sqlite3
import threading
import unittest
import psycopg
from fleet import SCHEMA
from native_fleet_import import ROWID_TABLES

URL=os.getenv('ASTRA_TEST_POSTGRES_URL')

@unittest.skipUnless(URL,'requires isolated PostgreSQL test service')
class NativeSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not URL.startswith('postgresql://postgres:postgres@localhost:5432/'):
            raise RuntimeError('Native schema tests require the disposable localhost database.')
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute('DROP SCHEMA IF EXISTS astra_fleet_v1 CASCADE')
            db.execute(Path(__file__).with_name('native_fleet_schema.sql').read_text())

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute('DROP SCHEMA IF EXISTS astra_fleet_v1 CASCADE')

    def test_matches_current_sqlite_tables_and_columns(self):
        with sqlite3.connect(':memory:') as sqlite:
            sqlite.executescript(SCHEMA)
            tables=[r[0] for r in sqlite.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            with psycopg.connect(URL,sslmode='disable') as pg:
                actual={r[0] for r in pg.execute("SELECT tablename FROM pg_tables WHERE schemaname='astra_fleet_v1'")}
                self.assertEqual(set(tables),actual)
                for name in tables:
                    columns=[r[1] for r in sqlite.execute('PRAGMA table_info("'+name+'")')]
                    pgcolumns=[r[0] for r in pg.execute("""SELECT column_name FROM information_schema.columns
                        WHERE table_schema='astra_fleet_v1' AND table_name=%s ORDER BY ordinal_position""",(name,))]
                    if name in ROWID_TABLES:columns.append('rowid')
                    self.assertEqual(columns,pgcolumns,name)

    def test_foreign_keys_identity_and_revocation_purge(self):
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute('SET LOCAL search_path = astra_fleet_v1, pg_catalog')
            db.execute("INSERT INTO farms(id,owner,name) VALUES('farm','owner','farm')")
            db.execute("INSERT INTO devices(id,farm,model,enrolled) VALUES('device','farm','UNO R4 WiFi',1)")
            db.execute("INSERT INTO wifi_credential_vault VALUES('device',1,%s,%s)",(b'nonce',b'ciphertext'))
            db.execute("INSERT INTO device_token_vault VALUES('device',%s,%s)",(b'nonce',b'ciphertext'))
            db.execute("INSERT INTO support(id) VALUES('ticket')")
            a=db.execute("INSERT INTO ticket_events(ticket) VALUES('ticket') RETURNING seq").fetchone()[0]
            b=db.execute("INSERT INTO ticket_events(ticket) VALUES('ticket') RETURNING seq").fetchone()[0]
            self.assertGreater(b,a)
            db.execute("UPDATE devices SET revoked=1 WHERE id='device'")
            self.assertEqual(db.execute('SELECT COUNT(*) FROM wifi_credential_vault').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM device_token_vault').fetchone()[0],0)
            db.rollback()

    def test_thousand_synthetic_devices_with_parallel_updates(self):
        # Checks row-level correctness on disposable local PG, not capacity/SLA.
        import concurrent.futures
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute("INSERT INTO astra_fleet_v1.farms(id,owner,name) VALUES('load','owner','test')")
            with db.cursor() as cur:
                cur.executemany("INSERT INTO astra_fleet_v1.devices(id,farm,model,enrolled) VALUES(%s,'load','UNO',1)",
                                [(f'load-{i:04}',) for i in range(1000)])
        def update(group):
            with psycopg.connect(URL,sslmode='disable') as db:
                for i in group:
                    db.execute('UPDATE astra_fleet_v1.devices SET seen=1 WHERE id=%s',(f'load-{i:04}',))
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(update,[range(i,1000,8) for i in range(8)]))
        with psycopg.connect(URL,sslmode='disable') as db:
            self.assertEqual(db.execute("SELECT count(*) FROM astra_fleet_v1.devices WHERE farm='load' AND seen=1").fetchone()[0],1000)
            db.execute("DELETE FROM astra_fleet_v1.devices WHERE farm='load'")
            db.execute("DELETE FROM astra_fleet_v1.farms WHERE id='load'")

    def test_sequential_heartbeat_through_native_compatibility_probe(self):
        # Probe only: this does not establish concurrent OTA safety or wire the app.
        import hashlib
        from contextlib import contextmanager
        from unittest.mock import patch
        from fleet import Fleet
        from ota_reports import freeze_due
        from native_fleet_probe import transaction
        @contextmanager
        def connect(instance,write=True):
            with transaction(URL,freeze_due,write) as db:yield db
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute("INSERT INTO astra_fleet_v1.farms(id,owner,name) VALUES('probe','owner','test')")
            db.execute("INSERT INTO astra_fleet_v1.devices(id,farm,model,enrolled,credential) VALUES(%s,'probe','UNO',1,%s)",
                       ('probe-board',hashlib.sha256(b'probe-token').hexdigest()))
        try:
            with patch.object(Fleet,'connect',connect):
                result=Fleet().heartbeat('probe-token',{'device':'probe-board','firmware':'3.0.4','mode':'Auto','ota':True})
                self.assertEqual(result,{})
                with self.assertRaises(PermissionError):
                    Fleet().heartbeat('wrong',{'device':'probe-board','firmware':'3.0.4','mode':'Auto','ota':True})
            with psycopg.connect(URL,sslmode='disable') as db:
                self.assertEqual(db.execute("SELECT count(*) FROM astra_fleet_v1.samples WHERE device='probe-board'").fetchone()[0],1)
        finally:
            with psycopg.connect(URL,sslmode='disable') as db:
                db.execute("DELETE FROM astra_fleet_v1.samples WHERE device='probe-board'")
                db.execute("DELETE FROM astra_fleet_v1.devices WHERE id='probe-board'")
                db.execute("DELETE FROM astra_fleet_v1.farms WHERE id='probe'")

    def test_existing_fleet_contracts_via_native_probe(self):
        # Reuse selected application contracts, with a fresh isolated schema for
        # each case. This is not a replacement for the full production suite.
        from contextlib import contextmanager
        from unittest.mock import patch
        from fleet import Fleet
        from ota_reports import freeze_due
        from native_fleet_probe import transaction
        from native_fleet_import import TABLES
        from test_fleet import FleetTests
        @contextmanager
        def connect(instance,write=True):
            with transaction(URL,freeze_due,write) as db:yield db
        cases=tuple(name for name in dir(FleetTests) if name.startswith('test_')
                    and name != 'test_no_temporary_render_enrollment')
        for case in cases:
            with self.subTest(case=case):
                with psycopg.connect(URL,sslmode='disable') as db:
                    db.execute('TRUNCATE '+','.join('astra_fleet_v1.'+t for t in TABLES)+' RESTART IDENTITY CASCADE')
                fixture=FleetTests(methodName=case)
                try:
                    with patch.object(Fleet,'connect',connect),patch.dict(os.environ,{'ASTRA_FLEET_POSTGRES_URL':URL}):
                        fixture.setUp()
                        getattr(fixture,case)()
                finally:
                    fixture.doCleanups()
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute('TRUNCATE '+','.join('astra_fleet_v1.'+t for t in TABLES)+' RESTART IDENTITY CASCADE')

    def test_concurrent_synthetic_heartbeats_through_native_probe(self):
        # Preliminary correctness probe, not production throughput or an SLA.
        import concurrent.futures
        import hashlib
        import time
        from contextlib import contextmanager
        from unittest.mock import patch
        from fleet import Fleet
        from ota_reports import freeze_due
        from native_fleet_probe import transaction
        @contextmanager
        def connect(instance,write=True):
            with transaction(URL,freeze_due,write) as db:yield db
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute("INSERT INTO astra_fleet_v1.farms(id,owner,name) VALUES('beat-load','owner','test')")
            with db.cursor() as cur:
                cur.executemany("INSERT INTO astra_fleet_v1.devices(id,farm,model,enrolled,credential) VALUES(%s,'beat-load','UNO',1,%s)",
                    [(f'beat-{i:04}',hashlib.sha256(f'token-{i}'.encode()).hexdigest()) for i in range(1000)])
        retry_lock=threading.Lock();retries=[0]
        def beat(i):
            for attempt in range(24):
                try:return Fleet().heartbeat(f'token-{i}',{'device':f'beat-{i:04}','firmware':'3.0.4','mode':'Auto','ota':True})
                except psycopg.errors.SerializationFailure:
                    with retry_lock:retries[0]+=1
                    if attempt==23:raise
                    time.sleep(.005*(attempt+1))
        started=time.monotonic()
        try:
            # Retrying an entire synthetic heartbeat is a test-harness strategy,
            # not an implemented application retry policy.
            with patch.object(Fleet,'connect',connect),concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(list(pool.map(beat,range(1000))),[{}]*1000)
            with psycopg.connect(URL,sslmode='disable') as db:
                self.assertEqual(db.execute("SELECT count(*) FROM astra_fleet_v1.samples WHERE device LIKE 'beat-%'").fetchone()[0],1000)
            print(f'Native probe: 1,000 synthetic heartbeats, 8 workers, {retries[0]} transaction retries, {time.monotonic()-started:.1f}s (local CI only)',flush=True)
        finally:
            with psycopg.connect(URL,sslmode='disable') as db:
                db.execute("DELETE FROM astra_fleet_v1.samples WHERE device LIKE 'beat-%'")
                db.execute("DELETE FROM astra_fleet_v1.devices WHERE farm='beat-load'")
                db.execute("DELETE FROM astra_fleet_v1.farms WHERE id='beat-load'")

    def test_sequential_signed_ota_through_native_compatibility_probe(self):
        # Synthetic images only; sequential probe does not prove concurrency safety.
        import hashlib
        import tempfile
        from contextlib import contextmanager
        from unittest.mock import patch
        from fleet import Fleet
        from ota_reports import freeze_due
        from native_fleet_probe import transaction
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from releases import signed_message
        from test_common_ota import ota
        @contextmanager
        def connect(instance,write=True):
            with transaction(URL,freeze_due,write) as db:yield db
        token='ota-probe-token';device='ota-probe-board'
        key=Ed25519PrivateKey.generate()
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute("INSERT INTO astra_fleet_v1.farms(id,owner,name) VALUES('ota-probe','owner','test')")
            db.execute("INSERT INTO astra_fleet_v1.devices(id,farm,model,enrolled,credential) VALUES(%s,'ota-probe','UNO R4 WiFi',1,%s)",
                       (device,hashlib.sha256(token.encode()).hexdigest()))
        try:
            with tempfile.TemporaryDirectory() as tmp, patch.object(Fleet,'connect',connect), patch.dict(os.environ,{
                'ASTRA_OTA_DIR':tmp,'ASTRA_OTA_BUCKET':'','ASTRA_OTA_PUBLIC_KEY':key.public_key().public_bytes_raw().hex(),
                'ASTRA_REQUIRE_RELEASE_REGISTRY':'1'}):
                fleet=Fleet();beat={'device':device,'firmware':'3.0.4','mode':'Auto','ota':True}
                self.assertEqual(fleet.heartbeat(token,beat),{})
                image=ota(False);digest=hashlib.sha256(image).hexdigest()
                signature=key.sign(signed_message(device,'UNO R4 WiFi','3.0.5',digest))
                fleet.upload(device,'3.0.5',image,signature)
                fleet.admin({'action':'update','kind':'OTA','devices':[device],
                             'target':'3.0.5','digest':digest,'confirm':'INSTALL'})
                offer=fleet.heartbeat(token,beat)
                # Force two readers past the initial ticket lookup concurrently.
                # Serializable transactions must never return the image twice.
                import fleet as fleet_module
                import concurrent.futures
                original=fleet_module.verified_release;barrier=threading.Barrier(2)
                def synchronize(*args):
                    value=original(*args);barrier.wait(timeout=10);return value
                def download():
                    try:return fleet.download(offer['ticket'])
                    except (PermissionError,psycopg.errors.SerializationFailure):return None
                with patch('fleet.verified_release',side_effect=synchronize):
                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        downloads=list(pool.map(lambda _:download(),range(2)))
                self.assertEqual(downloads.count(image),1)
                self.assertEqual(downloads.count(None),1)
                with self.assertRaises(PermissionError):fleet.download(offer['ticket'])
        finally:
            # Isolated test schema is discarded by tearDownClass; explicit cleanup
            # here allows later importer tests to require an empty destination.
            with psycopg.connect(URL,sslmode='disable') as db:
                db.execute('TRUNCATE '+','.join('astra_fleet_v1.'+t for t in __import__('native_fleet_import').TABLES)+' RESTART IDENTITY CASCADE')

    def test_import_verification_mismatch_rolls_back(self):
        import tempfile
        from unittest.mock import patch
        import native_fleet_import as importer
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'offline.sqlite'
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA)
                db.execute("INSERT INTO farms(id,owner,name) VALUES('private','owner','name')")
            original=importer.row_fingerprint;calls=[]
            def mismatch(rows):
                value=original(rows);calls.append(1)
                return (value[0]+1,*value[1:]) if len(calls)==2 else value
            with patch.object(importer,'row_fingerprint',side_effect=mismatch):
                with self.assertRaisesRegex(ValueError,'verification failed'):
                    importer.import_test_backup(path,URL)
            with psycopg.connect(URL,sslmode='disable') as db:
                self.assertEqual(db.execute('SELECT count(*) FROM astra_fleet_v1.farms').fetchone()[0],0)

    def test_sqlite_import_preserves_data_and_refuses_populated_target(self):
        import tempfile
        from native_fleet_import import import_test_backup
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'offline.sqlite'
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA)
                db.execute("INSERT INTO farms(id,owner,name,area) VALUES('imported','owner','α',12.5)")
                db.execute("INSERT INTO devices(id,farm,model,enrolled) VALUES('board','imported','UNO',1)")
                db.execute("INSERT INTO wifi_credential_vault VALUES('board',1,?,?)",(b'nonce',b'\x00ciphertext'))
                db.execute("INSERT INTO support(rowid,id) VALUES(37,'import-ticket')")
                db.execute("INSERT INTO ticket_events(seq,ticket) VALUES(42,'import-ticket')")
            import_test_backup(path,URL)
            with psycopg.connect(URL,sslmode='disable') as db:
                self.assertEqual(db.execute("SELECT id FROM astra_fleet_v1.devices WHERE id='board'").fetchone()[0],'board')
                self.assertEqual(db.execute("SELECT ciphertext FROM astra_fleet_v1.wifi_credential_vault WHERE device='board'").fetchone()[0],b'\x00ciphertext')
                self.assertEqual(db.execute("SELECT rowid FROM astra_fleet_v1.support WHERE id='import-ticket'").fetchone()[0],37)
                self.assertGreater(db.execute("INSERT INTO astra_fleet_v1.support(id) VALUES('later-ticket') RETURNING rowid").fetchone()[0],37)
                seq=db.execute("INSERT INTO astra_fleet_v1.ticket_events(ticket) VALUES('import-ticket') RETURNING seq").fetchone()[0]
                self.assertGreater(seq,42)
            with self.assertRaisesRegex(ValueError,'not empty'):import_test_backup(path,URL)
            with psycopg.connect(URL,sslmode='disable') as db:
                db.execute("DELETE FROM astra_fleet_v1.ticket_events WHERE ticket='import-ticket'")
                db.execute("DELETE FROM astra_fleet_v1.support WHERE id IN ('import-ticket','later-ticket')")
                db.execute("DELETE FROM astra_fleet_v1.wifi_credential_vault WHERE device='board'")
                db.execute("DELETE FROM astra_fleet_v1.devices WHERE id='board'")
                db.execute("DELETE FROM astra_fleet_v1.farms WHERE id='imported'")
            with self.assertRaisesRegex(ValueError,'localhost'):import_test_backup(path,'postgresql://example.com/db')

    def test_distinct_device_rows_allow_concurrent_writes(self):
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute("INSERT INTO astra_fleet_v1.farms(id,owner,name) VALUES('concurrent','owner','farm')")
            db.execute("INSERT INTO astra_fleet_v1.devices(id,farm,model,enrolled) VALUES('a','concurrent','x',1),('b','concurrent','x',1)")
        first_locked=threading.Event();second_done=threading.Event();release=threading.Event();errors=[]
        def first():
            try:
                with psycopg.connect(URL,sslmode='disable') as db:
                    db.execute("UPDATE astra_fleet_v1.devices SET seen=1 WHERE id='a'")
                    first_locked.set()
                    if not release.wait(8): raise RuntimeError('timeout')
            except Exception as exc:errors.append(exc)
        t=threading.Thread(target=first);t.start()
        try:
            self.assertTrue(first_locked.wait(5))
            with psycopg.connect(URL,sslmode='disable') as db:
                db.execute("SET LOCAL lock_timeout='2s'")
                db.execute("UPDATE astra_fleet_v1.devices SET seen=1 WHERE id='b'")
                second_done.set()
            self.assertTrue(second_done.is_set())
        finally:
            release.set();t.join(10)
        self.assertFalse(t.is_alive());self.assertFalse(errors)
        with psycopg.connect(URL,sslmode='disable') as db:
            db.execute("DELETE FROM astra_fleet_v1.devices WHERE farm='concurrent'")
            db.execute("DELETE FROM astra_fleet_v1.farms WHERE id='concurrent'")

if __name__=='__main__':unittest.main()
