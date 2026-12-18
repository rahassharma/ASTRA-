"""CI-only real compiler + signed OTA pipeline using synthetic credentials."""
import base64
import datetime
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa, ed25519
from cryptography.x509.oid import NameOID

spec = importlib.util.spec_from_file_location('worker', Path(__file__).with_name('worker.py'))
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
sys.path.insert(0,str(worker.ROOT/'03_Core_OS_App'))
import managed_build
from fleet import Fleet
from releases import signed_message

key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'test.invalid')])
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(1)
        .not_valid_before(datetime.datetime(2020,1,1)).not_valid_after(datetime.datetime(2030,1,1))
        .sign(key,hashes.SHA256())).public_bytes(serialization.Encoding.PEM).decode()
source = hashlib.sha256(worker.SKETCH.read_bytes()).hexdigest()
signing=ed25519.Ed25519PrivateKey.generate()

class ImmediateThread:
    def __init__(self,target,**kwargs):self.target=target
    def start(self):self.target()

with tempfile.TemporaryDirectory(prefix='astra-ci-') as tmp:
    os.environ.update(ASTRA_OTA_DIR=tmp, ASTRA_OTA_PUBLIC_KEY=signing.public_key().public_bytes_raw().hex(),
                      ASTRA_CREDENTIAL_VAULT_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode(),
                      ASTRA_MANAGED_BUILDER='1', ASTRA_OTA_CA_PEM=cert)
    fleet=Fleet(Path(tmp)/'fleet.db')
    fleet.member('alice',{'action':'sync','name':'Test farm'})
    token=fleet.admin({'action':'enroll','device':'CI-01','farm':'workflow-alice'})['credential']
    heartbeat={'device':'CI-01','firmware':'9.8.6','mode':'Auto','ota':True,'relay':False,'ble_connected':False}
    fleet.heartbeat(token,heartbeat)
    fleet.sync_wifi_credentials(token,{'device':'CI-01','revision':1,'ssid':'test-wifi','password':'test-only'})
    images=[]
    for device,device_token,ping_host in [('CI-01',token,None),('CI-02','y'*43,'test.invalid')]:
        image=worker.build_one(device=device,token=device_token,ssid='test-wifi',password='test-only',
                               version='9.8.7',ca_pem=cert,source_sha256=source,bundle_sha256=worker.bundle_digest(),timeout=900,ping_host=ping_host)
        assert device.encode() in image and device_token.encode() in image and b'9.8.7' in image
        images.append(image)
    assert images[0] != images[1]
    def use_compiled(**args):
        assert args['device']=='CI-01' and args['token']==token and args['ssid']=='test-wifi'
        return images[0]
    manager=managed_build.ManagedBuilds(build=use_compiled,thread_factory=ImmediateThread)
    reviewed=manager.preview(fleet,['CI-01'],'9.8.7',source)['devices'][0]
    assert reviewed['ready']
    job=manager.start(fleet,'CI-01','9.8.7',source,reviewed['revision'],reviewed['ping_host'],reviewed['ca_fingerprint'])['job']
    status=manager.status(job)
    assert status['status']=='ready' and 'image' not in status
    signature=signing.sign(signed_message('CI-01','UNO R4 WiFi','9.8.7',status['digest'])).hex()
    assert manager.stage(fleet,job,signature)['digest']==status['digest']
    fleet.admin({'action':'update','kind':'OTA','devices':['CI-01'],'target':'9.8.7',
                 'digest':status['digest'],'confirm':'INSTALL'})
    ticket=fleet.heartbeat(token,heartbeat)['ticket']
    image=fleet.download(ticket)
    assert hashlib.sha256(image).hexdigest()==status['digest']
    try: fleet.download(ticket)
    except PermissionError: pass
    else: raise AssertionError('OTA grant was reused')
print('Real synthetic Core and Firebase UNO builds; Core image packaged, signed, queued and downloaded once.')
