"""Experimental importer must reject non-test destinations before connecting."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fleet import SCHEMA
from native_fleet_import import import_test_backup, row_fingerprint

class NativeImportSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'fleet.sqlite'
        with sqlite3.connect(self.path) as db:db.executescript(SCHEMA)

    def test_row_fingerprint_is_order_independent_but_type_sensitive(self):
        rows=[('a',1,b'bytes',None,1.5),('b',2,memoryview(b'other'),None,0.0)]
        self.assertEqual(row_fingerprint(rows),row_fingerprint(reversed(rows)))
        self.assertNotEqual(row_fingerprint(rows),row_fingerprint(rows[:1]))
        self.assertNotEqual(row_fingerprint([(1,)]),row_fingerprint([('1',)]))
        self.assertEqual(row_fingerprint([(-0.0,)]),row_fingerprint([(0.0,)]))
        with self.assertRaises(ValueError):row_fingerprint([(float('inf'),)])

    def test_remote_destinations_never_connect(self):
        for url in ('postgresql://example.com/fleet','postgresql://127.0.0.1/fleet',
                    'postgresql://localhost.evil.example/fleet','postgresql://localhost',
                    'file:///tmp/postgres'):
            with self.subTest(url=url),patch('native_fleet_import.psycopg.connect') as connect:
                with self.assertRaises(ValueError):import_test_backup(self.path,url)
                connect.assert_not_called()

    def test_unknown_tables_and_missing_tables_never_connect(self):
        with sqlite3.connect(self.path) as db:db.execute('CREATE TABLE unexpected(private TEXT)')
        with patch('native_fleet_import.psycopg.connect') as connect:
            with self.assertRaisesRegex(ValueError,'tables'):import_test_backup(self.path,'postgresql://localhost/test')
            connect.assert_not_called()

    def test_foreign_key_failures_never_connect(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO devices(id,farm,model,enrolled) VALUES('dev','missing','UNO',1)")
        with patch('native_fleet_import.psycopg.connect') as connect:
            with self.assertRaisesRegex(ValueError,'foreign key'):import_test_backup(self.path,'postgresql://localhost/test')
            connect.assert_not_called()

if __name__=='__main__':unittest.main()
