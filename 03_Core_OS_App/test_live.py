"""Integration tests: real HTTP handler, database and signatures, no cloud writes."""

import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import astra_backend as api
from cloud_bridge import research_page
from fleet import Fleet
from releases import signed_message, release_path


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.key = Ed25519PrivateKey.generate()
        self.enterContext(
            patch.dict(
                os.environ,
                ASTRA_OTA_DIR=self.root,
                ASTRA_OTA_PUBLIC_KEY=self.key.public_key().public_bytes_raw().hex(),
            )
        )
        self.fleet = Fleet(Path(self.root) / "fleet.db")
        self.enterContext(patch.object(api, "FLEET", self.fleet))
        self.enterContext(patch.object(api, "_cores", {}))
        self.enterContext(patch.object(api, "_verified_tokens", {}))
        self.enterContext(patch.object(api, "ADMIN_SECRET", secrets.token_hex()))
        self.enterContext(patch.object(api, "ADMIN_SESSIONS", api.AdminSessionManager()))
        self.enterContext(patch.object(api, "SUPABASE_SERVICE_ROLE_KEY", "fixture"))

        def auth(request, **kwargs):
            self.assertTrue(request.full_url.endswith("/auth/v1/user"))
            token = request.get_header("Authorization")
            if token not in ("Bearer alice", "Bearer bob"):
                raise TimeoutError()
            response = MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps({"id": token.split()[1]}).encode()
            return response

        self.enterContext(patch.object(api.urllib.request, "urlopen", side_effect=auth))
        server = api.ReusableHTTPServer(("127.0.0.1", 0), api.MasterASTRABackendHandler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        self.admin = {"X-Admin-Token": self.post("admin/login", {"secret": api.ADMIN_SECRET})["token"]}
        self.alice = {"Authorization": "Bearer alice"}
        self.bob = {"Authorization": "Bearer bob"}

    def test_parallel_downloads_consume_ticket_at_most_once(self):
        ticket = self.offer()
        barrier = threading.Barrier(8)
        results = []
        errors = []

        def request():
            try:
                conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
                barrier.wait(timeout=5)
                conn.request('GET', '/r/' + ticket)
                response = conn.getresponse()
                results.append((response.status, response.read()))
                conn.close()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=request) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertFalse(errors, errors)
        self.assertEqual(len(results), 8)
        self.assertEqual(sorted(status for status, body in results), [200] + [404] * 7)
        self.assertEqual(next(body for status, body in results if status == 200), self.image.read_bytes())
        self.assertEqual(self.fleet.snapshot()['jobs'][0]['status'], 'Received')

    def test_parallel_distinct_reoffered_tickets_claim_only_one_download(self):
        first = self.offer()
        second = self.post("fleet/check-in", self.check, self.device)["ticket"]
        self.assertNotEqual(first, second)
        barrier = threading.Barrier(2)
        results, errors = [], []
        def request(ticket):
            try:
                conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
                barrier.wait(timeout=5)
                conn.request('GET', '/r/' + ticket)
                response = conn.getresponse()
                results.append((response.status, response.read()))
                conn.close()
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=request, args=(ticket,)) for ticket in (first, second)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(20)
        self.assertFalse(errors, errors)
        self.assertEqual(sorted(status for status, _ in results), [200, 404])
        self.assertEqual(self.fleet.snapshot()['jobs'][0]['status'], 'Received')

    def test_expired_old_ticket_does_not_revoke_new_offer(self):
        old = self.offer()
        new = self.post("fleet/check-in", self.check, self.device)["ticket"]
        with self.fleet.connect() as db:
            db.execute("UPDATE grants SET expires=0 WHERE hash=?", (hashlib.sha256(old.encode()).hexdigest(),))
        self.download(old, 404)
        self.assertEqual(self.download(new, 200), self.image.read_bytes())
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["status"], "Received")

    def test_existing_database_restart_reoffers_only_before_download(self):
        ticket = self.offer()
        old_job = self.fleet.snapshot()['jobs'][0]['id']
        restarted = Fleet(Path(self.root) / 'fleet.db')
        with patch.object(api, 'FLEET', restarted):
            self.assertEqual(self.post('fleet/check-in', self.check, self.device)['id'], old_job)
            self.assertEqual(self.download(ticket, 200), self.image.read_bytes())
            self.assertEqual(self.post('fleet/check-in', self.check, self.device), {})
            self.assertEqual(restarted.snapshot()['jobs'][0]['id'], old_job)
            self.assertEqual(restarted.snapshot()['jobs'][0]['status'], 'Received')

    def test_short_ota_route_uses_same_one_time_grant(self):
        # The standard fixture creates an authorized release through its helper.
        ticket = self.offer()
        self.assertEqual(self.download(ticket, 200, short=True), self.image.read_bytes())
        self.download(ticket, 404)

    def test_admin_studio_asset_is_same_origin_framed(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/admin/ota-studio.html")
        response = conn.getresponse()
        data = response.read()
        self.assertEqual(response.status, 200)
        self.assertIn("frame-ancestors 'self'", response.getheader("Content-Security-Policy"))
        self.assertIn(b"astra-studio-stage", data)
        self.assertIn(b"connect-src 'none'", data)
        conn.close()

    def post(self, path, body, headers=None, expected=200):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/" + path, json.dumps(body), headers or {})
        res = conn.getresponse()
        content = res.read()
        conn.close()
        self.assertEqual(res.status, expected, content)
        return json.loads(content)

    def download(self, ticket, status, short=False):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", ("/r/" if short else "/api/fleet/release/") + ticket)
        res = conn.getresponse()
        content = res.read()
        conn.close()
        self.assertEqual(res.status, status)
        return content

    def enroll(self):
        self.post("fleet/member", dict(action="sync", name="West"), self.alice)
        credential = self.post(
            "admin/fleet",
            dict(action="enroll", device="node", farm="workflow-alice"),
            self.admin,
        )["credential"]
        return {"X-Device-Token": credential}

    def test_core_session_and_engine_isolation(self):
        self.post("admin/fleet", {}, expected=401)
        self.post("analysis-start", {"days": 3}, {"Authorization": "Bearer invalid"}, 403)
        self.post("analysis-start", {"days": 3}, self.alice)
        self.assertEqual(self.post("analysis-status", {}, self.bob)["status"], "NO_SESSION")
        reading = dict(moisture_pct=52, air_temp_c=20, soil_temp_c=21, humidity_pct=78)
        for _ in range(2):
            self.post("sensor-reading", reading, self.alice)
        self.assertEqual(self.post("analysis-status", {}, self.alice)["readings_collected"], 1)
        self.post("watering/override", dict(override="prevent"), self.alice)
        self.assertEqual(self.post("watering/decision", {}, self.bob)["override_mode"], "auto")
        self.assertEqual(self.post("watering/decision", {}, self.alice)["override_mode"], "prevent")
        api._cores.clear()
        self.assertEqual(self.post("analysis-status", {}, self.alice)["readings_collected"], 1)
        self.assertEqual(self.post("admin/fleet", {}, self.admin)["sessions"][0]["owner"], "alice")

    def test_production_boundary(self):
        with patch.dict(os.environ, ASTRA_MANAGED_ONLY="1"):
            for path in (
                "analysis-start",
                "analysis-status",
                "sensor-reading",
                "watering/override",
                "compute-full-advisory",
            ):
                self.post(path, {}, expected=403)
            self.post("analysis-start", dict(days=1), self.alice)
        self.post("admin/fleet", dict(action="connections"), expected=401)
        self.post("admin/fleet", dict(action="research"), expected=401)

    def test_owner_visibility(self):
        self.enroll()
        inbox = {"action": "inbox", "owner": "alice"}
        self.assertEqual(self.post("fleet/member", inbox, self.bob)["devices"], [])
        nodes = self.post("fleet/member", inbox, self.alice)["devices"]
        self.assertEqual(nodes[0]["id"], "node")
        self.assertNotIn("credential", nodes[0])
        self.post(
            "admin/fleet",
            dict(action="revoke", device="node", reason="retired"),
            self.admin,
        )
        self.assertEqual(self.post("fleet/member", inbox, self.alice)["devices"], [])

    def stage(self):
        path = release_path(self.root, "node", "UNO R4 WiFi", "2.0.1")
        path.parent.mkdir()
        path.write_bytes(b"synthetic-test-image")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        Path(str(path) + ".sig").write_bytes(
            self.key.sign(signed_message("node", "UNO R4 WiFi", "2.0.1", digest))
        )
        return path

    def offer(self):
        self.device = self.enroll()
        self.check = dict(
            device="node",
            ota=True,
            mode="BLE connected",
            firmware="2.0.0-09",
            relay=False,
            ble_connected=True,
        )
        self.post("fleet/check-in", self.check, self.device)
        rollout = dict(
            action="update",
            kind="OTA",
            devices=["node"],
            target="2.0.1",
            confirm="INSTALL",
        )
        self.post("admin/fleet", rollout, self.admin, 400)
        self.image = self.stage()
        self.post("admin/fleet", rollout, self.admin)
        self.assertEqual(self.post("fleet/check-in", self.check, self.device), {})
        self.check.update(ble_connected=False, relay=True)
        self.assertEqual(self.post("fleet/check-in", self.check, self.device), {})
        self.check.update(relay=False)
        return self.post("fleet/check-in", self.check, self.device)["ticket"]

    def upload(self, image, signature, expected=200, authorized=True):
        headers = {
            "Content-Type": "application/octet-stream",
            "X-Device-ID": "node",
            "X-Firmware-Version": "2.0.1",
            "X-Release-Signature": signature.hex(),
        }
        if authorized:
            headers.update(self.admin)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/admin/ota-upload", image, headers)
        res = conn.getresponse()
        data = json.loads(res.read())
        conn.close()
        self.assertEqual(res.status, expected, data)
        return data

    def test_private_bucket_signed_ota(self):
        self.enterContext(
            patch.dict(
                os.environ,
                ASTRA_OTA_DIR="",
                ASTRA_OTA_BUCKET="astra-ota",
                SUPABASE_SERVICE_ROLE_KEY="private-test",
            )
        )
        objects = {}
        bucket = {"id": "astra-ota", "public": False}
        name = "astra-ota/v1/node/2.0.1.ota"

        def storage(method, url, headers, data, allow_redirects, **kwargs):
            self.assertFalse(allow_redirects)
            self.assertEqual(headers["apikey"], "private-test")
            path = url.removeprefix(api.SUPABASE_PROJECT_URL + "/storage/v1/")
            status = 200
            if path == "bucket/astra-ota":
                self.assertEqual(method, "GET")
                body = json.dumps(bucket).encode()
            elif method == "POST":
                obj = path.removeprefix("object/")
                self.assertTrue(
                    obj in (name, "astra-ota/v1/node/2.0.2.ota")
                    or obj.startswith(name + ".sig.")
                    or obj.startswith("astra-ota/digests/node/")
                )
                self.assertEqual(headers["x-upsert"], "false")
                if obj in objects:
                    status = 409
                else:
                    objects[obj] = data
                body = b"{}"
            else:
                obj = path.removeprefix("object/authenticated/")
                self.assertTrue(
                    obj in (name, "astra-ota/v1/node/2.0.2.ota")
                    or obj.startswith(name + ".sig.")
                    or obj.startswith("astra-ota/digests/node/")
                )
                if obj not in objects:
                    status = 404
                body = objects.get(obj, b"")
            response = MagicMock()
            response.__enter__.return_value = response
            response.status_code = status
            response.iter_content.return_value = [body]
            return response

        calls = self.enterContext(patch("supabase_storage.requests.request", side_effect=storage))
        device = self.enroll()
        self.assertTrue(self.fleet.snapshot()["ota_ready"])

        def sign(data):
            return self.key.sign(
                signed_message("node", "UNO R4 WiFi", "2.0.1", hashlib.sha256(data).hexdigest())
            )

        image = b"signed-test-package"
        sig = sign(image)
        self.upload(image + b"!", sig, 400)
        calls.assert_not_called()
        bucket["public"] = True
        self.upload(image, sig, 400)
        self.assertFalse(objects)
        bucket["public"] = False
        self.upload(image, sig)
        self.upload(image, sig)
        with self.fleet.connect() as db:
            db.execute("DELETE FROM audit")
        signature = self.key.sign(
            signed_message("node", "UNO R4 WiFi", "2.0.2", hashlib.sha256(image).hexdigest())
        )
        with self.assertRaisesRegex(ValueError, "Identical firmware"):
            self.fleet.upload("node", "2.0.2", image, signature)
        self.assertNotIn("astra-ota/v1/node/2.0.2.ota", objects)
        self.upload(b"different", sign(b"different"), 400)
        self.assertEqual(objects[name], sig + image)
        self.assertFalse(Path(self.root, "node").exists())
        self.key = Ed25519PrivateKey.generate()
        os.environ["ASTRA_OTA_PUBLIC_KEY"] = self.key.public_key().public_bytes_raw().hex()
        self.upload(image, sig, 400)
        self.assertEqual([k for k in objects if k.startswith("astra-ota/v1/")], [name])
        self.upload(image, sign(image))
        self.upload(image, sign(image))
        self.upload(b"other", sign(b"other"), 400)
        self.assertEqual(len([k for k in objects if k.startswith("astra-ota/v1/")]), 2)
        self.assertEqual(objects[name], sig + image)
        report = dict(
            device="node",
            firmware="2.0.0",
            mode="Autonomous",
            ota=True,
            relay=False,
            ble_connected=False,
        )
        self.post("fleet/check-in", report, device)
        command = dict(
            action="update",
            kind="OTA",
            devices=["node"],
            target="2.0.1",
            confirm="INSTALL",
        )
        self.post("admin/fleet", command, self.admin)
        ticket = self.post("fleet/check-in", report, device)["ticket"]
        objects[name] = sig + b"tampered"
        self.download(ticket, 404)
        objects[name] = sig + image
        self.assertEqual(self.download(ticket, 200), image)
        self.download(ticket, 404)

    def test_bucket_configuration(self):
        with patch.dict(os.environ, ASTRA_OTA_BUCKET="astra-ota", SUPABASE_SERVICE_ROLE_KEY=""):
            self.assertFalse(self.fleet.snapshot()["ota_ready"])
            os.environ["ASTRA_OTA_DIR"] = ""
            self.assertIn("SUPABASE_SERVICE_ROLE_KEY", self.fleet.snapshot()["ota_error"])
            os.environ["SUPABASE_SERVICE_ROLE_KEY"] = "private-test"
            os.environ["ASTRA_OTA_BUCKET"] = "../wrong"
            self.assertFalse(self.fleet.snapshot()["ota_ready"])
            os.environ["ASTRA_OTA_BUCKET"] = "astra-ota"
            os.environ["ASTRA_OTA_PUBLIC_KEY"] = ""
            self.assertIn("ASTRA_OTA_PUBLIC_KEY", self.fleet.snapshot()["ota_error"])

    def test_disk_rotation_keeps_firmware_immutable(self):
        from releases import verified_release

        self.enroll()
        image = b"original"

        def sign(content):
            return self.key.sign(
                signed_message("node", "UNO R4 WiFi", "2.0.1", hashlib.sha256(content).hexdigest())
            )

        previous = sign(image)
        self.upload(image, previous)
        self.key = Ed25519PrivateKey.generate()
        os.environ["ASTRA_OTA_PUBLIC_KEY"] = self.key.public_key().public_bytes_raw().hex()
        with self.assertRaises(ValueError):
            verified_release("node", "UNO R4 WiFi", "2.0.1")
        self.upload(image, previous, 400)
        self.upload(image, sign(image))
        self.upload(b"other", sign(b"other"), 400)
        self.assertEqual(verified_release("node", "UNO R4 WiFi", "2.0.1")[1], image)

    def test_signature_diagnostics(self):
        self.enroll()
        public = self.key.public_key().public_bytes_raw()
        fingerprint = hashlib.sha256(public).hexdigest()[:16]
        self.assertEqual(self.fleet.snapshot()["ota_key_id"], fingerprint)
        image = b"firmware"
        proof = self.upload(image, self.key.sign(public), 400)
        self.assertIn("public key, not firmware", proof["error"])
        error = self.upload(image, self.key.sign(b"not this release"), 400)["error"]
        self.assertIn(fingerprint, error)
        self.assertIn(hashlib.sha256(image).hexdigest(), error)
        self.assertFalse(Path(self.root, "node").exists())

    def test_upload_then_confirm(self):
        device = self.enroll()
        image = b"\x00\xfftest firmware"
        digest = hashlib.sha256(image).hexdigest()
        signature = self.key.sign(signed_message("node", "UNO R4 WiFi", "2.0.1", digest))
        self.upload(image, signature, 401, False)
        self.upload(image + b"x", signature, 400)
        self.assertFalse(Path(self.root, "node").exists())
        self.assertEqual(self.upload(image, signature)["digest"], digest)
        self.assertFalse(self.fleet.snapshot()["jobs"])
        command = dict(
            action="update",
            kind="OTA",
            devices=["node"],
            target="2.0.1",
            confirm="INSTALL",
            digest=digest,
        )
        self.post("admin/fleet", command, self.admin, 400)
        report = dict(
            device="node",
            mode="Autonomous",
            firmware="2.0.0",
            ota=True,
            relay=False,
            ble_connected=False,
        )
        self.post("fleet/check-in", report, device)
        self.post("admin/fleet", dict(command, digest="0" * 64), self.admin, 400)
        self.post("admin/fleet", command, self.admin)
        ticket = self.post("fleet/check-in", report, device)["ticket"]
        self.assertEqual(self.download(ticket, 200), image)
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["status"], "Received")
        self.post("fleet/check-in", dict(report, firmware="2.0.1"), device)
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["status"], "Applied")

    def fail_ota(self, **fields):
        job = self.fleet.snapshot()["jobs"][0]
        self.post(
            "fleet/check-in",
            dict(self.check, ack=job["id"], failed=True, **fields),
            self.device,
        )
        job = self.fleet.snapshot()["jobs"][0]
        self.assertEqual(job["status"], "Failed")
        return job

    def test_ota_verified_receipt_is_not_application_or_telemetry(self):
        ticket = self.offer()
        job = self.fleet.snapshot()["jobs"][0]
        size = len(self.image.read_bytes())
        self.assertEqual(job["ota_size"], size)
        receipt = dict(
            self.check,
            ack=job["id"],
            ota_verified=True,
            ota_phase="install",
            ota_ms=4789,
            ota_bytes=size,
            firmware="2.0.1",
        )
        before = self.fleet.admin(dict(action="history", device="node"))["samples"]
        self.post("fleet/check-in", receipt, self.device)
        self.assertIsNone(self.fleet.snapshot()["jobs"][0]["ota_bytes"])
        self.download(ticket, 200)
        for extra in [
            dict(ack="stale"),
            dict(ota_bytes=size - 1),
            dict(ota_bytes=size + 1),
            dict(ota_ms=True),
            dict(ota_phase=ticket),
        ]:
            self.post("fleet/check-in", {**receipt, **extra}, self.device)
            self.assertIsNone(self.fleet.snapshot()["jobs"][0]["ota_bytes"])
        for _ in range(2):
            self.assertEqual(self.post("fleet/check-in", receipt, self.device), {})
        snapshot = self.fleet.snapshot()
        self.assertEqual(self.fleet.admin(dict(action="history", device="node"))["samples"], before)
        self.assertNotIn(ticket, json.dumps(snapshot))
        self.assertEqual(
            sum(row["event"] == "OTA package verified by device" for row in snapshot["audit"]),
            1,
        )
        job = snapshot["jobs"][0]
        self.assertEqual((job["status"], job["ota_bytes"], job["ota_ms"]), ("Received", size, 4789))
        self.post("fleet/check-in", dict(self.check, firmware="2.0.1"), self.device)
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["status"], "Applied")

    def test_failed_partial_transfer(self):
        ticket = self.offer()
        self.check["ota_modem"] = "0.5.2"
        self.assertEqual(self.post("fleet/check-in", self.check, self.device)["kind"], "OTA")
        self.download(ticket, 200)
        job = self.fail_ota(
            ota_error="OTA_DOWNLOAD_TIMEOUT",
            ota_phase="progress",
            ota_bytes=10,
            ota_ms=30500,
        )
        self.assertEqual(
            (
                job["ota_modem"],
                job["ota_error"],
                job["ota_phase"],
                job["ota_bytes"],
                job["ota_ms"],
            ),
            ("0.5.2", "OTA_DOWNLOAD_TIMEOUT", "progress", 10, 30500),
        )
        self.assertEqual(self.fleet.snapshot()["devices"][0]["vitals"]["ota_modem"], "0.5.2")

    def test_device_failure_details(self):
        ticket = self.offer()
        self.download(ticket, 200)
        job = self.fail_ota(ota_error="OTA_INSTALL_FAILED", ota_native=-7)
        self.assertEqual(
            (job["ota_error"], job["ota_source"], job["ota_native"]),
            ("OTA_INSTALL_FAILED", "Device", -7),
        )
        snapshot = self.fleet.snapshot()
        self.assertIn("OTA_INSTALL_FAILED", json.dumps(snapshot["audit"]))
        self.assertNotIn(ticket, json.dumps(snapshot))

    def test_untrusted_stage_is_not_logged(self):
        ticket = self.offer()
        job = self.fail_ota(ota_error=ticket, ota_native=2**42)
        self.assertIsNone(job["ota_native"])
        self.assertEqual(job["ota_error"], "OTA_DEVICE_FAILED")
        self.assertNotIn(ticket, json.dumps(self.fleet.snapshot()))

    def test_offer_retries_then_expires_without_device_and_manual_retry(self):
        ticket = self.offer()
        first = self.fleet.snapshot()["jobs"][0]
        retry = self.post("fleet/check-in", self.check, self.device)
        self.assertEqual(retry["id"], first["id"])
        self.assertNotEqual(retry["ticket"], ticket)
        self.assertEqual(self.post("fleet/check-in", dict(self.check, ack=first["id"]), self.device), {})
        with self.fleet.connect() as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM grants WHERE job=?", (first["id"],)).fetchone()[0],
                2,
            )
            db.execute("UPDATE jobs SET updated=updated-86401 WHERE id=?", (first["id"],))
            db.execute("UPDATE grants SET expires=0 WHERE job=?", (first["id"],))
        failed = self.fleet.snapshot()["jobs"][0]
        self.assertEqual((failed["status"], failed["ota_error"]), ("Failed", "OTA_OFFER_UNCONFIRMED"))
        self.download(ticket, 404)
        self.assertEqual(self.post("fleet/check-in", self.check, self.device), {})
        self.post(
            "admin/fleet",
            dict(action="retry_ota", job=first["id"], confirm=""),
            self.admin,
            400,
        )
        self.post(
            "admin/fleet",
            dict(action="retry_ota", job=first["id"], confirm="INSTALL"),
            self.admin,
        )
        self.post(
            "admin/fleet",
            dict(action="retry_ota", job=first["id"], confirm="INSTALL"),
            self.admin,
            400,
        )
        offer = self.post("fleet/check-in", self.check, self.device)
        self.assertNotEqual(offer["id"], first["id"])
        self.assertNotEqual(offer["ticket"], ticket)
        self.assertEqual(self.download(offer["ticket"], 200), self.image.read_bytes())
        jobs = self.fleet.snapshot()["jobs"]
        self.assertEqual(len(jobs), 2)
        self.assertEqual(next(j for j in jobs if j["id"] == first["id"])["status"], "Failed")

    def test_late_device_failure_replaces_unconfirmed_outcome(self):
        self.offer()
        job = self.fleet.snapshot()["jobs"][0]
        with self.fleet.connect() as db:
            db.execute("UPDATE jobs SET updated=updated-86401 WHERE id=?", (job["id"],))
            db.execute("UPDATE grants SET expires=0 WHERE job=?", (job["id"],))
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["ota_error"], "OTA_OFFER_UNCONFIRMED")
        self.post(
            "fleet/check-in",
            dict(
                self.check,
                ack=job["id"],
                failed=True,
                ota_error="OTA_DOWNLOAD_FAILED",
                ota_native=-26,
            ),
            self.device,
        )
        failed = self.fleet.snapshot()["jobs"][0]
        self.assertEqual(
            (failed["status"], failed["ota_error"], failed["ota_native"]),
            ("Failed", "OTA_DOWNLOAD_FAILED", -26),
        )
        self.assertEqual(self.post("fleet/check-in", self.check, self.device), {})

    def test_received_never_reoffered_or_retried_while_flash_unknown(self):
        self.download(self.offer(), 200)
        job = self.fleet.snapshot()["jobs"][0]
        self.assertEqual(self.post("fleet/check-in", self.check, self.device), {})
        self.post(
            "admin/fleet",
            dict(action="retry_ota", job=job["id"], confirm="INSTALL"),
            self.admin,
            400,
        )
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["status"], "Received")

    def test_expired_ticket_legacy_ack(self):
        ticket = self.offer()
        with self.fleet.connect() as db:
            db.execute("UPDATE grants SET expires=0")
        self.download(ticket, 404)
        self.assertEqual(self.fail_ota()["ota_error"], "OTA_TICKET_EXPIRED")

    def test_storage_error_over_generic_download(self):
        ticket = self.offer()
        self.image.unlink()
        self.download(ticket, 404)
        job = self.fail_ota(ota_error="OTA_DOWNLOAD_FAILED")
        self.assertEqual((job["ota_error"], job["ota_source"]), ("OTA_STORAGE_FAILED", "Server"))

    def test_version_not_confirmed(self):
        self.download(self.offer(), 200)
        with self.fleet.connect() as db:
            db.execute("UPDATE jobs SET updated=updated-1801")
        self.post("fleet/check-in", self.check, self.device)
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["ota_error"], "OTA_VERSION_MISMATCH")

    def test_duplicate_version_upload_and_queue(self):
        device = self.enroll()
        image = b"test-binary"
        digest = hashlib.sha256(image).hexdigest()

        def sign(target):
            return self.key.sign(signed_message("node", "UNO R4 WiFi", target, digest))

        self.upload(image, sign("2.0.1"))
        with self.assertRaisesRegex(ValueError, "identical firmware"):
            self.fleet.upload("node", "2.0.2", image, sign("2.0.2"))
        path = Path(self.root, "node", "2.0.2.ota")
        self.assertFalse(path.exists())
        path.write_bytes(image)
        Path(str(path) + ".sig").write_bytes(sign("2.0.2"))
        self.post(
            "fleet/check-in",
            dict(device="node", firmware="2.0.0", mode="Autonomous", ota=True),
            device,
        )
        command = dict(
            action="update",
            kind="OTA",
            devices=["node"],
            target="2.0.2",
            confirm="INSTALL",
        )
        with self.assertRaisesRegex(ValueError, "identical firmware"):
            self.fleet.admin(command)
        with self.fleet.connect() as db:
            db.execute("DELETE FROM audit")
        with self.assertRaisesRegex(ValueError, "Identical firmware"):
            self.fleet.admin(command)
        self.assertFalse(self.fleet.snapshot()["jobs"])

    def test_signed_delivery(self):
        ticket = self.offer()
        self.assertNotIn(ticket, json.dumps(self.fleet.snapshot()))
        self.assertEqual(self.download(ticket, 200), self.image.read_bytes())
        self.download(ticket, 404)
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["status"], "Received")
        self.post("fleet/check-in", dict(self.check, firmware="2.0.1"), self.device)
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["status"], "Applied")

    def test_tamper_and_revoke(self):
        ticket = self.offer()
        original = self.image.read_bytes()
        self.image.write_bytes(b"changed")
        self.download(ticket, 404)
        self.assertEqual(self.fleet.snapshot()["jobs"][0]["ota_error"], "OTA_VERIFY_FAILED")
        self.image.write_bytes(original)
        self.post(
            "admin/fleet",
            dict(action="revoke", device="node", reason="manual"),
            self.admin,
        )
        self.download(ticket, 404)

    def test_activity_does_not_authenticate(self):
        self.fleet.member("alice", dict(action="sync", name="West"))
        key = self.fleet.admin(dict(action="enroll", device="uno", farm="workflow-alice"))["credential"]
        now = self.fleet.snapshot()["now"]
        monitor = api.Connectivity("https://example.org")
        self.enterContext(patch.object(api, "CONNECTIVITY", monitor))
        read = self.enterContext(
            patch(
                "cloud_bridge.research_page",
                return_value={
                    "rows": [
                        dict(node_id="uno", timestamp=now * 1000),
                        dict(node_id="uno", timestamp=(now + 3600) * 1000),
                        dict(node_id="other", timestamp=now * 1000),
                    ]
                },
            )
        )
        report = dict(action="snapshot", connectivity=True)
        body = dict(device="uno", firmware="2.0", mode="Autonomous")
        self.post("fleet/check-in", body, {"X-Device-Token": "wrong"}, 403)
        d = self.post("admin/fleet", report, self.admin)["devices"][0]
        self.assertEqual(d["sensor_activity"], now)
        self.assertEqual(d["checkin_error"], 403)
        self.assertIsNone(d["seen"])
        self.assertNotIn("sensor_activity", self.fleet.snapshot()["devices"][0])
        headers = {"X-Device-Token": key}
        self.post("fleet/check-in", dict(body, rssi=300), headers, 400)
        data = self.post(
            "admin/fleet",
            dict(action="analytics", sensor="moisture_pct", connectivity=True),
            self.admin,
        )
        self.assertEqual(data["nodes"][0]["checkin_error"], 400)
        self.assertEqual(data["nodes"][0]["sensor_activity"], now)
        read.assert_called_once()
        self.post("fleet/check-in", body, headers)
        monitor.retry = 0
        read.side_effect = ValueError("unavailable")
        snapshot = self.post("admin/fleet", report, self.admin)
        self.assertFalse(snapshot["archive_available"])
        self.assertTrue(snapshot["devices"][0]["seen"])
        self.assertNotIn("checkin_error", snapshot["devices"][0])
        self.assertNotIn(key, json.dumps(snapshot))

    def test_archive_match_ignores_stale_other_and_revoked(self):
        monitor = api.Connectivity("https://example.org")
        report = dict(
            now=2000,
            devices=[
                dict(
                    id=name,
                    enrolled=100,
                    seen=None,
                    firebase=False,
                    revoked=name == "retired",
                )
                for name in ("stale", "missing", "retired")
            ],
        )
        with patch.object(
            monitor,
            "readings",
            return_value={"other": 1999, "retired": 1999, "stale": 1279},
        ):
            monitor.annotate(report)
        self.assertFalse(any("sensor_activity" in d for d in report["devices"]))

        self.assertEqual(report["devices"][0]["previous_upload"], 1279)
        self.assertNotIn("previous_upload", report["devices"][2])

    def test_core_auth_when_full_registry_sync_fails(self):
        from firebase_fleet import FirebaseFleet, CloudUnavailable

        cloud = FirebaseFleet("https://private.firebaseio.com", "")
        self.fleet.cloud = cloud
        nodes = {}

        def rest(method, path, data=None):
            if method == "PUT":
                nodes[path] = data
            elif path == "nodes":
                raise CloudUnavailable("Registry unavailable")
            else:
                return nodes.get(path, {})

        request = self.enterContext(patch.object(cloud, "request", side_effect=rest))
        self.fleet.member("alice", dict(action="sync", name="Field"))
        reg = self.post(
            "admin/fleet",
            dict(action="enroll", channel="core", farm="workflow-alice", device="fixture"),
            self.admin,
        )
        headers = {"X-Device-Token": reg["credential"]}
        body = dict(device="fixture", firmware="2.0.1", mode="Autonomous")
        api.FLEET = Fleet(Path(self.root) / "fresh.db", cloud)
        cloud.refresh(api.FLEET)
        request.reset_mock()
        request.side_effect = CloudUnavailable("Registry unavailable")
        self.post("fleet/check-in", body, headers, 503)
        self.assertEqual(api.FLEET.snapshot()["devices"], [])
        request.side_effect = rest
        request.reset_mock()
        self.post("fleet/check-in", body, headers)
        request.assert_called_once_with("GET", "nodes/d_fixture")
        self.assertTrue(api.FLEET.snapshot()["devices"][0]["seen"])
        request.reset_mock()
        self.post("fleet/check-in", body, headers)
        self.post("fleet/check-in", body, {"X-Device-Token": "x" * 43}, 403)
        request.assert_not_called()
        api.FLEET = Fleet(Path(self.root) / "another.db", cloud)
        nodes["nodes/d_fixture"]["revoked"] = 1
        self.post("fleet/check-in", body, headers, 403)
        self.assertEqual(api.FLEET.snapshot()["devices"], [])

    def test_uno_http_token_after_firebase_recovery(self):
        from firebase_fleet import FirebaseFleet

        cloud = FirebaseFleet("https://private.firebaseio.com", "")
        self.fleet.cloud = cloud
        nodes = {}

        def rest(method, path, data=None):
            if method == "PUT":
                nodes[path.split("/")[-1]] = data
            elif method == "GET":
                self.assertEqual(path, "nodes")
                return json.loads(json.dumps(nodes))

        self.enterContext(patch.object(cloud, "request", side_effect=rest))
        self.fleet.member("alice", dict(action="sync", name="Field"))
        device = "fixture-003"
        reg = self.post(
            "admin/fleet",
            dict(action="enroll", channel="core", farm="workflow-alice", device=device),
            self.admin,
        )
        token = reg["credential"]
        digest = hashlib.sha256(token.encode()).hexdigest()
        self.assertEqual(len(token), 43)
        self.assertEqual(nodes["d_" + device]["core_hash"], digest)
        check = dict(action="setup_check", device=device)
        self.post("admin/fleet", check, expected=401)
        info = self.post("admin/fleet", check, self.admin)
        self.assertNotIn(digest, json.dumps(info))
        self.assertEqual(
            info["fingerprint"],
            hashlib.sha256(f"astra-setup-v1:{device}:{digest}".encode()).hexdigest(),
        )
        api.FLEET = Fleet(Path(self.root) / "new.db", cloud)
        cloud.refresh(api.FLEET)
        body = dict(
            device=device,
            firmware="2.0.1",
            mode="Autonomous",
            rssi=-62,
            soil_ok=True,
            soil_temp_c=15.5,
            moisture_pct=0.97,
            humidity_pct=76.3,
            air_temp_c=15.6,
            ec_uscm=107.9,
            light_lux=13,
            adc_dry=16288,
            adc_wet=7680,
            snapshot_ms=300000,
            diagnostics="Standard",
        )

        def send(value, payload):
            # Same HTTP version, header and endpoint as WiFiSSLClient on UNO R4.
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn._http_vsn = 10
            conn._http_vsn_str = "HTTP/1.0"
            conn.request(
                "POST",
                "/api/fleet/check-in",
                json.dumps(payload),
                {
                    "X-Device-Token": value,
                    "Host": "localhost",
                    "Content-Type": "application/json",
                    "Connection": "close",
                },
            )
            response = conn.getresponse()
            response.read()
            conn.close()
            return response.status

        self.assertEqual(send(token, dict(body, device="fixture-001")), 403)
        self.assertEqual(send(digest, body), 403)
        self.assertEqual(send(info["fingerprint"], body), 403)
        self.assertIsNone(api.FLEET.snapshot()["devices"][0]["seen"])
        self.assertEqual(send(token, body), 200)
        self.assertTrue(api.FLEET.snapshot()["devices"][0]["seen"])
        self.assertEqual(self.post("admin/fleet", check, self.admin), info)

    def test_cloud_projection(self):
        with patch("cloud_bridge.firebase_headers", return_value={}), patch(
            "cloud_bridge.urllib.request.urlopen"
        ) as get:
            get.return_value.__enter__.return_value.read.return_value = (
                b'{"b":{"timestamp":123,"private":"ignored"},"a":{"node_id":"unknown"}}'
            )
            data = research_page("https://example.org", size=1)
            self.assertEqual(data, {"before": "b", "rows": [{"timestamp": 123, "key": "b"}]})
            self.assertEqual(research_page("https://example.org", before="b")["rows"][0]["key"], "a")
        self.assertEqual(self.fleet.snapshot()["devices"], [])


if __name__ == "__main__":
    unittest.main()
