"""Experimental single-worker in-process builder. Images never returned to Admin.

Process-local jobs are lost on restart. This is NOT an isolated hosted worker.
Only a digest is exposed for browser-side signing; staging verifies that signature.
"""
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import secrets
import threading
import time

from uno_pack import package
from releases import version

_worker_path=Path(__file__).resolve().parents[1]/'tools/uno-build-worker/worker.py'
_worker = None
if _worker_path.is_file():
    _spec=importlib.util.spec_from_file_location('astra_uno_worker',_worker_path)
    _worker=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_worker)

class ManagedBuilds:
    def __init__(self, build=None, thread_factory=None):
        self.build=build or (_worker.build_one if _worker else None)
        self.thread_factory=thread_factory or threading.Thread
        self.lock=threading.Lock()
        self.jobs={}
    def configured(self):
        return bool(_worker and self.build and os.getenv('ASTRA_MANAGED_BUILDER')=='1' and os.getenv('ASTRA_OTA_CA_PEM'))
    def source_digest(self):
        if not _worker: raise ValueError('Managed builder source is unavailable.')
        return hashlib.sha256(_worker.SKETCH.read_bytes()).hexdigest()
    def start(self, fleet, device, target, source_digest):
        if not self.configured():raise ValueError('Experimental build worker is not configured.')
        version(target)
        if not re.fullmatch(r'(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})',target):
            raise ValueError('Managed builds require a numeric major.minor.patch version.')
        if not isinstance(source_digest,str) or not secrets.compare_digest(source_digest,self.source_digest()):
            raise ValueError('Selected sketch does not match the server-approved UNO source.')
        # Retrieve/check before creating a job; never return any secret to caller.
        config=fleet.managed_build_config(device,target)
        with self.lock:
            now=time.time()
            self.jobs={k:v for k,v in self.jobs.items() if now-v['created']<1800 or v['status']=='building'}
            if any(v['status'] in ('building','ready','staging') for v in self.jobs.values()):
                raise ValueError('Builder is busy; finish or discard the current build first.')
            job=secrets.token_hex(16)
            self.jobs[job]=dict(status='building',device=device,target=target,created=now,revision=config['revision'])
        def run():
            try:
                raw=self.build(device=device,token=config['token'],ssid=config['ssid'],password=config['password'],
                               version=target,ca_pem=os.environ['ASTRA_OTA_CA_PEM'],source_sha256=source_digest,
                               ping_host=config['ping_host'],timeout=900)
                image=package(raw)
                with self.lock:
                    entry=self.jobs[job];entry.update(status='ready',image=image,digest=hashlib.sha256(image).hexdigest(),size=len(image))
            except Exception:
                # Compiler output and exception details can contain private data.
                with self.lock:self.jobs[job].update(status='failed',error='Build failed. Check worker configuration and toolchain.')
            finally:
                config.clear()
        self.thread_factory(target=run,daemon=True,name='astra-managed-build').start()
        return {'job':job}
    def status(self,job):
        with self.lock:
            entry=self.jobs.get(job)
            if not entry or time.time()-entry['created']>=1800:
                self.jobs.pop(job,None);raise ValueError('Build expired or unavailable. Prepare again.')
            return {key:entry[key] for key in ('status','device','target','revision','digest','size','error') if key in entry}
    def discard(self,job):
        with self.lock:
            entry=self.jobs.get(job)
            if not entry: return {}
            if entry['status'] in ('building','staging'):raise ValueError('Build is still running; wait before discarding.')
            del self.jobs[job]
        return {}
    def stage(self,fleet,job,signature):
        if not isinstance(signature,str) or not re.fullmatch('[a-fA-F0-9]{128}',signature):
            raise ValueError('Invalid release signature.')
        with self.lock:
            entry=self.jobs.get(job)
            if not entry or entry['status']!='ready' or time.time()-entry['created']>=1800:
                raise ValueError('Build expired or not ready.')
            entry['status']='staging'
            device,target,image,revision=entry['device'],entry['target'],entry['image'],entry['revision']
        try:
            result=fleet.upload(device,target,image,bytes.fromhex(signature),expected_revision=revision)
        except Exception:
            with self.lock:
                if job in self.jobs:self.jobs[job]['status']='ready'
            raise
        with self.lock:
            if job in self.jobs:del self.jobs[job]
        return result

MANAGED_BUILDS=ManagedBuilds()
