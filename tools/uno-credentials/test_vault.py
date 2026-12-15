import base64
import importlib.util
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

spec=importlib.util.spec_from_file_location('vault',Path(__file__).resolve().parents[2] / '03_Core_OS_App/credential_vault.py')
vault=importlib.util.module_from_spec(spec);spec.loader.exec_module(vault)

class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory());self.path=Path(self.tmp)/'vault.db'
        self.key=os.urandom(32)
        with self.connect() as db:db.execute(vault.SCHEMA)
    def connect(self):return sqlite3.connect(self.path,timeout=5)
    def put(self,device,revision,ssid='Farm Network',password='private password'):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');return vault.put(db,self.key,device,revision,ssid,password)
    def test_encrypted_idempotent_revision_and_stale_retry(self):
        self.assertEqual(self.put('one',1),1);self.assertEqual(self.put('one',1),1)
        with self.assertRaisesRegex(ValueError,'Conflicting'):self.put('one',1,password='different')
        self.assertEqual(self.put('one',2,password='latest'),2)
        with self.assertRaisesRegex(ValueError,'Stale'):self.put('one',1)
        raw=self.path.read_bytes()
        for private in (b'Farm Network',b'private password',b'latest'):self.assertNotIn(private,raw)
        with self.connect() as db:self.assertEqual(vault.get_for_worker(db,self.key,'one')['password'],'latest')
    def test_key_and_record_tampering_and_transplant(self):
        self.put('one',1);self.put('two',1,password='other')
        with self.connect() as db:
            with self.assertRaisesRegex(ValueError,'cannot be decrypted'):vault.get_for_worker(db,os.urandom(32),'one')
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError,'cannot be decrypted'):
                vault.put(db,os.urandom(32),'one',2,'SSID','new secret')
            db.rollback()
            self.assertEqual(vault.get_for_worker(db,self.key,'one')['revision'],1)
            _,nonce,cipher=db.execute("SELECT * FROM wifi_credential_vault WHERE device='one'").fetchone()[1:]
            db.execute("UPDATE wifi_credential_vault SET nonce=?,ciphertext=? WHERE device='two'",(nonce,cipher))
        with self.connect() as db:
            with self.assertRaisesRegex(ValueError,'cannot be decrypted'):vault.get_for_worker(db,self.key,'two')
            db.execute("UPDATE wifi_credential_vault SET revision=2 WHERE device='one'")
        with self.connect() as db:
            with self.assertRaisesRegex(ValueError,'cannot be decrypted'):vault.get_for_worker(db,self.key,'one')
    def test_concurrent_revisions_never_leave_older_result(self):
        self.put('one',1);barrier=threading.Barrier(2);errors=[]
        def update(revision):
            barrier.wait()
            try:self.put('one',revision,password=str(revision))
            except ValueError as e:errors.append(str(e))
        threads=[threading.Thread(target=update,args=(n,)) for n in (2,3)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertTrue(all('Stale' in e for e in errors))
        with self.connect() as db:self.assertEqual(vault.get_for_worker(db,self.key,'one')['revision'],3)
    def test_validation_and_key_decode(self):
        self.assertEqual(vault.decode_key(base64.urlsafe_b64encode(self.key).decode()),self.key)
        for key in ('bad',None,'$'*44):
            with self.assertRaises(ValueError):vault.decode_key(key)
        for name,ssid,password in [('id','', 'p'),('id','x'*33,'p'),('id','ok','x'*65),('id','ok','x\0secret')]:
            with self.assertRaises(ValueError) as e:self.put(name,1,ssid,password)
            self.assertNotIn(password,str(e.exception))

if __name__=='__main__':unittest.main()
