"""Inspect an offline SQLite fleet backup; never contacts or modifies production.

Run only against a verified, self-contained backup made with the SQLite backup
API after writers have stopped. Never publish the backup; it contains private data.
"""
import argparse
import json
from pathlib import Path
import sqlite3

TABLES = ('farms', 'devices', 'firebase_links', 'samples', 'jobs', 'grants',
          'wifi_credential_vault', 'device_token_vault', 'ota_release_registry', 'ota_build_bindings',
          'push_subscriptions', 'support', 'audit')
MAX_IMAGE_BYTES = 64 * 1024 * 1024


def inspect_backup(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError('Backup file does not exist.')
    # immutable=1 ignores WAL: refuse a potentially incomplete copy outright.
    if any(Path(str(path) + suffix).exists() for suffix in ('-wal', '-journal')):
        raise ValueError('Backup has a WAL or journal sidecar. Create a self-contained backup with SQLite backup API.')
    size = path.stat().st_size
    uri = path.as_uri() + '?mode=ro&immutable=1'
    with sqlite3.connect(uri, uri=True) as db:
        integrity = db.execute('PRAGMA quick_check').fetchall()
        if integrity != [('ok',)]:
            raise ValueError('Backup failed SQLite integrity check.')
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # A new empty database or unrelated SQLite file is not a fleet backup.
        required = {'farms', 'devices', 'jobs'}
        if not required.issubset(tables):
            raise ValueError('Backup is missing essential fleet tables.')
        counts = {name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                  for name in TABLES if name in tables}
        foreign_key_errors = len(db.execute('PRAGMA foreign_key_check').fetchall())
    return {'integrity': 'ok', 'bytes': size, 'within_image_limit': size <= MAX_IMAGE_BYTES,
            'foreign_key_errors': foreign_key_errors, 'counts': counts,
            'missing_optional_tables': [name for name in TABLES if name not in tables],
            'cutover_approved': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('backup', help='Path to a private, self-contained offline SQLite backup')
    args = parser.parse_args()
    try:
        result = inspect_backup(args.backup)
    except (ValueError, sqlite3.Error, OSError):
        # Avoid leaking paths, SQLite data or credentials to logs.
        parser.exit(1, 'Preflight failed: backup missing, invalid, incomplete, or unreadable. See the migration checklist.\n')
    print(json.dumps(result, indent=2))
    if not result['within_image_limit'] or result['foreign_key_errors']:
        parser.exit(1, 'Preflight detected a blocker. Do not cut over.\n')
    print('Inspection only: this does not approve or perform a migration.')


if __name__ == '__main__':
    main()
