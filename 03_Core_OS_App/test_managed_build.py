"""Synthetic tests for the managed build/sign/stage flow. No Arduino or cloud."""
import base64
import hashlib
import json
import os
import unittest
from unittest.mock import patch
import managed_build
from releases import signed_message, inspect_shared_uno
import test_live
import uno_pack

class ImmediateThread:
    def __init__(self, target, **kwargs):self.target=target
    def start(self):self.target()

class ManagedBuildTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_live.LiveTests(methodName='runTest');self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.key=os.urandom(32)
        self.enterContext(patch.dict(os.environ,{'ASTRA_MANAGED_BUILDER':'1','ASTRA_OTA_CA_PEM':'test-only','ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(self.key).decode()}))
        self.headers=self.fx.enroll();self.token=self.headers['X-Device-Token']
        self.fx.fleet.heartbeat(self.token,{'device':'node','firmware':'3.0.4','mode':'Auto','ota':True,'relay':False,'ble_connected':False})
        self.fx.fleet.sync_wifi_credentials(self.token,{'device':'node','revision':1,'ssid':'private ssid','password':'private pass'})
        def build(**args):
            self.assertEqual(args['token'],self.token);self.assertIsNone(args['ping_host'])
            data=bytearray(512);data[:4]=(0x20007000).to_bytes(4,'little');data[4:8]=(0x4009).to_bytes(4,'little')
            data[32:32+len(args['ssid'])]=args['ssid'].encode()
            return bytes(data)
        self.manager=managed_build.ManagedBuilds(build=build,thread_factory=ImmediateThread)
        self.enterContext(patch.object(managed_build,'MANAGED_BUILDS',self.manager))
    def start(self):
        return self.fx.fleet.admin({'action':'build_start','device':'node','target':'3.0.5','source_digest':self.manager.source_digest()})['job']
    def status(self,job):return self.fx.fleet.admin({'action':'build_status','job':job})
    def signature(self,digest,device='node'):
        return self.fx.key.sign(signed_message(device,'UNO R4 WiFi','3.0.5',digest)).hex()
    def update_wifi(self):
        self.fx.fleet.sync_wifi_credentials(self.token,{'device':'node','revision':2,'ssid':'new ssid','password':'new pass'})
    def test_build_sign_stage_queue_and_offer(self):
        job=self.start();status=self.status(job)
        self.assertEqual(status['status'],'ready');self.assertNotIn('image',status)
        for secret in (self.token,'private ssid','private pass'):self.assertNotIn(secret,json.dumps(status))
        with self.assertRaises(ValueError):self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'],'other')})
        result=self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        self.assertEqual(result['digest'],status['digest'])
        params={'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5','digest':status['digest'],'confirm':'INSTALL'}
        self.fx.fleet.admin(params)
        response=self.fx.fleet.heartbeat(self.token,{'device':'node','firmware':'3.0.4','mode':'Auto','ota':True,'relay':False,'ble_connected':False})
        image=self.fx.fleet.download(response['ticket']);self.assertEqual(hashlib.sha256(image).hexdigest(),status['digest'])
        self.assertFalse(inspect_shared_uno(image))
    def test_changed_settings_refuse_stage_and_queued_offer(self):
        job=self.start();status=self.status(job);self.update_wifi()
        with self.assertRaisesRegex(ValueError,'changed'):self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        self.fx.fleet.admin({'action':'build_discard','job':job})
        job=self.start();status=self.status(job)
        self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        self.fx.fleet.admin({'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5','digest':status['digest'],'confirm':'INSTALL'})
        self.fx.fleet.sync_wifi_credentials(self.token,{'device':'node','revision':3,'ssid':'third','password':'secret'})
        result=self.fx.fleet.heartbeat(self.token,{'device':'node','firmware':'3.0.4','mode':'Auto','ota':True,'relay':False,'ble_connected':False})
        self.assertEqual(result,{})
    def test_changed_settings_refuse_queue(self):
        job=self.start();status=self.status(job)
        self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        self.update_wifi()
        with self.assertRaisesRegex(ValueError,'changed'):
            self.fx.fleet.admin({'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5','digest':status['digest'],'confirm':'INSTALL'})
        self.assertEqual(self.fx.fleet.snapshot()['jobs'],[])
    def test_changed_settings_invalidate_outstanding_ticket(self):
        job=self.start();status=self.status(job)
        self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        self.fx.fleet.admin({'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5','digest':status['digest'],'confirm':'INSTALL'})
        offer=self.fx.fleet.heartbeat(self.token,{'device':'node','firmware':'3.0.4','mode':'Auto','ota':True,'relay':False,'ble_connected':False})
        self.update_wifi()
        with self.assertRaises(PermissionError):self.fx.fleet.download(offer['ticket'])
        row=self.fx.fleet.snapshot()['jobs'][0]
        self.assertEqual((row['status'],row['ota_error']),('Failed','OTA_CREDENTIALS_CHANGED'))
    def test_failures_do_not_expose_secrets_and_discard_releases_slot(self):
        def fail(**kwargs):raise RuntimeError('private pass')
        self.manager.build=fail
        job=self.start();status=self.status(job)
        self.assertEqual(status['status'],'failed');self.assertNotIn('private pass',json.dumps(status))
        self.fx.fleet.admin({'action':'build_discard','job':job})
        with self.assertRaises(ValueError):self.status(job)
    def test_http_build_actions_require_admin(self):
        start={'action':'build_start','device':'node','target':'3.0.5','source_digest':self.manager.source_digest()}
        self.fx.post('admin/fleet',start,expected=401)
        job=self.fx.post('admin/fleet',start,self.fx.admin)['job']
        status=self.fx.post('admin/fleet',{'action':'build_status','job':job},self.fx.admin)
        self.assertEqual(status['status'],'ready')
        self.fx.post('admin/fleet',{'action':'build_stage','job':job,'signature':self.signature(status['digest'])},expected=401)
        result=self.fx.post('admin/fleet',{'action':'build_stage','job':job,'signature':self.signature(status['digest'])},self.fx.admin)
        self.assertEqual(result['digest'],status['digest'])
    def test_wrong_source_disabled_missing_private_settings(self):
        with self.assertRaisesRegex(ValueError,'source'):
            self.fx.fleet.admin({'action':'build_start','device':'node','target':'3.0.5','source_digest':'0'*64})
        with patch.dict(os.environ,{'ASTRA_MANAGED_BUILDER':'0'}):
            with self.assertRaisesRegex(ValueError,'not configured'):self.start()
        with self.fx.fleet.connect() as db:db.execute('DELETE FROM wifi_credential_vault')
        with self.assertRaisesRegex(ValueError,'No stored'):self.start()

class UnoPackTests(unittest.TestCase):
    def test_python_container_accepted_by_browser_decoder(self):
        import subprocess
        from pathlib import Path
        raw=bytearray(4096);raw[:4]=(0x20007000).to_bytes(4,'little');raw[4:8]=(0x4009).to_bytes(4,'little')
        for i in range(8,len(raw)):raw[i]=i%251
        image=uno_pack.package(bytes(raw));self.assertFalse(inspect_shared_uno(image))
        js="""const vm=require('vm'),fs=require('fs');vm.runInThisContext(fs.readFileSync(process.argv[1],'utf8')+'\\nglobalThis.ota=AstraOta');const b=fs.readFileSync(0);process.stdout.write(Buffer.from(ota.packageImage('UNO R4 WiFi','test.ota',b)));"""
        self.assertEqual(subprocess.check_output(['node','-e',js,str(Path(__file__).parent/'admin/ota.js')],input=image),image)

if __name__=='__main__':unittest.main()
