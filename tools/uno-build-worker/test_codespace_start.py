"""Exercise Codespace image pinning without Docker or cloud credentials."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
SCRIPT=ROOT/'tools/uno-build-worker/start_codespace.sh'
IMAGE='sha256:'+'a'*64

class CodespaceStartTest(unittest.TestCase):
    def run_script(self, home, **extra):
        env=dict(os.environ,HOME=str(home),PATH=str(home/'.local/bin')+':'+os.environ['PATH'],
                 ASTRA_FLEET_POSTGRES_URL='fixture',ASTRA_CREDENTIAL_VAULT_KEY='fixture',
                 ASTRA_OTA_PUBLIC_KEY='fixture',ASTRA_OTA_CA_PEM='fixture',ASTRA_OTA_BUCKET='fixture',
                 SUPABASE_SERVICE_ROLE_KEY='fixture',**extra)
        return subprocess.run(['bash',str(SCRIPT)],cwd=ROOT,env=env,capture_output=True,text=True,timeout=10)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.home=Path(self.temp.name)
        (self.home/'.local/bin').mkdir(parents=True)
        (self.home/'.astra-worker-venv/bin').mkdir(parents=True)
        for path in ('.astra-worker-venv/bin/activate','supabase-ca.crt','.astra-ota-seed'):
            (self.home/path).write_text('')
        for name,text in {
          'python': '''#!/bin/sh
if [ "$1" = "-c" ]; then echo "${HOST_BUNDLE:-bundle}"; fi
exit 0
''',
          'docker': '''#!/bin/sh
if [ "$1" = "image" ] && [ "$2" = "inspect" ]; then
  [ "${IMAGE_MISSING:-0}" = 1 ] && exit 1
  case "$*" in *--format*) echo "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";; esac
  exit 0
fi
if [ "$1" = "run" ]; then echo "${IMAGE_BUNDLE:-bundle}"; exit 0; fi
echo unexpected-docker >&2; exit 1
'''
        }.items():
            path=self.home/'.local/bin'/name;path.write_text(text);path.chmod(0o755)
    def test_adopts_then_reuses_existing_image_without_build(self):
        a=self.run_script(self.home);self.assertEqual(a.returncode,0,a.stderr)
        self.assertIn('Reusing the verified existing worker image',a.stdout)
        self.assertEqual((self.home/'.astra-worker-image-id').read_text().strip(),IMAGE)
        b=self.run_script(self.home);self.assertEqual(b.returncode,0,b.stderr)
        self.assertIn(IMAGE,b.stdout)
    def test_missing_or_changed_image_fails_without_rebuild(self):
        (self.home/'.astra-worker-image-id').write_text(IMAGE+'\n')
        result=self.run_script(self.home,IMAGE_MISSING='1')
        self.assertNotEqual(result.returncode,0);self.assertIn('saved worker image is missing',result.stderr)
        result=self.run_script(self.home,IMAGE_BUNDLE='different')
        self.assertNotEqual(result.returncode,0);self.assertIn('different worker source',result.stderr)
        self.assertEqual((self.home/'.astra-worker-image-id').read_text().strip(),IMAGE)

if __name__=='__main__':unittest.main()
