"""Admin token reveal uses explicit consent, encrypted storage and an audit entry."""
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fleet import Fleet


class DeviceTokenRevealTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {"ASTRA_CREDENTIAL_VAULT_KEY": base64.urlsafe_b64encode(b"a" * 32).decode()}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.fleet = Fleet(Path(self.tmp.name) / "fleet.db")
        self.fleet.member("alice", {"action": "sync", "name": "Farm"})
        self.token = self.fleet.admin({"action": "enroll", "device": "uno", "farm": "workflow-alice"})["credential"]
        self.request = {"action": "reveal_device_token", "device": "uno", "confirm": "REVEAL"}

    def test_confirmation_audit_and_no_snapshot_secret(self):
        with self.assertRaisesRegex(ValueError, "disclaimer"):
            self.fleet.admin(dict(self.request, confirm=""))
        self.assertEqual(self.fleet.admin(self.request), {"credential": self.token})
        snapshot = self.fleet.snapshot()
        self.assertNotIn(self.token, json.dumps(snapshot))
        self.assertEqual([x["event"] for x in snapshot["audit"]].count("Device token revealed"), 1)

    def test_missing_token_wrong_key_and_revoked(self):
        with patch.dict(os.environ, {"ASTRA_CREDENTIAL_VAULT_KEY": base64.urlsafe_b64encode(b"b" * 32).decode()}):
            with self.assertRaisesRegex(ValueError, "cannot be decrypted"):
                self.fleet.admin(self.request)
        with self.fleet.connect() as db:
            db.execute("DELETE FROM device_token_vault WHERE device=?", ("uno",))
        with self.assertRaisesRegex(ValueError, "No stored device credential"):
            self.fleet.admin(self.request)
        self.fleet.admin({"action": "revoke", "device": "uno", "reason": "Retired"})
        with self.assertRaisesRegex(ValueError, "active enrollment"):
            self.fleet.admin(self.request)
        self.assertNotIn("Device token revealed", json.dumps(self.fleet.snapshot()["audit"]))

    def test_firebase_registry_must_match(self):
        class Cloud:
            def __init__(self, response): self.response = response
            def request(self, method, path): return self.response
        import hashlib
        remote = {"credential": hashlib.sha256(self.token.encode()).hexdigest(), "farm": {"id": "workflow-alice"}, "model": "UNO R4 WiFi"}
        with self.fleet.connect() as db:
            db.execute("INSERT INTO firebase_links VALUES (?,0)", ("uno",))
        self.fleet.cloud = Cloud(dict(remote, revoked=True))
        with self.assertRaisesRegex(ValueError, "registry"):
            self.fleet.admin(self.request)
        self.fleet.cloud.response = remote
        self.assertEqual(self.fleet.admin(self.request)["credential"], self.token)


if __name__ == "__main__":
    unittest.main()
