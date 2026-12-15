"""Experimental shared-image gates. No devices, cloud writes or real firmware."""
import hashlib
import base64
import subprocess
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zlib
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fleet import Fleet
from releases import COMMON_UNO_MARKER, inspect_shared_uno, signed_message


def ota(tag=True):
    raw=bytearray(256)
    raw[:4]=(0x20007000).to_bytes(4,'little')
    raw[4:8]=(0x4009).to_bytes(4,'little')
    if tag: raw[40:40+len(COMMON_UNO_MARKER)]=COMMON_UNO_MARKER
    # Valid LZSS: each byte represented as a 1-bit literal flag plus 8 bits.
    bits=''.join('1'+format(b,'08b') for b in raw)
    bits += '0' * ((-len(bits))%8)
    compressed=bytes(int(bits[i:i+8],2) for i in range(0,len(bits),8))
    out=bytearray(20)+compressed
    out[:4]=(len(out)-8).to_bytes(4,'little')
    out[8:12]=(0x23411002).to_bytes(4,'little')
    out[19]=64
    out[4:8]=zlib.crc32(out[8:]).to_bytes(4,'little')
    return bytes(out)


class CommonOtaTests(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.key=Ed25519PrivateKey.generate()
        public=self.key.public_key().public_bytes_raw().hex()
        self.enterContext(patch.dict(os.environ, {'ASTRA_OTA_DIR':self.tmp, 'ASTRA_OTA_PUBLIC_KEY':public},clear=False))
        os.environ.pop('ASTRA_OTA_BUCKET',None)
        os.environ.pop('ASTRA_EXPERIMENTAL_SHARED_OTA',None)
        self.fleet=Fleet(Path(self.tmp)/'fleet.db')
        self.fleet.member('alice', {'action':'sync','name':'Test'})
        self.tokens={name:self.fleet.admin({'action':'enroll','farm':'workflow-alice','device':name})['credential'] for name in ('one','two')}
        self.image=ota()
        self.digest=hashlib.sha256(self.image).hexdigest()
    def sign(self,name):
        return self.key.sign(signed_message(name,'UNO R4 WiFi','3.0.5',self.digest))
    def beat(self,name,ready=True):
        return self.fleet.heartbeat(self.tokens[name],{'device':name,'firmware':'3.0.4','mode':'Autonomous','ota':True,'identity_ready':ready})
    def test_marker_decoder_and_rejections(self):
        self.assertTrue(inspect_shared_uno(self.image)); self.assertFalse(inspect_shared_uno(ota(False)))
        bad=bytearray(self.image);bad[-1]^=1
        with self.assertRaisesRegex(ValueError,'CRC'): inspect_shared_uno(bytes(bad))
        self.assertFalse(inspect_shared_uno(b'synthetic old fixture'))
        with self.assertRaisesRegex(ValueError, 'container'): inspect_shared_uno(b'raw' + COMMON_UNO_MARKER)
    def test_decoder_accepts_actual_admin_compressor_backreferences(self):
        js = r"""const fs=require('fs'),vm=require('vm');
vm.runInThisContext(fs.readFileSync(process.argv[1],'utf8')+'\nglobalThis.ota=AstraOta;');
const a=new Uint8Array(4096),v=new DataView(a.buffer);
v.setUint32(0,0x20007000,true);v.setUint32(4,0x4009,true);
for(let i=8;i<a.length;i++)a[i]=i%13;
a.set(new TextEncoder().encode('ASTRA-COMMON-IDENTITY-V1:CORE\0'),500);
process.stdout.write(Buffer.from(ota.packageImage('UNO R4 WiFi','test.bin',a)).toString('base64'));"""
        compressed=subprocess.check_output(['node','-e',js,str(Path(__file__).parent/'admin/ota.js')])
        self.assertTrue(inspect_shared_uno(base64.b64decode(compressed)))
    def test_shared_staging_and_queue_recheck_readiness_and_signature(self):
        for name in self.tokens: self.beat(name)
        with self.assertRaisesRegex(ValueError,'guarded'): self.fleet.upload('one','3.0.5',self.image,self.sign('one'))
        with self.assertRaisesRegex(ValueError,'disabled'): self.fleet.upload('one','3.0.5',self.image,self.sign('one'),shared=True)
        os.environ['ASTRA_EXPERIMENTAL_SHARED_OTA']='1'
        self.beat('two',False)
        with self.assertRaisesRegex(ValueError,'ready'): self.fleet.upload('two','3.0.5',self.image,self.sign('two'),shared=True)
        with self.assertRaises(ValueError): self.fleet.upload('one','3.0.5',self.image,self.sign('two'),shared=True)
        self.fleet.upload('one','3.0.5',self.image,self.sign('one'),shared=True)
        self.beat('two',True); self.fleet.upload('two','3.0.5',self.image,self.sign('two'),shared=True)
        payload=dict(action='update',devices=['one','two'],kind='OTA',target='3.0.5',confirm='INSTALL',shared=True,digest=self.digest)
        self.beat('two',False)
        with self.assertRaisesRegex(ValueError,'ready'): self.fleet.admin(payload)
        self.assertEqual(self.fleet.snapshot()['jobs'],[])
        self.beat('two',True)
        with self.assertRaisesRegex(ValueError,'guarded'): self.fleet.admin(dict(payload,shared=False))
        with self.assertRaisesRegex(ValueError,'digest'): self.fleet.admin(dict(payload,digest='bad'))
        self.fleet.admin(payload)
        # Readiness is checked again on the authenticated polling report.
        self.assertEqual(self.beat('one',False),{})
        os.environ.pop('ASTRA_EXPERIMENTAL_SHARED_OTA')
        self.assertEqual(self.beat('one',True),{})
        os.environ['ASTRA_EXPERIMENTAL_SHARED_OTA']='1'
        offer=self.beat('one',True)
        self.assertEqual(offer['target'],'3.0.5')
        with self.assertRaises(PermissionError):
            self.fleet.heartbeat(self.tokens['one'],{'device':'two','firmware':'3.0.4','mode':'Autonomous','ota':True,'identity_ready':True})

if __name__=='__main__':unittest.main()
