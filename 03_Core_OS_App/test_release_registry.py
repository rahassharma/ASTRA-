"""Fail closed on an OTA storage write whose fleet transaction did not commit."""
import hashlib
import os
import unittest
from unittest.mock import patch
import test_live
from releases import signed_message
from test_common_ota import ota

class ReleaseRegistryTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_live.LiveTests(methodName='runTest')
        self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.headers=self.fx.enroll()
        self.token=self.headers['X-Device-Token']
        self.fx.fleet.heartbeat(self.token,{'device':'node','firmware':'3.0.4','mode':'Auto','ota':True})
        self.image=ota(False);self.digest=hashlib.sha256(self.image).hexdigest()
        self.signature=self.fx.key.sign(signed_message('node','UNO R4 WiFi','3.0.5',self.digest))
        self.request={'action':'update','kind':'OTA','devices':['node'],'target':'3.0.5',
                      'digest':self.digest,'confirm':'INSTALL'}

    def test_durable_mode_refuses_orphan_then_allows_idempotent_restage(self):
        with patch.dict(os.environ,{'ASTRA_MANAGED_BUILDER_MODE':'durable'}):
            with patch('fleet.audit',side_effect=RuntimeError('simulate failed transaction')):
                with self.assertRaises(RuntimeError):
                    self.fx.fleet.upload('node','3.0.5',self.image,self.signature)
            # Storage retains the immutable object but the fleet transaction rolled back.
            with self.fx.fleet.connect(False) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM ota_release_registry').fetchone()[0],0)
            with self.assertRaisesRegex(ValueError,'staging was not confirmed'):
                self.fx.fleet.admin(self.request)
            self.assertEqual(self.fx.fleet.snapshot()['jobs'],[])
            result=self.fx.fleet.upload('node','3.0.5',self.image,self.signature)
            self.assertEqual(result['digest'],self.digest)
            self.assertIn('batch',self.fx.fleet.admin(self.request))

    def test_missing_registry_invalidates_queued_offer_and_outstanding_ticket(self):
        self.fx.fleet.upload('node','3.0.5',self.image,self.signature)
        self.fx.fleet.admin(self.request)
        beat={'device':'node','firmware':'3.0.4','mode':'Auto','ota':True}
        offer=self.fx.fleet.heartbeat(self.token,beat)
        with self.fx.fleet.connect() as db:db.execute('DELETE FROM ota_release_registry')
        with patch.dict(os.environ,{'ASTRA_REQUIRE_RELEASE_REGISTRY':'1'}):
            with self.assertRaises(PermissionError):self.fx.fleet.download(offer['ticket'])
        row=self.fx.fleet.snapshot()['jobs'][0]
        self.assertEqual((row['status'],row['ota_error']),('Failed','OTA_STAGING_UNCONFIRMED'))
        with self.assertRaises(PermissionError):self.fx.fleet.download(offer['ticket'])

    def test_missing_registry_blocks_an_offer_before_ticket_creation(self):
        self.fx.fleet.upload('node','3.0.5',self.image,self.signature)
        self.fx.fleet.admin(self.request)
        with self.fx.fleet.connect() as db:db.execute('DELETE FROM ota_release_registry')
        with patch.dict(os.environ,{'ASTRA_REQUIRE_RELEASE_REGISTRY':'1'}):
            result=self.fx.fleet.heartbeat(self.token,{'device':'node','firmware':'3.0.4','mode':'Auto','ota':True})
        self.assertEqual(result,{})
        row=self.fx.fleet.snapshot()['jobs'][0]
        self.assertEqual((row['status'],row['ota_error']),('Failed','OTA_STAGING_UNCONFIRMED'))

    def test_explicit_registry_mode_covers_manual_uploads(self):
        with patch.dict(os.environ,{'ASTRA_REQUIRE_RELEASE_REGISTRY':'1'}):
            self.fx.fleet.upload('node','3.0.5',self.image,self.signature)
            self.assertIn('batch',self.fx.fleet.admin(self.request))

if __name__=='__main__':unittest.main()
