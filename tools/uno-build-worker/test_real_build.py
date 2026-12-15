"""CI-only real compiler test, synthetic credentials and untrusted test CA."""
import datetime
import hashlib
import importlib.util
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

spec = importlib.util.spec_from_file_location('worker', Path(__file__).with_name('worker.py'))
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'test.invalid')])
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(1)
        .not_valid_before(datetime.datetime(2020,1,1)).not_valid_after(datetime.datetime(2030,1,1))
        .sign(key,hashes.SHA256())).public_bytes(serialization.Encoding.PEM).decode()
digest = hashlib.sha256(worker.SKETCH.read_bytes()).hexdigest()
images=[]
for device,token,ping_host in [('CI-01','x'*43,None),('CI-02','y'*43,'test.invalid')]:
    image=worker.build_one(device=device,token=token,ssid='test-wifi',password='test-only',
                           version='9.8.7',ca_pem=cert,source_sha256=digest,timeout=900,ping_host=ping_host)
    assert device.encode() in image and token.encode() in image and b'9.8.7' in image
    images.append(image)
assert images[0] != images[1]
print('Two isolated UNO builds embedded distinct synthetic identities and the approved version.')
