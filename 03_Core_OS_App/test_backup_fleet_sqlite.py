"""Backups include committed WAL, remain private, and never overwrite."""
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from backup_fleet_sqlite import backup

class FleetBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.source=Path(self.tmp.name)/'live.sqlite'; self.dest=Path(self.tmp.name)/'backup.sqlite'
        self.live=sqlite3.connect(self.source); self.addCleanup(self.live.close)
        self.live.execute('PRAGMA journal_mode=WAL')
        self.live.executescript('CREATE TABLE farms(id TEXT PRIMARY KEY); CREATE TABLE devices(id TEXT PRIMARY KEY); CREATE TABLE jobs(id TEXT PRIMARY KEY);')
        self.live.execute("INSERT INTO farms VALUES('private')"); self.live.commit()

    def test_consistent_backup_includes_wal_and_is_private(self):
        self.assertTrue(Path(str(self.source)+'-wal').exists())
        result=backup(self.source,self.dest)
        self.assertEqual(result['counts']['farms'],1)
        self.assertEqual(self.dest.stat().st_mode & 0o777,0o600)
        with sqlite3.connect(self.dest) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM farms').fetchone()[0],1)
        self.assertFalse(Path(str(self.dest)+'-wal').exists())

    def test_existing_destination_is_never_overwritten(self):
        self.dest.write_bytes(b'preserve')
        with self.assertRaises(ValueError):backup(self.source,self.dest)
        self.assertEqual(self.dest.read_bytes(),b'preserve')

    def test_unknown_database_and_invalid_foreign_keys_fail_without_output(self):
        other=Path(self.tmp.name)/'unrelated.sqlite'
        with sqlite3.connect(other) as db:db.execute('CREATE TABLE unrelated(id TEXT)')
        with self.assertRaises(ValueError):backup(other,self.dest)
        self.assertFalse(self.dest.exists())
        self.live.execute('CREATE TABLE child(parent TEXT REFERENCES farms(id))')
        self.live.execute("INSERT INTO child VALUES('missing')");self.live.commit()
        with self.assertRaises(ValueError):backup(self.source,self.dest)
        self.assertFalse(self.dest.exists())
        self.assertFalse(list(Path(self.tmp.name).glob('.astra-backup-*')))

    def test_dangling_symlink_is_not_replaced(self):
        self.dest.symlink_to('missing')
        with self.assertRaises(ValueError):backup(self.source,self.dest)
        self.assertTrue(self.dest.is_symlink())

if __name__=='__main__':unittest.main()
