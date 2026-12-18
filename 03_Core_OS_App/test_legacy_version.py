"""Explicit legacy version compatibility, exercised through real HTTP and signing."""
import hashlib
import unittest

import test_live
from fleet import reported_ota_version
from releases import signed_message, version


class LegacyVersionTests(test_live.LiveTests):
    def test_v3_board_can_stage_and_receive_newer_signed_release(self):
        device_id = "ASTRA-UR4-003"
        self.post("fleet/member", dict(action="sync", name="West"), self.alice)
        credential = self.post("admin/fleet", dict(action="enroll", device=device_id, farm="workflow-alice"), self.admin)["credential"]
        headers = {"X-Device-Token": credential}
        report = dict(device=device_id, firmware="3", mode="Autonomous", ota=True, relay=False, ble_connected=False)
        self.assertEqual(self.post("fleet/check-in", report, headers), {})
        image = b"v3-signed-test-image"
        digest = hashlib.sha256(image).hexdigest()
        sign = lambda target: self.key.sign(signed_message(device_id, "UNO R4 WiFi", target, digest))
        with self.assertRaises(ValueError):
            self.fleet.upload(device_id, "3.0.0", image, sign("3.0.0"))
        with self.assertRaises(ValueError):
            self.fleet.upload(device_id, "3", image, sign("3"))
        staged = self.fleet.upload(device_id, "3.0.1", image, sign("3.0.1"))
        self.assertEqual(staged["digest"], digest)
        self.post("admin/fleet", dict(action="update", kind="OTA", devices=[device_id], target="3.0.1", confirm="INSTALL"), self.admin)
        offer = self.post("fleet/check-in", report, headers)
        self.assertEqual(offer["target"], "3.0.1")
        retry = self.post("fleet/check-in", report, headers)
        self.assertEqual(retry["id"], offer["id"])
        self.assertEqual(self.download(offer["ticket"], 200, short=True), image)
        self.download(retry["ticket"], 404, short=True)
        self.post("fleet/check-in", dict(report, firmware="3.0.1"), headers)
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["status"], "Applied")

    def test_alias_only_accepts_exact_confirmed_board_and_value(self):
        self.assertEqual(reported_ota_version("ASTRA-UR4-003", "3"), (3, 0, 0))
        for device, value in [("another", "3"), ("ASTRA-UR4-003", "3.0"), ("ASTRA-UR4-003", "4")]:
            with self.assertRaises(ValueError):
                reported_ota_version(device, value)
        with self.assertRaises(ValueError):
            version("3")


if __name__ == "__main__":
    unittest.main()
