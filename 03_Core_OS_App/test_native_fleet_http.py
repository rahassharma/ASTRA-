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
        from contextlib import contextmanager
        from unittest.mock import patch
        from fleet import Fleet
        from ota_reports import freeze_due
        from native_fleet_probe import transaction
        from native_fleet_import import TABLES
        from test_live import LiveTests
        @contextmanager
        def connect(instance,write=True):
            with transaction(URL,freeze_due,write) as db:yield db
        cases=('test_existing_database_restart_does_not_reoffer',
               'test_short_ota_route_uses_same_one_time_grant',
               'test_core_session_and_engine_isolation','test_owner_visibility',
               'test_upload_then_confirm','test_ota_verified_receipt_is_not_application_or_telemetry',
               'test_failed_partial_transfer','test_device_failure_details',
               'test_untrusted_stage_is_not_logged','test_signed_delivery',
               'test_tamper_and_revoke','test_duplicate_version_upload_and_queue',
               'test_version_not_confirmed')
        for case in cases:
            with self.subTest(case=case):
                with psycopg.connect(URL,sslmode='disable') as db:
                    db.execute('TRUNCATE '+','.join('astra_fleet_v1.'+t for t in TABLES)+' RESTART IDENTITY CASCADE')
                fixture=LiveTests(methodName=case)
                try:
                    with patch.object(Fleet,'connect',connect),patch.dict(os.environ,{'ASTRA_FLEET_POSTGRES_URL':URL}):
                        fixture.setUp()
                        getattr(fixture,case)()
                finally:
                    fixture.doCleanups()

if __name__=='__main__':unittest.main()
