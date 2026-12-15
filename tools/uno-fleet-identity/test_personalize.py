import os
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
