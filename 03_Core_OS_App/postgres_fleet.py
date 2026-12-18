"""Experimental transactional fleet storage in PostgreSQL.

A single locked row stores a SQLite database image. This preserves the existing
SQLite transaction semantics across process restarts without asynchronous backups.
It is deliberately coarse-grained, NOT a scalable replacement for native tables.
All instances must use this same row; never run a local and remote writer together.
"""
from contextlib import contextmanager
import sqlite3
from pathlib import Path
import time

MAX_IMAGE_BYTES = 64 * 1024 * 1024


def open_postgres(url):
    # Verify the server certificate even when the URL says otherwise.
    import psycopg
    return psycopg.connect(url, sslmode='verify-full', connect_timeout=10)


@contextmanager
def transaction(url, schema, freeze_due, write=True, connector=open_postgres):
    """Serialize writers; readers use the latest committed image without a lock.

    Failed/unavailable PostgreSQL transactions never fall back to local storage.
    Application exceptions remain intact; database connection errors are exposed
    only as a sanitized sqlite3 error for existing HTTP error handling.
    """
    try:
        pg = connector(url)
    except Exception:
        raise sqlite3.OperationalError('Fleet database unavailable.') from None
    db = None
    try:
        try:
            cursor = pg.cursor()
            cursor.execute("SET LOCAL lock_timeout = '20s'")
            cursor.execute("SET LOCAL statement_timeout = '60s'")
            query = "SELECT image FROM astra_private.fleet_image WHERE singleton = true"
            cursor.execute(query + (" FOR UPDATE" if write else ""))
            row = cursor.fetchone()
        except Exception:
            raise sqlite3.OperationalError('Fleet database unavailable.') from None
        if not row or not row[0]:
            raise sqlite3.OperationalError('Fleet database is not initialized.')
        image = bytes(row[0])
        if len(image) > MAX_IMAGE_BYTES:
            raise sqlite3.OperationalError('Fleet database exceeds configured limit.')
        db = sqlite3.connect(':memory:')
        db.deserialize(image)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(schema)
        baseline = db.total_changes
        with db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            started = int(time.time()) if write else None
            if write:
                freeze_due(db, started)
            yield db
            if write:
                freeze_due(db, int(time.time()), started)
        if write and db.total_changes != baseline:
            image = db.serialize()
            if len(image) > MAX_IMAGE_BYTES:
                raise sqlite3.OperationalError('Fleet database exceeds configured limit.')
            try:
                cursor.execute('UPDATE astra_private.fleet_image SET image=%s, updated_at=now() WHERE singleton=true', (image,))
                if cursor.rowcount != 1:
                    raise RuntimeError('missing fleet image')
            except Exception:
                raise sqlite3.OperationalError('Fleet database unavailable.') from None
        try:
            pg.commit()
        except Exception:
            # Commit may have succeeded despite a lost response. Do not retry a
            # mutation here: the caller must reconcile with the durable state.
            raise sqlite3.OperationalError('Fleet database commit could not be confirmed.') from None
    finally:
        if db is not None:
            db.close()
        pg.close()  # psycopg rolls back any uncommitted PostgreSQL transaction


def initialize(url, schema, source=None, connector=open_postgres):
    """One-time import of an offline SQLite database, or explicitly empty state.

    INSERT only: never overwrites an existing fleet. Stop all old writers first.
    """
    if source:
        source_db = sqlite3.connect(Path(source).resolve().as_uri() + '?mode=ro', uri=True)
        db = sqlite3.connect(':memory:')
        try:
            if source_db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('Source database integrity check failed.')
            source_db.backup(db)
        finally:
            source_db.close()
    else:
        db = sqlite3.connect(':memory:')
    try:
        db.executescript(schema)
        image = db.serialize()
        if len(image) > MAX_IMAGE_BYTES:
            raise ValueError('Fleet database exceeds configured limit.')
    finally:
        db.close()
    pg = connector(url)
    try:
        cur = pg.cursor()
        cur.execute('INSERT INTO astra_private.fleet_image(singleton,image) VALUES(true,%s) ON CONFLICT DO NOTHING', (image,))
        if cur.rowcount != 1:
            raise ValueError('Fleet database is already initialized; refusing to overwrite.')
        pg.commit()
    finally:
        pg.close()
