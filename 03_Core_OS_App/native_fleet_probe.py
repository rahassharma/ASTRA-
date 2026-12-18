"""Local-test-only SQL compatibility probe, NOT a production storage adapter.

This deliberately does not wire Fleet to native storage. It is used to discover
SQL and behavior gaps against a disposable PostgreSQL service. It provides no
production concurrency, migration, privilege, retry, or error-handling contract.
"""
from contextlib import closing, contextmanager
from urllib.parse import urlsplit
import psycopg


# Share the compatibility layer with the opt-in native implementation.
from native_fleet_sql import sql_parameters, Row, Cursor, Connection


@contextmanager
def transaction(url,freeze_due,write=True):
    if urlsplit(url).hostname != 'localhost':raise ValueError('Local test database required.')
    with closing(psycopg.connect(url,sslmode='disable',connect_timeout=5)) as pg, pg:
        # Fail conflicting mutations rather than replaying an uncertain OTA.
        # Application-level retries and side effects remain unimplemented.
        pg.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
        pg.execute('SET LOCAL search_path = astra_fleet_v1, pg_catalog')
        # This probe is deliberately not safe for production writes.
        db=Connection(pg)
        if write:
            import time
            started=int(time.time());freeze_due(db,started)
        yield db
        if write:freeze_due(db,int(time.time()),started)
