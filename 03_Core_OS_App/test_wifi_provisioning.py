import base64
import hashlib
import os
import struct
import unittest
from unittest.mock import patch
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import test_managed_build
import wifi_provisioning as provision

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
    def test_each_packet_uses_fresh_nonce(self):
        one=base64.b64decode(self.fx.fx.fleet.member('alice',self.payload)['packet'])
        two=base64.b64decode(self.fx.fx.fleet.member('alice',self.payload)['packet'])
        self.assertNotEqual(one[4:16],two[4:16])
if __name__=='__main__':unittest.main()
