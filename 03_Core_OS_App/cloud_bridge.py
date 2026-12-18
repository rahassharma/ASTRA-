"""Read-only projection of the existing ASTRA research logs. No relay or heartbeat writes."""

import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

_lock = threading.Lock()
_credentials = {}


class FirebaseError(ValueError):
    """Only static, operator-safe messages, never upstream response bodies."""


def firebase_headers(*, archive=False):
    setting = (
        "ASTRA_FIREBASE_ARCHIVE_CREDENTIALS"
        if archive and os.getenv("ASTRA_FIREBASE_ARCHIVE_CREDENTIALS")
        else "GOOGLE_APPLICATION_CREDENTIALS"
    )
    path = os.getenv(setting)
    if not path:
        return {}
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request

    with _lock:
        credentials = _credentials.get(path)
        if credentials is None:
            try:
                credentials = service_account.Credentials.from_service_account_file(
                    path,
                    scopes=[
                        "https://www.googleapis.com/auth/firebase.database",
                        "https://www.googleapis.com/auth/userinfo.email",
                    ],
                )
            except Exception:
                raise FirebaseError(
                    f"Check {setting}: unreadable or invalid service account file."
                ) from None
            _credentials[path] = credentials
        if not credentials.valid:
            try:
                credentials.refresh(Request())
            except Exception:
                raise FirebaseError(
                    f"Google authorization failed. Check the key for {setting} and server connectivity."
                ) from None
        return {"Authorization": "Bearer " + credentials.token}


def research_page(base, stream="readings", before="", size=100, *, timeout=8):
    if (
        stream not in ("readings", "decisions", "serial_log")
        or not isinstance(before, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{0,128}", before)
    ):
        raise ValueError("Invalid research stream or cursor.")
    params = {"orderBy": '"$key"', "limitToLast": size + 2}
    if before:
        params["endAt"] = json.dumps(before)
    url = f"{base}/{stream}.json?" + urllib.parse.urlencode(params)
    try:
        request = urllib.request.Request(url, headers=firebase_headers(archive=True))
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            data = json.loads(resp.read(2_000_000)) or {}
        if not isinstance(data, dict):
            raise ValueError()
    except FirebaseError:
        raise
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise FirebaseError(
                f"Sensor database denied access (HTTP {error.code}). Grant the server read access in the sensor project or set ASTRA_FIREBASE_ARCHIVE_CREDENTIALS."
            ) from None
        raise FirebaseError(
            f"Sensor database returned HTTP {error.code}. Check the archive instance."
        ) from None
    except (TimeoutError, urllib.error.URLError):
        raise FirebaseError(
            "Cannot reach sensor database. Check server connectivity and retry."
        ) from None
    except Exception as e:
        raise ValueError(
            "Firebase read failed. Check the database, service account and read permissions."
        ) from e
    keys = sorted((k for k in data if k != before), reverse=True)
    rows = []
    for key in keys[:size]:
        src = data[key]
        if not isinstance(src, dict):
            continue
        row = {"key": key}
        for field in ("node_id", "source", "action", "reason", "crop_name", "engine_state", "override_mode", "tag"):
            if isinstance(src.get(field), str):
                row[field] = src[field][:320]
        if stream == "serial_log" and isinstance(src.get("line"), str):
            # Only the sketch's known profile/autonomy messages are surfaced.
            # Do not inadvertently expose unrelated serial output or credentials.
            line = src["line"]
            patterns = (
                r"\[PROFILE\] Crop profile unchanged -- skipping flash write",
                r"\[PROFILE\] Crop profile saved -- cropId=\d+ moisture\[-?\d+(?:\.\d+)?,\s*-?\d+(?:\.\d+)?\]",
                r"\[AUTO\] Soil at -?\d+(?:\.\d+)?% (?:<=|>=) threshold -?\d+(?:\.\d+)?% -- pump (?:ON|OFF) \(offline autonomy\)",
            )
            row["line"] = line if any(re.fullmatch(pattern, line) for pattern in patterns) else "[Unrecognized serial message hidden]"
        for field in (
            "timestamp",
            "moisture_pct",
            "soil_temp_c",
            "air_temp_c",
            "humidity_pct",
            "ec_uscm",
            "light_lux",
            "crop_id",
            "moisture_threshold_low",
            "moisture_threshold_high",
        ):
            val = src.get(field)
            if type(val) in (int, float) and -1e14 < val < 1e14 and math.isfinite(val):
                row[field] = val
        rows.append(row)
    return {"rows": rows, "before": keys[size - 1] if len(keys) > size else None}


class Connectivity:
    """Admin-only hints. Never update authenticated telemetry or retain request bodies."""

    def __init__(self, base):
        self.base = base
        self.refresh_lock = threading.Lock()
        self.retry = 0
        self.recent = None
        self.archive_error = None
        self.reject_lock = threading.Lock()
        self.rejections = {}

    def reject(self, device, code):
        if not isinstance(device, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", device):
            return
        with self.reject_lock:
            self.rejections.pop(device, None)
            if len(self.rejections) >= 512:
                self.rejections.pop(next(iter(self.rejections)))
            self.rejections[device] = (int(time.time()), code)

    def readings(self):
        with self.refresh_lock:
            if time.monotonic() >= self.retry:
                try:
                    rows = research_page(self.base, size=500, timeout=3)["rows"]
                    latest = {}
                    for row in rows:
                        device, stamp = row.get("node_id"), row.get("timestamp")
                        if device and stamp and 0 < stamp <= time.time() * 1000:
                            latest[device] = max(latest.get(device, 0), int(stamp / 1000))
                    self.recent = latest
                except ValueError as error:
                    self.archive_error = (
                        str(error)
                        if isinstance(error, FirebaseError)
                        else "Check sensor database availability and read access."
                    )
                    self.recent = None
                self.retry = time.monotonic() + 30
            return self.recent

    def annotate(self, report):
        devices = [d for d in report.get("devices", report.get("nodes", [])) if not d.get("revoked")]
        if not devices:
            return
        latest = self.readings()
        report["archive_available"] = latest is not None
        if latest is None:
            report["archive_error"] = self.archive_error
        now = report["now"]
        with self.reject_lock:
            for d in devices:
                start = max(now - 720, d["enrolled"])
                stamp = (latest or {}).get(d["id"])
                if stamp and d["enrolled"] <= stamp <= now:
                    if stamp >= start:
                        d["sensor_activity"] = stamp
                    else:
                        d["previous_upload"] = stamp
                rejected, code = self.rejections.get(d["id"], (0, None))
                if not d["firebase"] and start <= rejected <= now and rejected > (d["seen"] or 0):
                    d["checkin_error"] = code
                    d["rejected_at"] = rejected
