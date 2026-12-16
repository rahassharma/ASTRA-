"""Experimental native fleet import, for disposable localhost tests ONLY.

Not an application storage adapter or production migration. No network host
except localhost is accepted. No existing target data is overwritten.
"""
import sqlite3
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


def import_test_backup(source, url):
    parsed=urlsplit(url)
    if parsed.scheme not in ('postgres','postgresql') or parsed.hostname != 'localhost' or not parsed.path.strip('/'):
        raise ValueError('Experimental import requires an isolated localhost PostgreSQL database.')
    result=inspect_backup(source)
    if result['foreign_key_errors']:
        raise ValueError('SQLite foreign key check failed.')
    path=Path(source).resolve(strict=True)
    with sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True) as src:
        available={r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # Require a schema-matched source; missing tables must be upgraded on a
        # separate copy first rather than silently dropping any fleet state.
        if set(TABLES) != available - {'sqlite_sequence'}:
            raise ValueError('Source tables do not match the native schema.')
        with psycopg.connect(url,sslmode='disable',connect_timeout=5) as pg:
            pg.execute('SET LOCAL search_path = astra_fleet_v1, pg_catalog')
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
            for table,column in [(t,'rowid') for t in sorted(ROWID_TABLES)]+[(t,'seq') for t in ('ticket_events','ota_diagnostic_events')]:
                pg.execute(sql.SQL("SELECT setval(pg_get_serial_sequence(%s,%s), COALESCE(MAX({}),1), MAX({}) IS NOT NULL) FROM {}")
                           .format(sql.Identifier(column),sql.Identifier(column),sql.Identifier(table)),('astra_fleet_v1.'+table,column))
    return result['counts']
