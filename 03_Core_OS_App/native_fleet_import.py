"""Experimental native fleet import, for disposable localhost tests ONLY.

Not an application storage adapter or production migration. No network host
except localhost is accepted. No existing target data is overwritten.
"""
from contextlib import closing
import sqlite3
import hashlib
import math
import struct
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg import sql
from fleet_migration_preflight import inspect_backup

# Foreign-key parents precede their children. Explicit allowlist avoids importing
# unexpected SQLite tables or interpolating user-controlled SQL identifiers.
ROWID_TABLES = frozenset(('samples','jobs','advice','support','audit'))

TABLES = ('farms','removed_farms','devices','wifi_credential_vault','wifi_store_required',
          'device_token_vault','core_sessions','firebase_links','core_backups','samples',
          'grants','jobs','ota_transfer','ota_shared_jobs','ota_release_registry',
          'ota_build_bindings','ota_build_jobs','ota_build_runtime_pins','ota_report_batches',
          'ota_report_nodes','ota_report_notices','push_subscriptions','push_deliveries',
          'ota_diagnostics','ota_diagnostic_events','advice','support','ticket_meta',
          'ticket_events','audit')


def row_fingerprint(rows):
    """Order-independent, type-sensitive digest; never serialize values to logs."""
    count=total=xor=0
    mask=(1 << 256)-1
    for row in rows:
        h=hashlib.sha256()
        for value in row:
            if value is None: tag,data=b'n',b''
            elif isinstance(value,int): tag,data=b'i',str(value).encode('ascii')
            elif isinstance(value,float):
                if not math.isfinite(value):raise ValueError('Non-finite value cannot be compared.')
                # SQLite and PostgreSQL treat both zero signs as the same value.
                tag,data=b'f',struct.pack('!d',0.0 if value == 0 else value)
            elif isinstance(value,str): tag,data=b's',value.encode('utf-8')
            elif isinstance(value,(bytes,bytearray,memoryview)): tag,data=b'b',bytes(value)
            else: raise ValueError('Unsupported source or target value.')
            h.update(tag);h.update(len(data).to_bytes(8,'big'));h.update(data)
        number=int.from_bytes(h.digest(),'big')
        count+=1;total=(total+number)&mask;xor^=number
    return count,total,xor


def import_test_backup(source, url):
    parsed=urlsplit(url)
    if parsed.scheme not in ('postgres','postgresql') or parsed.hostname != 'localhost' or not parsed.path.strip('/'):
        raise ValueError('Experimental import requires an isolated localhost PostgreSQL database.')
    result=inspect_backup(source)
    if result['foreign_key_errors']:
        raise ValueError('SQLite foreign key check failed.')
    path=Path(source).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
        available={r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # Require a schema-matched source; missing tables must be upgraded on a
        # separate copy first rather than silently dropping any fleet state.
        if set(TABLES) != available - {'sqlite_sequence'}:
            raise ValueError('Source tables do not match the native schema.')
        with closing(psycopg.connect(url,sslmode='disable',connect_timeout=5)) as pg, pg:
            pg.execute('SET LOCAL search_path = astra_fleet_v1, pg_catalog')
            # Checking emptiness and importing must be one isolated operation;
            # a concurrent importer must wait and observe the committed rows.
            pg.execute(sql.SQL('LOCK TABLE {} IN ACCESS EXCLUSIVE MODE').format(
                sql.SQL(',').join(sql.Identifier(table) for table in TABLES)))
            for table in TABLES:
                if pg.execute(sql.SQL('SELECT EXISTS (SELECT 1 FROM {})').format(sql.Identifier(table))).fetchone()[0]:
                    raise ValueError('Target native fleet schema is not empty.')
            for table in TABLES:
                columns=[r[1] for r in src.execute('PRAGMA table_info("'+table+'")')]
                target=[r[0] for r in pg.execute("""SELECT column_name FROM information_schema.columns
                    WHERE table_schema='astra_fleet_v1' AND table_name=%s ORDER BY ordinal_position""",(table,))]
                if table in ROWID_TABLES:
                    columns.append('rowid')
                if columns != target:
                    raise ValueError('Source and target columns do not match.')
                query=sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(sql.Identifier(table),
                    sql.SQL(',').join(map(sql.Identifier,columns)),sql.SQL(',').join(sql.Placeholder()*len(columns)))
                cursor=src.execute('SELECT *'+(', rowid' if table in ROWID_TABLES else '')+' FROM "'+table+'"')
                with pg.cursor() as writer:
                    while rows:=cursor.fetchmany(500):
                        writer.executemany(query,rows)
                source_rows=src.execute('SELECT *'+(', rowid' if table in ROWID_TABLES else '')+' FROM "'+table+'"')
                with pg.cursor(name='verify_'+table) as verify:
                    verify.execute(sql.SQL('SELECT {} FROM {}').format(
                        sql.SQL(',').join(map(sql.Identifier,columns)),sql.Identifier(table)))
                    if row_fingerprint(source_rows) != row_fingerprint(verify):
                        raise ValueError('Native import verification failed.')
            for table,column in [(t,'rowid') for t in sorted(ROWID_TABLES)]+[(t,'seq') for t in ('ticket_events','ota_diagnostic_events')]:
                pg.execute(sql.SQL("SELECT setval(pg_get_serial_sequence(%s,%s), COALESCE(MAX({}),1), MAX({}) IS NOT NULL) FROM {}")
                           .format(sql.Identifier(column),sql.Identifier(column),sql.Identifier(table)),('astra_fleet_v1.'+table,column))
    return result['counts']
