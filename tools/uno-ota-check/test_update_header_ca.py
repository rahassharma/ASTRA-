import os
from pathlib import Path
import tempfile
import unittest
from update_header_ca import replace_ca, update

# Syntax fixtures; TLS verifier is injected and never touches the network.
OLD = '-----BEGIN CERTIFICATE-----\nYQ==\n-----END CERTIFICATE-----'
NEW = '-----BEGIN CERTIFICATE-----\nYg==\n-----END CERTIFICATE-----'
HEADER = '#pragma once\n#define SECRET_PASS "sensitive-test"\n#define ASTRA_FIRMWARE_VERSION "3.0.0"\nstatic const char ASTRA_ROOT_CA[] = R"PEM(\n'+OLD+'\n)PEM";\n#define END 1\n'

class HeaderUpdate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.dir = Path(self.tmp.name)
        self.h = self.dir/'arduino_secrets.h'; self.h.write_text(HEADER)
        (self.dir/'astra_node_uno_r4_ble_PRODUCTION.ino').write_text('// fixture')
        self.c = self.dir/'root.pem'; self.c.write_text(NEW)
    def tearDown(self): self.tmp.cleanup()
    def test_updates_only_certificate_and_creates_private_backup(self):
        seen=[]
        self.assertEqual(update(self.h,self.c,lambda ca: seen.append(ca) or True),'updated')
        self.assertEqual(seen,[NEW]); self.assertEqual(self.h.read_text(),HEADER.replace(OLD,NEW))
        backup=self.dir/'arduino_secrets.h.before-ota-ca'
        self.assertEqual(backup.read_text(),HEADER)
        self.assertEqual(backup.stat().st_mode & 0o077,0)
    def test_failed_verification_does_not_write(self):
        with self.assertRaises(ValueError): update(self.h,self.c,lambda ca: False)
        self.assertEqual(self.h.read_text(),HEADER)
        self.assertFalse((self.dir/'arduino_secrets.h.before-ota-ca').exists())
    def test_existing_backup_aborts_before_modify(self):
        backup=self.dir/'arduino_secrets.h.before-ota-ca';backup.write_text('existing')
        with self.assertRaises(FileExistsError): update(self.h,self.c,lambda ca: True)
        self.assertEqual(self.h.read_text(),HEADER);self.assertEqual(backup.read_text(),'existing')
    def test_no_change_does_not_create_backup(self):
        self.c.write_text(OLD)
        self.assertEqual(update(self.h,self.c,lambda ca: True),'unchanged')
        self.assertFalse((self.dir/'arduino_secrets.h.before-ota-ca').exists())
    def test_duplicate_or_missing_sketch_aborts(self):
        self.h.write_text(HEADER+HEADER)
        with self.assertRaises(ValueError): update(self.h,self.c,lambda ca: True)
        self.h.write_text(HEADER);(self.dir/'astra_node_uno_r4_ble_PRODUCTION.ino').unlink()
        with self.assertRaises(ValueError): update(self.h,self.c,lambda ca: True)
    def test_symlink_refused(self):
        real=self.dir/'real';self.h.rename(real);self.h.symlink_to(real)
        with self.assertRaises(ValueError): update(self.h,self.c,lambda ca: True)
        self.assertEqual(real.read_text(),HEADER)

if __name__ == '__main__': unittest.main()
