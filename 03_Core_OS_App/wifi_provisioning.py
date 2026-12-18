"""Authenticated encrypted BLE Wi-Fi packets; no credential persistence here.

Farmer authenticates to Core over HTTPS. The board owns the revision/challenge;
only the board can decrypt and commit the update. The server learns credentials
while preparing the packet but does not store them until the board checks in.
"""
import base64
import binascii
import hashlib
import os
import re
import struct
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def packet(device, token, revision, challenge, ssid, password):
    if not isinstance(device,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',device):
        raise ValueError('Invalid device.')
    if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):
        raise ValueError('Device credential is unavailable.')
    if type(revision) is not int or not 1<=revision<0xffffffff:
        raise ValueError('Invalid device revision.')
    if not isinstance(challenge,str) or not re.fullmatch('[0-9a-f]{24}',challenge):
        raise ValueError('Invalid device challenge.')
    if not isinstance(ssid,str) or not isinstance(password,str) or '\0' in ssid or '\0' in password:
        raise ValueError('Invalid Wi-Fi settings.')
    try:
        network=ssid.encode('utf-8');secret=password.encode('utf-8')
    except UnicodeEncodeError:
        raise ValueError('Invalid Wi-Fi settings.') from None
    if not 1<=len(network)<=32 or len(secret)>64:
        raise ValueError('Wi-Fi network must fit 32 bytes and password 64 bytes.')
    revision_bytes=struct.pack('<I',revision+1)
    nonce=os.urandom(12)
    key=hashlib.sha256(b'ASTRA-BLE-WIFI-KEY/1\0'+token.encode('ascii')).digest()
    aad=b'ASTRA-WIFI/1\0'+device.encode('ascii')+b'\0'+bytes.fromhex(challenge)+revision_bytes
    payload=bytes([len(network)])+network.ljust(32,b'\0')+bytes([len(secret)])+secret.ljust(64,b'\0')
    data=revision_bytes+nonce+AESGCM(key).encrypt(nonce,payload,aad)
    assert len(data)==130
    return {'packet':base64.b64encode(data).decode('ascii'),'revision':revision+1}
