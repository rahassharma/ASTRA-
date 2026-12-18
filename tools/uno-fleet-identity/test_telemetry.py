"""Identity readiness is only accepted as a boolean from authenticated reports."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '03_Core_OS_App'))
from firebase_ping.telemetry import measurement

class IdentityTelemetry(unittest.TestCase):
    def test_bool_only(self):
        data={'firmware':'3.0.5', 'mode':'Autonomous'}
        self.assertNotIn('identity_ready', measurement(data)[2])
        for value in ('true', 1, None):
            self.assertNotIn('identity_ready', measurement(dict(data, identity_ready=value))[2])
        for value in (True,False):
            self.assertIs(measurement(dict(data, identity_ready=value))[2]['identity_ready'], value)

if __name__=='__main__': unittest.main()
