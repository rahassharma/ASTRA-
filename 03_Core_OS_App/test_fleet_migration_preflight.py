"""Offline migration inspection must fail closed and never reveal row contents."""
import contextlib
import io
import json
import os
from unittest.mock import patch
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

    def test_empty_initialization_requires_explicit_separate_confirmation(self):
        import init_postgres_fleet
        args=['init_postgres_fleet.py','--empty','--confirm','STOPPED-ALL-OLD-WRITERS']
        with patch.dict(os.environ,{'ASTRA_FLEET_POSTGRES_URL':'not-used'}), \
             patch('sys.argv',args), patch.object(init_postgres_fleet,'initialize') as initialize, \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):init_postgres_fleet.main()
            initialize.assert_not_called()
        args[-1]='CREATE-EMPTY-NEW-FLEET'
        with patch.dict(os.environ,{'ASTRA_FLEET_POSTGRES_URL':'not-used'}), \
             patch('sys.argv',args), patch.object(init_postgres_fleet,'initialize') as initialize, \
             contextlib.redirect_stdout(io.StringIO()):
            init_postgres_fleet.main()
            initialize.assert_called_once_with('not-used',init_postgres_fleet.SCHEMA,None)

    def test_import_cli_refuses_bad_backup_before_database_write(self):
        import init_postgres_fleet
        Path(str(self.path) + '-wal').touch()
        args=['init_postgres_fleet.py','--import-sqlite',str(self.path),'--confirm','STOPPED-ALL-OLD-WRITERS']
        with patch.dict(os.environ,{'ASTRA_FLEET_POSTGRES_URL':'not-used'}), \
             patch('sys.argv',args), patch.object(init_postgres_fleet,'initialize') as initialize, \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):init_postgres_fleet.main()
            initialize.assert_not_called()

    def test_import_cli_uses_only_preflighted_backup(self):
        import init_postgres_fleet
        args=['init_postgres_fleet.py','--import-sqlite',str(self.path),'--confirm','STOPPED-ALL-OLD-WRITERS']
        with patch.dict(os.environ,{'ASTRA_FLEET_POSTGRES_URL':'not-used'}), \
             patch('sys.argv',args), patch.object(init_postgres_fleet,'initialize') as initialize, \
             contextlib.redirect_stdout(io.StringIO()):
            init_postgres_fleet.main()
            initialize.assert_called_once_with('not-used',init_postgres_fleet.SCHEMA,self.path)

    def test_reports_foreign_key_errors(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO devices VALUES('private-id','missing')")
        self.assertEqual(inspect_backup(self.path)['foreign_key_errors'], 1)

if __name__ == '__main__':
    unittest.main()
