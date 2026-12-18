"""Opt-in Web Push for priority OTA notices. Generic payloads, never credentials.

At-least-once delivery: a process crash after sending can cause a duplicate.
Subscriptions and outbox use the fleet transaction store; they are not durable
unless that store is durable. Web Push requires HTTPS and user permission.
"""
import base64
import hashlib
import json
import os
import re
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization

ALLOWED_HOSTS = {'fcm.googleapis.com', 'updates.push.services.mozilla.com', 'web.push.apple.com'}


def public_key():
    pem = os.getenv('ASTRA_PUSH_VAPID_PRIVATE_KEY', '')
    subject = os.getenv('ASTRA_PUSH_VAPID_SUBJECT', '')
    if not pem or not re.fullmatch(r'(mailto:[^\s@]+@[^\s@]+|https://[^\s]+)', subject):
        raise ValueError('Push notifications are not configured on this server.')
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError()
        public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    except (ValueError, TypeError):
        raise ValueError('Push notifications are not configured on this server.') from None
    return base64.urlsafe_b64encode(public).rstrip(b'=').decode('ascii')


def decode_key(value, size):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        raise ValueError('Invalid push subscription.')
    try:
        raw = base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))
        if len(raw) != size or base64.urlsafe_b64encode(raw).rstrip(b'=').decode() != value:
            raise ValueError()
        return raw
    except (ValueError, TypeError):
        raise ValueError('Invalid push subscription.') from None


def validate(subscription):
    if not isinstance(subscription, dict) or set(subscription) != {'endpoint', 'keys'}:
        raise ValueError('Invalid push subscription.')
    endpoint, keys = subscription['endpoint'], subscription['keys']
    if not isinstance(endpoint, str) or len(endpoint) > 2048 or not isinstance(keys, dict) or set(keys) != {'p256dh', 'auth'}:
        raise ValueError('Invalid push subscription.')
    try:
        u = urlsplit(endpoint)
        if (u.scheme != 'https' or u.hostname not in ALLOWED_HOSTS or u.username or u.password or
            u.port not in (None,443) or not u.path.startswith('/') or u.query or u.fragment or
            any(ord(c) < 33 or ord(c) > 126 for c in endpoint)):
            raise ValueError()
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode_key(keys['p256dh'],65))
        decode_key(keys['auth'],16)
    except (ValueError, TypeError):
        raise ValueError('Invalid push subscription.') from None
    return endpoint, hashlib.sha256(endpoint.encode()).hexdigest()


def subscribe(db, owner, subscription, now):
    public_key()  # do not accept a subscription if the server cannot send
    endpoint, digest = validate(subscription)
    if not db.execute('SELECT 1 FROM push_subscriptions WHERE id=? AND owner=?',(digest,owner)).fetchone():
        if db.execute('SELECT COUNT(*) FROM push_subscriptions WHERE owner=?',(owner,)).fetchone()[0] >= 10:
            raise ValueError('This account already has ten push devices. Disable one first.')
    # A browser subscription is one endpoint, even when accounts are switched.
    # Old-owner delivery rows are cancelled when the endpoint changes ownership.
    db.execute('DELETE FROM push_deliveries WHERE subscription=? AND owner<>?', (digest,owner))
    db.execute('''INSERT INTO push_subscriptions VALUES(?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET owner=excluded.owner,endpoint=excluded.endpoint,
        p256dh=excluded.p256dh,auth=excluded.auth,updated=excluded.updated''',
        (digest,owner,endpoint,subscription['keys']['p256dh'],subscription['keys']['auth'],now))
    return {'enabled':True}


def unsubscribe(db, owner, subscription):
    _, digest = validate(subscription)
    db.execute('DELETE FROM push_deliveries WHERE subscription=? AND owner=?', (digest,owner))
    db.execute('DELETE FROM push_subscriptions WHERE id=? AND owner=?', (digest,owner))
    return {'enabled':False}


def enqueue(db, owner, ticket, now):
    return db.execute('''INSERT INTO push_deliveries
        (ticket,subscription,owner,status,attempts,next_attempt,lease_until)
        SELECT ?,id,?,'pending',0,?,0 FROM push_subscriptions WHERE owner=? ON CONFLICT DO NOTHING''',
        (ticket,owner,now,owner)).rowcount


def claim(fleet, now):
    with fleet.connect() as db:
        row = db.execute('''SELECT q.ticket,q.subscription,q.owner,q.attempts,s.endpoint,s.p256dh,s.auth
            FROM push_deliveries q JOIN push_subscriptions s ON s.id=q.subscription AND s.owner=q.owner
            JOIN support t ON t.id=q.ticket AND t.owner=q.owner
            WHERE q.status='pending' AND q.next_attempt<=? AND q.lease_until<=?
            ORDER BY q.next_attempt LIMIT 1''', (now,now)).fetchone()
        if not row: return None
        db.execute('UPDATE push_deliveries SET lease_until=? WHERE ticket=? AND subscription=?',
                   (now+120,row['ticket'],row['subscription']))
        return dict(row)


def send_one(row):
    # Enforce the allowlist again immediately before network access. pywebpush's
    # requests session must not follow redirects to attacker-controlled hosts.
    import requests
    from pywebpush import webpush, WebPushException
    from py_vapid import Vapid
    class NoRedirect(requests.Session):
        def post(self, *args, **kwargs):
            kwargs['allow_redirects'] = False
            return super().post(*args, **kwargs)
    subscription={'endpoint':row['endpoint'], 'keys':{'p256dh':row['p256dh'],'auth':row['auth']}}
    validate(subscription)
    try:
        response=webpush(subscription, data=json.dumps({'title':'ASTRA priority update',
            'body':'A device update needs your attention. Open ASTRA to view your inbox.'}),
            vapid_private_key=Vapid(private_key=serialization.load_pem_private_key(
                os.environ['ASTRA_PUSH_VAPID_PRIVATE_KEY'].encode(), password=None)),
            vapid_claims={'sub':os.environ['ASTRA_PUSH_VAPID_SUBJECT']},
            headers={'Urgency':'high'},ttl=86400,timeout=10,requests_session=NoRedirect())
        return 'sent' if 200 <= response.status_code < 300 else 'retry'
    except WebPushException as error:
        if error.response is not None and error.response.status_code in (404,410): return 'expired'
        return 'retry'


def process_one(fleet, now=None, sender=send_one):
    public_key()
    now = int(time.time()) if now is None else now
    row = claim(fleet, now)
    if not row: return False
    try:
        result=sender(row)
        if result not in ('sent','expired','retry'): result='retry'
    except Exception:
        result='retry'  # never expose subscription endpoints, responses, or keys
    with fleet.connect() as db:
        if result == 'expired':
            db.execute('DELETE FROM push_deliveries WHERE subscription=? AND owner=?', (row['subscription'],row['owner']))
            db.execute('DELETE FROM push_subscriptions WHERE id=? AND owner=?', (row['subscription'],row['owner']))
        elif result == 'sent':
            db.execute("UPDATE push_deliveries SET status='sent',lease_until=0 WHERE ticket=? AND subscription=? AND owner=?",
                       (row['ticket'],row['subscription'],row['owner']))
        else:
            delay=min(3600, 30 * 2**min(row['attempts'],7))
            db.execute('UPDATE push_deliveries SET attempts=attempts+1,next_attempt=?,lease_until=0 WHERE ticket=? AND subscription=? AND owner=?',
                       (now+delay,row['ticket'],row['subscription'],row['owner']))
    return True


def scheduler(fleet, stop):
    while not stop.is_set():
        try:
            worked=process_one(fleet)
        except Exception:
            worked=False
        stop.wait(0.1 if worked else 15)
