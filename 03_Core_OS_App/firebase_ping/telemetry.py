"""Shared validation for the existing Core endpoint and Firebase Function."""

import hashlib
import hmac
import math
import re
import time


def text(data, field, limit=100, optional=False):
    val = data.get(field, "")
    if not isinstance(val, str) or len(val) > limit or (not optional and not val.strip()):
        raise ValueError(f"Invalid {field} (maximum {limit} characters).")
    return val.strip()


def number(value, low, high):
    if value is None or value == "":
        return None
    if not isinstance(value, (float, int, str)) or isinstance(value, bool):
        raise ValueError("Invalid measurement.")
    n = float(value)
    if not math.isfinite(n) or not low <= n <= high:
        raise ValueError(f"Expected a value between {low} and {high}.")
    return n


def identifier(data, key):
    value = text(data, key, 64)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError(f"Invalid {key}. Use letters, digits, underscores or hyphens.")
    return value


def measurement(p):
    firmware, mode = text(p, "firmware", 32), text(p, "mode", 40)
    bounds = {
        "moisture_pct": (0, 100),
        "humidity_pct": (0, 100),
        "air_temp_c": (-80, 120),
        "soil_temp_c": (-80, 150),
        "ec_uscm": (0, 1e7),
        "light_lux": (0, 1e7),
        "rssi": (-150, 0),
        "uptime_s": (0, 1e10),
        "buffer": (0, 1e6),
        "free_heap": (0, 1e8),
        "battery_pct": (0, 100),
        "ec_adc": (0, 16383),
        "ec_v": (0, 5),
        "adc_dry": (0, 16383),
        "adc_wet": (0, 16383),
        "adc_raw": (0, 16383),
        "ble_ms": (1, 86400000),
        "snapshot_ms": (1, 86400000),
        "relay_elapsed_s": (0, 1e10),
        "relay_limit_s": (1, 1e10),
        "buffer_max": (1, 1e6),
        "crop_id": (0, 255),
        "vwc_low": (0, 100),
        "vwc_high": (0, 100),
        "temp_low": (-80, 150),
        "temp_high": (-80, 150),
        "ec_limit": (0, 1e7),
    }
    vitals = {k: number(p.get(k), *limits) for k, limits in bounds.items() if k in p}
    for k in (
        "relay",
        "profile",
        "light_ok",
        "soil_ok",
        "air_ok",
        "humidity_ok",
        "ble_ready",
        "ota",
        "ble_connected",
        "identity_ready",
    ):
        if type(p.get(k)) is bool:
            vitals[k] = p[k]
    level = text(p, "diagnostics", 20, True)
    modem = p.get("ota_modem")
    if (
        isinstance(modem, str)
        and re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", modem)
        and modem != "99.99.99"
    ):
        vitals["ota_modem"] = modem
    vitals["diagnostics"] = level
    return firmware, mode, vitals


def accept(root, token, payload):
    if not isinstance(payload, dict) or not isinstance(token, str) or not token:
        raise PermissionError()
    key = "d_" + identifier(payload, "device")
    digest = hashlib.sha256(token.encode()).hexdigest()
    firmware, mode, vitals = measurement(payload)
    # Capability only. The collector cannot issue jobs or authorize downloads.
    now = int(time.time())

    def update(node):
        if (
            not node
            or node.get("revoked")
            or not hmac.compare_digest(node.get("credential", ""), digest)
        ):
            raise PermissionError()
        last = node.get("latest", {})
        if last.get("seen", 0) >= now:
            return node
        node["latest"] = dict(
            seen=now, firmware=firmware, mode=mode, vitals=vitals, seq=last.get("seq", 0) + 1
        )
        return node

    # Transaction retries re-check the token if the admin revokes concurrently.
    latest = root.child("nodes/" + key).transaction(update)["latest"]
    # Keep a bounded recovery window even when the portal is asleep. Latest
    # remains authoritative if the optional history write gets interrupted.
    slot = root.child(f"history/{key}/s{latest['seq'] % 288}")
    slot.transaction(lambda old: latest if not old or old["seq"] < latest["seq"] else old)
