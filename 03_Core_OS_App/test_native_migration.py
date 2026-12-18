"""Native initialization tests; only against disposable localhost PostgreSQL."""
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import psycopg
from fleet import SCHEMA
from init_native_fleet import initialize

class MigrationInventoryTests(unittest.TestCase):
    def test_sqlite_source_table_inventory_matches_import_allowlist(self):
        from native_fleet_import import check_source_tables
        with sqlite3.connect(':memory:') as db:
            db.executescript(SCHEMA)
            check_source_tables(db)
            db.execute('CREATE TABLE unexpected_sensitive_data(secret TEXT)')
            with self.assertRaisesRegex(ValueError, 'Source tables'):
                check_source_tables(db)

URL=os.getenv('ASTRA_TEST_POSTGRES_URL')

@unittest.skipUnless(URL,'requires disposable PostgreSQL test service')
class NativeMigrationTests(unittest.TestCase):
    @staticmethod
    def connect(url):return psycopg.connect(url,sslmode='disable',connect_timeout=5)
    @classmethod
    def setUpClass(cls):
        if not URL.startswith('postgresql://postgres:postgres@localhost:5432/'):
            raise RuntimeError('Only disposable localhost PostgreSQL is allowed.')
        with cls.connect(URL) as db:
            db.execute('CREATE SCHEMA IF NOT EXISTS astra_private')
            db.execute('''CREATE TABLE IF NOT EXISTS astra_private.fleet_image
                (singleton boolean PRIMARY KEY,image bytea NOT NULL,updated_at timestamptz DEFAULT now())''')
    def setUp(self):
        with self.connect(URL) as db:
            db.execute('DROP SCHEMA IF EXISTS astra_fleet_v1 CASCADE')
            db.execute('DELETE FROM astra_private.fleet_image')
    def tearDown(self):
        with self.connect(URL) as db:
            db.execute('DROP SCHEMA IF EXISTS astra_fleet_v1 CASCADE')
            db.execute('DELETE FROM astra_private.fleet_image')

    def test_empty_is_explicit_and_refuses_overwrite(self):
        initialize(URL,'empty',connector=self.connect)
        with self.connect(URL) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM astra_fleet_v1.devices').fetchone()[0],0)
        with self.assertRaisesRegex(ValueError,'already exists'):
            initialize(URL,'empty',connector=self.connect)

    def test_sqlite_snapshot_includes_committed_wal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'fleet.sqlite'
            with sqlite3.connect(path) as db:
                db.execute('PRAGMA journal_mode=WAL');db.executescript(SCHEMA)
                db.execute("INSERT INTO farms(id,owner,name) VALUES('farm','owner','name')");db.commit()
                self.assertTrue(Path(str(path)+'-wal').exists())
                initialize(URL,'sqlite',path,connector=self.connect)
            with self.connect(URL) as pg:
                self.assertEqual(pg.execute('SELECT name FROM astra_fleet_v1.farms WHERE id=%s',('farm',)).fetchone()[0],'name')

    def test_import_existing_postgresql_image(self):
        with sqlite3.connect(':memory:') as db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO farms(id,owner,name) VALUES('old','owner','existing')");db.commit()
            image=db.serialize()
        with self.connect(URL) as pg:
            pg.execute('INSERT INTO astra_private.fleet_image(singleton,image) VALUES(true,%s)',(image,))
        initialize(URL,'image',connector=self.connect)
        with self.connect(URL) as pg:
            self.assertEqual(pg.execute("SELECT name FROM astra_fleet_v1.farms WHERE id='old'").fetchone()[0],'existing')
            self.assertTrue(pg.execute('SELECT image FROM astra_private.fleet_image').fetchone()[0])

    def test_bad_source_leaves_no_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'other.sqlite'
            with sqlite3.connect(path) as db:db.execute('CREATE TABLE unrelated(x)')
            with self.assertRaises(ValueError):initialize(URL,'sqlite',path,connector=self.connect)
        with self.connect(URL) as pg:
            self.assertIsNone(pg.execute("SELECT to_regnamespace('astra_fleet_v1')").fetchone()[0])
        with self.assertRaises(ValueError):initialize(URL,'image',connector=self.connect)
        with self.connect(URL) as pg:
            self.assertIsNone(pg.execute("SELECT to_regnamespace('astra_fleet_v1')").fetchone()[0])

    def test_two_initializers_cannot_both_succeed(self):
        start=threading.Barrier(2);results=[]
        def run():
            try:start.wait(5);initialize(URL,'empty',connector=self.connect);results.append('success')
            except (ValueError,psycopg.Error):results.append('refused')
        threads=[threading.Thread(target=run) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(20)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(sorted(results),['refused','success'])

if __name__=='__main__':unittest.main()
