import os
import json
import hashlib
import subprocess
from pathlib import Path
import tempfile
import unittest
import zlib
from make_candidate import MARKER, generate
from personalize import personalize, record

class CandidateTests(unittest.TestCase):
    def template(self):
        b=bytearray(2048)
        b[:4]=(0x20007000).to_bytes(4,'little')
        b[4:8]=(0x4009).to_bytes(4,'little')
        b[500:500+len(MARKER)]=MARKER
        return b
    def item(self,device):
        return dict(device=device,token='x'*43,ssid='fixture',password='secret')
    def test_batch_generated_without_recompilation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); image=root/'template.bin'; image.write_bytes(self.template())
            manifest=[self.item(f'node-{i:04d}') for i in range(1000)]
            out=root/'private'; self.assertEqual(personalize(image,manifest,out),1000)
            self.assertEqual(len(list(out.iterdir())),1000)
            for name in ('node-0000','node-0999'):
                p=out/(name+'.bin'); actual=p.read_bytes()
                self.assertEqual(actual[:500],self.template()[:500])
                self.assertEqual(actual[500:844],record(self.item(name)))
                self.assertEqual(actual[844:],self.template()[844:])
                self.assertEqual(p.stat().st_mode & 0o777,0o600)
                self.assertEqual(int.from_bytes(actual[840:844],'little'),zlib.crc32(actual[500:840]))
            self.assertEqual(out.stat().st_mode & 0o777,0o700)
            with self.assertRaisesRegex(ValueError,'already exists'): personalize(image,manifest,out)
    def test_bad_entries_never_leave_partial_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); image=root/'template.bin'; image.write_bytes(self.template()); out=root/'private'
            for values in ([self.item('ok'),self.item('ok')], [self.item('ok'),self.item('../oops')],
                           [self.item('ok'),dict(self.item('bad'),token='short')], [dict(self.item('ok'),ssid='')]):
                with self.assertRaises(ValueError): personalize(image,values,out)
                self.assertFalse(out.exists())
            image.write_bytes(self.template()+MARKER)
            with self.assertRaisesRegex(ValueError,'exactly one'): personalize(image,[self.item('ok')],out)
            self.assertFalse(out.exists())
    def test_browser_record_patcher_and_fingerprint_match_python(self):
        item=self.item('node-0001')
        script=r"""const fs=require('fs'),vm=require('vm');
global.crypto=require('crypto').webcrypto;
vm.runInThisContext(fs.readFileSync(process.argv[1],'utf8')+'\nglobalThis.ota=AstraOta;');
(async()=>{
 const item=JSON.parse(process.argv[2]);
 const parts=[];for(let i=0;i<11;i++)parts.push(Buffer.from(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(`ASTRA identity template ${i}`))));
 const marker=Buffer.concat(parts).subarray(0,344),buf=new Uint8Array(2048),view=new DataView(buf.buffer);
 view.setUint32(0,0x20007000,true);view.setUint32(4,0x4009,true);buf.set(marker,500);
 const patch=await ota.prepareBootstrap(buf), value=patch(item);
 process.stdout.write(JSON.stringify({record:Buffer.from(value.subarray(500,844)).toString('hex'),fingerprint:await ota.setupFingerprint(item.device,item.token)}));
})().catch(e=>{console.error(e);process.exitCode=1});"""
        output=subprocess.check_output(['node','-e',script,str(Path(__file__).resolve().parents[2]/'03_Core_OS_App/admin/ota.js'),json.dumps(item)],text=True)
        result=json.loads(output)
        self.assertEqual(bytes.fromhex(result['record']), record(item))
        token_hash=hashlib.sha256(item['token'].encode()).hexdigest()
        self.assertEqual(result['fingerprint'],hashlib.sha256(f"astra-setup-v1:{item['device']}:{token_hash}".encode()).hexdigest())
    def test_python_record_matches_cpp_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'record.cpp'
            source.write_text(r"""#include "identity_store.h"
#include <cstdio>
int main() {
  astra_identity::Record r;
  if (astra_identity::make(r,"node-0001","xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx","fixture","secret","") != astra_identity::Result::OK) return 1;
  return fwrite(r.bytes, 1, sizeof r.bytes, stdout) != sizeof r.bytes;
}
""")
            exe = root / 'record'
            subprocess.run(['g++','-std=c++17','-I',str(Path(__file__).resolve().parent),str(source),'-o',str(exe)],check=True)
            output = subprocess.check_output([exe])
            self.assertEqual(output, record(self.item('node-0001')))
    def test_bootstrap_common_and_cross_identity_fail_closed(self):
        # Real candidate initializer, with a fake Arduino EEPROM persisted across processes.
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); folder=root/'candidate'; generate(folder)
            (folder/'EEPROM.h').write_text(r"""#pragma once
#include <cstdint>
#include <cstring>
#define FLASH_BLOCK_SIZE 1024
struct FakeEEPROM {
  uint8_t data[8192];
  unsigned length() const { return sizeof data; }
  template<class T> void get(int at,T& value) { memcpy(&value,data+at,sizeof value); }
  template<class T> void put(int at,const T& value) { memcpy(data+at,&value,sizeof value); }
};
extern FakeEEPROM EEPROM;
""")
            (folder/'test.cpp').write_text(r"""#include <cstdio>
#include <cstring>
#include <EEPROM.h>
FakeEEPROM EEPROM;
#include "candidate_identity.h"
int main(int argc,char** argv) {
  if (argc!=2) return 9;
  memset(EEPROM.data,0xff,sizeof EEPROM.data);
  FILE *f=fopen(argv[1],"rb"); if(f) {fread(EEPROM.data,1,sizeof EEPROM.data,f); fclose(f);}
  bool ready=initializeIdentity();
  f=fopen(argv[1],"wb"); if(!f) return 8;
  fwrite(EEPROM.data,1,sizeof EEPROM.data,f); fclose(f);
  if(!ready) {puts("NO_ID");return 0;}
  printf("%s:%d\n",identityDevice(),identityRedundant ? 1 : 0);
  return 0;
}
""")
            import make_candidate
            template=(folder/'candidate_identity.h').read_text()
            marker=','.join(str(v) for v in make_candidate.MARKER)
            a=record(self.item('node-a')); b=record(self.item('node-b'))
            def compile_exe(name, seed, bootstrap):
                (folder/'candidate_identity.h').write_text(template.replace(marker,','.join(str(v) for v in seed)))
                cmd=['g++','-std=c++17','-I',str(folder),str(folder/'test.cpp'),'-o',str(root/name)]
                if bootstrap: cmd.insert(1,'-DASTRA_BOOTSTRAP_TEMPLATE=1')
                subprocess.run(cmd,check=True)
            compile_exe('bootstrap_a',a,True)
            compile_exe('bootstrap_b',b,True)
            compile_exe('common',bytes(len(a)),False)
            flash=root/'flash.dat'
            def run(name): return subprocess.check_output([root/name,flash],text=True).strip()
            self.assertEqual(run('common'),'NO_ID')
            self.assertEqual(run('bootstrap_a'),'node-a:1')
            before=flash.read_bytes()
            self.assertEqual(run('bootstrap_b'),'NO_ID')
            self.assertEqual(flash.read_bytes(),before)
            self.assertEqual(run('common'),'node-a:1')
            contents=bytearray(flash.read_bytes()); contents[1024+20]^=1; flash.write_bytes(contents)
            self.assertEqual(run('common'),'node-a:0')
            self.assertEqual(run('bootstrap_a'),'node-a:1')
            contents=bytearray(flash.read_bytes()); contents[1024+20]^=1; contents[2048+20]^=1; flash.write_bytes(contents)
            self.assertEqual(run('common'),'NO_ID')
    def test_generator_never_overwrites_private_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'candidate'; folder.mkdir()
            private=folder/'arduino_secrets.h'; private.write_text('private fixture')
            with self.assertRaisesRegex(ValueError,'overwrite'): generate(folder)
            self.assertEqual(private.read_text(),'private fixture')
            self.assertFalse((folder/'candidate.ino').exists())
    def test_generator_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'candidate'; generate(folder)
            sketch=(folder/'candidate.ino').read_text()
            self.assertIn('!identityReady',sketch)
            self.assertIn('identityDevice()',sketch)
            self.assertIn('"0.0.0"',sketch)
            self.assertNotIn('SECRET_SSID;',sketch)
            self.assertIn('astraSeed', (folder/'candidate_identity.h').read_text())

if __name__ == '__main__': unittest.main()
