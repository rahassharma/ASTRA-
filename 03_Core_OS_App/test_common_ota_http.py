"""HTTP round-trip for opt-in common rollout, using synthetic local firmware."""
import hashlib
import http.client
import json
import os
import unittest
from unittest.mock import patch
import test_live
from test_common_ota import ota
from releases import signed_message

class CommonOtaHttpTests(unittest.TestCase):
    def setUp(self):
        self.fixture=test_live.LiveTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.enterContext(patch.dict(os.environ, {'ASTRA_EXPERIMENTAL_SHARED_OTA':'1'}))
        self.device=self.fixture.enroll()
        self.image=ota()
        self.digest=hashlib.sha256(self.image).hexdigest()
    def upload(self, mode, expected, auth=True):
        headers={'Content-Type':'application/octet-stream','X-Device-ID':'node',
                 'X-Firmware-Version':'3.0.5','X-OTA-Mode':mode,
                 'X-Release-Signature':self.fixture.key.sign(signed_message('node','UNO R4 WiFi','3.0.5',self.digest)).hex()}
        if auth: headers.update(self.fixture.admin)
        conn=http.client.HTTPConnection('127.0.0.1',self.fixture.port,timeout=5)
        try:
            conn.request('POST','/api/admin/ota-upload',self.image,headers)
            res=conn.getresponse();body=json.loads(res.read()); self.assertEqual(res.status,expected,body);return body
        finally: conn.close()
    def test_http_upload_queue_offer_and_one_use(self):
        data={'device':'node','firmware':'3.0.4','mode':'Autonomous','ota':True,'relay':False,'ble_connected':False,'identity_ready':True}
        self.fixture.post('fleet/check-in',data,self.device)
        self.upload('shared',401,False)
        self.upload('',400)
        self.upload('unknown',400)
        self.assertEqual(self.upload('shared',200)['digest'],self.digest)
        params={'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5',
                'confirm':'INSTALL','shared':True,'digest':self.digest}
        self.fixture.post('admin/fleet',params,self.fixture.admin)
        self.assertEqual(self.fixture.post('fleet/check-in',dict(data,identity_ready=False),self.device),{})
        ticket=self.fixture.post('fleet/check-in',data,self.device)['ticket']
        self.assertEqual(self.fixture.download(ticket,200,short=True),self.image)
        self.fixture.download(ticket,404,short=True)

if __name__=='__main__': unittest.main()
