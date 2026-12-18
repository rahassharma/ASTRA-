"""Experimental transactional encrypted credential record, not an HTTP API.

The caller must authenticate the device, own the database transaction, and
provide a durable encrypted database and securely managed key. No credentials
or decrypted records should be logged or put in telemetry. Admin token reveal
is an explicit, audited operation; Wi-Fi passwords remain worker-only.
"""
import base64
import binascii
import hmac
import json
import os
import re
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SCHEMA = '''CREATE TABLE IF NOT EXISTS wifi_credential_vault(
    device TEXT PRIMARY KEY, revision INTEGER NOT NULL CHECK(revision > 0),
    nonce BLOB NOT NULL, ciphertext BLOB NOT NULL)'''


def decode_key(value):
    """Parse a deployment-provided URL-safe base64 AES-256 key, without logging it."""
    if not isinstance(value, str):
        raise ValueError('Credential encryption key is not configured.')
    try:
        key = base64.b64decode(value, altchars=b'-_', validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('Invalid credential encryption key.') from None
    if len(key) != 32:
        raise ValueError('Invalid credential encryption key.')
    return key


def _device(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value):
        raise ValueError('Invalid device ID.')
    return value


def _revision(value):
    if type(value) is not int or not 1 <= value <= 0x7fffffffffffffff:
        raise ValueError('Invalid credential revision.')
    return value


def _serialize(ssid, password):
    if not isinstance(ssid, str) or not isinstance(password, str) or '\0' in ssid or '\0' in password:
        raise ValueError('Invalid Wi-Fi credentials.')
    try:
        ssid_len, pass_len = len(ssid.encode('utf-8')), len(password.encode('utf-8'))
    except UnicodeEncodeError:
        raise ValueError('Invalid Wi-Fi credentials.') from None
    if not 1 <= ssid_len <= 32 or pass_len > 64:
        raise ValueError('Invalid Wi-Fi credential length.')
    return json.dumps({'ssid':ssid, 'password':password}, ensure_ascii=True,
                      sort_keys=True, separators=(',', ':')).encode('ascii')


def _aad(device, revision):
    return f'ASTRA-WIFI-VAULT/1\n{device}\n{revision}'.encode('ascii')


def _decrypt(key, device, revision, nonce, ciphertext):
    try:
        return AESGCM(key).decrypt(bytes(nonce), bytes(ciphertext), _aad(device, revision))
    except (InvalidTag, ValueError, TypeError):
        raise ValueError('Credential record cannot be decrypted; check key and storage.') from None


def put(db, key, device, revision, ssid, password):
    """Store a newer device revision atomically within caller's write transaction.

    Equal revision is an idempotent retry only for identical credentials; older
    or conflicting data never overwrites a newer value. Returns the revision.
    """
    device=_device(device);revision=_revision(revision)
    if not db.in_transaction:
        raise ValueError('Credential update requires a serialized write transaction.')
    if not isinstance(key, bytes) or len(key)!=32:
        raise ValueError('Credential encryption key is not configured.')
    plaintext=_serialize(ssid,password)
    row=db.execute('SELECT revision,nonce,ciphertext FROM wifi_credential_vault WHERE device=?',(device,)).fetchone()
    if row:
        existing,nonce,ciphertext=row
        # Authenticate the existing record before replacing it, including when
        # a higher revision arrives under a misconfigured encryption key.
        old=_decrypt(key,device,existing,nonce,ciphertext)
        if revision < existing:
            raise ValueError('Stale credential revision.')
        if revision == existing:
            if not hmac.compare_digest(old,plaintext):
                raise ValueError('Conflicting credential revision.')
            return existing
    nonce=os.urandom(12)
    ciphertext=AESGCM(key).encrypt(nonce,plaintext,_aad(device,revision))
    db.execute('''INSERT INTO wifi_credential_vault VALUES(?,?,?,?)
        ON CONFLICT(device) DO UPDATE SET revision=excluded.revision,nonce=excluded.nonce,ciphertext=excluded.ciphertext''',
        (device,revision,nonce,ciphertext))
    return revision


def get_for_worker(db, key, device):
    """Return private fields only to an authorized isolated build worker."""
    device=_device(device)
    if not isinstance(key, bytes) or len(key)!=32:
        raise ValueError('Credential encryption key is not configured.')
    row=db.execute('SELECT revision,nonce,ciphertext FROM wifi_credential_vault WHERE device=?',(device,)).fetchone()
    if not row:
        raise ValueError('No stored Wi-Fi credentials for device.')
    revision,nonce,ciphertext=row
    try:
        result=json.loads(_decrypt(key,device,revision,nonce,ciphertext))
        if not isinstance(result,dict) or set(result)!={'ssid','password'}:
            raise ValueError()
        _serialize(result['ssid'],result['password'])
    except (ValueError, TypeError, KeyError):
        raise ValueError('Credential record cannot be decrypted; check key and storage.') from None
    return {'revision':revision,**result}

TOKEN_SCHEMA = '''CREATE TABLE IF NOT EXISTS device_token_vault(
    device TEXT PRIMARY KEY, nonce BLOB NOT NULL, ciphertext BLOB NOT NULL)'''


def put_token(db, key, device, token):
    """Save a token already authenticated by the caller."""
    device = _device(device)
    if not db.in_transaction:
        raise ValueError('Credential update requires a serialized write transaction.')
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError('Credential encryption key is not configured.')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        raise ValueError('Invalid device credential.')
    aad = ('ASTRA-DEVICE-TOKEN/1\n' + device).encode('ascii')
    row = db.execute('SELECT nonce,ciphertext FROM device_token_vault WHERE device=?', (device,)).fetchone()
    if row:
        try:
            existing = AESGCM(key).decrypt(bytes(row[0]), bytes(row[1]), aad)
        except (InvalidTag, ValueError, TypeError):
            raise ValueError('Credential record cannot be decrypted; check key and storage.') from None
        if not hmac.compare_digest(existing, token.encode('ascii')):
            raise ValueError('Conflicting device token record.')
        return
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, token.encode('ascii'), aad)
    db.execute('INSERT INTO device_token_vault VALUES(?,?,?)', (device, nonce, ciphertext))


def token_for_worker(db, key, device):
    device = _device(device)
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError('Credential encryption key is not configured.')
    row = db.execute('SELECT nonce,ciphertext FROM device_token_vault WHERE device=?', (device,)).fetchone()
    if not row:
        raise ValueError('No stored device credential.')
    try:
        plaintext = AESGCM(key).decrypt(bytes(row[0]), bytes(row[1]), ('ASTRA-DEVICE-TOKEN/1\n' + device).encode('ascii'))
        token = plaintext.decode('ascii')
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
            raise ValueError()
        return token
    except (InvalidTag, ValueError, UnicodeError, TypeError):
        raise ValueError('Credential record cannot be decrypted; check key and storage.') from None
