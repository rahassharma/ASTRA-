"""Native PostgreSQL leased build jobs for independently hosted UNO workers.

Only configuration pins and encrypted output live in this queue. Wi-Fi and
identity are read from the fleet vault by the worker immediately before build.
A signer still has to approve a digest from the authenticated Admin browser;
this module does not grant installation or hold an OTA signing private key.
"""
import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
from contextlib import closing, contextmanager
import psycopg
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import credential_vault
from postgres_fleet import open_postgres
from uno_pack import package

LEASE_SECONDS = 1200  # builder timeout is 900s; worker result is fenced by lease ID
MAX_ATTEMPTS = 3
BUILD_ERRORS = {
    'build_failed': 'Build failed. Check worker configuration and toolchain.',
    'settings_unavailable': 'Device settings are unavailable or invalid. Review enrollment and synced Wi-Fi.',
    'settings_changed': 'Device settings changed after review. Review and build again.',
    'profile_changed': 'The approved worker image or source changed. Review and build again.',
}


# Publish only fixed messages, never arbitrary worker exceptions or credentials.
STAGING_ERRORS = {
    'settings_changed': 'Automatic staging deferred: Wi-Fi settings changed after this build. Sync the board, then review and rebuild.',
    'host_changed': 'Automatic staging deferred: device connection host changed after this build. Review and rebuild.',
    'ca_changed': 'Automatic staging deferred: OTA certificate changed after this build. Review and rebuild.',
    'profile_changed': 'Automatic staging deferred: approved worker profile or certificate changed. Review and rebuild.',
    'image_decrypt': 'Automatic staging deferred: build image cannot be decrypted. Check the worker vault key and build storage.',
    'image_integrity': 'Automatic staging deferred: build image integrity verification failed. Check storage and rebuild.',
    'version_old': 'Automatic staging deferred: the device reports this version or newer. Review the device and build a newer version.',
    'version_occupied': 'Automatic staging deferred: this version already contains different firmware. Build a newer version.',
    'duplicate_image': 'Automatic staging deferred: identical firmware was recorded under another version. Set the firmware version and rebuild.',
    'wifi_unsupported': 'Automatic staging deferred: firmware does not support the board’s saved Wi-Fi store. Use a compatible sketch and rebuild.',
    'device_unavailable': 'Automatic staging deferred: the device is unavailable or de-enrolled. Review its enrollment.',
    'signature': 'Automatic staging deferred: signature verification failed. Check that the worker signing key matches the OTA public key.',
    'storage_config': 'Automatic staging deferred: private OTA storage or verification key is not configured on the worker.',
    'storage_access': 'Automatic staging deferred: private OTA storage is unavailable or inaccessible. Check bucket privacy, connectivity and worker permissions.',
    'database': 'Automatic staging deferred: database unavailable or commit unconfirmed. Refresh Recover builds before retrying.',
    'unknown': 'Automatic staging deferred: unexpected worker error. Check worker configuration and storage; private error details are not displayed.',
}
_STAGE_KNOWN = {
    'Wi-Fi settings changed during the build. Build again.': 'settings_changed',
    'Device connection host changed during the build. Build again.': 'host_changed',
    'OTA certificate changed during the build. Build again.': 'ca_changed',
    'Approved build source, worker image or OTA certificate changed. Build again.': 'profile_changed',
    'Build image cannot be decrypted.': 'image_decrypt',
    'Build image integrity check failed.': 'image_integrity',
    'Choose a newer major.minor.patch version.': 'version_old',
    'Upload verified, but this version already contains different firmware. Build a newer version.': 'version_occupied',
    'Identical firmware already exists for another version. Change ASTRA_FIRMWARE_VERSION, rebuild and sign again.': 'duplicate_image',
    'Identical firmware is already bound to another version. Change ASTRA_FIRMWARE_VERSION, rebuild and sign again.': 'duplicate_image',
    'This board requires firmware supporting its saved Wi-Fi store.': 'wifi_unsupported',
    'Select an enrolled device.': 'device_unavailable',
    'Configure private OTA storage and a verification key on the server.': 'storage_config',
    'Cannot reach Supabase Storage. Retry shortly.': 'storage_access',
    'Cannot verify Supabase bucket privacy.': 'storage_access',
    'OTA requires a private Supabase bucket. Do not enable public access.': 'storage_access',
}

def staging_error_code(error):
    from releases import ReleaseVerificationError
    if isinstance(error, ReleaseVerificationError): return 'signature'
    if isinstance(error, (sqlite3.Error, psycopg.Error)): return 'database'
    if isinstance(error, OSError): return 'storage_access'
    if isinstance(error, ValueError):
        message = str(error)
        if re.fullmatch(r'Supabase Storage HTTP [1-5][0-9][0-9]\. Check the private OTA bucket, object and server permissions\.', message): return 'storage_access'
        if re.fullmatch(r'[A-Za-z0-9_-]{1,64}: identical firmware already recorded as [0-9A-Za-z.-]+\. Change ASTRA_FIRMWARE_VERSION, rebuild and sign the new image\.', message): return 'duplicate_image'
        return _STAGE_KNOWN.get(message, 'unknown')
    return 'unknown'


def _queue_url():
    url = os.getenv('ASTRA_BUILD_DATABASE_URL')
    if not url:
        raise ValueError('Durable build database is not configured.')
    return url


def _key():
    master = credential_vault.decode_key(os.getenv('ASTRA_CREDENTIAL_VAULT_KEY'))
    return hmac.new(master, b'ASTRA-UNO-BUILD-IMAGE/1', hashlib.sha256).digest()


def source_profile_pin(bundle, image, auto_stage=False):
    """Bind queue claims to a reviewed source bundle and immutable worker image."""
    if (not isinstance(bundle,str) or not re.fullmatch(r'[a-f0-9]{64}',bundle) or
        not isinstance(image,str) or not re.fullmatch(r'sha256:[a-f0-9]{64}',image)):
        raise ValueError('Configure the reviewed immutable worker image and source bundle.')
    profile=hashlib.sha256(f'ASTRA-UNO-BUILD-PROFILE/4-MISSING-WIFI\n{bundle}\n{image}\n'.encode('ascii')).hexdigest()
    if auto_stage:
        return hashlib.sha256(f'ASTRA-AUTO-STAGE/1\n{profile}\n'.encode('ascii')).hexdigest()
    return profile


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
    @contextmanager
    def transaction(self):
        try:
            with closing(self.connect()) as db, db:
                yield db
        except psycopg.Error:
            # A commit can be uncertain: never automatically replay a mutation.
            raise sqlite3.OperationalError('Build database unavailable or commit unconfirmed. Check Recover builds.') from None
    def heartbeat(self, worker, source, ca):
        with self.transaction() as db:
            db.execute('''INSERT INTO astra_private.uno_build_workers(id,source_digest,ca_fingerprint,last_seen)
                VALUES(%s,%s,%s,now()) ON CONFLICT(id) DO UPDATE SET
                source_digest=excluded.source_digest,ca_fingerprint=excluded.ca_fingerprint,last_seen=now()''',
                (worker,source,ca))
    def online(self, source, ca):
        with self.transaction() as db:
            return bool(db.execute('''SELECT 1 FROM astra_private.uno_build_workers
                WHERE source_digest=%s AND ca_fingerprint=%s AND last_seen > now()-interval '75 seconds' LIMIT 1''',
                (source,ca)).fetchone())
    def put_source(self, encoded):
        if not isinstance(encoded,str) or len(encoded)>700000:
            raise ValueError('Sketch must be a single UTF-8 .ino file up to 512 KiB.')
        try:
            raw=base64.b64decode(encoded,validate=True)
            if not 0<len(raw)<=512*1024 or b'\0' in raw:raise ValueError()
            raw.decode('utf-8')
        except (ValueError,UnicodeDecodeError):
            raise ValueError('Sketch must be a single UTF-8 .ino file up to 512 KiB.') from None
        digest=hashlib.sha256(raw).hexdigest();nonce=os.urandom(12)
        encrypted=AESGCM(_key()).encrypt(nonce,raw,('ASTRA-SKETCH/1\n'+digest).encode('ascii'))
        with self.transaction() as db:
            db.execute("""INSERT INTO astra_private.uno_build_sources(digest,nonce,source)
                VALUES(%s,%s,%s) ON CONFLICT(digest) DO UPDATE SET nonce=excluded.nonce,source=excluded.source""",(digest,nonce,encrypted))
        return {'source_digest':digest}
    def get_source(self, digest):
        if not isinstance(digest,str) or not re.fullmatch(r'[a-f0-9]{64}',digest):
            raise ValueError('Invalid sketch digest.')
        with self.transaction() as db:
            row=db.execute('SELECT nonce,source FROM astra_private.uno_build_sources WHERE digest=%s',(digest,)).fetchone()
        if not row:raise ValueError('Sketch unavailable. Upload it again.')
        try: raw=AESGCM(_key()).decrypt(bytes(row[0]),bytes(row[1]),('ASTRA-SKETCH/1\n'+digest).encode('ascii'))
        except Exception:raise ValueError('Sketch cannot be decrypted.') from None
        if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(),digest):
            raise ValueError('Sketch integrity check failed.')
        return raw
    def enqueue(self, device, target, source, revision, host, ca, source_ref=None):
        job=secrets.token_hex(16)
        with self.transaction() as db:
            db.execute('''INSERT INTO astra_private.uno_build_jobs
                (id,device,target,source_digest,revision,ping_host,ca_fingerprint,state,source_ref)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'queued',%s)''',
                (job,device,target,source,revision,host,ca,source_ref))
        return job
    def enqueue_batch(self, target, source, entries, source_ref=None):
        jobs=[dict(job=secrets.token_hex(16), device=item['device']) for item in entries]
        rows=[]
        for job,entry in zip(jobs,entries):
            nonce=cipher=None
            if entry.get('wifi_override') is not None:
                raw=credential_vault._serialize(entry['wifi_override']['ssid'],entry['wifi_override']['password'])
                nonce=os.urandom(12)
                cipher=AESGCM(_key()).encrypt(nonce,raw,b'ASTRA-BUILD-WIFI/1\n'+_aad(job['job'],entry['device'],target))
            rows.append((job['job'],entry['device'],target,source,entry['revision'],entry['ping_host'],entry['ca_fingerprint'],source_ref,entry.get('header_overrides',''),nonce,cipher))
        with self.transaction() as db:
            with db.cursor() as cur:
                cur.executemany("""INSERT INTO astra_private.uno_build_jobs
                    (id,device,target,source_digest,revision,ping_host,ca_fingerprint,state,source_ref,header_overrides,wifi_nonce,wifi_override)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,'queued',%s,%s,%s,%s)""",rows)
        return jobs
    def build_wifi(self,job):
        if job.get('wifi_nonce') is None and job.get('wifi_override') is None:return None
        try:
            raw=AESGCM(_key()).decrypt(bytes(job['wifi_nonce']),bytes(job['wifi_override']),b'ASTRA-BUILD-WIFI/1\n'+_aad(job['id'],job['device'],job['target']))
            value=json.loads(raw)
            if not isinstance(value,dict) or set(value)!={'ssid','password'}:raise ValueError()
            credential_vault._serialize(value['ssid'],value['password'])
            return value
        except Exception:
            raise ValueError('Build Wi-Fi settings cannot be decrypted.') from None
    def status(self,job):
        with self.transaction() as db:
            row=db.execute('''SELECT state,device,target,revision,digest,size,error
                FROM astra_private.uno_build_jobs WHERE id=%s''',(job,)).fetchone()
        if not row or row[0] == 'discarded':
            raise ValueError('Build unavailable or already finished.')
        status='building' if row[0] in ('queued','building') else row[0]
        return {k:v for k,v in zip(('status','device','target','revision','digest','size','error'),
                                    (status,*row[1:])) if v is not None}
    def status_batch(self, jobs):
        if (not isinstance(jobs,list) or not 1<=len(jobs)<=1000 or
            any(not isinstance(j,str) or not re.fullmatch(r'[a-f0-9]{32}',j) for j in jobs) or len(set(jobs))!=len(jobs)):
            raise ValueError('Select 1–1000 distinct build jobs.')
        with self.transaction() as db:
            rows=db.execute("""SELECT id,state,device,target,digest,error FROM astra_private.uno_build_jobs
                               WHERE id=ANY(%s)""",(jobs,)).fetchall()
        found={r[0]:dict(zip(('job','status','device','target','digest','error'),r)) for r in rows}
        if len(found)!=len(jobs) or any(found[j]['status']=='discarded' for j in jobs):
            raise ValueError('A build is unavailable. Refresh and review again.')
        return {'jobs':[found[j] for j in jobs]}

    def recent(self, cursor=None):
        """List pending builds with a stable creation-time/id keyset cursor.

        Concurrent staging/discards cannot make older rows disappear from later
        pages. New jobs before the cursor appear on refresh, not in later pages.
        """
        where=''
        params=[]
        if cursor is not None:
            if (not isinstance(cursor,dict) or set(cursor)!={'created','job'} or
                not isinstance(cursor['created'],str) or not isinstance(cursor['job'],str) or
                not re.fullmatch(r'[a-f0-9]{32}',cursor['job']) or
                not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z',cursor['created'])):
                raise ValueError('Invalid build recovery cursor.')
            try:datetime.datetime.strptime(cursor['created'],'%Y-%m-%dT%H:%M:%S.%fZ')
            except ValueError:raise ValueError('Invalid build recovery cursor.') from None
            where=' AND (created_at,id)<(%s::timestamptz,%s)'
            params=[cursor['created'],cursor['job']]
        with self.transaction() as db:
            rows=db.execute("""SELECT id,device,target,state,revision,digest,size,error,
                           CAST(EXTRACT(EPOCH FROM created_at) AS bigint),
                           to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
                           FROM astra_private.uno_build_jobs
                           WHERE state IN ('queued','building','ready','failed','staged')"""+where+
                           ' ORDER BY created_at DESC,id DESC LIMIT 201',params).fetchall()
        keys=('job','device','target','status','revision','digest','size','error','created')
        visible=rows[:200]
        next_cursor={'created':visible[-1][9],'job':visible[-1][0]} if len(rows)>200 else None
        return {'jobs':[dict(zip(keys,row[:9])) for row in visible], 'next_cursor':next_cursor}
    def discard(self,job):
        with self.transaction() as db:
            # Fences running workers. An already staged image is never deleted.
            changed=db.execute('''UPDATE astra_private.uno_build_jobs SET state='discarded',image=NULL,nonce=NULL,wifi_nonce=NULL,wifi_override=NULL,
                       lease_id=NULL,lease_until=NULL,updated_at=now()
                       WHERE id=%s AND state IN ('queued','building','ready','failed')''',(job,)).rowcount
        return {'discarded':changed==1}
    def claim(self, source, ca):
        lease=secrets.token_hex(16)
        with self.transaction() as db:
            # Exhausted leases fail rather than being restarted indefinitely.
            db.execute('''UPDATE astra_private.uno_build_jobs SET state='failed',error='Worker stopped repeatedly; review and retry.',
                       wifi_nonce=NULL,wifi_override=NULL,lease_id=NULL,lease_until=NULL,updated_at=now() WHERE state='building'
                       AND lease_until < now() AND attempts >= %s''',(MAX_ATTEMPTS,))
            row=db.execute('''WITH picked AS (
                SELECT id FROM astra_private.uno_build_jobs WHERE source_digest=%s AND ca_fingerprint=%s
                  AND (state='queued' OR (state='building' AND lease_until < now())) AND attempts < %s
                ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
                UPDATE astra_private.uno_build_jobs j SET state='building',lease_id=%s,
                  lease_until=now()+(%s * interval '1 second'),attempts=j.attempts+1,updated_at=now()
                FROM picked WHERE j.id=picked.id RETURNING j.id,j.device,j.target,j.source_digest,
                  j.revision,j.ping_host,j.ca_fingerprint,j.source_ref,j.header_overrides,j.wifi_nonce,j.wifi_override''',
                (source,ca,MAX_ATTEMPTS,lease,LEASE_SECONDS)).fetchone()
        if not row:return None
        return dict(zip(('id','device','target','source_digest','revision','ping_host','ca_fingerprint','source_ref','header_overrides','wifi_nonce','wifi_override'),row),lease=lease)
    def finish(self, job, image=None, error_code='build_failed'):
        if error_code not in BUILD_ERRORS:
            raise ValueError('Invalid build error code.')
        if image is not None:
            nonce=os.urandom(12); encrypted=AESGCM(_key()).encrypt(nonce,image,_aad(job['id'],job['device'],job['target']))
            digest=hashlib.sha256(image).hexdigest();size=len(image);state='ready';error=None
        else:
            nonce=encrypted=digest=size=None;state='failed';error=BUILD_ERRORS[error_code]
        with self.transaction() as db:
            return db.execute('''UPDATE astra_private.uno_build_jobs SET state=%s,nonce=%s,image=%s,digest=%s,size=%s,
                     error=%s,wifi_nonce=NULL,wifi_override=NULL,lease_id=NULL,lease_until=NULL,updated_at=now() WHERE id=%s AND state='building' AND lease_id=%s
                     AND lease_until > now()''',
                     (state,nonce,encrypted,digest,size,error,job['id'],job['lease'])).rowcount==1
    def authorize_signatures(self, entries, pins):
        """Approve exact ready image digests, atomically, without holding signing keys."""
        if not isinstance(entries,list) or not 1<=len(entries)<=1000:
            raise ValueError('Select 1–1000 ready builds to sign.')
        seen=set()
        with self.transaction() as db:
            for entry in entries:
                if (not isinstance(entry,dict) or set(entry)!={'job','digest'} or
                    not isinstance(entry['job'],str) or not re.fullmatch(r'[a-f0-9]{32}',entry['job']) or
                    not isinstance(entry['digest'],str) or not re.fullmatch(r'[a-f0-9]{64}',entry['digest']) or
                    entry['job'] in seen):
                    raise ValueError('Invalid or duplicate build selection.')
                seen.add(entry['job'])
                row=db.execute("""SELECT state,digest,source_digest,ca_fingerprint FROM astra_private.uno_build_jobs
                                  WHERE id=%s FOR UPDATE""",(entry['job'],)).fetchone()
                if (not row or row[0]!='ready' or not hmac.compare_digest(row[1] or '',entry['digest']) or
                    not hmac.compare_digest(row[2],pins[0]) or not hmac.compare_digest(row[3],pins[1])):
                    raise ValueError('A selected build changed or is no longer ready. Refresh the review.')
                db.execute("UPDATE astra_private.uno_build_jobs SET sign_digest=%s,updated_at=now() WHERE id=%s",
                           (entry['digest'],entry['job']))
        return {'authorized':len(entries)}

    def auto_candidate(self, source, ca):
        with self.transaction() as db:
            row=db.execute("""SELECT id,device,target,digest FROM astra_private.uno_build_jobs
                WHERE state='ready' AND sign_digest=digest AND source_digest=%s AND ca_fingerprint=%s
                AND updated_at < now()-interval '5 seconds' ORDER BY updated_at,id LIMIT 1""",(source,ca)).fetchone()
        return dict(zip(('job','device','target','digest'),row)) if row else None

    def defer_auto_stage(self, job, error_code='unknown'):
        message = STAGING_ERRORS.get(error_code, STAGING_ERRORS['unknown'])
        with self.transaction() as db:
            db.execute("""UPDATE astra_private.uno_build_jobs SET updated_at=now(), error=%s
                WHERE id=%s AND state='ready'""",(message,job))

    def stage(self, fleet, job, signature, pins):
        if not isinstance(signature,str) or not re.fullmatch('[a-fA-F0-9]{128}',signature):
            raise ValueError('Invalid release signature.')
        # One holder at a time; a lost connection rolls back. Fleet upload still
        # validates the signature and checks the latest credential revision.
        with self.transaction() as db:
            row=db.execute('''SELECT device,target,revision,nonce,image,digest,source_digest,ca_fingerprint,ping_host FROM astra_private.uno_build_jobs
                               WHERE id=%s AND state='ready' FOR UPDATE''',(job,)).fetchone()
            if not row:raise ValueError('Build unavailable or not ready.')
            device,target,revision,nonce,ciphertext,digest,source,ca,ping_host=row
            if not hmac.compare_digest(source,pins[0]) or not hmac.compare_digest(ca,pins[1]):
                raise ValueError('Approved build source, worker image or OTA certificate changed. Build again.')
            try:
                image=AESGCM(_key()).decrypt(bytes(nonce),bytes(ciphertext),_aad(job,device,target))
            except Exception:
                raise ValueError('Build image cannot be decrypted.') from None
            if not hmac.compare_digest(hashlib.sha256(image).hexdigest(),digest):
                raise ValueError('Build image integrity check failed.')
            result=fleet.upload(device,target,image,bytes.fromhex(signature),expected_revision=revision,expected_ping_host=ping_host,expected_ca=ca)
            db.execute("UPDATE astra_private.uno_build_jobs SET state='staged',image=NULL,nonce=NULL,error=NULL,updated_at=now() WHERE id=%s",(job,))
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
        profile=source_profile_pin(self.base.bundle_digest(),os.getenv('ASTRA_APPROVED_WORKER_IMAGE'),
                                   os.getenv('ASTRA_MANAGED_AUTO_STAGE')=='1')
        return profile, cert.fingerprint(hashes.SHA256()).hex()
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
        if not isinstance(source_digest,str) or not re.fullmatch(r'[a-f0-9]{64}',source_digest):
            raise ValueError('Invalid sketch digest.')
        if not hmac.compare_digest(source_digest,self.source_digest()):
            self.queue.get_source(source_digest)  # Verify availability, decryption and digest.
        pem=os.environ['ASTRA_OTA_CA_PEM'];cert=x509.load_pem_x509_certificate(pem.encode('ascii'))
        return pem,cert.fingerprint(hashes.SHA256()).hex()
    def preview(self,fleet,devices,target,source):
        import managed_build
        pem,ca=self.validate_request(target,source)
        if (not isinstance(devices,list) or not 1<=len(devices)<=1000 or
            any(not isinstance(d,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',d) for d in devices) or len(set(devices))!=len(devices)):
            raise ValueError('Select 1–1000 distinct enrolled devices.')
        rows=[]
        with fleet.managed_build_reader(target,allow_missing_wifi=True) as read:
            for device in devices:
                config=None
                try:
                    config=read(device)
                    managed_build._worker.make_header(device,config['token'],config['ssid'] or 'temporary',config['password'] or '',target,pem,config['ping_host'])
                    rows.append(dict(device=device,ready=True,revision=config['revision'],wifi_required=config['revision']==0,ping_host=config['ping_host'],ca_fingerprint=ca))
                except ValueError as error:rows.append(dict(device=device,ready=False,error=str(error)))
                finally:
                    if config is not None:config.clear()
        return dict(target=target,source_digest=source,devices=rows)
    def start(self,fleet,device,target,source,approved_revision,approved_host,approved_ca):
        _,ca=self.validate_request(target,source)
        config=fleet.managed_build_config(device,target)
        try:
            if (type(approved_revision) is not int or config['revision']!=approved_revision or
                config['ping_host']!=approved_host or not isinstance(approved_ca,str) or not hmac.compare_digest(ca,approved_ca)):
                raise ValueError('The reviewed settings changed. Review the header again.')
            profile,current_ca=self._pins()
            if not hmac.compare_digest(ca,current_ca):
                raise ValueError('The reviewed settings changed. Review the header again.')
            return {'job':self.queue.enqueue(device,target,profile,approved_revision,approved_host,ca,
                None if hmac.compare_digest(source,self.source_digest()) else source)}
        finally:config.clear()
    def start_batch(self,fleet,target,source,entries):
        _,ca=self.validate_request(target,source)
        if not isinstance(entries,list) or not 1<=len(entries)<=1000:
            raise ValueError('Select 1–1000 approved devices.')
        import managed_build
        if not managed_build._worker:
            raise ValueError('Managed builder source is unavailable.')
        source_bytes=(managed_build._worker.SKETCH.read_bytes() if hmac.compare_digest(source,self.source_digest())
                      else self.queue.get_source(source))
        supports_header=b'ASTRA_MANAGED_HEADER_OVERRIDES_V1' in source_bytes
        seen=set();clean=[]
        with fleet.managed_build_reader(target,allow_missing_wifi=True) as read:
            for entry in entries:
                if (not isinstance(entry,dict) or not {'device','revision','ping_host','ca_fingerprint'} <= set(entry) or set(entry)-{'device','revision','ping_host','ca_fingerprint','header_overrides','wifi_override'}):
                    raise ValueError('Invalid approved device review.')
                device=entry['device']
                if not isinstance(device,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',device) or device in seen:
                    raise ValueError('Select distinct enrolled devices.')
                seen.add(device)
                header=managed_build._worker.validate_header_overrides(entry.get('header_overrides'))
                wifi=entry.get('wifi_override')
                if wifi is not None:
                    if not isinstance(wifi,dict) or set(wifi)!={'ssid','password'}:
                        raise ValueError('Provide a new Wi-Fi network and password.')
                    credential_vault._serialize(wifi['ssid'],wifi['password'])
                if header and not supports_header:
                    raise ValueError('Selected sketch does not support editable header settings.')
                config=read(device)
                try:
                    if config['revision']==0 and wifi is None:
                        raise ValueError(f'{device}: enter Wi-Fi settings before building.')
                    if (type(entry['revision']) is not int or config['revision']!=entry['revision'] or
                        config['ping_host']!=entry['ping_host'] or not isinstance(entry['ca_fingerprint'],str) or
                        not hmac.compare_digest(ca,entry['ca_fingerprint'])):
                        raise ValueError(f'{device}: reviewed settings changed. Review again.')
                    clean.append(dict(device=device,revision=entry['revision'],ping_host=entry['ping_host'],ca_fingerprint=ca,header_overrides=header,wifi_override=wifi))
                finally:config.clear()
        # One database transaction: no partial batch if enqueue fails. The worker
        # rechecks credentials again before compiling each job.
        profile,current_ca=self._pins()
        if not hmac.compare_digest(ca,current_ca):
            raise ValueError('The reviewed settings changed. Review the header again.')
        source_ref=None if hmac.compare_digest(source,self.source_digest()) else source
        return {'jobs':self.queue.enqueue_batch(target,profile,clean,source_ref)}
    def upload_source(self, encoded):return self.queue.put_source(encoded)
    def authorize_signatures(self,entries,confirm):
        if confirm!='SIGN':raise ValueError('Type SIGN to authorize the worker to digitally sign.')
        if os.getenv('ASTRA_MANAGED_AUTO_STAGE')!='1':
            raise ValueError('The worker signer is not configured.')
        return self.queue.authorize_signatures(entries,self._pins())
    def status(self,job):return self.queue.status(job)
    def status_batch(self,jobs):return self.queue.status_batch(jobs)
    def list(self,cursor=None):return self.queue.recent(cursor)
    def discard(self,job):return self.queue.discard(job)
    def stage(self,fleet,job,signature):return self.queue.stage(fleet,job,signature,self._pins())


def run_one(queue, fleet, builder, source, ca_fingerprint, ca_pem):
    job=queue.claim(source,ca_fingerprint)
    if not job:return False
    config=None
    error_code='settings_unavailable'
    try:
        config=fleet.managed_build_config(job['device'],job['target'],allow_missing_wifi=True)
        error_code='settings_changed'
        if config['revision']!=job['revision'] or config['ping_host']!=job['ping_host']:
            raise ValueError('Reviewed credentials changed.')
        error_code='profile_changed'
        import managed_build
        manager=managed_build.ManagedBuilds()
        sketch_digest=manager.source_digest()
        bundle=manager.bundle_digest()
        image=os.getenv('ASTRA_WORKER_IMAGE')
        approved=os.getenv('ASTRA_APPROVED_WORKER_IMAGE')
        if (image!=approved or not hmac.compare_digest(source_profile_pin(bundle,image,os.getenv('ASTRA_MANAGED_AUTO_STAGE')=='1'),job['source_digest'])):
            raise ValueError('Approved worker profile changed.')
        error_code='build_failed'
        source_ref=job.get('source_ref')
        extra={}
        if source_ref:
            sketch=queue.get_source(source_ref)
            sketch_digest=source_ref
            extra['source_b64']=base64.b64encode(sketch).decode('ascii')
        if job.get('header_overrides'):
            extra['header_overrides']=job['header_overrides']
        wifi=queue.build_wifi(job)
        if config['revision']==0 and wifi is None:raise ValueError('Missing Wi-Fi override.')
        raw=builder(device=job['device'],token=config['token'],ssid=wifi['ssid'] if wifi else config['ssid'],password=wifi['password'] if wifi else config['password'],
                    version=job['target'],ca_pem=ca_pem,source_sha256=sketch_digest,bundle_sha256=bundle,
                    ping_host=config['ping_host'],timeout=900,**extra)
        queue.finish(job,package(raw))
    except Exception:
        # Exceptions can contain credentials. Persist only a generic error.
        queue.finish(job,error_code=error_code)
    finally:
        if config is not None:config.clear()
    return True


def load_auto_signer():
    """Optional persistent signer; never log the seed or derive a new key."""
    flag=os.getenv('ASTRA_MANAGED_AUTO_STAGE','')
    if not flag:return None
    if flag!='1':raise ValueError('Invalid automatic staging configuration.')
    seed=os.getenv('ASTRA_OTA_SIGNING_SEED','')
    public=os.getenv('ASTRA_OTA_PUBLIC_KEY','')
    if not re.fullmatch(r'[a-fA-F0-9]{64}',seed) or not re.fullmatch(r'[a-fA-F0-9]{64}',public):
        raise ValueError('Automatic staging requires the existing signing seed and public key.')
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed))
    if not hmac.compare_digest(key.public_key().public_bytes_raw(),bytes.fromhex(public)):
        raise ValueError('Automatic staging key does not match the configured OTA public key.')
    return key


def auto_stage_one(queue,fleet,key,source,ca):
    candidate=queue.auto_candidate(source,ca)
    if not candidate:return False
    try:
        from releases import signed_message
        signature=key.sign(signed_message(candidate['device'],'UNO R4 WiFi',candidate['target'],candidate['digest']))
        queue.stage(fleet,candidate['job'],signature.hex(),(source,ca))
    except Exception as error:
        # Keep the encrypted image for retry; persist a fixed safe message only.
        queue.defer_auto_stage(candidate['job'], staging_error_code(error))
    return True


def serve(queue, fleet, builder, source, ca_fingerprint, ca_pem, stop, poll_seconds=2, auto_signer=None, concurrency=1):
    """Run independent leased build slots and a separate staging loop.

    Every slot claims its own fenced job. The heartbeat and staging continue
    during long builds, including when only one build slot is configured.
    Threads finish any in-flight build before this function returns on shutdown.
    """
    if type(concurrency) is not int or not 1 <= concurrency <= 8:
        raise ValueError('Worker concurrency must be between 1 and 8.')
    worker=secrets.token_hex(16)
    def pulse():
        while not stop.is_set():
            try:queue.heartbeat(worker,source,ca_fingerprint)
            except Exception:pass
            stop.wait(20)
    def build_loop():
        while not stop.is_set():
            try:
                if not run_one(queue,fleet,builder,source,ca_fingerprint,ca_pem):stop.wait(poll_seconds)
            except Exception:
                # No sensitive output; retry transient database/storage failures.
                stop.wait(poll_seconds)
    def stage_loop():
        while not stop.is_set():
            try:
                if not auto_stage_one(queue,fleet,auto_signer,source,ca_fingerprint):stop.wait(poll_seconds)
            except Exception:
                stop.wait(poll_seconds)
    threads=[threading.Thread(target=pulse,daemon=True,name='astra-build-heartbeat')]
    threads.extend(threading.Thread(target=build_loop,name=f'astra-build-{i+1}') for i in range(concurrency))
    if auto_signer is not None:
        threads.append(threading.Thread(target=stage_loop,name='astra-build-staging'))
    for thread in threads:thread.start()
    for thread in threads:thread.join()
