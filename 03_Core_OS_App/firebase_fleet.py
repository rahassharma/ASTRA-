"""Server-only bridge to a locked Realtime Database, not the public research log."""

import os
import re
import secrets
import threading
import time

import requests
from cloud_bridge import FirebaseError, firebase_headers


class CloudUnavailable(Exception):
    pass


class FirebaseFleet:
    def __init__(self, url, host):
        if not re.fullmatch(
            r"https://[a-z0-9-]+(?:\.[a-z0-9-]+\.firebasedatabase\.app|\.firebaseio\.com)", url
        ):
            raise ValueError("Invalid private Firebase Realtime Database URL")
        if host and not re.fullmatch(r"asia-southeast1-[a-z0-9-]+\.cloudfunctions\.net", host):
            raise ValueError("Set ASTRA_FIREBASE_PING_HOST to the deployed Firebase Function host")
        self.host = host
        self.base = url + "/fleet_v1/"
        self.lock = threading.Lock()
        self.next_sync = 0
        self.recovery_lock = threading.Lock()
        self.recovery_reset = 0
        self.status = {"state": "Waiting for first sync"}

    def request(self, method, path, data=None):
        try:
            headers = firebase_headers()
            if not headers:
                raise CloudUnavailable("Check GOOGLE_APPLICATION_CREDENTIALS on the server.")
            if method == "PUT":
                # An enrollment may never overwrite an existing or retired identity.
                headers = {**headers, "if-match": "null_etag"}
            reply = requests.request(
                method,
                self.base + path + ".json",
                json=data,
                headers=headers,
                timeout=6,
                allow_redirects=False,
            )
            if not 200 <= reply.status_code < 300 and reply.status_code != 412:
                raise CloudUnavailable(
                    f"Fleet database {method} returned HTTP {reply.status_code}. Check the fleet URL and service account permissions."
                )
            result = reply.json()
        except CloudUnavailable:
            raise
        except FirebaseError as error:
            raise CloudUnavailable(str(error)) from None
        except requests.Timeout:
            raise CloudUnavailable("Fleet database request timed out. Retry shortly.") from None
        except Exception:
            raise CloudUnavailable(
                "Private Firebase fleet unavailable. Check URL and credentials."
            ) from None
        if reply.status_code == 412:
            raise ValueError("This device ID is already registered in Firebase.")
        return result or {}

    def enroll(self, device, farm, model, digest, now, *, core=False, last_seen=None):
        record = dict(farm=dict(farm), model=model, enrolled=now)
        if core:
            # Do not use the Firebase collector's credential field for Core boards.
            record.update(channel="core", core_hash=digest, last_seen=last_seen)
        else:
            record["credential"] = digest
        self.request("PUT", "nodes/d_" + device, record)

    def revoke(self, device, now):
        self.request("PATCH", "nodes/d_" + device, dict(revoked=now, credential=None, core_hash=None))

    def remove_farm(self, farm, devices, now):
        # One atomic multi-location update: no partially revoked cloud fleet.
        nodes = self.request("GET", "nodes")
        active = {
            key[2:]
            for key, node in nodes.items()
            if key.startswith("d_") and node["farm"]["id"] == farm and not node.get("revoked")
        }
        if active != set(devices):
            raise ValueError("Firebase assignments changed. Sync the fleet before removing this farm.")
        changes = {"removed_" + farm: now}
        for device in devices:
            changes[f"d_{device}/revoked"] = now
            changes[f"d_{device}/credential"] = None
            changes[f"d_{device}/core_hash"] = None
        self.request("PATCH", "nodes", changes)

    def recover_core(self, fleet, device, digest):
        """Restore one missing Core identity without waiting for global sync or history."""
        # Bound outbound calls on the public check-in route, including nonexistent IDs.
        with self.recovery_lock:
            now = time.monotonic()
            if now >= self.recovery_reset:
                self.recovery_reset = now + 30
                self.recovery_count = 0
            if self.recovery_count >= 30:
                raise CloudUnavailable("Enrollment lookup busy. Retry shortly.")
            self.recovery_count += 1
        node = self.request("GET", "nodes/d_" + device)
        if not isinstance(node, dict):
            raise CloudUnavailable("Malformed enrollment record.")
        if not node or node.get("revoked") or node.get("channel") != "core":
            raise PermissionError("Device enrollment invalid.")
        expected = node.get("core_hash")
        if not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{64}", expected):
            raise CloudUnavailable("Core credential is unavailable in the registry.")
        if not secrets.compare_digest(expected, digest):
            raise PermissionError("Device enrollment invalid.")
        # Only a verified credential can trigger projection. Farm removals atomically
        # revoke the remote node; project also checks local removals and ownership.
        try:
            fleet.project(device, node, [])
        except (KeyError, ValueError, TypeError, AttributeError):
            raise CloudUnavailable(
                "Cannot restore device registration. Check fleet synchronization."
            ) from None

    def refresh(self, fleet):
        # Serialize first recovery so a concurrent request never sees a half-restored registry.
        if time.monotonic() < self.next_sync or not self.lock.acquire(
            blocking=not self.status.get("updated")
        ):
            return
        try:
            if time.monotonic() < self.next_sync:
                return
            nodes = self.request("GET", "nodes")
            fleet.restore_removals(
                {key[8:]: ts for key, ts in nodes.items() if key.startswith("removed_")}
            )
            with fleet.connect(False) as db:
                cursors = dict(db.execute("SELECT device,seq FROM firebase_links"))
                recovered = {r[0] for r in db.execute("SELECT device FROM core_backups")}
                core = dict(
                    db.execute(
                        "SELECT id,seen FROM devices WHERE credential IS NOT NULL AND revoked IS NULL"
                    )
                )
            failure = None
            timestamps = {}
            for device in core:
                if "d_" + device not in nodes:
                    if device in recovered:
                        failure = "A registered board is missing from the fleet database. Check ASTRA_FIREBASE_FLEET_URL."
                        continue
                    try:
                        fleet.backup_core(device)
                    except Exception:
                        failure = "Core registration backup failed. Check fleet write access and duplicate IDs."
            for key, node in nodes.items():
                if not re.fullmatch(r"d_[a-zA-Z0-9_-]{1,64}", key):
                    continue
                device = key[2:]
                try:
                    if node.get("channel") == "core":
                        if device not in recovered or node.get("revoked"):
                            fleet.project(device, node, [])
                        seen = core.get(device)
                        if not node.get("revoked") and seen and seen > (node.get("last_seen") or 0):
                            timestamps[key + "/last_seen"] = seen
                        continue
                    previous = cursors.get(device, 0)
                    latest = node.get("latest") or {}
                    missed = []
                    if not node.get("revoked") and latest.get("seq", 0) > previous + 1:
                        try:
                            missed = self.request("GET", "history/" + key).values()
                        except CloudUnavailable:
                            # Restore the identity even when historical sensor data is unavailable.
                            failure = "Fleet history unavailable. Check read access."
                            if device not in cursors:
                                fleet.project(device, dict(node, latest=None), [])
                            continue
                    if device not in cursors or node.get("revoked") or latest.get("seq", 0) > previous:
                        fleet.project(device, node, missed)
                except Exception:
                    # A conflicting identity must not hide the rest of the registry.
                    failure = f"Cannot restore {device}. Check its registration and farm assignment."
            if timestamps:
                self.request("PATCH", "nodes", timestamps)
            if failure:
                raise CloudUnavailable(failure)
            self.status = {"state": "Synced", "updated": int(time.time())}
        except Exception as error:
            reason = (
                str(error)
                if isinstance(error, CloudUnavailable)
                else "Check registry format and local storage."
            )
            self.status = {
                "state": "Sync failed · cached data",
                "updated": self.status.get("updated"),
                "reason": reason,
            }
        finally:
            self.next_sync = time.monotonic() + 30
            self.lock.release()


def configured_fleet():
    url = os.environ.get("ASTRA_FIREBASE_FLEET_URL", "").rstrip("/")
    host = os.environ.get("ASTRA_FIREBASE_PING_HOST", "")
    if not url and not host:
        return None
    if not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        raise ValueError("Firebase fleet requires server credentials")
    return FirebaseFleet(url, host)
