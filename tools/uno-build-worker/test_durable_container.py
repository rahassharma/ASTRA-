"""CI-only synthetic PostgreSQL queue -> real isolated compiler -> signed OTA.

Requires the disposable localhost PostgreSQL service and the CI Docker image.
Never connects to production, writes real credentials, or flashes hardware.
"""
import base64
from contextlib import contextmanager
import datetime
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import psycopg
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.x509.oid import NameOID
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'03_Core_OS_App'))
import container_build
import durable_build
import managed_build
import postgres_fleet
import native_fleet
from fleet import Fleet, SCHEMA
from ota_reports import freeze_due
from releases import signed_message

url=os.environ['ASTRA_TEST_POSTGRES_URL']
native=os.getenv('ASTRA_TEST_NATIVE_FLEET')=='1'
if not url.startswith('postgresql://postgres:postgres@localhost:5432/'):
    raise RuntimeError('Only disposable CI localhost PostgreSQL is allowed.')
def connect(_):return psycopg.connect(url,sslmode='disable',connect_timeout=5)
with connect(url) as db:
    sql=Path(durable_build.__file__).with_name('supabase_build_queue.sql').read_text()
    db.execute('\n'.join(line for line in sql.splitlines() if not line.startswith('REVOKE ALL')))
    db.execute('''CREATE TABLE IF NOT EXISTS astra_private.fleet_image (
      singleton boolean PRIMARY KEY CHECK(singleton),image bytea NOT NULL,updated_at timestamptz NOT NULL DEFAULT now())''')
    db.execute('DELETE FROM astra_private.fleet_image')
    db.execute('DELETE FROM astra_private.uno_build_jobs')
    db.execute('DELETE FROM astra_private.uno_build_workers')
    if native:
        db.execute('DROP SCHEMA IF EXISTS astra_fleet_v1 CASCADE')
        db.execute(Path(native_fleet.__file__).with_name('native_fleet_schema.sql').read_text())
if not native:postgres_fleet.initialize(url,SCHEMA,connector=connect)
real=postgres_fleet.transaction
@contextmanager
def transaction(url,schema,freeze,write=True):
    with real(url,schema,freeze,write,connector=connect) as db:yield db
ca_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'test.invalid')])
cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key()).serial_number(1)
      .not_valid_before(datetime.datetime(2020,1,1)).not_valid_after(datetime.datetime(2030,1,1))
      .sign(ca_key,hashes.SHA256())).public_bytes(serialization.Encoding.PEM).decode()
signing=ed25519.Ed25519PrivateKey.generate()
with tempfile.TemporaryDirectory(prefix='astra-ci-synthetic-') as tmp, patch.dict(os.environ,{
    'ASTRA_FLEET_POSTGRES_URL':url,'ASTRA_BUILD_DATABASE_URL':url,
    'ASTRA_EXPERIMENTAL_NATIVE_FLEET':'1' if native else '',
    'ASTRA_MANAGED_AUTO_STAGE':'1' if native else '',
    'ASTRA_OTA_SIGNING_SEED':signing.private_bytes_raw().hex() if native else '',
    'ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(os.urandom(32)).decode(),
    'ASTRA_MANAGED_BUILDER':'1','ASTRA_MANAGED_BUILDER_MODE':'durable','ASTRA_OTA_CA_PEM':cert,'ASTRA_OTA_DIR':tmp,
    'ASTRA_APPROVED_WORKER_IMAGE':os.environ['ASTRA_WORKER_IMAGE'],
    'ASTRA_OTA_PUBLIC_KEY':signing.public_key().public_bytes_raw().hex()}), patch('postgres_fleet.transaction',transaction),patch('native_fleet.open_postgres',connect):
    fleet=Fleet();fleet.member('alice',{'action':'sync','name':'Synthetic'})
    token=fleet.admin({'action':'enroll','device':'SYNTHETIC-UNO','farm':'workflow-alice'})['credential']
    beat={'device':'SYNTHETIC-UNO','firmware':'3.0.4','mode':'Auto','ota':True,'relay':False,'ble_connected':False}
    fleet.heartbeat(token,beat)
    fleet.sync_wifi_credentials(token,{'device':'SYNTHETIC-UNO','revision':1,'ssid':'fixture network','password':'fixture password'})
    queue=durable_build.Queue(connect)
    worker_path=Path(__file__).with_name('run_durable_worker.py')
    worker_spec=importlib.util.spec_from_file_location('durable_worker_preflight_integration',worker_path)
    worker_module=importlib.util.module_from_spec(worker_spec);worker_spec.loader.exec_module(worker_module)
    worker_module.check_databases(queue,url,connect_fleet=connect)
    manager=durable_build.DurableBuilds(managed_build.ManagedBuilds(),queue)
    source,ca=manager._pins();queue.heartbeat('synthetic-worker',source,ca)
    assert manager.configured()
    # Exercise an uploaded compatible sketch, not just the built-in digest.
    sketch_bytes=(Path(managed_build.__file__).with_name('astra_node_uno_r4_v4') / 'astra_node_uno_r4_v4.ino').read_bytes()
    sketch=manager.upload_source(base64.b64encode(sketch_bytes).decode())['source_digest']
    assert sketch==hashlib.sha256(sketch_bytes).hexdigest()
    review=manager.preview(fleet,['SYNTHETIC-UNO'],'4.0.0',sketch)['devices'][0]
    headers='#define ASTRA_MOISTURE_AIR_RAW 15000\n#define ASTRA_MOISTURE_WATER_RAW 7000\n#define ASTRA_RELAY_ACTIVE_LOW 0\n'
    entries=[dict(device='SYNTHETIC-UNO',revision=review['revision'],ping_host=review['ping_host'],
                  ca_fingerprint=review['ca_fingerprint'],header_overrides=headers)]
    job=manager.start_batch(fleet,'4.0.0',sketch,entries)['jobs'][0]['job']
    assert manager.status(job)['status']=='building'
    assert durable_build.run_one(queue,fleet,container_build.build_one,source,ca,cert)
    status=manager.status(job)
    if status['status']!='ready':raise AssertionError('Synthetic isolated build failed: '+str(status.get('error')))
    with connect(url) as db:
        encrypted=bytes(db.execute('SELECT image FROM astra_private.uno_build_jobs WHERE id=%s',(job,)).fetchone()[0])
    assert token.encode() not in encrypted and b'fixture password' not in encrypted
    sig=signing.sign(signed_message('SYNTHETIC-UNO','UNO R4 WiFi','4.0.0',status['digest']))
    other_image='sha256:'+('0'*64 if os.environ['ASTRA_WORKER_IMAGE']!='sha256:'+'0'*64 else '1'*64)
    with patch.dict(os.environ,{'ASTRA_APPROVED_WORKER_IMAGE':other_image}):
        try:manager.stage(fleet,job,sig.hex())
        except ValueError as error:
            assert 'changed' in str(error)
        else:raise AssertionError('Changed worker image was accepted for staging')
    assert manager.status(job)['status']=='ready'
    if native:
        manager.authorize_signatures([{'job':job,'digest':status['digest']}], 'SIGN')
        with connect(url) as db:
            db.execute("UPDATE astra_private.uno_build_jobs SET updated_at=now()-interval '10 seconds' WHERE id=%s",(job,))
        assert durable_build.auto_stage_one(queue,fleet,durable_build.load_auto_signer(),source,ca)
        assert manager.status(job)['status']=='staged'
    else:
        staged=manager.stage(fleet,job,sig.hex());assert staged['digest']==status['digest']
    fleet.admin({'action':'update','kind':'OTA','devices':['SYNTHETIC-UNO'],'target':'4.0.0','digest':status['digest'],'confirm':'INSTALL'})
    offer=fleet.heartbeat(token,beat);image=fleet.download(offer['ticket'])
    assert hashlib.sha256(image).hexdigest()==status['digest']
print('Synthetic durable queue, '+('native fleet' if native else 'fleet image')+', real isolated UNO compile, encrypted storage, signature, OTA offer and download passed.')
