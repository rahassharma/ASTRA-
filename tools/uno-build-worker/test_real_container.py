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

key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'test.invalid')])
cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
      .not_valid_before(datetime.datetime(2020,1,1)).not_valid_after(datetime.datetime(2030,1,1))
      .sign(key,hashes.SHA256())).public_bytes(serialization.Encoding.PEM).decode()
sketch=Path(__file__).resolve().parents[2]/'03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/astra_node_uno_r4_ble_PRODUCTION.ino'
image=container_build.build_one(device='CI-ISOLATED',token='z'*43,ssid='test-only',password='test-password',
    version='9.8.7',ca_pem=cert,source_sha256=hashlib.sha256(sketch.read_bytes()).hexdigest(),ping_host=None,timeout=900)
assert b'CI-ISOLATED' in image and b'z'*43 in image and b'9.8.7' in image
print('Network-isolated container compiled a synthetic UNO firmware; image was not saved or uploaded.')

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
