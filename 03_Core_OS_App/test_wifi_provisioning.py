import base64
import hashlib
import os
import struct
import unittest
from unittest.mock import patch
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import test_managed_build
import wifi_provisioning as provision
import uno_pack
from releases import inspect_wifi_uno

class WifiProvisioningTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_managed_build.ManagedBuildTests(methodName='runTest')
        self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.payload=dict(action='wifi_provision_packet',device='node',revision=1,challenge='ab'*12,
                          ssid='farm network',password='private-password')
    def test_packet_is_bound_to_device_challenge_revision_and_hides_credentials(self):
        result=self.fx.fx.fleet.member('alice',self.payload)
        raw=base64.b64decode(result['packet']);self.assertEqual(len(raw),130);self.assertEqual(result['revision'],2)
        for value in (self.payload['ssid'],self.payload['password'],self.fx.token):
            self.assertNotIn(value,result['packet'])
            self.assertNotIn(value.encode(),raw)
        key=hashlib.sha256(b'ASTRA-BLE-WIFI-KEY/1\0'+self.fx.token.encode()).digest()
        aad=b'ASTRA-WIFI/1\0node\0'+bytes.fromhex(self.payload['challenge'])+struct.pack('<I',2)
        decrypted=AESGCM(key).decrypt(raw[4:16],raw[16:],aad)
        self.assertEqual(decrypted[0],12);self.assertEqual(decrypted[1:13],b'farm network')
        self.assertEqual(decrypted[33],16);self.assertEqual(decrypted[34:50],b'private-password')
        for wrong in (aad+b'x', aad[:-1]+bytes([aad[-1]^1])):
            with self.assertRaises(Exception):AESGCM(key).decrypt(raw[4:16],raw[16:],wrong)
        # Server vault still has the board's last acknowledged credentials.
        cfg=self.fx.fx.fleet.managed_build_config('node','3.0.5')
        self.assertEqual((cfg['revision'],cfg['ssid']),(1,'private ssid'))
    def test_other_owner_and_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError):self.fx.fx.fleet.member('bob',self.payload)
        for field,value in [('revision',True),('revision',0xffffffff),('challenge','x'*24),
                            ('ssid','x'*33),('password','x'*65),('ssid','')]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.fx.fx.fleet.member('alice',dict(self.payload,**{field:value}))
    def test_ota_compatibility_latches_when_packet_issued(self):
        self.fx.fx.fleet.member('alice',self.payload)
        with self.fx.fx.fleet.connect(False) as db:
            self.assertTrue(db.execute("SELECT 1 FROM wifi_store_required WHERE device='node'").fetchone())
        raw=bytearray(512);raw[:4]=(0x20007000).to_bytes(4,'little');raw[4:8]=(0x4009).to_bytes(4,'little')
        old=uno_pack.package(bytes(raw))
        self.assertFalse(inspect_wifi_uno(old))
        raw[100:120]=b'ASTRA-WIFI-STORE-V1\0'
        compatible=uno_pack.package(bytes(raw))
        self.assertTrue(inspect_wifi_uno(compatible))
        with self.assertRaisesRegex(ValueError,'Wi-Fi store'):
            self.fx.fx.fleet.upload('node','3.0.5',old,bytes(64))
        # The marker is not signature authority: a fake signature must still fail.
        with self.assertRaises(ValueError):
            self.fx.fx.fleet.upload('node','3.0.5',compatible,bytes(64))

    def test_pending_ota_blocks_packet_and_does_not_latch(self):
        job=self.fx.start();status=self.fx.status(job)
        self.fx.fx.fleet.admin({'action':'build_stage','job':job,'signature':self.fx.signature(status['digest'])})
        self.fx.fx.fleet.admin({'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5','digest':status['digest'],'confirm':'INSTALL'})
        with self.assertRaisesRegex(ValueError,'pending firmware'):
            self.fx.fx.fleet.member('alice',self.payload)
        with self.fx.fx.fleet.connect(False) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM wifi_store_required WHERE device='node'").fetchone())

    def test_each_packet_uses_fresh_nonce(self):
        one=base64.b64decode(self.fx.fx.fleet.member('alice',self.payload)['packet'])
        two=base64.b64decode(self.fx.fx.fleet.member('alice',self.payload)['packet'])
        self.assertNotEqual(one[4:16],two[4:16])
if __name__=='__main__':unittest.main()
