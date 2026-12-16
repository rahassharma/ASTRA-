"""Experimental single-worker builder. Images never returned to Admin.

Process-local jobs are lost on restart. Optional Docker compilation is local and
is not a separately hosted scalable worker or durable queue.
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
from cryptography import x509
from cryptography.hazmat.primitives import hashes

_worker_path=Path(__file__).resolve().parents[1]/'tools/uno-build-worker/worker.py'
_worker = None
if _worker_path.is_file():
    _spec=importlib.util.spec_from_file_location('astra_uno_worker',_worker_path)
    _worker=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_worker)

class ManagedBuilds:
    def __init__(self, build=None, thread_factory=None):
        self.build=build
        self.thread_factory=thread_factory or threading.Thread
        self.lock=threading.Lock()
        self.jobs={}
    def selected_builder(self):
        if self.build:
            return self.build
        mode=os.getenv('ASTRA_MANAGED_BUILDER_MODE','inprocess')
        if mode=='container':
            from container_build import build_one
            return build_one if re.fullmatch(r'sha256:[0-9a-f]{64}',os.getenv('ASTRA_WORKER_IMAGE','')) else None
        return _worker.build_one if mode=='inprocess' and _worker else None
    def configured(self):
        return bool(_worker and self.selected_builder() and os.getenv('ASTRA_MANAGED_BUILDER')=='1' and os.getenv('ASTRA_OTA_CA_PEM'))
    def source_digest(self):
        if not _worker: raise ValueError('Managed builder source is unavailable.')
        return hashlib.sha256(_worker.SKETCH.read_bytes()).hexdigest()
    def bundle_digest(self):
        if not _worker: raise ValueError('Managed builder source is unavailable.')
        return _worker.bundle_digest()
    def stage_pins(self):
        """Current approval pins without requiring a worker to be online."""
        ca_pem=os.getenv('ASTRA_OTA_CA_PEM','')
        try:
            cert=x509.load_pem_x509_certificate(ca_pem.encode('ascii'))
        except (ValueError,UnicodeEncodeError):
            raise ValueError('The configured OTA certificate is invalid.') from None
        return self.bundle_digest(),cert.fingerprint(hashes.SHA256()).hex()
    def validate_request(self, target, source_digest):
        if not self.configured():raise ValueError('Experimental build worker is not configured.')
        version(target)
        if not re.fullmatch(r'(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})',target):
            raise ValueError('Managed builds require a numeric major.minor.patch version.')
        if not isinstance(source_digest,str) or not secrets.compare_digest(source_digest,self.source_digest()):
            raise ValueError('Selected sketch does not match the server-approved UNO source.')
        ca_pem=os.getenv('ASTRA_OTA_CA_PEM','')
        try:
            cert=x509.load_pem_x509_certificate(ca_pem.encode('ascii'))
        except (ValueError,UnicodeEncodeError):
            raise ValueError('The configured OTA certificate is invalid.') from None
        return ca_pem,cert.fingerprint(hashes.SHA256()).hex()
    def preview(self, fleet, devices, target, source_digest):
        ca_pem,ca_fingerprint=self.validate_request(target,source_digest)
        if (not isinstance(devices,list) or not 1<=len(devices)<=1000 or
            not all(isinstance(d,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',d) for d in devices) or
            len(set(devices))!=len(devices)):
            raise ValueError('Select 1–1000 distinct enrolled devices.')
        rows=[]
        with fleet.managed_build_reader(target) as read:
            for device in devices:
                config=None
                try:
                    config=read(device)
                    # Validate the actual header without returning its private bytes.
                    _worker.make_header(device,config['token'],config['ssid'],config['password'],target,ca_pem,config['ping_host'])
                    rows.append(dict(device=device,ready=True,revision=config['revision'],
                                     ping_host=config['ping_host'],ca_fingerprint=ca_fingerprint))
                except ValueError as error:
                    rows.append(dict(device=device,ready=False,error=str(error)))
                finally:
                    if config is not None:config.clear()
        return dict(target=target,source_digest=source_digest,devices=rows)
    def start(self, fleet, device, target, source_digest, approved_revision, approved_host, approved_ca):
        ca_pem,ca_fingerprint=self.validate_request(target,source_digest)
        # Retrieve/check before creating a job; never return any secret to caller.
        config=fleet.managed_build_config(device,target)
        if (type(approved_revision) is not int or config['revision'] != approved_revision or
            config['ping_host'] != approved_host or not isinstance(approved_ca,str) or
            not secrets.compare_digest(ca_fingerprint,approved_ca)):
            config.clear()
            raise ValueError('The reviewed settings changed. Review the header again.')
        bundle_digest=self.bundle_digest()
        with self.lock:
            now=time.time()
            self.jobs={k:v for k,v in self.jobs.items() if now-v['created']<1800 or v['status']=='building'}
            if any(v['status'] in ('building','ready','staging') for v in self.jobs.values()):
                raise ValueError('Builder is busy; finish or discard the current build first.')
            job=secrets.token_hex(16)
            self.jobs[job]=dict(status='building',device=device,target=target,created=now,revision=config['revision'],
                                ping_host=config['ping_host'],source_digest=bundle_digest,ca_fingerprint=ca_fingerprint)
        def run():
            try:
                raw=self.selected_builder()(device=device,token=config['token'],ssid=config['ssid'],password=config['password'],
                               version=target,ca_pem=ca_pem,source_sha256=source_digest,bundle_sha256=bundle_digest,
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
            source,ca=self.stage_pins()
            if not secrets.compare_digest(source,entry['source_digest']) or not secrets.compare_digest(ca,entry['ca_fingerprint']):
                raise ValueError('Approved sketch or OTA certificate changed. Build again.')
            entry['status']='staging'
            device,target,image,revision=entry['device'],entry['target'],entry['image'],entry['revision']
            ping_host=entry['ping_host']
        try:
            result=fleet.upload(device,target,image,bytes.fromhex(signature),expected_revision=revision,expected_ping_host=ping_host,expected_ca=ca)
        except Exception:
            with self.lock:
                if job in self.jobs:self.jobs[job]['status']='ready'
            raise
        with self.lock:
            if job in self.jobs:del self.jobs[job]
        return result

MANAGED_BUILDS=ManagedBuilds()
if os.getenv('ASTRA_MANAGED_BUILDER_MODE') == 'durable':
    from durable_build import DurableBuilds
    MANAGED_BUILDS=DurableBuilds(MANAGED_BUILDS)
