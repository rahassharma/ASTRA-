#!/usr/bin/env python3
"""Run on an independently hosted Docker-capable worker, not the Render web process.

Requires the same pinned repository revision, fleet/queue PostgreSQL URLs, vault
key, approved image ID and CA as the backend. Docker compiles each job offline as an unprivileged,
read-only container. It must never log generated headers or firmware.
"""
import os
from contextlib import closing
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'03_Core_OS_App'))
from fleet import Fleet
from firebase_fleet import configured_fleet
from managed_build import ManagedBuilds
from durable_build import DurableBuilds, Queue, serve, _key, load_auto_signer
from container_build import build_one
from postgres_fleet import open_postgres


def check_databases(queue, fleet_url, connect_fleet=open_postgres):
    """Fail before advertising readiness if either private store is unreadable.

    This performs no writes and does not prove RLS policies, vault contents,
    worker throughput, or compatibility with every enrolled device.
    """
    try:
        with closing(queue.connect()) as db, db:
            db.execute('SELECT id FROM astra_private.uno_build_jobs WHERE false')
            db.execute('SELECT id FROM astra_private.uno_build_workers WHERE false')
            db.execute('SELECT digest,nonce,source FROM astra_private.uno_build_sources WHERE false')
            db.execute('SELECT source_ref,sign_digest,header_overrides,wifi_nonce,wifi_override FROM astra_private.uno_build_jobs WHERE false')
            privileges=db.execute("""SELECT
                has_schema_privilege(current_user,'astra_private','USAGE') AND
                has_table_privilege(current_user,'astra_private.uno_build_jobs','SELECT') AND
                has_table_privilege(current_user,'astra_private.uno_build_jobs','UPDATE') AND
                has_table_privilege(current_user,'astra_private.uno_build_sources','SELECT') AND
                has_table_privilege(current_user,'astra_private.uno_build_workers','SELECT') AND
                has_table_privilege(current_user,'astra_private.uno_build_workers','INSERT') AND
                has_table_privilege(current_user,'astra_private.uno_build_workers','UPDATE')""").fetchone()
            if not privileges or not privileges[0]:
                raise ValueError('Insufficient queue privileges.')
        with closing(connect_fleet(fleet_url)) as db, db:
            native=os.getenv('ASTRA_EXPERIMENTAL_NATIVE_FLEET','')
            if native:
                if native!='1':raise ValueError('Unknown fleet backend.')
                row=db.execute('SELECT version FROM astra_fleet_v1.native_metadata WHERE version=1').fetchone()
                if not row:raise ValueError('Native fleet is uninitialized.')
                db.execute("""SELECT d.id,w.revision,t.device FROM astra_fleet_v1.devices d
                    JOIN astra_fleet_v1.active_farms f ON f.id=d.farm
                    LEFT JOIN astra_fleet_v1.wifi_credential_vault w ON w.device=d.id
                    LEFT JOIN astra_fleet_v1.device_token_vault t ON t.device=d.id WHERE false""")
                db.execute('SELECT device FROM astra_fleet_v1.firebase_links WHERE false')
            else:
                row=db.execute('SELECT octet_length(image) FROM astra_private.fleet_image WHERE singleton=true').fetchone()
                if not row or not row[0]:
                    raise ValueError('Fleet image is uninitialized.')
    except Exception:
        # Driver errors can include URLs or server details; never print them.
        raise SystemExit('Worker preflight failed: check private fleet and build database configuration and initialization.') from None


def main():
    required=('ASTRA_FLEET_POSTGRES_URL','ASTRA_BUILD_DATABASE_URL','ASTRA_CREDENTIAL_VAULT_KEY','ASTRA_OTA_CA_PEM','ASTRA_WORKER_IMAGE','ASTRA_APPROVED_WORKER_IMAGE')
    missing=[name for name in required if not os.getenv(name)]
    if missing:raise SystemExit('Missing worker configuration: '+', '.join(missing))
    if not re.fullmatch(r'sha256:[a-f0-9]{64}',os.environ['ASTRA_WORKER_IMAGE']):
        raise SystemExit('ASTRA_WORKER_IMAGE must be a reviewed immutable local Docker image ID.')
    if os.environ['ASTRA_WORKER_IMAGE'] != os.environ['ASTRA_APPROVED_WORKER_IMAGE']:
        raise SystemExit('The local worker image does not match the approved worker image.')
    slots=os.getenv('ASTRA_WORKER_CONCURRENCY','1')
    if not re.fullmatch(r'[1-8]',slots):
        raise SystemExit('ASTRA_WORKER_CONCURRENCY must be a number from 1 to 8.')
    concurrency=int(slots)
    _key()
    try:
        auto_signer=load_auto_signer()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    try:
        subprocess.run(['docker','image','inspect',os.environ['ASTRA_WORKER_IMAGE']],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       timeout=15,check=True)
    except (OSError,subprocess.SubprocessError):
        raise SystemExit('Docker is unavailable or the pinned worker image is missing.') from None
    manager=DurableBuilds(ManagedBuilds())
    source,ca=manager._pins()
    fleet=Fleet(cloud=configured_fleet())
    queue=Queue()
    check_databases(queue,os.environ['ASTRA_FLEET_POSTGRES_URL'])
    stop=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:stop.set())
    print(f'UNO build worker starting with {concurrency} build slot(s); no credentials or firmware are logged.',flush=True)
    serve(queue,fleet,build_one,source,ca,os.environ['ASTRA_OTA_CA_PEM'],stop,auto_signer=auto_signer,concurrency=concurrency)
    print('UNO build worker stopped.',flush=True)

if __name__=='__main__':main()
