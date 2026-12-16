"""Initialize native PostgreSQL fleet storage from an existing fleet or empty.

Stop all old writers before migration. A SQLite source is copied into memory via
SQLite's backup API (including committed WAL), not written to a backup file.
Old and new backends must never accept writes simultaneously. No existing native
schema is overwritten. This is experimental; test on disposable data first.
"""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3

from fleet import SCHEMA
from native_fleet_import import copy_into_empty_native
from postgres_fleet import open_postgres, MAX_IMAGE_BYTES


def prepare_source(db, require_existing):
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise ValueError('SQLite integrity check failed.')
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if require_existing and not {'farms','devices','jobs'}.issubset(tables):
        raise ValueError('Source is not an existing fleet.')
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Source contains invalid references.')
    # Upgrade older schemas in this private memory snapshot only.
    db.executescript(SCHEMA)
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Upgraded source contains invalid references.')


def initialize(url, mode, source=None, connector=open_postgres):
    if mode not in ('sqlite','image','empty'):
        raise ValueError('Unknown source mode.')
    if mode=='sqlite' and not source:
        raise ValueError('A SQLite source is required.')
    with closing(sqlite3.connect(':memory:')) as snapshot:
        if mode=='sqlite':
            path=Path(source).resolve(strict=True)
            if not path.is_file():raise ValueError('SQLite source is not a file.')
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=10)) as existing:
                existing.backup(snapshot,pages=256,sleep=0.1)
            prepare_source(snapshot,True)
        elif mode=='empty':
            prepare_source(snapshot,False)
        with closing(connector(url)) as pg, pg:
            pg.execute("SET LOCAL lock_timeout = '20s'")
            pg.execute("SET LOCAL statement_timeout = '600s'")
            if pg.execute("SELECT to_regnamespace('astra_fleet_v1')").fetchone()[0] is not None:
                raise ValueError('Native fleet schema already exists; refusing to overwrite.')
            if mode=='image':
                row=pg.execute('SELECT image FROM astra_private.fleet_image WHERE singleton=true FOR UPDATE').fetchone()
                if not row or not row[0] or len(row[0])>MAX_IMAGE_BYTES:
                    raise ValueError('Existing fleet image is uninitialized or too large.')
                snapshot.deserialize(bytes(row[0]));prepare_source(snapshot,True)
            schema=Path(__file__).with_name('native_fleet_schema.sql').read_text()
            # A concurrent initializer must fail, even if it passed the earlier
            # existence check before the first transaction committed.
            marker='CREATE SCHEMA IF NOT EXISTS astra_fleet_v1;'
            if marker not in schema:raise ValueError('Unexpected native schema definition.')
            pg.execute(schema.replace(marker,'CREATE SCHEMA astra_fleet_v1;',1))
            copy_into_empty_native(snapshot,pg)
    return {'mode':mode,'initialized':True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--sqlite',metavar='PATH',help='Existing SQLite fleet on this machine')
    group.add_argument('--fleet-image',action='store_true',help='Existing PostgreSQL fleet image in the target database')
    group.add_argument('--empty',action='store_true',help='Create an empty new fleet; existing devices will not be imported')
    args=parser.parse_args()
    url=os.getenv('ASTRA_FLEET_POSTGRES_URL')
    if not url:parser.error('Set ASTRA_FLEET_POSTGRES_URL in the private server environment.')
    mode='sqlite' if args.sqlite else ('image' if args.fleet_image else 'empty')
    try:
        initialize(url,mode,args.sqlite)
    except Exception:
        # Driver errors may include credentials, server names or fleet data.
        parser.exit(1,'Native fleet initialization failed; no existing native schema was overwritten. Check source and database access.\n')
    print('Native fleet schema initialized. Old writers must remain stopped before enabling the new backend.')


if __name__=='__main__':main()
