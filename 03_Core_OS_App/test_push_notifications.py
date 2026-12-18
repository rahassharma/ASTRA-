import base64
import json
import os
import unittest
from unittest.mock import patch

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import push_notifications as push
import test_ota_reports


def b64(raw): return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()

class PushTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_ota_reports.ReportTests(methodName='runTest')
        self.fx.setUp(); self.addCleanup(self.fx.doCleanups)
        key=ec.generate_private_key(ec.SECP256R1())
        pem=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        self.enterContext(patch.dict(os.environ, {'ASTRA_PUSH_VAPID_PRIVATE_KEY':pem,'ASTRA_PUSH_VAPID_SUBJECT':'mailto:test@example.com'}))
        receiver=ec.generate_private_key(ec.SECP256R1()).public_key()
        self.subscription={'endpoint':'https://fcm.googleapis.com/fcm/send/synthetic-example',
            'keys':{'p256dh':b64(receiver.public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)),
                    'auth':b64(b'a'*16)}}
    def subscribe(self,owner='alice'):
        return self.fx.fx.fleet.member(owner,{'action':'push_subscribe','subscription':self.subscription})
    def queue_failed(self):
        fleet=self.fx.fx.fleet; batch=self.fx.queue()
        with fleet.connect() as db:
            db.execute("UPDATE jobs SET status='Failed' WHERE batch=? AND device='one'",(batch,))
            db.execute("UPDATE jobs SET status='Cancelled' WHERE batch=? AND device='two'",(batch,))
        result=fleet.admin({'action':'ota_report_notify','batch':batch,'confirm':'SEND'})
        return batch,result
    def test_opt_in_enqueue_retry_and_idempotence(self):
        self.assertTrue(self.subscribe()['enabled'])
        batch,result=self.queue_failed(); self.assertEqual((result['already_sent'],result['push_queued']),(1,0))
        with self.fx.fx.fleet.connect(False) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM push_deliveries').fetchone()[0],1)
        again=self.fx.fx.fleet.admin({'action':'ota_report_notify','batch':batch,'confirm':'SEND'})
        self.assertEqual((again['already_sent'],again['push_queued']),(1,0))
        fleet=self.fx.fx.fleet
        self.assertTrue(push.process_one(fleet,now=100000,sender=lambda row:'retry'))
        self.assertFalse(push.process_one(fleet,now=100029,sender=lambda row:'sent'))
        self.assertTrue(push.process_one(fleet,now=100030,sender=lambda row:'sent'))
        with fleet.connect(False) as db:
            row=db.execute('SELECT status,attempts FROM push_deliveries').fetchone()
            self.assertEqual(tuple(row),('sent',1))
        self.assertTrue(fleet.member('alice',{'action':'push_unsubscribe','subscription':self.subscription})['enabled'] is False)
    def test_real_encryption_no_redirect_and_generic_message(self):
        self.subscribe();self.queue_failed(); calls=[]
        def fake_post(session,url,**kwargs):
            calls.append((url,kwargs)); response=requests.Response();response.status_code=201;return response
        with patch.object(requests.Session,'post',fake_post):
            self.assertTrue(push.process_one(self.fx.fx.fleet,now=100000))
        self.assertEqual(len(calls),1);url,kwargs=calls[0]
        self.assertFalse(kwargs['allow_redirects']); self.assertEqual(kwargs['headers']['Urgency'],'high')
        self.assertEqual(kwargs['headers']['Content-Encoding'],'aes128gcm')
        self.assertNotIn(b'device update', kwargs['data'])
        with self.fx.fx.fleet.connect(False) as db:
            self.assertEqual(db.execute('SELECT status FROM push_deliveries').fetchone()[0],'sent')
    def test_forbidden_urls_and_other_accounts_cannot_remove(self):
        for endpoint in ('https://127.0.0.1/private','https://fcm.googleapis.com.evil.test/a',
                         'https://fcm.googleapis.com:444/a','http://fcm.googleapis.com/a',
                         'https://fcm.googleapis.com/a?url=x'):
            sub={**self.subscription,'endpoint':endpoint}
            with self.assertRaises(ValueError): push.validate(sub)
        self.subscribe()
        self.fx.fx.fleet.member('bob',{'action':'push_unsubscribe','subscription':self.subscription})
        with self.fx.fx.fleet.connect(False) as db:
            self.assertEqual(db.execute('SELECT owner FROM push_subscriptions').fetchone()[0],'alice')
        self.subscribe('bob')
        with self.fx.fx.fleet.connect(False) as db:
            self.assertEqual(db.execute('SELECT owner FROM push_subscriptions').fetchone()[0],'bob')
    def test_missing_config_and_expired_endpoint(self):
        with patch.dict(os.environ,{'ASTRA_PUSH_VAPID_PRIVATE_KEY':''}):
            with self.assertRaises(ValueError):self.subscribe()
        self.subscribe();self.queue_failed()
        push.process_one(self.fx.fx.fleet,now=100000,sender=lambda row:'expired')
        with self.fx.fx.fleet.connect(False) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0],0)


class PushHttpTests(unittest.TestCase):
    def test_authenticated_registration_and_service_worker(self):
        import http.client
        import test_live
        fx=test_live.LiveTests(methodName='runTest');fx.setUp();self.addCleanup(fx.doCleanups)
        key=ec.generate_private_key(ec.SECP256R1())
        pem=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        self.enterContext(patch.dict(os.environ,{'ASTRA_PUSH_VAPID_PRIVATE_KEY':pem,'ASTRA_PUSH_VAPID_SUBJECT':'mailto:test@example.com'}))
        conn=http.client.HTTPConnection('127.0.0.1',fx.port,timeout=5)
        try:
            conn.request('GET','/astra-push-sw.js');response=conn.getresponse();body=response.read()
            self.assertEqual(response.status,200);self.assertIn(b'showNotification',body)
            self.assertIn('javascript',response.getheader('Content-Type'))
        finally:conn.close()
        fx.post('fleet/member',{'action':'push_config'},expected=403)
        config=fx.post('fleet/member',{'action':'push_config'},fx.alice)
        self.assertEqual(len(base64.urlsafe_b64decode(config['public_key']+'='*(-len(config['public_key'])%4))),65)
        receiver=ec.generate_private_key(ec.SECP256R1()).public_key()
        sub={'endpoint':'https://fcm.googleapis.com/fcm/send/synthetic-http',
             'keys':{'p256dh':b64(receiver.public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)),
                     'auth':b64(b'b'*16)}}
        self.assertTrue(fx.post('fleet/member',{'action':'push_subscribe','subscription':sub},fx.alice)['enabled'])
        self.assertFalse(fx.post('fleet/member',{'action':'push_unsubscribe','subscription':sub},fx.alice)['enabled'])

if __name__=='__main__':unittest.main()
