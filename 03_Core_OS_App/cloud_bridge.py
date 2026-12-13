"""Read-only projection of the existing ASTRA research logs. No relay or heartbeat writes."""

import json
import math
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

_lock = threading.Lock()
_credentials = None


def firebase_headers():
    global _credentials
    if not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        # Existing deployments may already allow reads by the remote monitor.
        return {}
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request

    with _lock:
        if _credentials is None:
            _credentials = service_account.Credentials.from_service_account_file(
                os.environ["GOOGLE_APPLICATION_CREDENTIALS"],
                scopes=[
                    "https://www.googleapis.com/auth/firebase.database",
                    "https://www.googleapis.com/auth/userinfo.email",
                ],
            )
        if not _credentials.valid:
            _credentials.refresh(Request())
        return {"Authorization": "Bearer " + _credentials.token}


def research_page(base, stream="readings", before="", size=100):
    if (
        stream not in ("readings", "decisions")
        or not isinstance(before, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{0,128}", before)
    ):
        raise ValueError("Invalid research stream or cursor.")
    params = {"orderBy": '"$key"', "limitToLast": size + 2}
    if before:
        params["endAt"] = json.dumps(before)
    url = f"{base}/{stream}.json?" + urllib.parse.urlencode(params)
    try:
        request = urllib.request.Request(url, headers=firebase_headers())
        with urllib.request.urlopen(request, timeout=8) as resp:
            data = json.loads(resp.read(2_000_000)) or {}
        if not isinstance(data, dict):
            raise ValueError()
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
        for field in ("node_id", "source", "action", "reason", "crop_name"):
            if isinstance(src.get(field), str):
                row[field] = src[field][:320]
        for field in (
            "timestamp",
            "moisture_pct",
            "soil_temp_c",
            "air_temp_c",
            "humidity_pct",
            "ec_uscm",
            "light_lux",
        ):
            val = src.get(field)
            if type(val) in (int, float) and -1e14 < val < 1e14 and math.isfinite(val):
                row[field] = val
        rows.append(row)
    return {"rows": rows, "before": keys[size - 1] if len(keys) > size else None}
