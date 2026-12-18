"""Exercise both sides of the Firebase contract with an in-memory RTDB."""

from copy import deepcopy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from firebase_fleet import FirebaseFleet, CloudUnavailable
from firebase_ping.telemetry import accept
from fleet import Fleet


class Reference:
    def __init__(self, tree, key=None):
        self.tree, self.key = tree, key

    def child(self, path):
        data = self.tree
        *parts, key = path.split("/")
        for part in parts:
            data = data.setdefault(part, {})
        return Reference(data, key)

    def transaction(self, update):
        value = update(deepcopy(self.tree.get(self.key)))
        self.tree[self.key] = value
        return value


class FirebaseTests(unittest.TestCase):
    def setUp(self):
        self.data = {}
        self.root = Reference(self.data)
        self.cloud = FirebaseFleet(
            "https://private.firebaseio.com", "asia-southeast1-test.cloudfunctions.net"
        )
        self.enterContext(patch.object(self.cloud, "request", side_effect=self.rest))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fleet = Fleet(self.folder / "first.db", self.cloud)
        self.fleet.member("alice", dict(action="sync", name="Field 1"))
        result = self.fleet.admin(dict(action="enroll", device="uno", farm="workflow-alice"))
        self.assertEqual(result["ping_host"], self.cloud.host)
        self.token = result["credential"]
        self.payload = dict(
            device="uno",
            firmware="2",
            mode="Autonomous",
            moisture_pct=31,
            soil_ok=False,
            soil_temp_c=25,
            ota=True,
            seen=9999999999,
            credential="ignore",
        )

    def rest(self, method, path, data=None):
        ref = self.root.child(path)
        if method == "PUT":
            self.assertNotIn(ref.key, ref.tree)
            ref.tree[ref.key] = json.loads(json.dumps(data))
        elif method == "PATCH":
            for key, value in data.items():
                target = self.root.child(path + "/" + key)
                target.tree[target.key] = value
        return deepcopy(ref.tree.get(ref.key, {}))

    def test_core_enrollment_survives_no_ping_long_offline_and_revocation(self):
        result = self.fleet.admin(dict(action="enroll", channel="core", device="core", farm="workflow-alice"))
        token = result["credential"]
        self.assertIsNone(result["ping_host"])
        self.assertNotIn(token, json.dumps(self.data))
        payload = dict(self.payload, device="core")
        with self.assertRaises(PermissionError):
            accept(self.root, token, payload)

        def restart(name):
            fresh = Fleet(self.folder / name, self.cloud)
            self.cloud.next_sync = 0
            self.cloud.refresh(fresh)
            self.assertEqual(self.cloud.status["state"], "Synced")
            return fresh

        first = restart("first-restart.db")
        devices = {d["id"]: d for d in first.snapshot()["devices"]}
        self.assertEqual(set(devices), {"uno", "core"})
        self.assertTrue(all(d["backed_up"] and not d["seen"] for d in devices.values()))
        self.assertFalse(devices["core"]["firebase"])
        with patch("fleet.time.time", return_value=1000):
            first.heartbeat(token, payload)
        self.cloud.next_sync = 0
        self.cloud.refresh(first)
        later = restart("long-offline.db")
        restored = next(d for d in later.snapshot()["devices"] if d["id"] == "core")
        self.assertEqual(restored["seen"], 1000)
        self.assertIsNone(restored["firmware"])
        self.assertIsNone(restored["mode"])
        self.assertEqual(restored["vitals"], {})
        report = later.admin(dict(action="analytics", sensor="moisture_pct"))
        self.assertEqual(len(report["nodes"]), 2)
        self.assertEqual(report["nodes"][0]["seen"], 1000)
        self.assertGreater(report["now"] - 1000, 720)
        self.assertEqual(len(later.member("alice", dict(action="inbox"))["devices"]), 2)
        self.assertEqual(later.member("bob", dict(action="inbox"))["devices"], [])
        later.heartbeat(token, payload)
        restored = next(d for d in later.snapshot()["devices"] if d["id"] == "core")
        self.assertEqual(restored["firmware"], payload["firmware"])
        self.assertEqual(restored["mode"], payload["mode"])
        self.assertEqual(restored["vitals"]["moisture_pct"], payload["moisture_pct"])
        self.assertTrue(restored["vitals"]["ota"])
        later.admin(dict(action="revoke", device="core", reason="Retired"))
        retired = restart("retired.db")
        with self.assertRaises(PermissionError):
            retired.heartbeat(token, payload)
        self.assertEqual(
            [d["id"] for d in retired.member("alice", dict(action="inbox"))["devices"]],
            ["uno"],
        )

    def test_existing_core_registration_backup_without_changing_token(self):
        legacy = Fleet(self.folder / "legacy.db")
        legacy.member("bob", dict(action="sync", name="East"))
        token = legacy.admin(dict(action="enroll", farm="workflow-bob", device="prior"))["credential"]
        legacy.cloud = self.cloud
        self.cloud.refresh(legacy)
        self.assertTrue(self.data["nodes"]["d_prior"]["core_hash"])
        self.assertNotIn(token, json.dumps(self.data))
        fresh = Fleet(self.folder / "replacement.db", self.cloud)
        self.cloud.next_sync = 0
        self.cloud.refresh(fresh)
        fresh.heartbeat(token, dict(self.payload, device="prior"))
        fresh.admin(dict(action="remove_farm", farm="workflow-bob", confirm="East", count=1))
        self.assertTrue(self.data["nodes"]["d_prior"]["revoked"])
        self.assertFalse(self.data["nodes"]["d_prior"]["core_hash"])

    def test_core_enrollment_requires_successful_cloud_write(self):
        self.cloud.request.side_effect = CloudUnavailable("offline")
        with self.assertRaises(CloudUnavailable):
            self.fleet.admin(
                dict(
                    action="enroll",
                    device="missing",
                    farm="workflow-alice",
                    channel="core",
                )
            )
        self.assertEqual([d["id"] for d in self.fleet.snapshot()["devices"]], ["uno"])

    def test_remove_cloud_farm(self):
        remove = dict(action="remove_farm", farm="workflow-alice", confirm="Field 1", count=1)
        with patch.object(self.cloud, "remove_farm", side_effect=CloudUnavailable("offline")):
            with self.assertRaises(CloudUnavailable):
                self.fleet.admin(remove)
        self.assertEqual(len(self.fleet.snapshot()["farms"]), 1)
        accept(self.root, self.token, self.payload)
        self.fleet.admin(remove)
        with self.assertRaises(PermissionError):
            accept(self.root, self.token, self.payload)
        fresh = Fleet(self.folder / "restarted.db", self.cloud)
        self.cloud.refresh(fresh)
        self.assertEqual(self.cloud.status["state"], "Synced")
        self.assertEqual(fresh.snapshot()["farms"], [])
        self.assertEqual(fresh.snapshot()["devices"], [])
        self.assertTrue(fresh.member("alice", dict(action="sync", name="Field 1"))["primary_removed"])

    def test_offline_then_empty_render(self):
        for ts in (1000, 1300, 1600):
            with patch("firebase_ping.telemetry.time.time", return_value=ts):
                accept(self.root, self.token, self.payload)
        self.assertNotIn(self.token, json.dumps(self.data))
        fresh = Fleet(self.folder / "new.db", self.cloud)
        for i in range(2):
            self.cloud.next_sync = 0
            self.cloud.refresh(fresh)
            self.assertEqual(self.cloud.status["state"], "Synced")
        self.assertEqual(len(fresh.admin(dict(action="history", device="uno"))["samples"]), 3)
        self.assertEqual(fresh.member("bob", dict(action="inbox"))["devices"], [])
        node = fresh.member("alice", dict(action="inbox"))["devices"][0]
        self.assertEqual(node["farm"], "Field 1")
        self.assertEqual(node["seen"], 1600)
        self.assertTrue(node["vitals"]["ota"])
        self.assertNotIn("credential", json.dumps(fresh.snapshot()))
        with patch("fleet.time.time", return_value=1610):
            report = fresh.admin(dict(action="analytics", sensor="moisture_pct", hours=1))
            self.assertEqual(sum(r["count"] for r in report["series"]), 3)
            self.assertIsNone(report["nodes"][0]["soil_temp_c"])
        with self.assertRaises(ValueError):
            fresh.admin(
                dict(
                    action="update",
                    devices=["uno"],
                    kind="Diagnostics",
                    target="Extended",
                )
            )
        with self.assertRaises(PermissionError):
            fresh.heartbeat(self.token, self.payload)

    def test_cloud_poll_captures_only_authenticated_token_for_builds(self):
        import base64, os, credential_vault
        key=os.urandom(32)
        env={'ASTRA_CREDENTIAL_VAULT_KEY':base64.urlsafe_b64encode(key).decode()}
        report=dict(self.payload,firmware='2.0.0',relay=False,ble_connected=False)
        with patch.dict(os.environ,env):
            with self.assertRaises(PermissionError):self.fleet.poll_ota('x'*43,report)
            with self.fleet.connect(False) as db:
                self.assertIsNone(db.execute("SELECT 1 FROM device_token_vault WHERE device='uno'").fetchone())
            self.assertEqual(self.fleet.poll_ota(self.token,report),{})
            with self.fleet.connect(False) as db:
                self.assertEqual(credential_vault.token_for_worker(db,key,'uno'),self.token)
            self.assertNotIn(self.token,json.dumps(self.fleet.snapshot()))

    def test_cloud_ota_poll_is_not_telemetry(self):
        report = dict(self.payload, firmware="2.0.0", relay=False, ble_connected=False)
        accept(self.root, self.token, report)
        self.cloud.refresh(self.fleet)
        with patch("fleet.verified_release", return_value=("a" * 64, b"fixture")):
            self.fleet.admin(
                dict(
                    action="update",
                    kind="OTA",
                    devices=["uno"],
                    target="2.0.1",
                    confirm="INSTALL",
                )
            )
            with self.assertRaises(PermissionError):
                self.fleet.poll_ota("wrong", report)
            self.assertEqual(self.fleet.poll_ota(self.token, dict(report, relay=True)), {})
            offer = self.fleet.poll_ota(self.token, report)
            # A lost response can be retried without invalidating an in-flight ticket.
            again = self.fleet.poll_ota(self.token, report)
            self.assertEqual(again["id"], offer["id"])
            self.assertNotEqual(again["ticket"], offer["ticket"])
            self.assertEqual(self.fleet.download(offer["ticket"]), b"fixture")
            with self.assertRaises(PermissionError):
                self.fleet.download(again["ticket"])
            self.fleet.poll_ota(
                self.token,
                dict(
                    report,
                    ack=offer["id"],
                    ota_verified=True,
                    ota_phase="install",
                    ota_bytes=7,
                    ota_ms=5000,
                ),
            )
            job = self.fleet.snapshot()["jobs"][0]
            self.assertEqual((job["status"], job["ota_ms"]), ("Received", 5000))
            self.fleet.poll_ota(self.token, dict(report, firmware="2.0.1"))
            self.assertEqual(self.fleet.snapshot()["jobs"][0]["status"], "Applied")
            self.assertEqual(
                len(self.fleet.admin(dict(action="history", device="uno"))["samples"]),
                1,
            )

    def test_firebase_unconfirmed_offer_requires_admin_reattempt(self):
        report = dict(self.payload, firmware="2.0.0", relay=False, ble_connected=False)
        accept(self.root, self.token, report)
        self.cloud.refresh(self.fleet)
        with patch("fleet.verified_release", return_value=("a" * 64, b"fixture")), patch(
            "fleet.bind_queued_release"
        ):
            self.fleet.admin(
                dict(
                    action="update",
                    kind="OTA",
                    devices=["uno"],
                    target="2.0.1",
                    confirm="INSTALL",
                )
            )
            offer = self.fleet.poll_ota(self.token, report)
            again = self.fleet.poll_ota(self.token, report)
            self.assertEqual(again["id"], offer["id"])
            with self.fleet.connect() as db:
                db.execute("UPDATE jobs SET updated=updated-86401 WHERE id=?", (offer["id"],))
                db.execute("UPDATE grants SET expires=0 WHERE job=?", (offer["id"],))
            failed = self.fleet.snapshot()["jobs"][0]
            self.assertEqual(
                (failed["status"], failed["ota_error"]),
                ("Failed", "OTA_OFFER_UNCONFIRMED"),
            )
            self.assertEqual(self.fleet.poll_ota(self.token, report), {})
            self.fleet.admin(dict(action="retry_ota", job=offer["id"], confirm="INSTALL"))
            new = self.fleet.poll_ota(self.token, report)
            self.assertNotEqual(new["id"], offer["id"])
            self.assertNotEqual(new["ticket"], offer["ticket"])

    def test_remote_failure_poll(self):
        report = dict(self.payload, firmware="2.0.0", relay=False, ble_connected=False)
        accept(self.root, self.token, report)
        self.cloud.refresh(self.fleet)
        with patch("fleet.verified_release", return_value=("a" * 64, b"fixture")):
            self.fleet.admin(
                dict(
                    action="update",
                    kind="OTA",
                    devices=["uno"],
                    target="2.0.1",
                    confirm="INSTALL",
                )
            )
        offer = self.fleet.poll_ota(self.token, report)
        self.fleet.poll_ota(
            self.token,
            dict(
                report,
                ack=offer["id"],
                failed=True,
                ota_error="OTA_CA_FAILED",
                ota_native=-1,
            ),
        )
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["ota_error"], "OTA_CA_FAILED")

    def test_invalid_tokens_and_revocation(self):
        with self.assertRaises(PermissionError):
            accept(self.root, "bad", self.payload)
        with self.assertRaises(ValueError):
            accept(self.root, self.token, dict(self.payload, moisture_pct=101))
        self.assertNotIn("latest", self.data["nodes"]["d_uno"])
        self.fleet.admin(dict(action="revoke", device="uno", reason="Replaced"))
        with self.assertRaises(PermissionError):
            accept(self.root, self.token, self.payload)
        fresh = Fleet(self.folder / "new.db", self.cloud)
        self.cloud.refresh(fresh)
        self.assertTrue(fresh.snapshot()["devices"][0]["revoked"])

    def test_cold_auth_does_not_import_unverified_or_wrong_channel(self):
        fresh = Fleet(self.folder / "cold.db", self.cloud)
        with self.assertRaises(PermissionError):
            fresh.heartbeat(self.token, self.payload)
        self.fleet.admin(dict(action="enroll", device="board", farm="workflow-alice", channel="core"))
        with self.assertRaises(PermissionError):
            fresh.heartbeat("x" * 43, dict(self.payload, device="board"))
        self.assertEqual(fresh.snapshot()["devices"], [])
        self.assertEqual(fresh.snapshot()["farms"], [])

    def test_no_local_only_enrollment_or_revocation_on_outage(self):
        self.cloud.request.side_effect = CloudUnavailable("offline")
        for command in [
            dict(action="enroll", device="new", farm="workflow-alice"),
            dict(action="revoke", device="uno", reason="Replaced"),
        ]:
            with self.assertRaises(CloudUnavailable):
                self.fleet.admin(command)
        self.cloud.refresh(self.fleet)
        devices = self.fleet.snapshot()["devices"]
        self.assertEqual(len(devices), 1)
        self.assertFalse(devices[0]["revoked"])
        self.assertIn("Sync failed", self.cloud.status["state"])


class FirebaseAccessTests(unittest.TestCase):
    def test_separate_read_identity(self):
        from cloud_bridge import firebase_headers, research_page
        from unittest.mock import Mock
        import os

        with patch.dict(
            os.environ,
            GOOGLE_APPLICATION_CREDENTIALS="fleet.json",
            ASTRA_FIREBASE_ARCHIVE_CREDENTIALS="reader.json",
        ), patch("cloud_bridge._credentials", {}), patch(
            "google.oauth2.service_account.Credentials.from_service_account_file",
            side_effect=lambda path, **kw: Mock(valid=True, token=path),
        ) as load, patch(
            "cloud_bridge.urllib.request.urlopen"
        ) as read:
            read.return_value.__enter__.return_value.read.return_value = b"{}"
            self.assertEqual(firebase_headers()["Authorization"], "Bearer fleet.json")
            research_page("https://archive.firebaseio.com")
            self.assertEqual(read.call_args.args[0].get_header("Authorization"), "Bearer reader.json")
            self.assertEqual(firebase_headers()["Authorization"], "Bearer fleet.json")
            self.assertEqual(load.call_count, 2)
            del os.environ["ASTRA_FIREBASE_ARCHIVE_CREDENTIALS"]
            self.assertEqual(firebase_headers(archive=True), firebase_headers())

    def test_independent_redacted_diagnostics(self):
        from cloud_bridge import Connectivity
        from urllib.error import HTTPError

        report = dict(now=2000, devices=[dict(id="uno", enrolled=100, seen=None, firebase=False)])
        with patch("cloud_bridge.firebase_headers", return_value={}), patch(
            "cloud_bridge.urllib.request.urlopen",
            side_effect=HTTPError("secret", 403, "secret", {}, None),
        ):
            Connectivity("https://archive.firebaseio.com").annotate(report)
        self.assertIn("403", report["archive_error"])
        self.assertNotIn("secret", json.dumps(report))
        cloud = FirebaseFleet("https://private.firebaseio.com", "")
        with patch("firebase_fleet.firebase_headers", return_value={"Authorization": "secret"}), patch(
            "firebase_fleet.requests.request"
        ) as get:
            get.return_value.status_code = 401
            cloud.refresh(None)
        self.assertIn("401", cloud.status["reason"])
        self.assertNotIn("secret", json.dumps(cloud.status))
