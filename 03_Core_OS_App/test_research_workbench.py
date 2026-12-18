"""Research workbench selection and data-quality regression tests."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from fleet import Fleet

class ResearchWorkbenchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.fleet = Fleet(Path(directory.name) / 'fleet.sqlite3')
        for owner in ('alice', 'bob'):
            self.fleet.member(owner, dict(action='sync', name=owner, crop='Rice'))
            self.fleet.admin(dict(action='enroll', farm='workflow-' + owner, device=owner))
        now = int(time.time())
        with self.fleet.connect() as db:
            for name in ('alice', 'bob'):
                db.execute('INSERT INTO samples VALUES(?,?,?,?,?)', (name, now, 'Auto', '4.1', json.dumps({'moisture_pct': 50, 'soil_temp_c': 21, 'soil_ok': False, 'relay': False})))

    def test_filters_and_invalid_sensor(self):
        result = self.fleet.admin(dict(action='research_workbench', farm='workflow-alice', device='alice', days=7))
        self.assertEqual(len(result['rows']), 1)
        row = result['rows'][0]
        self.assertEqual(row['moisture_pct'], 50)
        self.assertIsNone(row['soil_temp_c'])
        self.assertFalse(row['relay'])
        self.assertEqual(result['retained_per_device'], 288)

    def test_bad_scope_rejected(self):
        for params in (dict(farm='workflow-alice', device='bob', days=7), dict(farm='missing', days=7), dict(days=31), dict(days=True)):
            with self.assertRaises(ValueError):
                self.fleet.admin(dict(action='research_workbench', **params))

if __name__ == '__main__':
    unittest.main()
