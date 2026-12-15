"""Native PostgreSQL leased build jobs for independently hosted UNO workers.

Only configuration pins and encrypted output live in this queue. Wi-Fi and
identity are read from the fleet vault by the worker immediately before build.
A signer still has to approve a digest from the authenticated Admin browser;
this module does not grant installation or hold an OTA signing private key.
"""
import hashlib
import hmac
import os
import re
import secrets
import threading
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import credential_vault
from postgres_fleet import open_postgres
from uno_pack import package

LEASE_SECONDS = 1200  # builder timeout is 900s; worker result is fenced by lease ID
MAX_ATTEMPTS = 3


def _queue_url():
    url = os.getenv('ASTRA_BUILD_DATABASE_URL')
    if not url:
        raise ValueError('Durable build database is not configured.')
    return url


def _key():
    master = credential_vault.decode_key(os.getenv('ASTRA_CREDENTIAL_VAULT_KEY'))
    return hmac.new(master, b'ASTRA-UNO-BUILD-IMAGE/1', hashlib.sha256).digest()


def _aad(job, device, target):
    return f'ASTRA-BUILD-IMAGE/1\n{job}\n{device}\n{target}'.encode('ascii')


class Queue:
    def __init__(self, connector=open_postgres):
        self.connector=connector
    def connect(self):
        try:
            return self.connector(_queue_url())
        except Exception:
            raise ValueError('Durable build database unavailable.') from None
    def heartbeat(self, worker, source, ca):
        with self.connect() as db:
            db.execute('''INSERT INTO astra_private.uno_build_workers(id,source_digest,ca_fingerprint,last_seen)
                VALUES(%s,%s,%s,now()) ON CONFLICT(id) DO UPDATE SET
                source_digest=excluded.source_digest,ca_fingerprint=excluded.ca_fingerprint,last_seen=now()''',
                (worker,source,ca))
    def online(self, source, ca):
        with self.connect() as db:
            return bool(db.execute('''SELECT 1 FROM astra_private.uno_build_workers
                WHERE source_digest=%s AND ca_fingerprint=%s AND last_seen > now()-interval '75 seconds' LIMIT 1''',
                (source,ca)).fetchone())
    def enqueue(self, device, target, source, revision, host, ca):
        job=secrets.token_hex(16)
        with self.connect() as db:
            db.execute('''INSERT INTO astra_private.uno_build_jobs
                (id,device,target,source_digest,revision,ping_host,ca_fingerprint,state)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'queued')''',
                (job,device,target,source,revision,host,ca))
        return job
    def status(self,job):
        with self.connect() as db:
            row=db.execute('''SELECT state,device,target,revision,digest,size,error
                FROM astra_private.uno_build_jobs WHERE id=%s''',(job,)).fetchone()
        if not row or row[0] in ('staged','discarded'):
            raise ValueError('Build unavailable or already finished.')
        status='building' if row[0] in ('queued','building') else row[0]
        return {k:v for k,v in zip(('status','device','target','revision','digest','size','error'),
                                    (status,*row[1:])) if v is not None}
    def discard(self,job):
        with self.connect() as db:
            # Fences running workers. An already staged image is never deleted.
            db.execute('''UPDATE astra_private.uno_build_jobs SET state='discarded',image=NULL,nonce=NULL,
                       lease_id=NULL,lease_until=NULL,updated_at=now()
                       WHERE id=%s AND state IN ('queued','building','ready','failed')''',(job,))
    def claim(self, source, ca):
        lease=secrets.token_hex(16)
        with self.connect() as db:
            # Exhausted leases fail rather than being restarted indefinitely.
            db.execute('''UPDATE astra_private.uno_build_jobs SET state='failed',error='Worker stopped repeatedly; review and retry.',
                       lease_id=NULL,lease_until=NULL,updated_at=now() WHERE state='building'
                       AND lease_until < now() AND attempts >= %s''',(MAX_ATTEMPTS,))
            row=db.execute('''WITH picked AS (
                SELECT id FROM astra_private.uno_build_jobs WHERE source_digest=%s AND ca_fingerprint=%s
                  AND (state='queued' OR (state='building' AND lease_until < now())) AND attempts < %s
                ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
                UPDATE astra_private.uno_build_jobs j SET state='building',lease_id=%s,
                  lease_until=now()+(%s * interval '1 second'),attempts=j.attempts+1,updated_at=now()
                FROM picked WHERE j.id=picked.id RETURNING j.id,j.device,j.target,j.source_digest,
                  j.revision,j.ping_host,j.ca_fingerprint''',
                (source,ca,MAX_ATTEMPTS,lease,LEASE_SECONDS)).fetchone()
        if not row:return None
        return dict(zip(('id','device','target','source_digest','revision','ping_host','ca_fingerprint'),row),lease=lease)
    def finish(self, job, image=None):
        if image is not None:
            nonce=os.urandom(12); encrypted=AESGCM(_key()).encrypt(nonce,image,_aad(job['id'],job['device'],job['target']))
            digest=hashlib.sha256(image).hexdigest();size=len(image);state='ready';error=None
        else:
            nonce=encrypted=digest=size=None;state='failed';error='Build failed. Check worker configuration and toolchain.'
        with self.connect() as db:
            return db.execute('''UPDATE astra_private.uno_build_jobs SET state=%s,nonce=%s,image=%s,digest=%s,size=%s,
                     error=%s,lease_id=NULL,lease_until=NULL,updated_at=now() WHERE id=%s AND state='building' AND lease_id=%s
                     AND lease_until > now()''',
                     (state,nonce,encrypted,digest,size,error,job['id'],job['lease'])).rowcount==1
    def stage(self, fleet, job, signature):
        if not isinstance(signature,str) or not re.fullmatch('[a-fA-F0-9]{128}',signature):
            raise ValueError('Invalid release signature.')
        # One holder at a time; a lost connection rolls back. Fleet upload still
        # validates the signature and checks the latest credential revision.
        with self.connect() as db:
            row=db.execute('''SELECT device,target,revision,nonce,image,digest FROM astra_private.uno_build_jobs
                               WHERE id=%s AND state='ready' FOR UPDATE''',(job,)).fetchone()
            if not row:raise ValueError('Build unavailable or not ready.')
            device,target,revision,nonce,ciphertext,digest=row
            try:
                image=AESGCM(_key()).decrypt(bytes(nonce),bytes(ciphertext),_aad(job,device,target))
            except Exception:
                raise ValueError('Build image cannot be decrypted.') from None
            if not hmac.compare_digest(hashlib.sha256(image).hexdigest(),digest):
                raise ValueError('Build image integrity check failed.')
            result=fleet.upload(device,target,image,bytes.fromhex(signature),expected_revision=revision)
            db.execute("UPDATE astra_private.uno_build_jobs SET state='staged',image=NULL,nonce=NULL,updated_at=now() WHERE id=%s",(job,))
            return result


class DurableBuilds:
    """Web-facing adapter; builds are performed only by separate workers."""
    def __init__(self, base, queue=None):
        self.base=base;self.queue=queue or Queue()
    def source_digest(self):return self.base.source_digest()
    def _pins(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        pem=os.getenv('ASTRA_OTA_CA_PEM','')
        try: cert=x509.load_pem_x509_certificate(pem.encode('ascii'))
        except (ValueError,UnicodeError): raise ValueError('The configured OTA certificate is invalid.') from None
        return self.source_digest(), cert.fingerprint(hashes.SHA256()).hex()
    def configured(self):
        if os.getenv('ASTRA_MANAGED_BUILDER')!='1' or not os.getenv('ASTRA_FLEET_POSTGRES_URL') or not os.getenv('ASTRA_BUILD_DATABASE_URL'):
            return False
        try:
            _key();source,ca=self._pins();return self.queue.online(source,ca)
        except Exception:return False
    def validate_request(self,target,source_digest):
        if not self.configured():raise ValueError('No compatible durable build worker is online.')
        # The base validates target, source, and certificate; its configuration
        # guard is replaced only for this independent worker adapter.
        from releases import version
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        version(target)
        if not re.fullmatch(r'(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})',target):
            raise ValueError('Managed builds require a numeric major.minor.patch version.')
        if not isinstance(source_digest,str) or not hmac.compare_digest(source_digest,self.source_digest()):
            raise ValueError('Selected sketch does not match the server-approved UNO source.')
        pem=os.environ['ASTRA_OTA_CA_PEM'];cert=x509.load_pem_x509_certificate(pem.encode('ascii'))
        return pem,cert.fingerprint(hashes.SHA256()).hex()
    def preview(self,fleet,devices,target,source):
        # Reuse exactly the existing masked validation without mutating global state.
        import managed_build
        base=managed_build.ManagedBuilds(build=lambda **kwargs: None)
        base.configured=lambda: self.configured()
        return base.preview(fleet,devices,target,source)
    def start(self,fleet,device,target,source,approved_revision,approved_host,approved_ca):
        _,ca=self.validate_request(target,source)
        config=fleet.managed_build_config(device,target)
        try:
            if (type(approved_revision) is not int or config['revision']!=approved_revision or
                config['ping_host']!=approved_host or not isinstance(approved_ca,str) or not hmac.compare_digest(ca,approved_ca)):
                raise ValueError('The reviewed settings changed. Review the header again.')
            return {'job':self.queue.enqueue(device,target,source,approved_revision,approved_host,ca)}
        finally:config.clear()
    def status(self,job):return self.queue.status(job)
    def discard(self,job):return self.queue.discard(job)
    def stage(self,fleet,job,signature):return self.queue.stage(fleet,job,signature)


def run_one(queue, fleet, builder, source, ca_fingerprint, ca_pem):
    job=queue.claim(source,ca_fingerprint)
    if not job:return False
    config=None
    try:
        config=fleet.managed_build_config(job['device'],job['target'])
        if config['revision']!=job['revision'] or config['ping_host']!=job['ping_host']:
            raise ValueError('Reviewed credentials changed.')
        raw=builder(device=job['device'],token=config['token'],ssid=config['ssid'],password=config['password'],
                    version=job['target'],ca_pem=ca_pem,source_sha256=job['source_digest'],
                    ping_host=config['ping_host'],timeout=900)
        queue.finish(job,package(raw))
    except Exception:
        # Exceptions can contain credentials. Persist only a generic error.
        queue.finish(job)
    finally:
        if config is not None:config.clear()
    return True


def serve(queue, fleet, builder, source, ca_fingerprint, ca_pem, stop, poll_seconds=2):
    worker=secrets.token_hex(16)
    def pulse():
        while not stop.is_set():
            try:queue.heartbeat(worker,source,ca_fingerprint)
            except Exception:pass
            stop.wait(20)
    threading.Thread(target=pulse,daemon=True,name='astra-build-heartbeat').start()
    while not stop.is_set():
        try:
            if not run_one(queue,fleet,builder,source,ca_fingerprint,ca_pem):stop.wait(poll_seconds)
        except Exception:
            # No sensitive output; retry transient database/storage failures.
            stop.wait(poll_seconds)
