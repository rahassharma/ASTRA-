"""One-time offline migration into the experimental PostgreSQL fleet store."""
import argparse
import os
import sqlite3
from pathlib import Path
from fleet import SCHEMA
from fleet_migration_preflight import inspect_backup
from postgres_fleet import initialize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--import-sqlite', metavar='PATH', help='Existing fleet DB; all old writers MUST be stopped')
    source.add_argument('--empty', action='store_true', help='Create a NEW empty fleet, not a recovery')
    parser.add_argument('--confirm', required=True,
                        choices=['STOPPED-ALL-OLD-WRITERS', 'CREATE-EMPTY-NEW-FLEET'])
    args = parser.parse_args()
    expected = 'CREATE-EMPTY-NEW-FLEET' if args.empty else 'STOPPED-ALL-OLD-WRITERS'
    if args.confirm != expected:
        parser.error('Confirmation does not match the requested initialization mode.')
    url = os.getenv('ASTRA_FLEET_POSTGRES_URL')
    if not url:
        parser.error('Set ASTRA_FLEET_POSTGRES_URL in the server environment.')
    path = None
    if args.import_sqlite:
        path = Path(args.import_sqlite).resolve()
        if not path.is_file():
            parser.error('The SQLite fleet file does not exist.')
        try:
            result = inspect_backup(path)
        except (ValueError, OSError, sqlite3.Error):
            parser.error('Backup preflight failed. Use a verified self-contained offline fleet backup.')
        if not result['within_image_limit'] or result['foreign_key_errors']:
            parser.error('Backup preflight found a size or foreign-key blocker. Do not migrate.')
    initialize(url, SCHEMA, path)
    print('Fleet image initialized. No existing PostgreSQL image was overwritten.')


if __name__ == '__main__':
    main()
