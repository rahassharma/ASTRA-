"""Synthetic architecture test; it does not provision or contact any board."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '03_Core_OS_App'))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fleet import Fleet
from releases import signed_message, verified_release


class SharedRolloutTests(unittest.TestCase):
    def test_one_image_thousand_device_signatures_and_current_batch_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = Ed25519PrivateKey.generate()
            public = key.public_key().public_bytes_raw().hex()
            with patch.dict(os.environ, {'ASTRA_OTA_DIR': tmp, 'ASTRA_OTA_PUBLIC_KEY': public}, clear=False):
                os.environ.pop('ASTRA_OTA_BUCKET', None)
                fleet = Fleet(Path(tmp) / 'fleet.sqlite')
                fleet.member('alice', {'action': 'sync', 'name': 'Test'})
                ids = [f'node-{i:04d}' for i in range(1000)]
                tokens = [f'token-{i:04d}' for i in range(1000)]
                with fleet.connect() as db:
                    db.executemany('''INSERT INTO devices(id,farm,model,credential,enrolled,firmware,vitals)
                      VALUES(?, 'workflow-alice', 'UNO R4 WiFi', ?, 1, '3.0.4', '{"ota":true}')''',
                      [(name,hashlib.sha256(token.encode()).hexdigest()) for name,token in zip(ids,tokens)])
                # Deliberately synthetic, NOT real firmware and NOT safe to install.
                image=b'synthetic common image; no embedded identities'
                digest=hashlib.sha256(image).hexdigest()
                for device in ids:
                    sig=key.sign(signed_message(device,'UNO R4 WiFi','3.0.5',digest))
                    self.assertEqual(fleet.upload(device,'3.0.5',image,sig)['digest'], digest)
                with self.assertRaisesRegex(ValueError,'1–500'):
                    fleet.admin(dict(action='update', devices=ids, kind='OTA', target='3.0.5', confirm='INSTALL'))
                for start in (0,500):
                    fleet.admin(dict(action='update', devices=ids[start:start+500], kind='OTA', target='3.0.5', confirm='INSTALL'))
                with fleet.connect(False) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM jobs WHERE status='Queued'").fetchone()[0],1000)
                    self.assertEqual(db.execute('SELECT count(DISTINCT digest) FROM jobs').fetchone()[0],1)
                self.assertEqual(verified_release(ids[0],'UNO R4 WiFi','3.0.5'),(digest,image))
                self.assertEqual(verified_release(ids[-1],'UNO R4 WiFi','3.0.5'),(digest,image))
                with self.assertRaises(PermissionError):
                    fleet.heartbeat(tokens[0], dict(device=ids[1], firmware='3.0.4'))

if __name__ == '__main__':
    unittest.main()
