"""Worker readiness must fail closed, without emitting database secrets."""
import importlib.util
from pathlib import Path
import unittest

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

    def test_empty_or_unavailable_storage_fails_closed_without_details(self):
        for queue,fleet in ((Connection(),Connection(None)),(Connection(fail=True),Connection()),(Connection(),Connection(fail=True)),(Connection(row=(False,)),Connection())):
            with self.subTest(queue=queue,fleet=fleet):
                with self.assertRaises(SystemExit) as error:
                    worker.check_databases(Queue(queue),'private-url',lambda _:fleet)
                self.assertNotIn('sensitive',str(error.exception))
                self.assertNotIn('private-url',str(error.exception))

if __name__=='__main__':unittest.main()
