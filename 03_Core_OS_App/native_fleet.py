"""Opt-in experimental native PostgreSQL fleet adapter.

No automatic initialization or fallback. The schema must already be installed.
This is not yet approved for live deployment: retry behavior, integration with
real hosting and comprehensive multi-instance failure testing remain incomplete.
"""
from contextlib import closing, contextmanager
import sqlite3
import time
import psycopg
from postgres_fleet import open_postgres
from native_fleet_sql import Connection


class SerializationConflict(sqlite3.OperationalError):
    """PostgreSQL has definitely aborted this transaction; selected callers may retry."""


@contextmanager
def transaction(url, freeze_due, write=True):
    try:
        try:
            connection=open_postgres(url)
        except Exception:
            raise sqlite3.OperationalError('Native fleet database unavailable.') from None
        with closing(connection) as pg, pg:
            pg.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE'+('' if write else ' READ ONLY'))
            pg.execute("SET LOCAL lock_timeout = '20s'")
            pg.execute("SET LOCAL statement_timeout = '60s'")
            pg.execute('SET LOCAL search_path = astra_fleet_v1, pg_catalog')
            row=pg.execute('SELECT version FROM native_metadata WHERE version=1').fetchone()
            if not row:
                raise sqlite3.OperationalError('Native fleet database is not initialized.')
            db=Connection(pg)
            if write:
                started=int(time.time());freeze_due(db,started)
            yield db
            if write:freeze_due(db,int(time.time()),started)
    except (psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected):
        # PostgreSQL explicitly aborted the transaction. Only callers known to
        # have no external side effects may retry this particular failure.
        raise SerializationConflict('Native fleet transaction conflicted; retry.') from None
    except psycopg.Error:
        # Includes uncertain commits. Never automatically replay a
        # transaction here: the operation may have performed external effects.
        raise sqlite3.OperationalError('Native fleet database unavailable or transaction unconfirmed. Retry after checking state.') from None
