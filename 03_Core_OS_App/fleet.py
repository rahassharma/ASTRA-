"""ASTRA fleet registry. Separate from the legacy shared analysis session."""

from releases import verified_release, version
import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

SCHEMA = """
CREATE TABLE IF NOT EXISTS core_sessions(
 owner TEXT PRIMARY KEY, id TEXT, days INTEGER, started REAL, collected INTEGER, samples TEXT);
CREATE TABLE IF NOT EXISTS farms(
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, district TEXT,
 area REAL, crop TEXT, updated INTEGER);
CREATE TABLE IF NOT EXISTS devices(
 id TEXT PRIMARY KEY, farm TEXT NOT NULL REFERENCES farms(id), model TEXT NOT NULL,
 credential TEXT UNIQUE, enrolled INTEGER NOT NULL, revoked INTEGER,
 seen INTEGER, firmware TEXT, mode TEXT, vitals TEXT);
CREATE TABLE IF NOT EXISTS samples(
 device TEXT REFERENCES devices(id), seen INTEGER, mode TEXT, firmware TEXT, vitals TEXT);
CREATE INDEX IF NOT EXISTS samples_by_device ON samples(device,seen);
CREATE INDEX IF NOT EXISTS samples_by_time ON samples(seen);
CREATE TABLE IF NOT EXISTS grants(hash TEXT PRIMARY KEY,job TEXT,expires INTEGER);
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, batch TEXT, device TEXT REFERENCES devices(id), kind TEXT,
 target TEXT, url TEXT, digest TEXT, status TEXT, created INTEGER, updated INTEGER);
CREATE INDEX IF NOT EXISTS by_device ON jobs(device,status);
CREATE TABLE IF NOT EXISTS advice(
 id TEXT PRIMARY KEY, farm TEXT REFERENCES farms(id), crop TEXT, message TEXT,
 issued INTEGER, response TEXT, responded INTEGER);
CREATE INDEX IF NOT EXISTS by_farm ON advice(farm,issued);
CREATE TABLE IF NOT EXISTS support(
 id TEXT PRIMARY KEY, owner TEXT, topic TEXT, message TEXT, created INTEGER,
 status TEXT, updated INTEGER);
CREATE TABLE IF NOT EXISTS ticket_meta(id TEXT PRIMARY KEY REFERENCES support(id),category TEXT,farm TEXT,device TEXT,unread INTEGER);
CREATE TABLE IF NOT EXISTS ticket_events(seq INTEGER PRIMARY KEY,ticket TEXT REFERENCES support(id),author TEXT,body TEXT,status TEXT,ts INTEGER);
CREATE INDEX IF NOT EXISTS event_ticket ON ticket_events(ticket,seq);
CREATE TABLE IF NOT EXISTS audit(
 ts INTEGER, event TEXT, subject TEXT, detail TEXT);
"""


def uid():
    return secrets.token_hex(10)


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


def many(db, sql, params=()):
    return [dict(row) for row in db.execute(sql, params)]


def audit(db, event, subject, detail=""):
    db.execute("INSERT INTO audit VALUES(?,?,?,?)", (int(time.time()), event, subject, detail))


SENSORS = {
    "moisture_pct": None,
    "soil_temp_c": "soil_ok",
    "air_temp_c": "air_ok",
    "humidity_pct": "humidity_ok",
    "ec_uscm": None,
    "light_lux": "light_ok",
}
CATEGORIES = (
    "Setup assistance",
    "Sensor malfunction",
    "Connectivity",
    "Firmware",
    "Device replacement",
    "Device de-enrollment",
    "Account deletion",
    "Other",
)


def reading(v, key):
    flag = SENSORS[key]
    if flag and v.get(flag, v.get("air_ok") if flag == "humidity_ok" else None) is False:
        return None
    return v.get(key)


def research(db, p, now):
    key = text(p, "sensor", 32)
    hours = p.get("hours", 24)
    if type(hours) is not int or key not in SENSORS or hours not in (1, 6, 24):
        raise ValueError("Invalid metric or time range.")
    farm = text(p, "farm", 100, True)
    farms = many(db, "SELECT id,name,district,crop FROM farms ORDER BY name,id")
    if farm and not any(r["id"] == farm for r in farms):
        raise ValueError("Unknown farm.")
    nodes = many(
        db,
        """SELECT id,farm,seen,mode,vitals FROM devices WHERE revoked IS NULL
                   AND (?='' OR farm=?) ORDER BY seen DESC""",
        (farm, farm),
    )
    for d in nodes:
        v = json.loads(d.pop("vitals") or "{}")
        d.update({k: reading(v, k) for k in SENSORS})
    # Twelve 5-minute intervals/hour; keep the fleet payload bounded for a full day.
    step = {1: 300, 6: 600, 24: 1800}[hours]
    start = now - hours * 3600
    bins = [[0, 0] for _ in range(hours * 3600 // step)]
    for row in db.execute(
        """SELECT s.seen,s.vitals FROM samples s JOIN devices d ON s.device=d.id
         WHERE d.revoked IS NULL AND (?='' OR d.farm=?) AND s.seen>? AND s.seen<=?""",
        (farm, farm, start, now),
    ):
        value = reading(json.loads(row["vitals"]), key)
        if value is not None:
            bucket = bins[(row["seen"] - start - 1) // step]
            bucket[0] += value
            bucket[1] += 1
    series = [
        dict(time=start + (i + 1) * step, count=count, mean=round(total / count, 3) if count else None)
        for i, (total, count) in enumerate(bins)
    ]
    return dict(now=now, farms=farms, nodes=nodes, series=series, step=step)


def tickets(db, owner=None):
    sql = """SELECT s.*,m.category,m.farm,m.device,m.unread FROM support s LEFT JOIN ticket_meta m ON m.id=s.id"""
    rows = many(
        db,
        sql + (" WHERE s.owner=?" if owner else "") + " ORDER BY s.updated DESC,s.rowid DESC",
        (owner,) if owner else (),
    )
    for t in rows:
        t["history"] = many(
            db,
            "SELECT seq,author,body,status,ts FROM ticket_events WHERE ticket=? ORDER BY seq",
            (t["id"],),
        )
    return rows


def ticket_event(db, ticket, author, body, status, now):
    db.execute(
        "INSERT INTO ticket_events(ticket,author,body,status,ts) VALUES(?,?,?,?,?)",
        (ticket, author, body, status, now),
    )
    db.execute("UPDATE support SET status=?,updated=? WHERE id=?", (status, now, ticket))
    db.execute("UPDATE ticket_meta SET unread=? WHERE id=?", (int(author == "Admin"), ticket))
    audit(db, "Support · " + status, ticket, author)


def new_ticket(db, owner, p, now):
    topic = text(p, "topic", 240)
    category = p.get("category", "Setup assistance")
    if category not in CATEGORIES:
        raise ValueError("Select a valid request category.")
    device = text(p, "device", 64, True)
    farm = text(p, "farm", 100, True)
    if device:
        row = db.execute(
            """SELECT d.farm FROM devices d JOIN farms f ON f.id=d.farm
          WHERE d.id=? AND f.owner=? AND d.revoked IS NULL""",
            (device, owner),
        ).fetchone()
        if not row or (farm and farm != row["farm"]):
            raise ValueError("That device is not assigned to your farm.")
        farm = row["farm"]
    if farm and not db.execute("SELECT 1 FROM farms WHERE id=? AND owner=?", (farm, owner)).fetchone():
        raise ValueError("Farm unavailable.")
    if category in ("Device replacement", "Device de-enrollment") and not device:
        raise ValueError("Select the device for this request.")
    ticket = uid()
    db.execute("INSERT INTO support VALUES(?,?,?,'',?,'Open',?)", (ticket, owner, topic, now, now))
    db.execute("INSERT INTO ticket_meta VALUES(?,?,?,?,0)", (ticket, category, farm, device))
    ticket_event(db, ticket, "User", text(p, "message", 1500, True) or topic, "Open", now)
    return ticket


def update_ticket(db, p, now, owner=None):
    ticket = identifier(p, "ticket")
    t = db.execute("SELECT * FROM support WHERE id=?", (ticket,)).fetchone()
    if not t or (owner is not None and owner != t["owner"]):
        raise ValueError("Ticket unavailable.")
    if p["action"] == "read":
        db.execute(
            "UPDATE ticket_meta SET unread=0 WHERE id=? AND ?=(SELECT MAX(seq) FROM ticket_events WHERE ticket=?)",
            (ticket, p.get("seq"), ticket),
        )
        return
    if t["status"] == "Closed":
        raise ValueError("This ticket has been closed.")
    message = text(p, "message", 1500)
    status = "Open" if owner else p.get("status")
    if status not in ("Open", "In progress", "Resolved", "Closed"):
        raise ValueError("Invalid ticket status.")
    if not db.execute("SELECT 1 FROM ticket_meta WHERE id=?", (ticket,)).fetchone():
        db.execute("INSERT INTO ticket_meta VALUES(?,'Setup assistance','','',0)", (ticket,))
        if t["message"]:
            ticket_event(db, ticket, "Admin", t["message"], t["status"], t["updated"])
    ticket_event(db, ticket, "User" if owner else "Admin", message, status, now)
    db.execute("UPDATE support SET message=? WHERE id=?", (message, ticket))


class Fleet:
    def __init__(self, path=None):
        self.path = Path(
            path or os.getenv("ASTRA_FLEET_DB") or Path(__file__).with_name("astra-fleet.sqlite3")
        )

    @contextmanager
    def connect(self, write=True):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(SCHEMA)
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    def snapshot(self):
        with self.connect(False) as db:
            devices = many(
                db,
                """SELECT id,farm,model,enrolled,revoked,seen,firmware,mode,vitals
                                  FROM devices ORDER BY enrolled DESC""",
            )
            for d in devices:
                d["vitals"] = json.loads(d["vitals"] or "{}")
            return dict(
                sessions=many(
                    db, "SELECT owner,id,days,started,collected FROM core_sessions ORDER BY started DESC"
                ),
                farms=many(db, "SELECT * FROM farms ORDER BY updated DESC"),
                devices=devices,
                jobs=many(db, "SELECT * FROM jobs ORDER BY created DESC"),
                advice=many(db, "SELECT * FROM advice ORDER BY issued DESC"),
                support=tickets(db),
                audit=many(db, "SELECT * FROM audit ORDER BY rowid DESC LIMIT 500"),
                now=int(time.time()),
            )

    def admin(self, p):
        action = p.get("action", "snapshot")
        if action == "analytics":
            with self.connect(False) as db:
                return research(db, p, int(time.time()))
        if action == "snapshot":
            return self.snapshot()
        now = int(time.time())
        with self.connect() as db:
            if action == "history":
                rows = many(
                    db,
                    "SELECT * FROM samples WHERE device=? ORDER BY seen DESC LIMIT 288",
                    (identifier(p, "device"),),
                )
                for row in rows:
                    row.update(json.loads(row.pop("vitals")))
                return {"samples": rows}
            if action == "farm":
                farm, owner = uid(), identifier(p, "owner")
                db.execute(
                    "INSERT INTO farms VALUES(?,?,?,?,?,?,?)",
                    (
                        farm,
                        owner,
                        text(p, "name"),
                        text(p, "district", optional=True),
                        number(p.get("area"), 0, 1e8),
                        text(p, "crop", optional=True),
                        now,
                    ),
                )
                audit(db, "Farm registered", farm, owner)
                return {"id": farm}
            if action == "enroll":
                device, farm = identifier(p, "device"), text(p, "farm")
                if not db.execute("SELECT 1 FROM farms WHERE id=?", (farm,)).fetchone():
                    raise ValueError("Choose a registered farm.")
                if db.execute("SELECT 1 FROM devices WHERE id=?", (device,)).fetchone():
                    raise ValueError("That ID already exists. Use a new ID for a new enrollment.")
                model = p.get("model", "UNO R4 WiFi")
                if model not in ("UNO R4 WiFi", "ESP32"):
                    raise ValueError("Unsupported device model.")
                token = secrets.token_urlsafe(32)
                db.execute(
                    "INSERT INTO devices(id,farm,model,credential,enrolled) VALUES(?,?,?,?,?)",
                    (device, farm, model, hashlib.sha256(token.encode()).hexdigest(), now),
                )
                audit(db, "Device enrolled", device, farm)
                return {"credential": token}
            if action == "revoke":
                device = identifier(p, "device")
                if not db.execute(
                    "UPDATE devices SET revoked=?,credential=NULL WHERE id=? AND revoked IS NULL",
                    (now, device),
                ).rowcount:
                    raise ValueError("Not an enrolled device.")
                db.execute(
                    "UPDATE jobs SET status='Cancelled',updated=? WHERE device=? AND status IN ('Queued','Offered','Received')",
                    (now, device),
                )
                audit(db, "Device de-enrolled", device, text(p, "reason", 240))
            elif action == "update":
                return self.queue(db, p, now)
            elif action == "cancel":
                job = identifier(p, "job")
                if not db.execute(
                    "UPDATE jobs SET status='Cancelled',updated=? WHERE id=? AND (status='Queued' OR (kind='OTA' AND status='Offered') OR (kind='Firmware' AND status IN ('Received','Offered')))",
                    (now, job),
                ).rowcount:
                    raise ValueError("This update cannot be cancelled at its current delivery stage.")
                audit(db, "Update cancelled", job)
            elif action == "ticket":
                update_ticket(db, p, now)
            elif action == "assist":
                owner, message = identifier(p, "owner"), text(p, "message", 1000)
                if p.get("ticket"):
                    ticket = identifier(p, "ticket")
                    if not db.execute(
                        "UPDATE support SET message=?,status='Sent',updated=? WHERE id=? AND owner=? AND status IN ('Requested','Open')",
                        (message, now, ticket, owner),
                    ).rowcount:
                        raise ValueError("This request is no longer open.")
                else:
                    ticket = uid()
                    db.execute(
                        "INSERT INTO support VALUES(?,?,?,?,?,'Sent',?)",
                        (ticket, owner, text(p, "topic", 240), message, now, now),
                    )
                db.execute(
                    "INSERT OR IGNORE INTO ticket_meta VALUES(?,'Setup assistance','','',1)", (ticket,)
                )
                ticket_event(db, ticket, "Admin", message, "Sent", now)
                audit(db, "Setup guidance sent", owner, ticket)
            else:
                raise ValueError("Unknown fleet operation.")
        return {}

    def queue(self, db, p, now):
        targets = p.get("devices")
        if (
            not isinstance(targets, list)
            or not 1 <= len(targets) <= 500
            or not all(isinstance(i, str) for i in targets)
        ):
            raise ValueError("Select 1–500 devices.")
        kind, target = text(p, "kind"), text(p, "target", 32)
        url = digest = ""
        if kind == "OTA":
            version(target)
            if p.get("confirm") != "INSTALL":
                raise ValueError("Type INSTALL to authorize a signed rollout.")
        elif kind == "Firmware":
            url, digest = text(p, "url", 220), text(p, "digest", 64).lower()
            parts = urlsplit(url)
            if (
                parts.scheme != "https"
                or not parts.hostname
                or parts.username
                or not url.isascii()
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not re.fullmatch(r"[\w.-]+", target)
            ):
                raise ValueError("Specify a version, HTTPS release URL and SHA-256 digest.")
        elif kind != "Diagnostics" or target not in ("Standard", "Extended"):
            raise ValueError("Unknown update type or value.")
        batch = uid()
        models = set()
        for device in set(targets):
            node = db.execute(
                "SELECT * FROM devices WHERE id=? AND revoked IS NULL", (device,)
            ).fetchone()
            if not node:
                raise ValueError("A device is missing or de-enrolled. Refresh and retry.")
            if db.execute(
                "SELECT 1 FROM jobs WHERE device=? AND status IN ('Queued','Offered','Received')",
                (device,),
            ).fetchone():
                raise ValueError(f"{device} already has a pending update.")
            models.add(node["model"])
            if kind in ("Firmware", "OTA") and len(models) > 1:
                raise ValueError("Queue a separate firmware batch for each board model.")
            if kind == "OTA":
                if not json.loads(node["vitals"] or "{}").get("ota"):
                    raise ValueError(f"{device} has not reported OTA support.")
                if version(target) <= version(node["firmware"]):
                    raise ValueError("OTA requires a newer major.minor.patch version.")
                digest, _ = verified_release(device, node["model"], target)
            if kind == "Firmware" and target == node["firmware"]:
                raise ValueError(f"{device} already reports that version.")
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,'Queued',?,?)",
                (uid(), batch, device, kind, target, url, digest, now, now),
            )
            audit(db, "Update queued", device, f"{kind} → {target} · {batch}")
        return {"batch": batch}

    def _ota_offer(self, db, job, firmware, vitals, p, now):
        # Download authorization expires quickly, is single use, and is never
        # included in the admin snapshot, job URL, firmware history or audit.
        status = job["status"]
        if firmware == job["target"]:
            status = "Applied"
        elif p.get("ack") == job["id"] and p.get("failed") is True:
            status = "Failed"
        elif status == "Received":
            if now - job["updated"] < 1800:
                return {}
            status = "Failed"
        elif not vitals.get("ota") or vitals.get("relay") or vitals.get("ble_connected"):
            return {}
        elif version(firmware) >= version(job["target"]):
            status = "Failed"
        else:
            status = "Offered"
        if status != job["status"]:
            db.execute("UPDATE jobs SET status=?,updated=? WHERE id=?", (status, now, job["id"]))
            audit(db, "OTA " + status.lower(), job["device"], job["id"])
        if status != "Offered":
            return {}
        ticket = secrets.token_hex(32)
        db.execute("DELETE FROM grants WHERE expires<? OR job=?", (now, job["id"]))
        db.execute(
            "INSERT INTO grants VALUES(?,?,?)",
            (hashlib.sha256(ticket.encode()).hexdigest(), job["id"], now + 90),
        )
        return dict(id=job["id"], kind="OTA", target=job["target"], ticket=ticket, digest=job["digest"])

    def download(self, ticket):
        if not re.fullmatch("[0-9a-f]{64}", ticket):
            raise PermissionError()
        now = int(time.time())
        with self.connect() as db:
            row = db.execute(
                """SELECT j.*,d.model FROM grants g JOIN jobs j ON j.id=g.job
              JOIN devices d ON d.id=j.device WHERE g.hash=? AND g.expires>? AND j.status='Offered'
              AND j.kind='OTA' AND d.revoked IS NULL""",
                (hashlib.sha256(ticket.encode()).hexdigest(), now),
            ).fetchone()
            if not row:
                raise PermissionError()
            digest, content = verified_release(row["device"], row["model"], row["target"])
            if not secrets.compare_digest(digest, row["digest"]):
                raise PermissionError()
            db.execute("DELETE FROM grants WHERE job=?", (row["id"],))
            db.execute("UPDATE jobs SET status='Received',updated=? WHERE id=?", (now, row["id"]))
            audit(db, "OTA download requested", row["device"], row["id"])
        return content

    def heartbeat(self, token, p):
        if not isinstance(token, str) or not token:
            raise PermissionError("Device credential required.")
        now = int(time.time())
        with self.connect() as db:
            device = identifier(p, "device")
            node = db.execute(
                "SELECT * FROM devices WHERE id=? AND credential=? AND revoked IS NULL",
                (device, hashlib.sha256(token.encode()).hexdigest()),
            ).fetchone()
            if not node:
                raise PermissionError("Device enrollment invalid.")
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
            ):
                if type(p.get(k)) is bool:
                    vitals[k] = p[k]
            level = text(p, "diagnostics", 20, True)
            vitals["diagnostics"] = level
            db.execute(
                "UPDATE devices SET seen=?,firmware=?,mode=?,vitals=? WHERE id=?",
                (now, firmware, mode, json.dumps(vitals), device),
            )
            db.execute(
                "INSERT INTO samples VALUES(?,?,?,?,?)",
                (device, now, mode, firmware, json.dumps(vitals)),
            )
            db.execute(
                "DELETE FROM samples WHERE rowid IN (SELECT rowid FROM samples WHERE device=? ORDER BY seen DESC,rowid DESC LIMIT -1 OFFSET 288)",
                (device,),
            )
            job = db.execute(
                "SELECT * FROM jobs WHERE device=? AND status IN ('Queued','Offered','Received')",
                (device,),
            ).fetchone()
            if job and job["kind"] == "OTA":
                return self._ota_offer(db, job, firmware, vitals, p, now)
            if job:
                acknowledged = p.get("ack") == job["id"] and job["status"] != "Queued"
                applied = (job["kind"] == "Firmware" and firmware == job["target"]) or (
                    job["kind"] == "Diagnostics" and acknowledged and level == job["target"]
                )
                status = (
                    "Applied"
                    if applied
                    else (
                        "Failed"
                        if acknowledged and p.get("failed") is True
                        else "Received" if acknowledged or job["status"] == "Received" else "Offered"
                    )
                )
                if job["status"] != status:
                    db.execute("UPDATE jobs SET status=?,updated=? WHERE id=?", (status, now, job["id"]))
                    audit(db, "Update " + status.lower(), device, job["id"])
                if status in ("Offered", "Received"):
                    return {k: job[k] for k in ("id", "kind", "target", "url", "digest")}
            # Reconcile the last confirmed diagnostic setting after a restart.
            previous = db.execute(
                "SELECT id,target FROM jobs WHERE device=? AND kind='Diagnostics' AND status='Applied' ORDER BY rowid DESC LIMIT 1",
                (device,),
            ).fetchone()
            if previous and previous["target"] != level:
                return dict(previous, kind="Diagnostics")
            return {}

    def import_workflows(self, rows):
        count = skipped = 0
        with self.connect() as db:
            for row in rows:
                try:
                    owner = identifier(row, "user_id")
                    area = number(row.get("area"), 0, 1e8)
                    name = text(row, "name", optional=True) if row.get("name") else "Primary farm"
                    district = text(row, "district", optional=True) if row.get("district") else ""
                    crop = text(row, "crop", optional=True) if row.get("crop") else ""
                except (ValueError, TypeError):
                    skipped += 1
                    continue
                count += db.execute(
                    "INSERT OR IGNORE INTO farms VALUES(?,?,?,?,?,?,?)",
                    ("workflow-" + owner, owner, name, district, area, crop, int(time.time())),
                ).rowcount
            if count or skipped:
                audit(db, "Cloud workflows imported", str(count), f"{skipped} invalid rows")
        return count, skipped

    def member(self, owner, p):
        """Owner comes exclusively from the verified Supabase identity, never the payload."""
        if not owner:
            raise PermissionError("Sign in to access this account.")
        farm = "workflow-" + owner
        now = int(time.time())
        with self.connect() as db:
            action = p.get("action")
            if action == "sync":
                db.execute(
                    """INSERT INTO farms VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                            name=excluded.name,district=excluded.district,area=excluded.area,
                            crop=excluded.crop,updated=excluded.updated""",
                    (
                        farm,
                        owner,
                        text(p, "name"),
                        text(p, "district", optional=True),
                        number(p.get("area"), 0, 1e8),
                        text(p, "crop", optional=True),
                        now,
                    ),
                )
            elif action == "advice":
                crop, message = text(p, "crop"), text(p, "message", 2000)
                if not db.execute("SELECT 1 FROM farms WHERE id=?", (farm,)).fetchone():
                    raise ValueError("Sync your farm first.")
                last = db.execute(
                    "SELECT * FROM advice WHERE farm=? ORDER BY rowid DESC LIMIT 1", (farm,)
                ).fetchone()
                if (
                    last
                    and last["crop"] == crop
                    and last["message"] == message
                    and last["issued"] > now - 86400
                ):
                    return {"advisory": dict(last)}
                item = uid()
                db.execute(
                    "INSERT INTO advice VALUES(?,?,?,?,?,NULL,NULL)", (item, farm, crop, message, now)
                )
                return {
                    "advisory": dict(db.execute("SELECT * FROM advice WHERE id=?", (item,)).fetchone())
                }
            elif action == "respond":
                response = text(p, "response")
                if (
                    response not in ("Followed", "Deferred", "Declined")
                    or not db.execute(
                        "UPDATE advice SET response=?,responded=? WHERE id=? AND farm=? AND response IS NULL",
                        (response, now, identifier(p, "id"), farm),
                    ).rowcount
                ):
                    raise ValueError("Response unavailable or already recorded.")
            elif action == "request":
                new_ticket(db, owner, p, now)
            elif action in ("reply", "read"):
                update_ticket(db, p, now, owner)
            elif action == "acknowledge":
                if not db.execute(
                    "UPDATE support SET status='Acknowledged',updated=? WHERE owner=? AND id=? AND status='Sent'",
                    (now, owner, identifier(p, "id")),
                ).rowcount:
                    raise ValueError("Message not available.")
                ticket_event(db, p["id"], "User", "Acknowledged", "Acknowledged", now)
            elif action != "inbox":
                raise ValueError("Unknown member request.")
            nodes = many(
                db,
                """SELECT d.id,d.model,d.seen,d.mode,d.firmware,d.vitals,d.farm AS farm_id,f.name AS farm
                      FROM devices d JOIN farms f ON d.farm=f.id
                      WHERE f.owner=? AND d.revoked IS NULL ORDER BY d.seen DESC""",
                (owner,),
            )
            for node in nodes:
                node["vitals"] = json.loads(node["vitals"] or "{}")
            return {
                "devices": nodes,
                "now": now,
                "farms": many(db, "SELECT id,name FROM farms WHERE owner=? ORDER BY name", (owner,)),
                "support": tickets(db, owner),
            }
