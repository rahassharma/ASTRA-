"""Fleet isolation and lifecycle tests. No network or hardware required."""

import json
import os
from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path

from fleet import Fleet


class FleetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.fleet = Fleet(Path(directory.name) / "fleet.sqlite3")
        self.fleet.member("alice", dict(action="sync", name="West", crop="Rice"))
        self.key = self.enroll("one")
        self.payload = dict(
            device="one",
            firmware="1.0",
            mode="Autonomous",
            relay=False,
            rssi=-52,
            moisture_pct=42.3,
            diagnostics="Standard",
        )

    def enroll(self, device):
        return self.fleet.admin(dict(action="enroll", farm="workflow-alice", device=device))[
            "credential"
        ]

    def job(self):
        return self.fleet.snapshot()["jobs"][0]

    def test_no_temporary_render_enrollment(self):
        with patch.dict(os.environ, RENDER="true", ASTRA_FLEET_DB=str(self.fleet.path)):
            with patch("fleet.os.path.ismount", return_value=False):
                with self.assertRaisesRegex(ValueError, "persistent disk"):
                    self.enroll("temporary")
                self.assertIsNone(self.fleet.snapshot()["enrollment_storage"])
            with patch("fleet.os.path.ismount", return_value=True):
                self.enroll("persistent")
        self.assertEqual(len(self.fleet.snapshot()["devices"]), 2)

    def test_remove_farm(self):
        other = self.fleet.admin(dict(action="farm", owner="alice", name="East"))["id"]
        self.fleet.admin(dict(action="enroll", farm=other, device="unaffected"))
        self.fleet.heartbeat(self.key, self.payload)
        self.fleet.admin(dict(action="update", devices=["one"], kind="Diagnostics", target="Extended"))
        self.fleet.member("alice", dict(action="advice", crop="Rice", message="Advice"))
        self.fleet.member("alice", dict(action="request", farm="workflow-alice", topic="Question"))
        remove = dict(action="remove_farm", farm="workflow-alice", confirm="West", count=1)
        for invalid in [dict(remove, confirm="East"), dict(remove, count=0)]:
            with self.assertRaises(ValueError):
                self.fleet.admin(invalid)
        self.assertEqual(self.job()["status"], "Queued")
        self.fleet.admin(remove)
        with self.assertRaises(PermissionError):
            self.fleet.heartbeat(self.key, self.payload)
        with self.assertRaises(ValueError):
            self.enroll("new")
        with self.assertRaises(ValueError):
            self.fleet.member("alice", remove)
        self.assertEqual(self.fleet.import_workflows([dict(user_id="alice")]), (0, 0))
        inbox = self.fleet.member("alice", dict(action="sync", name="Restored"))
        self.assertTrue(inbox["primary_removed"])
        self.assertEqual(len(inbox["support"]), 1)
        self.assertEqual([f["id"] for f in inbox["farms"]], [other])
        snapshot = self.fleet.snapshot()
        self.assertEqual([d["id"] for d in snapshot["devices"]], ["unaffected"])
        self.assertFalse(snapshot["jobs"] or snapshot["advice"])
        report = self.fleet.admin(dict(action="analytics", sensor="moisture_pct"))
        self.assertEqual([r["id"] for r in report["farms"]], [other])
        with self.fleet.connect(False) as db:
            self.assertEqual(db.execute("SELECT status FROM jobs").fetchone()[0], "Cancelled")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM samples").fetchone()[0], 1)

    def test_analytics(self):
        self.fleet.member("bob", dict(action="sync", name="East"))
        key = self.fleet.admin(dict(action="enroll", farm="workflow-bob", device="two"))["credential"]
        self.fleet.heartbeat(self.key, dict(self.payload, soil_ok=False, soil_temp_c=25))
        self.fleet.heartbeat(key, dict(self.payload, device="two", moisture_pct=57.7, soil_temp_c=19))
        query = dict(action="analytics", sensor="moisture_pct", hours=1)
        report = self.fleet.admin(query)
        self.assertEqual(len(report["series"]), 12)
        self.assertEqual(report["series"][-1]["mean"], 50)
        self.assertEqual(report["series"][-1]["count"], 2)
        self.assertNotIn("credential", json.dumps(report))
        west = self.fleet.admin(dict(query, farm="workflow-alice", sensor="soil_temp_c"))
        self.assertEqual([r["id"] for r in west["nodes"]], ["one"])
        self.assertIsNone(west["nodes"][0]["soil_temp_c"])
        self.assertTrue(all(r["mean"] is None for r in west["series"]))
        self.fleet.admin(dict(action="revoke", device="two", reason="Retired"))
        self.assertEqual(self.fleet.admin(query)["series"][-1]["mean"], 42.3)
        with self.assertRaises(ValueError):
            self.fleet.admin(dict(query, sensor="credential"))

    def test_ticket_lifecycle(self):
        req = dict(
            action="request", topic="Please retire", category="Device de-enrollment", device="one"
        )
        with self.assertRaises(ValueError):
            self.fleet.member("bob", req)
        with self.assertRaises(PermissionError):
            self.fleet.member("", dict(action="inbox"))
        item = self.fleet.member("alice", req)["support"][0]
        self.assertEqual(item["farm"], "workflow-alice")
        reply = dict(action="reply", ticket=item["id"], message="More information")
        with self.assertRaises(ValueError):
            self.fleet.member("bob", reply)
        self.assertEqual(self.fleet.member("bob", dict(action="inbox"))["support"], [])
        for status in ("In progress", "Resolved"):
            self.fleet.admin(dict(reply, action="ticket", status=status))
        read = dict(action="read", ticket=item["id"], seq=item["history"][0]["seq"])
        item = self.fleet.member("alice", read)["support"][0]
        self.assertTrue(item["unread"])
        read["seq"] = item["history"][-1]["seq"]
        self.assertFalse(self.fleet.member("alice", read)["support"][0]["unread"])
        self.assertEqual(self.fleet.member("alice", reply)["support"][0]["status"], "Open")
        self.fleet.admin(dict(reply, action="ticket", status="Closed"))
        with self.assertRaises(ValueError):
            self.fleet.member("alice", reply)
        self.assertEqual(
            [e["status"] for e in self.fleet.snapshot()["support"][0]["history"]],
            ["Open", "In progress", "Resolved", "Open", "Closed"],
        )
        self.fleet.heartbeat(self.key, self.payload)

    def test_enrollment_isolation_and_revoke(self):
        other = self.enroll("two")
        self.assertNotIn(self.key, json.dumps(self.fleet.snapshot()))
        self.assertNotIn("credential", json.dumps(self.fleet.snapshot()))
        with self.assertRaises(PermissionError):
            self.fleet.heartbeat(other, self.payload)
        with self.assertRaises(ValueError):
            self.fleet.heartbeat(self.key, dict(self.payload, moisture_pct=101))
        self.fleet.admin(dict(action="update", devices=["one"], kind="Diagnostics", target="Extended"))
        self.fleet.admin(dict(action="revoke", device="one", reason="Retired"))
        with self.assertRaises(PermissionError):
            self.fleet.heartbeat(self.key, self.payload)
        self.assertEqual(self.job()["status"], "Cancelled")
        self.assertEqual(self.fleet.heartbeat(other, dict(self.payload, device="two")), {})

    def test_atomic_bulk_and_ack(self):
        self.enroll("two")
        rollout = dict(action="update", devices=["one", "two"], kind="Diagnostics", target="Extended")
        with self.assertRaises(ValueError):
            self.fleet.admin(dict(rollout, devices=["one", "missing"]))
        self.assertEqual(self.fleet.snapshot()["jobs"], [])
        batch = self.fleet.admin(rollout)["batch"]
        offer = self.fleet.heartbeat(self.key, self.payload)
        self.assertEqual(offer["target"], "Extended")
        self.assertEqual(self.fleet.heartbeat(self.key, self.payload), offer)
        self.assertEqual(
            self.fleet.heartbeat(self.key, dict(self.payload, ack=offer["id"], diagnostics="Extended")),
            {},
        )
        jobs = self.fleet.snapshot()["jobs"]
        self.assertEqual({j["batch"] for j in jobs}, {batch})
        self.assertEqual({j["device"]: j["status"] for j in jobs}, {"one": "Applied", "two": "Queued"})
        self.assertEqual(self.fleet.heartbeat(self.key, self.payload)["target"], "Extended")

    def test_firmware_receipt_is_not_installation(self):
        self.fleet.admin(
            dict(
                action="update",
                devices=["one"],
                kind="Firmware",
                target="1.1",
                url="https://example.org/release.bin",
                digest="0" * 64,
            )
        )
        self.assertEqual(self.job()["status"], "Queued")
        offer = self.fleet.heartbeat(self.key, self.payload)
        self.assertEqual(self.job()["status"], "Offered")
        self.fleet.heartbeat(self.key, dict(self.payload, ack=offer["id"]))
        self.assertEqual(self.job()["status"], "Received")
        self.fleet.heartbeat(self.key, dict(self.payload, firmware="1.1"))
        self.assertEqual(self.job()["status"], "Applied")
        self.assertEqual(Fleet(self.fleet.path).snapshot()["devices"][0]["vitals"]["moisture_pct"], 42.3)

    def test_advisory_owner_and_deduplication(self):
        msg = dict(action="advice", crop="Rice", message="Review field drainage")
        item = self.fleet.member("alice", msg)["advisory"]
        self.assertEqual(self.fleet.member("alice", msg)["advisory"], item)
        response = dict(action="respond", id=item["id"], response="Deferred")
        with self.assertRaises(ValueError):
            self.fleet.member("bob", response)
        self.fleet.member("alice", response)
        self.assertEqual(self.fleet.snapshot()["advice"][0]["response"], "Deferred")
        with self.assertRaises(ValueError):
            self.fleet.member("alice", response)

    def test_support_is_private(self):
        ticket = self.fleet.member("alice", dict(action="request", topic="Pair board"))["support"][0]
        self.fleet.admin(
            dict(action="assist", owner="alice", ticket=ticket["id"], message="Enable Bluetooth")
        )
        self.assertEqual(self.fleet.member("bob", dict(action="inbox"))["support"], [])
        ack = dict(action="acknowledge", id=ticket["id"])
        with self.assertRaises(ValueError):
            self.fleet.member("bob", ack)
        self.fleet.member("alice", ack)
        self.assertEqual(self.fleet.snapshot()["support"][0]["status"], "Acknowledged")

    def test_history_and_board_compatibility(self):
        self.fleet.admin(dict(action="enroll", device="esp", model="ESP32", farm="workflow-alice"))
        with self.assertRaises(ValueError):
            self.fleet.admin(
                dict(
                    action="update",
                    devices=["one", "esp"],
                    kind="Firmware",
                    target="2.0",
                    url="https://example.org/release.bin",
                    digest="0" * 64,
                )
            )
        self.fleet.heartbeat(self.key, self.payload)
        self.assertEqual(self.fleet.admin(dict(action="history", device="esp"))["samples"], [])
        rows = self.fleet.admin(dict(action="history", device="one"))["samples"]
        self.assertEqual(rows[0]["rssi"], -52)
        self.assertNotIn("credential", rows[0])

    def test_node09_reporting(self):
        report = dict(
            self.payload,
            firmware="2.0.0-09",
            adc_raw=11984,
            adc_dry=16288,
            adc_wet=7680,
            humidity_ok=False,
            air_ok=True,
            ble_connected=False,
            profile=True,
            crop_id=1,
            vwc_low=32,
            vwc_high=56,
            relay_limit_s=1800,
            snapshot_ms=300000,
            ble_ms=1500,
            ec_adc=1200,
            ec_v=0.3662,
            secret="never store this",
        )
        self.fleet.heartbeat(self.key, report)
        vitals = self.fleet.snapshot()["devices"][0]["vitals"]
        sample = self.fleet.admin(dict(action="history", device="one"))["samples"][0]
        for field in (
            "adc_raw",
            "adc_dry",
            "adc_wet",
            "humidity_ok",
            "air_ok",
            "ble_connected",
            "crop_id",
            "vwc_low",
            "vwc_high",
            "relay_limit_s",
            "snapshot_ms",
            "ble_ms",
            "ec_adc",
            "ec_v",
        ):
            self.assertEqual(vitals[field], report[field])
            self.assertEqual(sample[field], report[field])
        self.assertNotIn("secret", sample)
        with self.assertRaises(ValueError):
            self.fleet.heartbeat(self.key, dict(report, adc_raw=16384))

    def test_import_projection(self):
        rows = [dict(user_id="bob", name="South", area="1.2", integrations={"key": "SECRET"})]
        self.assertEqual(self.fleet.import_workflows(rows), (1, 0))
        self.assertEqual(self.fleet.import_workflows(rows), (0, 0))
        self.assertNotIn("SECRET", json.dumps(self.fleet.snapshot()))


if __name__ == "__main__":
    unittest.main()
