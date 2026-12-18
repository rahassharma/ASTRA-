"""Read-only, scoped OTA detail for the admin progress dialog."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fleet import Fleet


class OtaDeliveryDetailTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fleet = Fleet(Path(self.tmp.name) / 'fleet.sqlite')
        self.fleet.member('alice', {'action':'sync', 'name':'Farm'})
        self.fleet.admin({'action':'enroll','device':'uno','farm':'workflow-alice'})
        with self.fleet.connect() as db:
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)", ('job1','batch','uno','OTA','2.0','https://secret.invalid','digest','Received',1,2))
            db.execute("INSERT INTO ota_transfer(job,size,bytes,elapsed,phase) VALUES(?,?,?,?,?)", ('job1',1000,250,3000,'progress'))
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)", ('job2','batch','uno','Firmware','2.0','','','Queued',1,2))

    def test_returns_only_selected_reported_progress_read_only(self):
        with patch.object(self.fleet, 'connect', wraps=self.fleet.connect) as connect:
            result = self.fleet.admin({'action':'ota_delivery_detail','job':'job1'})['delivery']
            self.assertEqual(connect.call_args.args, (False,))
        self.assertEqual((result['ota_bytes'], result['ota_size'], result['ota_phase'], result['status']), (250,1000,'progress','Received'))
        self.assertNotIn('url',result)
        self.assertNotIn('credential',result)
        with self.fleet.connect() as db:
            db.execute("UPDATE ota_transfer SET bytes=1000,phase='install' WHERE job='job1'")
        self.assertEqual(self.fleet.admin({'action':'ota_delivery_detail','job':'job1'})['delivery']['ota_bytes'],1000)

    def test_rejects_unknown_and_non_ota(self):
        for job in ('job2', 'unknown'):
            with self.assertRaisesRegex(ValueError, 'not found'):
                self.fleet.admin({'action':'ota_delivery_detail','job':job})


if __name__ == '__main__': unittest.main()
