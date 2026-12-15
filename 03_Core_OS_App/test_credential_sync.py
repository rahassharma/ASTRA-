"""Authenticated credential-sync tests; synthetic credentials, local DB only."""
import base64
import http.client
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import credential_vault
import test_live
import test_firebase

class CredentialSyncTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_live.LiveTests(methodName='runTest');self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.key=os.urandom(32)
        self.enterContext(patch.dict(os.environ,{'ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(self.key).decode()}))
        self.headers=self.fx.enroll()
        self.payload={'device':'node','revision':1,'ssid':'synthetic ssid','password':'synthetic password'}
    def post(self,payload,headers=None,expected=200):
        return self.fx.post('fleet/credentials',payload,{'Content-Type':'application/json',**(headers or self.headers)},expected)
    def test_token_saved_encrypted_at_enrollment_before_wifi_sync(self):
        with self.fx.fleet.connect(False) as db:
            self.assertEqual(credential_vault.token_for_worker(db,self.key,'node'),self.headers['X-Device-Token'])
            self.assertIsNone(db.execute("SELECT 1 FROM wifi_credential_vault WHERE device='node'").fetchone())
        self.assertNotIn(self.headers['X-Device-Token'].encode(),Path(self.fx.fleet.path).read_bytes())
        self.assertNotIn(self.headers['X-Device-Token'],json.dumps(self.fx.fleet.snapshot()))

    def test_authentication_revision_and_encrypted_storage(self):
        self.post(self.payload,{'X-Device-Token':'z'*43},403)
        self.assertEqual(self.post(self.payload),{'revision':1})
        self.assertEqual(self.post(self.payload),{'revision':1})
        self.post(dict(self.payload,password='other'),expected=400)
        self.assertEqual(self.post(dict(self.payload,revision=2,password='new secret')),{'revision':2})
        self.post(self.payload,expected=400)
        self.post(dict(self.payload,revision=3,extra='not allowed'),expected=400)
        with self.fx.fleet.connect(False) as db:
            record=credential_vault.get_for_worker(db,self.key,'node')
            self.assertEqual((record['revision'],record['password']),(2,'new secret'))
            self.assertEqual(credential_vault.token_for_worker(db,self.key,'node'),self.headers['X-Device-Token'])
            audit=json.dumps([dict(row) for row in db.execute('SELECT * FROM audit')])
        snapshot=self.fx.fleet.snapshot()
        node=next(d for d in snapshot['devices'] if d['id']=='node')
        self.assertTrue(snapshot['wifi_sync_enabled'])
        self.assertEqual((node['wifi_sync_revision'],node['wifi_sync_key_present']),(2,1))
        for secret in ('new secret','synthetic ssid',self.headers['X-Device-Token']):
            self.assertNotIn(secret,json.dumps(snapshot))
        raw=Path(self.fx.fleet.path).read_bytes()
        for secret in ('synthetic ssid','synthetic password','new secret',self.headers['X-Device-Token']):
            self.assertNotIn(secret.encode(),raw);self.assertNotIn(secret,audit)
        self.fx.fleet.admin({'action':'revoke','device':'node','reason':'test'})
        self.post(dict(self.payload,revision=3),expected=403)
        with self.fx.fleet.connect(False) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM device_token_vault').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM wifi_credential_vault').fetchone()[0],0)
    def test_corrupt_token_record_rolls_back_wifi_update(self):
        self.post(self.payload)
        with self.fx.fleet.connect() as db:
            db.execute("UPDATE device_token_vault SET ciphertext=? WHERE device='node'",(b'corrupt',))
        self.post(dict(self.payload,revision=2,password='new wifi'),expected=400)
        with self.fx.fleet.connect(False) as db:
            self.assertEqual(credential_vault.get_for_worker(db,self.key,'node')['revision'],1)
    def test_unconfigured_and_bad_content_never_store(self):
        with patch.dict(os.environ,{'ASTRA_CREDENTIAL_VAULT_KEY':''}):
            self.post(self.payload,expected=400)
        conn=http.client.HTTPConnection('127.0.0.1',self.fx.port,timeout=5)
        conn.request('POST','/api/fleet/credentials','ssid=secret',{'X-Device-Token':self.headers['X-Device-Token'],'Content-Type':'text/plain'})
        response=conn.getresponse();self.assertEqual(response.status,415);response.read();conn.close()
        with self.fx.fleet.connect(False) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM wifi_credential_vault').fetchone()[0],0)

class FirebaseCredentialSyncTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_firebase.FirebaseTests(methodName='runTest');self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.key=os.urandom(32)
        self.enterContext(patch.dict(os.environ,{'ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(self.key).decode()}))
        self.payload={'device':'uno','revision':1,'ssid':'test ssid','password':'test pass'}
    def test_firebase_authenticates_authority_and_revocation(self):
        with self.assertRaises(PermissionError):self.fx.fleet.sync_wifi_credentials('x'*43,self.payload)
        self.assertEqual(self.fx.fleet.sync_wifi_credentials(self.fx.token,self.payload),{'revision':1})
        with self.fx.fleet.connect(False) as db:
            self.assertEqual(credential_vault.token_for_worker(db,self.key,'uno'),self.fx.token)
        self.fx.data['nodes']['d_uno']['revoked']=1
        with self.assertRaises(PermissionError):self.fx.fleet.sync_wifi_credentials(self.fx.token,dict(self.payload,revision=2))
    def test_firebase_wrong_assignment_fails_without_storing(self):
        self.fx.data['nodes']['d_uno']['farm']['id']='workflow-bob'
        with self.assertRaises(PermissionError):self.fx.fleet.sync_wifi_credentials(self.fx.token,self.payload)
        with self.fx.fleet.connect(False) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM wifi_credential_vault').fetchone()[0],0)

if __name__=='__main__':unittest.main()
