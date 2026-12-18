"""Create a private, consistent local fleet backup; never transmits the backup.

Run on the machine holding SQLite, with access to the database and WAL. A
backup alone does not stop writers or approve a migration. Never use stdout,
logs, a public directory, or a Git checkout to transfer sensitive fleet data.
"""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile

from fleet_migration_preflight import inspect_backup


def backup(source, destination):
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    if not source.is_file():
        raise ValueError('Source is not a file.')
    if destination.exists() or destination.is_symlink():
        raise ValueError('Destination already exists.')
    parent = destination.parent.resolve(strict=True)
    # Private permissions are set at creation, not after copying secrets.
    fd, temporary = tempfile.mkstemp(prefix='.astra-backup-', dir=parent)
    os.close(fd)
    try:
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=10)) as origin:
            with closing(sqlite3.connect(temporary)) as target:
                origin.backup(target, pages=256, sleep=0.1)
                # Backup copies the source journal mode. Force a self-contained
                # rollback-journal database before publishing the file.
                if target.execute('PRAGMA journal_mode=DELETE').fetchone()[0].lower() != 'delete':
                    raise ValueError('Could not make backup self-contained.')
        # Refuse arbitrary SQLite databases, invalid data and broken references.
        result = inspect_backup(temporary)
        if result['foreign_key_errors']:
            raise ValueError('Backup has foreign-key errors.')
        os.chmod(temporary, 0o600)
        # Atomic create without overwrite, even if another process races us.
        os.link(temporary, destination, follow_symlinks=False)
        return result
    finally:
        os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', help='Existing SQLite fleet DB on this host')
    parser.add_argument('destination', help='New private backup path; must not exist')
    args = parser.parse_args()
    try:
        result = backup(args.source, args.destination)
    except (ValueError, OSError, sqlite3.Error):
        parser.exit(1, 'Backup failed. Check source, destination and integrity; no existing destination was overwritten.\n')
    print('Consistent SQLite backup created with owner-only permissions.')
    print('Size:', result['bytes'], 'bytes. This does not stop writers, prove completeness or approve cutover.')
    if not result['within_image_limit']:
        print('Backup exceeds the current experimental fleet-image size limit.')


if __name__ == '__main__':
    main()
