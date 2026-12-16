"""Worker readiness must fail closed, without emitting database secrets."""
import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch

path=Path(__file__).resolve().parents[1]/'tools/uno-build-worker/run_durable_worker.py'
spec=importlib.util.spec_from_file_location('astra_durable_worker_test',path)
worker=importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

class Result:
    def __init__(self,row):self.row=row
    def fetchone(self):return self.row

class Connection:
    def __init__(self,row=(100,),fail=False):self.row=row;self.fail=fail;self.queries=[]
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def close(self):pass
    def execute(self,sql):
        self.queries.append(sql)
        if self.fail:raise RuntimeError('sensitive connection detail')
        return Result(self.row)

class Queue:
    def __init__(self,db):self.db=db
    def connect(self):return self.db

class WorkerPreflightTests(unittest.TestCase):
    def test_checks_both_databases_without_writes(self):
        queue=Connection();fleet=Connection()
        worker.check_databases(Queue(queue),'private-url',lambda _:fleet)
        self.assertEqual(len(queue.queries),3)
        self.assertEqual(len(fleet.queries),1)
        self.assertTrue(all(q.split()[0]=='SELECT' for q in queue.queries+fleet.queries))

    def test_checks_native_vault_access_without_requiring_an_image(self):
        queue=Connection();fleet=Connection(row=(1,))
        with patch.dict(os.environ,{'ASTRA_EXPERIMENTAL_NATIVE_FLEET':'1'}):
            worker.check_databases(Queue(queue),'private-url',lambda _:fleet)
        self.assertEqual(len(fleet.queries),3)
        self.assertIn('native_metadata',fleet.queries[0])
        self.assertNotIn('fleet_image',' '.join(fleet.queries))

    def test_unapproved_image_fails_before_start_or_database_access(self):
        env={'ASTRA_FLEET_POSTGRES_URL':'private', 'ASTRA_BUILD_DATABASE_URL':'private',
             'ASTRA_CREDENTIAL_VAULT_KEY':'private','ASTRA_OTA_CA_PEM':'private',
             'ASTRA_WORKER_IMAGE':'sha256:'+'a'*64,'ASTRA_APPROVED_WORKER_IMAGE':'sha256:'+'b'*64}
        with patch.dict(os.environ,env,clear=True), patch.object(worker.subprocess,'run') as docker, \
             patch.object(worker,'check_databases') as databases:
            with self.assertRaisesRegex(SystemExit,'does not match'):
                worker.main()
            docker.assert_not_called();databases.assert_not_called()

    def test_empty_or_unavailable_storage_fails_closed_without_details(self):
        for queue,fleet in ((Connection(),Connection(None)),(Connection(fail=True),Connection()),(Connection(),Connection(fail=True)),(Connection(row=(False,)),Connection())):
            with self.subTest(queue=queue,fleet=fleet):
                with self.assertRaises(SystemExit) as error:
                    worker.check_databases(Queue(queue),'private-url',lambda _:fleet)
                self.assertNotIn('sensitive',str(error.exception))
                self.assertNotIn('private-url',str(error.exception))

if __name__=='__main__':unittest.main()
