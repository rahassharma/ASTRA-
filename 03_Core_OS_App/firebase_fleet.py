"""Server-only bridge to a locked Realtime Database, not the public research log."""

import os
import re
import threading
import time

import requests
from cloud_bridge import firebase_headers


class CloudUnavailable(Exception):
    pass


class FirebaseFleet:
    def __init__(self, url, host):
        if not re.fullmatch(
            r"https://[a-z0-9-]+(?:\.[a-z0-9-]+\.firebasedatabase\.app|\.firebaseio\.com)", url
        ):
            raise ValueError("Invalid private Firebase Realtime Database URL")
        if not re.fullmatch(r"asia-southeast1-[a-z0-9-]+\.cloudfunctions\.net", host):
            raise ValueError("Set ASTRA_FIREBASE_PING_HOST to the deployed Firebase Function host")
        self.host = host
        self.base = url + "/fleet_v1/"
        self.lock = threading.Lock()
        self.next_sync = 0
        self.status = {"state": "Waiting for first sync"}

    def request(self, method, path, data=None):
        try:
            headers = firebase_headers()
            if not headers:
                raise CloudUnavailable()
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
                raise CloudUnavailable()
            result = reply.json()
        except Exception:
            raise CloudUnavailable(
                "Private Firebase fleet unavailable. Check URL and credentials."
            ) from None
        if reply.status_code == 412:
            raise ValueError("This device ID is already registered in Firebase.")
        return result or {}

    def enroll(self, device, farm, model, digest, now):
        self.request(
            "PUT",
            "nodes/d_" + device,
            dict(farm=dict(farm), model=model, credential=digest, enrolled=now),
        )

    def revoke(self, device, now):
        self.request("PATCH", "nodes/d_" + device, dict(revoked=now, credential=None))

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
        self.request("PATCH", "nodes", changes)

    def refresh(self, fleet):
        # One server per fleet. Only poll while a dashboard/member is active.
        if time.monotonic() < self.next_sync or not self.lock.acquire(blocking=False):
            return
        try:
            nodes = self.request("GET", "nodes")
            fleet.restore_removals(
                {key[8:]: ts for key, ts in nodes.items() if key.startswith("removed_")}
            )
            with fleet.connect(False) as db:
                cursors = dict(db.execute("SELECT device,seq FROM firebase_links"))
            for key, node in nodes.items():
                if not re.fullmatch(r"d_[a-zA-Z0-9_-]{1,64}", key):
                    continue
                device = key[2:]
                previous = cursors.get(device, 0)
                latest = node.get("latest") or {}
                missed = []
                if not node.get("revoked") and latest.get("seq", 0) > previous + 1:
                    missed = self.request("GET", "history/" + key).values()
                if device not in cursors or node.get("revoked") or latest.get("seq", 0) > previous:
                    fleet.project(device, node, missed)
            self.status = {"state": "Synced", "updated": int(time.time())}
        except Exception:
            self.status = {"state": "Sync failed · cached data", "updated": self.status.get("updated")}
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
