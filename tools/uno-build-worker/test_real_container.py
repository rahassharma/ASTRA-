"""CI: real one-shot Docker/Arduino build, synthetic identity and certificate."""
import datetime
import hashlib
import os
from pathlib import Path
import sys
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'03_Core_OS_App'))
import container_build
import managed_build

key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'test.invalid')])
cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
      .not_valid_before(datetime.datetime(2020,1,1)).not_valid_after(datetime.datetime(2030,1,1))
      .sign(key,hashes.SHA256())).public_bytes(serialization.Encoding.PEM).decode()
sketch=Path(__file__).resolve().parents[2]/'03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/astra_node_uno_r4_ble_PRODUCTION.ino'
args=dict(device='CI-ISOLATED',token='z'*43,ssid='test-only',password='test-password',
    version='9.8.7',ca_pem=cert,source_sha256=hashlib.sha256(sketch.read_bytes()).hexdigest(),bundle_sha256=managed_build.ManagedBuilds().bundle_digest(),ping_host=None,timeout=900)
try:
    image=container_build.build_one(**args)
except RuntimeError:
    # CI-only diagnostic in a second disposable container. Everything in this
    # script is synthetic; production worker output stays suppressed.
    import base64 as b64
    import subprocess
    from worker import make_header
    header=make_header(args['device'],args['token'],args['ssid'],args['password'],args['version'],args['ca_pem'])
    script=("set -e; id; mkdir -p /tmp/check/astra_node_uno_r4_ble_PRODUCTION; "
       "cp /opt/astra/03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/*.ino /tmp/check/astra_node_uno_r4_ble_PRODUCTION/; "
       "echo "+b64.b64encode(header).decode()+" | base64 -d > /tmp/check/astra_node_uno_r4_ble_PRODUCTION/arduino_secrets.h; "
       "arduino-cli compile --fqbn arduino:renesas_uno:unor4wifi --build-path /tmp/check/build --output-dir /tmp/check/out /tmp/check/astra_node_uno_r4_ble_PRODUCTION")
    command=['docker','run','--rm','--pull=never','--network=none','--read-only','--user=65532:65532',
       '--cap-drop=ALL','--security-opt=no-new-privileges','--pids-limit=128','--memory=1024m','--cpus=1',
       '--tmpfs','/tmp:rw,nosuid,nodev,size=512m,mode=1777','--entrypoint','/bin/sh',os.environ['ASTRA_WORKER_IMAGE'],'-c',script]
    try:
        result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=900,check=False)
        log=result.stdout.decode('utf-8',errors='replace')[-10000:]
    except Exception as exc:
        log='Diagnostic could not complete: '+type(exc).__name__
    print('::error::Synthetic-only isolated diagnostic: '+log.replace('%','%25').replace('\n','%0A').replace('\r','%0D'),flush=True)
    raise
assert b'CI-ISOLATED' in image and b'z'*43 in image and b'9.8.7' in image
# This proves the feature was compiled into the image, not hardware behavior.
assert b'ASTRA-WIFI-STORE-V1\0' in image, 'Wi-Fi provisioning marker missing from managed build'
# A real container must refuse a mismatched sketch or support bundle before
# compilation, not merely rely on host-side checks or synthetic mocks.
for field in ('source_sha256','bundle_sha256'):
    bad=dict(args,**{field:'0'*64})
    try:container_build.build_one(**bad)
    except RuntimeError:pass
    else:raise AssertionError('Container accepted an incorrect '+field)
print('Network-isolated container compiled a synthetic UNO firmware and rejected mismatched source pins; image was not saved or uploaded.')

# Exercise normal review/sign/stage/offer with the actual isolated output.
import base64
import tempfile
import managed_build
from fleet import Fleet
from releases import signed_message
from cryptography.hazmat.primitives.asymmetric import ed25519
class ImmediateThread:
    def __init__(self,target,**kwargs): self.target=target
    def start(self): self.target()
with tempfile.TemporaryDirectory(prefix='astra-sandbox-ci-') as tmp:
    signing=ed25519.Ed25519PrivateKey.generate()
    os.environ.update(ASTRA_OTA_DIR=tmp,ASTRA_OTA_PUBLIC_KEY=signing.public_key().public_bytes_raw().hex(),
                      ASTRA_CREDENTIAL_VAULT_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode(),
                      ASTRA_MANAGED_BUILDER='1',ASTRA_OTA_CA_PEM=cert)
    fleet=Fleet(Path(tmp)/'fleet.db');fleet.member('alice',{'action':'sync','name':'Synthetic'})
    credential=fleet.admin({'action':'enroll','device':'CI-ISOLATED','farm':'workflow-alice'})['credential']
    # The container image was built with synthetic token z*43; this fixture
    # verifies packaging/signing only, and is not a hardware compatibility test.
    beat={'device':'CI-ISOLATED','firmware':'9.8.6','mode':'Auto','ota':True,'relay':False,'ble_connected':False}
    fleet.heartbeat(credential,beat)
    fleet.sync_wifi_credentials(credential,{'device':'CI-ISOLATED','revision':1,'ssid':'test-only','password':'test-password'})
    manager=managed_build.ManagedBuilds(build=lambda **kwargs:image,thread_factory=ImmediateThread)
    source=manager.source_digest(); review=manager.preview(fleet,['CI-ISOLATED'],'9.8.7',source)['devices'][0]
    assert review['ready']
    job=manager.start(fleet,'CI-ISOLATED','9.8.7',source,review['revision'],review['ping_host'],review['ca_fingerprint'])['job']
    status=manager.status(job)
    assert status['status']=='ready' and 'image' not in status
    signature=signing.sign(signed_message('CI-ISOLATED','UNO R4 WiFi','9.8.7',status['digest'])).hex()
    manager.stage(fleet,job,signature)
    fleet.admin({'action':'update','kind':'OTA','devices':['CI-ISOLATED'],'target':'9.8.7',
                 'digest':status['digest'],'confirm':'INSTALL'})
    ticket=fleet.heartbeat(credential,beat)['ticket']
    assert hashlib.sha256(fleet.download(ticket)).hexdigest()==status['digest']
    try:fleet.download(ticket)
    except PermissionError:pass
    else:raise AssertionError('reused grant')
print('Isolated image passed synthetic review, signing, staging, INSTALL queue and one-use download.')
