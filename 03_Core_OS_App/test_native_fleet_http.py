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
        # One SQLite-specific test assumes each new Fleet(path) creates a fresh
        # database; the native adapter intentionally shares its database. The
        # parallel ticket race has a dedicated native transactional test.
        excluded={'test_core_design_preview_is_separate_from_original',
                  'test_core_auth_when_full_registry_sync_fails',
                  'test_parallel_downloads_consume_ticket_at_most_once'}
        cases=tuple(name for name in dir(LiveTests) if name.startswith('test_') and name not in excluded)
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

    def test_managed_build_credential_report_and_push_contracts(self):
        import psycopg
        from contextlib import contextmanager
        from unittest.mock import patch
        from fleet import Fleet
        from ota_reports import freeze_due
        from native_fleet_probe import transaction
        from native_fleet_import import TABLES
        from test_managed_build import ManagedBuildTests
        from test_ota_reports import ReportTests
        from test_push_notifications import PushTests
        from test_credential_sync import CredentialSyncTests, FirebaseCredentialSyncTests
        @contextmanager
        def connect(instance,write=True):
            with transaction(URL,freeze_due,write) as db:yield db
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
                        with patch.object(Fleet,'connect',connect),patch.dict(os.environ,{'ASTRA_FLEET_POSTGRES_URL':URL}):
                            fixture.setUp()
                            getattr(fixture,case)()
                    finally:
                        fixture.doCleanups()


if __name__=='__main__':unittest.main()
