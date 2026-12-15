#!/usr/bin/env python3
"""Run on an independently hosted Docker-capable worker, not the Render web process.

Requires the same pinned repository revision, fleet/queue PostgreSQL URLs, vault
key and CA as the backend. Docker compiles each job offline as an unprivileged,
read-only container. It must never log generated headers or firmware.
"""
import os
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
from durable_build import DurableBuilds, Queue, serve, _key
from container_build import build_one


def main():
    required=('ASTRA_FLEET_POSTGRES_URL','ASTRA_BUILD_DATABASE_URL','ASTRA_CREDENTIAL_VAULT_KEY','ASTRA_OTA_CA_PEM','ASTRA_WORKER_IMAGE')
    missing=[name for name in required if not os.getenv(name)]
    if missing:raise SystemExit('Missing worker configuration: '+', '.join(missing))
    if not re.fullmatch(r'sha256:[a-f0-9]{64}',os.environ['ASTRA_WORKER_IMAGE']):
        raise SystemExit('ASTRA_WORKER_IMAGE must be a reviewed immutable local Docker image ID.')
    _key()
    try:
        subprocess.run(['docker','image','inspect',os.environ['ASTRA_WORKER_IMAGE']],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       timeout=15,check=True)
    except (OSError,subprocess.SubprocessError):
        raise SystemExit('Docker is unavailable or the pinned worker image is missing.') from None
    manager=DurableBuilds(ManagedBuilds())
    source,ca=manager._pins()
    fleet=Fleet(cloud=configured_fleet())
    stop=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:stop.set())
    print('UNO build worker starting; no credentials or firmware are logged.',flush=True)
    serve(Queue(),fleet,build_one,source,ca,os.environ['ASTRA_OTA_CA_PEM'],stop)
    print('UNO build worker stopped.',flush=True)

if __name__=='__main__':main()
