"""Native mode is explicit and never silently falls back to a local fleet."""
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from fleet import Fleet

class NativeFleetModeTests(unittest.TestCase):
    def test_missing_url_or_invalid_opt_in_never_creates_local_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'must-not-exist.sqlite'
            for native,url in (('1',''),('unexpected','db-url')):
                with self.subTest(native=native),patch.dict(os.environ,{
                    'ASTRA_EXPERIMENTAL_NATIVE_FLEET':native,'ASTRA_FLEET_POSTGRES_URL':url}):
                    with self.assertRaisesRegex(sqlite3.OperationalError,'not configured'):
                        with Fleet(path).connect():pass
                    self.assertFalse(path.exists())

    def test_heartbeat_retries_only_confirmed_rollbacks(self):
        from native_fleet import SerializationConflict
        fleet=Fleet()
        payload={'device':'synthetic'}
        with patch.dict(os.environ,{'ASTRA_EXPERIMENTAL_NATIVE_FLEET':'1'}), \
             patch.object(fleet,'_heartbeat_transaction',side_effect=[SerializationConflict(),SerializationConflict(),{}]) as perform, \
             patch('fleet.time.sleep') as pause:
            self.assertEqual(fleet.heartbeat('test-token',payload),{})
            self.assertEqual(perform.call_count,3);self.assertEqual(pause.call_count,2)
        with patch.dict(os.environ,{'ASTRA_EXPERIMENTAL_NATIVE_FLEET':'1'}), \
             patch.object(fleet,'_heartbeat_transaction',side_effect=sqlite3.OperationalError('unknown commit')) as perform, \
             patch('fleet.time.sleep') as pause:
            with self.assertRaisesRegex(sqlite3.OperationalError,'unknown commit'):fleet.heartbeat('test-token',payload)
            self.assertEqual(perform.call_count,1);pause.assert_not_called()

    def test_connection_failure_is_sanitized_and_never_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'must-not-exist.sqlite'
            with patch.dict(os.environ,{'ASTRA_EXPERIMENTAL_NATIVE_FLEET':'1','ASTRA_FLEET_POSTGRES_URL':'private'}), \
                 patch('native_fleet.open_postgres',side_effect=RuntimeError('secret detail')):
                with self.assertRaises(sqlite3.OperationalError) as error:
                    with Fleet(path).connect():pass
                self.assertNotIn('secret',str(error.exception));self.assertFalse(path.exists())

if __name__=='__main__':unittest.main()
