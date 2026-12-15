"""Offline migration inspection must fail closed and never reveal row contents."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from fleet_migration_preflight import inspect_backup


class FleetMigrationPreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'fleet.sqlite'
        with sqlite3.connect(self.path) as db:
            db.executescript('''CREATE TABLE farms(id TEXT PRIMARY KEY);
                CREATE TABLE devices(id TEXT PRIMARY KEY, farm TEXT REFERENCES farms(id));
                CREATE TABLE jobs(id TEXT PRIMARY KEY);
                INSERT INTO farms VALUES('private-farm-name');''')

    def test_read_only_counts_without_disclosing_rows(self):
        before = self.path.read_bytes()
        result = inspect_backup(self.path)
        self.assertEqual(result['counts']['farms'], 1)
        self.assertNotIn('private-farm-name', json.dumps(result))
        self.assertFalse(result['cutover_approved'])
        self.assertEqual(self.path.read_bytes(), before)

    def test_rejects_sidecars_and_unknown_database(self):
        Path(str(self.path) + '-wal').touch()
        with self.assertRaisesRegex(ValueError, 'WAL'):
            inspect_backup(self.path)
        other = Path(self.tmp.name) / 'other.sqlite'
        with sqlite3.connect(other) as db:
            db.execute('CREATE TABLE unrelated(id INTEGER)')
        with self.assertRaisesRegex(ValueError, 'essential'):
            inspect_backup(other)

    def test_reports_foreign_key_errors(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO devices VALUES('private-id','missing')")
        self.assertEqual(inspect_backup(self.path)['foreign_key_errors'], 1)

if __name__ == '__main__':
    unittest.main()
