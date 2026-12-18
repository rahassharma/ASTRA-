"""Synthetic tests for the managed build/sign/stage flow. No Arduino or cloud."""
import base64
import datetime
import hashlib
import json
import os
import unittest
from unittest.mock import patch
import managed_build
import credential_vault
from releases import signed_message, inspect_shared_uno
import test_live
import uno_pack
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

class ImmediateThread:
    def __init__(self, target, **kwargs):self.target=target
    def start(self):self.target()

class ManagedBuildTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_live.LiveTests(methodName='runTest');self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.key=os.urandom(32)
        signing=Ed25519PrivateKey.generate(); name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'test.invalid')])
        cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(signing.public_key()).serial_number(1)
              .not_valid_before(datetime.datetime(2020,1,1)).not_valid_after(datetime.datetime(2030,1,1)).sign(signing,None))
        ca=cert.public_bytes(serialization.Encoding.PEM).decode()
        self.enterContext(patch.dict(os.environ,{'ASTRA_MANAGED_BUILDER':'1','ASTRA_OTA_CA_PEM':ca,'ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(self.key).decode()}))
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
    def preview(self):
        return self.fx.fleet.admin({'action':'build_preview','devices':['node'],'target':'3.0.5','source_digest':self.manager.source_digest()})['devices'][0]
    def start(self):
        reviewed=self.preview()
        return self.fx.fleet.admin({'action':'build_start','device':'node','target':'3.0.5','source_digest':self.manager.source_digest(),
                                    'approved_revision':reviewed.get('revision'), 'approved_host':reviewed.get('ping_host'),
                                    'approved_ca':reviewed.get('ca_fingerprint')})['job']
    def status(self,job):return self.fx.fleet.admin({'action':'build_status','job':job})
    def signature(self,digest,device='node'):
        return self.fx.key.sign(signed_message(device,'UNO R4 WiFi','3.0.5',digest)).hex()
    def update_wifi(self):
        self.fx.fleet.sync_wifi_credentials(self.token,{'device':'node','revision':2,'ssid':'new ssid','password':'new pass'})
    def test_authenticated_checkin_captures_missing_token_without_exposure(self):
        with self.fx.fleet.connect() as db:
            db.execute("DELETE FROM device_token_vault WHERE device='node'")
        beat={'device':'node','firmware':'3.0.4','mode':'Auto','ota':True,'relay':False,'ble_connected':False}
        with self.assertRaises(PermissionError):self.fx.fleet.heartbeat('x'*43,beat)
        with self.fx.fleet.connect(False) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM device_token_vault WHERE device='node'").fetchone())
        with patch.dict(os.environ,{'ASTRA_CREDENTIAL_VAULT_KEY':'invalid'}):
            self.fx.fleet.heartbeat(self.token,beat)
        with self.fx.fleet.connect(False) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM device_token_vault WHERE device='node'").fetchone())
        self.fx.fleet.heartbeat(self.token,beat)
        with self.fx.fleet.connect(False) as db:
            row=db.execute("SELECT ciphertext FROM device_token_vault WHERE device='node'").fetchone()
            self.assertIsNotNone(row)
            self.assertNotIn(self.token.encode(),bytes(row[0]))
            self.assertEqual(credential_vault.token_for_worker(db,self.key,'node'),self.token)
        self.assertNotIn(self.token,json.dumps(self.fx.fleet.snapshot()))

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
    def test_changed_sketch_ca_or_connection_host_refuses_staging(self):
        from types import SimpleNamespace
        job=self.start();status=self.status(job);signature=self.signature(status['digest'])
        stage={'action':'build_stage','job':job,'signature':signature}
        with patch.object(self.manager,'bundle_digest',return_value='0'*64):
            with self.assertRaisesRegex(ValueError,'sketch or OTA certificate changed'):
                self.fx.fleet.admin(stage)
        name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'another-test.invalid')])
        signing=Ed25519PrivateKey.generate()
        changed=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(signing.public_key()).serial_number(2)
            .not_valid_before(datetime.datetime(2020,1,1)).not_valid_after(datetime.datetime(2030,1,1)).sign(signing,None)
            .public_bytes(serialization.Encoding.PEM).decode())
        with patch.dict(os.environ,{'ASTRA_OTA_CA_PEM':changed}):
            with self.assertRaisesRegex(ValueError,'sketch or OTA certificate changed'):
                self.fx.fleet.admin(stage)
        with self.fx.fleet.connect() as db:db.execute("INSERT INTO firebase_links(device,seq) VALUES('node',0)")
        self.fx.fleet.cloud=SimpleNamespace(host='changed.invalid')
        with self.assertRaisesRegex(ValueError,'connection host changed'):
            self.fx.fleet.admin(stage)
        self.assertEqual(self.status(job)['status'],'ready')
        self.fx.fleet.cloud=None
        with self.fx.fleet.connect() as db:db.execute("DELETE FROM firebase_links WHERE device='node'")
        self.assertEqual(self.fx.fleet.admin(stage)['digest'],status['digest'])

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
    def test_changed_connection_host_after_queue_refuses_offer(self):
        from types import SimpleNamespace
        job=self.start();status=self.status(job)
        self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        self.fx.fleet.admin({'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5','digest':status['digest'],'confirm':'INSTALL'})
        with self.fx.fleet.connect() as db:db.execute("INSERT INTO firebase_links(device,seq) VALUES('node',0)")
        self.fx.fleet.cloud=SimpleNamespace(host='changed.invalid',status={'state':'Synced'})
        result=self.fx.fleet.heartbeat(self.token,{'device':'node','firmware':'3.0.4','mode':'Auto','ota':True,'relay':False,'ble_connected':False})
        self.fx.fleet.cloud=None
        self.assertEqual(result,{})
        row=self.fx.fleet.snapshot()['jobs'][0]
        self.assertEqual((row['status'],row['ota_error']),('Failed','OTA_BUILD_CONFIG_CHANGED'))

    def test_changed_ota_ca_after_staging_refuses_queue(self):
        job=self.start();status=self.status(job)
        self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        params={'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5','digest':status['digest'],'confirm':'INSTALL'}
        with patch.dict(os.environ,{'ASTRA_OTA_CA_PEM':'invalid-test-ca'}):
            with self.assertRaisesRegex(ValueError,'certificate or device connection changed'):
                self.fx.fleet.admin(params)
        self.assertEqual(self.fx.fleet.snapshot()['jobs'],[])
        self.fx.fleet.admin(params)

    def test_changed_ota_ca_after_queue_refuses_offer(self):
        job=self.start();status=self.status(job)
        self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        self.fx.fleet.admin({'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5','digest':status['digest'],'confirm':'INSTALL'})
        with patch.dict(os.environ,{'ASTRA_OTA_CA_PEM':'invalid-test-ca'}):
            result=self.fx.fleet.heartbeat(self.token,{'device':'node','firmware':'3.0.4','mode':'Auto','ota':True,'relay':False,'ble_connected':False})
        self.assertEqual(result,{})
        row=self.fx.fleet.snapshot()['jobs'][0]
        self.assertEqual((row['status'],row['ota_error']),('Failed','OTA_BUILD_CONFIG_CHANGED'))

    def test_changed_ota_ca_invalidates_outstanding_ticket(self):
        job=self.start();status=self.status(job)
        self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        self.fx.fleet.admin({'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5','digest':status['digest'],'confirm':'INSTALL'})
        offer=self.fx.fleet.heartbeat(self.token,{'device':'node','firmware':'3.0.4','mode':'Auto','ota':True,'relay':False,'ble_connected':False})
        with patch.dict(os.environ,{'ASTRA_OTA_CA_PEM':'invalid-test-ca'}):
            with self.assertRaises(PermissionError):self.fx.fleet.download(offer['ticket'])
        row=self.fx.fleet.snapshot()['jobs'][0]
        self.assertEqual((row['status'],row['ota_error']),('Failed','OTA_BUILD_CONFIG_CHANGED'))
        with self.assertRaises(PermissionError):self.fx.fleet.download(offer['ticket'])

    def test_changed_settings_refuse_queue(self):
        job=self.start();status=self.status(job)
        self.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.signature(status['digest'])})
        self.update_wifi()
        with self.assertRaisesRegex(ValueError,r'WIFI_CHANGED\|node\|2'):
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
    def test_preview_one_thousand_enrolled_boards_without_secrets(self):
        devices=['node']
        with self.fx.fleet.connect() as db:
            for i in range(999):
                device=f'n{i:04d}'; token=base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('=')
                db.execute("INSERT INTO devices(id,farm,model,credential,enrolled,firmware) VALUES(?,?,?,?,?,?)",
                           (device,'workflow-alice','UNO R4 WiFi',hashlib.sha256(token.encode()).hexdigest(),1,'3.0.4'))
                credential_vault.put(db,self.key,device,1,'private ssid','private pass')
                credential_vault.put_token(db,self.key,device,token)
                devices.append(device)
        review=self.fx.fleet.admin({'action':'build_preview','devices':devices,'target':'3.0.5','source_digest':self.manager.source_digest()})
        self.assertEqual(len(review['devices']),1000);self.assertTrue(all(row['ready'] for row in review['devices']))
        self.assertNotIn('private pass',json.dumps(review));self.assertNotIn('private ssid',json.dumps(review))
        with self.assertRaisesRegex(ValueError,'1000'):
            self.fx.fleet.admin({'action':'build_preview','devices':devices+['another'],'target':'3.0.5','source_digest':self.manager.source_digest()})
    def test_per_device_preview_masks_secrets_and_pins_review(self):
        reviewed=self.preview();self.assertTrue(reviewed['ready'])
        for secret in (self.token,'private ssid','private pass'):self.assertNotIn(secret,json.dumps(reviewed))
        start={'action':'build_start','device':'node','target':'3.0.5','source_digest':self.manager.source_digest(),
               'approved_revision':reviewed['revision'],'approved_host':reviewed['ping_host'],'approved_ca':reviewed['ca_fingerprint']}
        self.update_wifi()
        with self.assertRaisesRegex(ValueError,'reviewed settings changed'):self.fx.fleet.admin(start)
        latest=self.preview();start.update(approved_revision=latest['revision'],approved_ca='0'*64)
        with self.assertRaisesRegex(ValueError,'reviewed settings changed'):self.fx.fleet.admin(start)
        start.update(approved_ca=latest['ca_fingerprint'],approved_host='wrong.invalid')
        with self.assertRaisesRegex(ValueError,'reviewed settings changed'):self.fx.fleet.admin(start)
    def test_failures_do_not_expose_secrets_and_discard_releases_slot(self):
        def fail(**kwargs):raise RuntimeError('private pass')
        self.manager.build=fail
        job=self.start();status=self.status(job)
        self.assertEqual(status['status'],'failed');self.assertNotIn('private pass',json.dumps(status))
        self.fx.fleet.admin({'action':'build_discard','job':job})
        with self.assertRaises(ValueError):self.status(job)
    def test_http_build_actions_require_admin(self):
        reviewed=self.preview()
        start={'action':'build_start','device':'node','target':'3.0.5','source_digest':self.manager.source_digest(),
               'approved_revision':reviewed['revision'],'approved_host':reviewed['ping_host'],'approved_ca':reviewed['ca_fingerprint']}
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
        self.assertIn('No stored',self.preview()['error'])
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
