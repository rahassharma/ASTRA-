"""ASTRA fleet registry. Separate from the legacy shared analysis session."""

from firebase_ping.telemetry import identifier, text, number, measurement
import ota_reports
import credential_vault
from releases import (
    bind_queued_release,
    ReleaseVerificationError,
    verified_release,
    version,
    verify_shared_uno,
    inspect_shared_uno,
    inspect_wifi_uno,
    stage_release,
    ota_configuration_error,
    ota_key_id,
)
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
CREATE TABLE IF NOT EXISTS crop_planning_controls(
 crop TEXT PRIMARY KEY, revision INTEGER NOT NULL, config TEXT NOT NULL, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS wifi_credential_vault(
 device TEXT PRIMARY KEY,revision INTEGER NOT NULL CHECK(revision > 0),nonce BLOB NOT NULL,ciphertext BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS wifi_store_required(device TEXT PRIMARY KEY REFERENCES devices(id));
CREATE TABLE IF NOT EXISTS device_token_vault(
 device TEXT PRIMARY KEY,nonce BLOB NOT NULL,ciphertext BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS core_sessions(
 owner TEXT PRIMARY KEY, id TEXT, days INTEGER, started REAL, collected INTEGER, samples TEXT);
CREATE TABLE IF NOT EXISTS farms(
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, district TEXT,
 area REAL, crop TEXT, updated INTEGER);
CREATE TABLE IF NOT EXISTS removed_farms(id TEXT PRIMARY KEY NOT NULL, removed INTEGER NOT NULL);
CREATE VIEW IF NOT EXISTS active_farms AS SELECT * FROM farms WHERE id NOT IN (SELECT id FROM removed_farms);
CREATE TABLE IF NOT EXISTS devices(
 id TEXT PRIMARY KEY, farm TEXT NOT NULL REFERENCES farms(id), model TEXT NOT NULL,
 credential TEXT UNIQUE, enrolled INTEGER NOT NULL, revoked INTEGER,
 seen INTEGER, firmware TEXT, mode TEXT, vitals TEXT);
CREATE TRIGGER IF NOT EXISTS purge_revoked_device_credentials
 AFTER UPDATE OF revoked ON devices WHEN NEW.revoked IS NOT NULL BEGIN
 DELETE FROM wifi_credential_vault WHERE device=NEW.id;
 DELETE FROM device_token_vault WHERE device=NEW.id;
 END;
CREATE TABLE IF NOT EXISTS firebase_links(device TEXT PRIMARY KEY REFERENCES devices(id),seq INTEGER);
CREATE TABLE IF NOT EXISTS core_backups(device TEXT PRIMARY KEY REFERENCES devices(id));
CREATE VIEW IF NOT EXISTS durable_devices AS SELECT device FROM firebase_links UNION SELECT device FROM core_backups;
CREATE TABLE IF NOT EXISTS samples(
 device TEXT REFERENCES devices(id), seen INTEGER, mode TEXT, firmware TEXT, vitals TEXT);
CREATE INDEX IF NOT EXISTS samples_by_device ON samples(device,seen);
CREATE INDEX IF NOT EXISTS samples_by_time ON samples(seen);
CREATE TABLE IF NOT EXISTS grants(hash TEXT PRIMARY KEY,job TEXT,expires INTEGER);
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, batch TEXT, device TEXT REFERENCES devices(id), kind TEXT,
 target TEXT, url TEXT, digest TEXT, status TEXT, created INTEGER, updated INTEGER);
CREATE INDEX IF NOT EXISTS by_device ON jobs(device,status);
CREATE INDEX IF NOT EXISTS jobs_by_batch ON jobs(batch,status);
CREATE TABLE IF NOT EXISTS ota_transfer(
 job TEXT PRIMARY KEY REFERENCES jobs(id),size INTEGER,modem TEXT,bytes INTEGER,elapsed INTEGER,phase TEXT);
CREATE TABLE IF NOT EXISTS ota_shared_jobs(job TEXT PRIMARY KEY REFERENCES jobs(id));
CREATE TABLE IF NOT EXISTS ota_release_registry(
 device TEXT NOT NULL,target TEXT NOT NULL,digest TEXT NOT NULL,staged INTEGER NOT NULL,
 PRIMARY KEY(device,target,digest));
CREATE TABLE IF NOT EXISTS ota_build_bindings(
 device TEXT NOT NULL,target TEXT NOT NULL,digest TEXT NOT NULL,revision INTEGER NOT NULL,
 PRIMARY KEY(device,target,digest));
CREATE TABLE IF NOT EXISTS ota_build_jobs(job TEXT PRIMARY KEY REFERENCES jobs(id),revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS ota_build_runtime_pins(
 device TEXT NOT NULL,target TEXT NOT NULL,digest TEXT NOT NULL,ca_fingerprint TEXT NOT NULL,ping_host TEXT,
 PRIMARY KEY(device,target,digest));
CREATE TABLE IF NOT EXISTS ota_report_batches(
 batch TEXT PRIMARY KEY,target TEXT NOT NULL,created INTEGER NOT NULL,deadline INTEGER NOT NULL,report TEXT);
CREATE TABLE IF NOT EXISTS ota_report_nodes(
 job TEXT PRIMARY KEY REFERENCES jobs(id),before TEXT NOT NULL,farm TEXT,owner TEXT,district TEXT);
CREATE TABLE IF NOT EXISTS ota_report_notices(
 batch TEXT NOT NULL,owner TEXT NOT NULL,ticket TEXT NOT NULL,PRIMARY KEY(batch,owner));
CREATE TABLE IF NOT EXISTS push_subscriptions(
 id TEXT PRIMARY KEY,owner TEXT NOT NULL,endpoint TEXT NOT NULL,p256dh TEXT NOT NULL,auth TEXT NOT NULL,updated INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS push_subscriptions_owner ON push_subscriptions(owner);
CREATE TABLE IF NOT EXISTS push_deliveries(
 ticket TEXT NOT NULL,subscription TEXT NOT NULL,owner TEXT NOT NULL,status TEXT NOT NULL,
 attempts INTEGER NOT NULL,next_attempt INTEGER NOT NULL,lease_until INTEGER NOT NULL,
 PRIMARY KEY(ticket,subscription));
CREATE INDEX IF NOT EXISTS push_delivery_due ON push_deliveries(status,next_attempt,lease_until);
CREATE TABLE IF NOT EXISTS ota_diagnostics(
 job TEXT PRIMARY KEY REFERENCES jobs(id),code TEXT NOT NULL,source TEXT NOT NULL,native INTEGER);
CREATE TABLE IF NOT EXISTS ota_diagnostic_events(
 seq INTEGER PRIMARY KEY,job TEXT NOT NULL REFERENCES jobs(id),ts INTEGER NOT NULL,
 code TEXT NOT NULL,source TEXT NOT NULL,native INTEGER);
CREATE INDEX IF NOT EXISTS ota_diagnostic_events_by_job ON ota_diagnostic_events(job,seq);
CREATE INDEX IF NOT EXISTS release_history ON jobs(device,digest);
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


def reported_ota_version(device, value):
    """Compatibility for the operator-confirmed V3 on this specific board.

    The device reports the literal string '3'; its owner confirmed it is the
    3.0.0 build. Never generalize this inference to other devices or versions.
    Signed release targets still pass strict version() validation.
    """
    if device == "ASTRA-UR4-003" and value == "3":
        return (3, 0, 0)
    return version(value)


def notify_ota_report(db, batch, report, now):
    """Create idempotent priority notices for still-assigned failed devices."""
    grouped = {}
    for item in report["devices"]:
        if item["status"] != "Failed" or not item["owner"]:
            continue
        # Never notify a different owner if a board was reassigned or retired.
        node = db.execute("""SELECT f.owner FROM devices d JOIN active_farms f ON f.id=d.farm
                             WHERE d.id=? AND d.revoked IS NULL""", (item["device"],)).fetchone()
        if node and node["owner"] == item["owner"]:
            grouped.setdefault(item["owner"], []).append(item["device"])
    from push_notifications import enqueue
    sent = already = push_queued = 0
    for owner, devices in grouped.items():
        notice = db.execute("SELECT ticket FROM ota_report_notices WHERE batch=? AND owner=?", (batch, owner)).fetchone()
        if notice:
            already += 1
            push_queued += enqueue(db, owner, notice['ticket'], now)
            continue
        ticket = uid()
        names = ", ".join(devices[:8])
        if len(devices) > 8:
            names += f" and {len(devices)-8} more"
        message = (f"An ASTRA firmware update reported a problem for {names}. "
                   "Please check the device in Core or contact ASTRA support. "
                   "This describes a completed update report; the current device state may have changed.")
        db.execute("INSERT INTO support VALUES(?,?,?, ?,?,'Sent',?)",
                   (ticket, owner, "Priority: device update issue", message, now, now))
        db.execute("INSERT INTO ticket_meta VALUES(?,?,?,?,0)", (ticket, "Update issue", "", ""))
        ticket_event(db, ticket, "Admin", message, "Sent", now)
        db.execute("INSERT INTO ota_report_notices VALUES(?,?,?)", (batch, owner, ticket))
        sent += 1
        push_queued += enqueue(db, owner, ticket, now)
    audit(db, "OTA in-app notices", batch, f"{sent} new · {already} already sent")
    return dict(sent=sent, already_sent=already, channel="in-app", push_sent=False, push_queued=push_queued)


def uid():
    return secrets.token_hex(10)


def many(db, sql, params=()):
    return [dict(row) for row in db.execute(sql, params)]


def audit(db, event, subject, detail=""):
    db.execute("INSERT INTO audit VALUES(?,?,?,?)", (int(time.time()), event, subject, detail))


# Only accept documented device stages. Server-side failures are never supplied
# by clients; neither upstream responses nor download credentials enter the log.
BOARD_OTA_ERRORS = {
    "OTA_INIT_FAILED",
    "OTA_CA_FAILED",
    "OTA_DOWNLOAD_FAILED",
    "OTA_DNS_FAILED",
    "OTA_MODEM_UNSUPPORTED",
    "OTA_MODEM_UNKNOWN",
    "OTA_DOWNLOAD_TIMEOUT",
    "OTA_SIZE_INVALID",
    "OTA_URL_TOO_LONG",
    "OTA_RESTART_REQUIRED",
    "OTA_VERIFY_FAILED",
    "OTA_INSTALL_FAILED",
    "OTA_NOT_IDLE",
}


def save_transfer(db, job, p, verified=False):
    # Reported counters are evidence, never authorization or proof of install.
    phase = p.get("ota_phase")
    if phase not in ("preflight", "start", "progress", "verify", "install"):
        return False
    count, elapsed = p.get("ota_bytes"), p.get("ota_ms")
    if type(count) is not int or type(elapsed) is not int or not 0 <= elapsed <= 3600000:
        return False
    row = db.execute("SELECT size,phase FROM ota_transfer WHERE job=?", (job["id"],)).fetchone()
    if not row or not 0 <= count <= row["size"]:
        return False
    if verified and (phase != "install" or count != row["size"] or row["phase"] is not None):
        return False
    db.execute(
        "UPDATE ota_transfer SET bytes=?,elapsed=?,phase=? WHERE job=?",
        (count, elapsed, phase, job["id"]),
    )
    audit(
        db,
        "OTA package verified by device" if verified else "OTA transfer report",
        job["device"],
        f"{job['id']} · {phase} · {count}/{row['size']} bytes · {elapsed} ms",
    )
    return True


def verified_receipt(db, device, p):
    job = db.execute(
        "SELECT * FROM jobs WHERE device=? AND kind='OTA' AND status='Received'",
        (device,),
    ).fetchone()
    if job and job["id"] == p.get("ack") and not p.get("failed"):
        save_transfer(db, job, p, verified=True)
    return {}


def ota_diagnostic(db, job, code, source, native=None):
    if type(native) is not int or not -2147483648 <= native <= 2147483647:
        native = None
    db.execute(
        "INSERT INTO ota_diagnostics VALUES(?,?,?,?) ON CONFLICT(job) DO UPDATE SET code=excluded.code,source=excluded.source,native=excluded.native",
        (job["id"], code, source, native),
    )
    db.execute("INSERT INTO ota_diagnostic_events(job,ts,code,source,native) VALUES(?,?,?,?,?)",
               (job["id"], int(time.time()), code, source, native))
    detail = f"{job['id']} · {code} · {source}"
    if native is not None:
        detail += f" ({native})"
    audit(db, "OTA diagnostic", job["device"], detail)


def expire_unconfirmed_offers(db, now):
    # Keep an unredeemed authorization available for later authenticated polls.
    # An expired grant alone cannot prove whether an earlier response was lost.
    # Bound the overall offer window to one day; a downloaded job is Received.
    rows = db.execute(
        """SELECT j.* FROM jobs j WHERE j.kind='OTA' AND j.status='Offered'
           AND j.updated<=? AND NOT EXISTS
             (SELECT 1 FROM grants g WHERE g.job=j.id AND g.expires>?)""",
        (now - 86400, now),
    ).fetchall()
    for job in rows:
        db.execute("DELETE FROM grants WHERE job=?", (job["id"],))
        if not db.execute(
            "UPDATE jobs SET status='Failed',updated=? WHERE id=? AND status='Offered'",
            (now, job["id"]),
        ).rowcount:
            continue
        if not db.execute("SELECT 1 FROM ota_diagnostics WHERE job=?", (job["id"],)).fetchone():
            ota_diagnostic(db, job, "OTA_OFFER_UNCONFIRMED", "Server")
        audit(db, "OTA failed", job["device"], job["id"])


def accept_late_ota_failure(db, device, p):
    # An expired offer may be marked Failed before the device reconnects. Keep
    # the actual device evidence if it later arrives for that exact job.
    if p.get("failed") is not True or not isinstance(p.get("ack"), str):
        return
    job = db.execute(
        """SELECT j.* FROM jobs j JOIN ota_diagnostics d ON d.job=j.id
           WHERE j.id=? AND j.device=? AND j.kind='OTA' AND j.status='Failed'
           AND d.code='OTA_OFFER_UNCONFIRMED'""",
        (p["ack"], device),
    ).fetchone()
    if not job:
        return
    save_transfer(db, job, p)
    code = p.get("ota_error")
    ota_diagnostic(
        db,
        job,
        (code if isinstance(code, str) and code in BOARD_OTA_ERRORS else "OTA_DEVICE_FAILED"),
        "Device",
        p.get("ota_native"),
    )


def current_ota_ca_fingerprint():
    """Read the public OTA trust pin; invalid or missing configuration fails closed."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    try:
        pem=os.getenv('ASTRA_OTA_CA_PEM','').encode('ascii')
        return x509.load_pem_x509_certificate(pem).fingerprint(hashes.SHA256()).hex()
    except (ValueError, UnicodeError):
        return None


def current_build_host(db, device, cloud):
    firebase=bool(db.execute("SELECT 1 FROM firebase_links WHERE device=?",(device,)).fetchone())
    host=cloud.host if firebase and cloud else None
    return firebase, host


def build_runtime_pins_match(db, device, target, digest, cloud):
    """Guard new managed releases; legacy/manual releases have no runtime pin."""
    pin=db.execute("SELECT ca_fingerprint,ping_host FROM ota_build_runtime_pins WHERE device=? AND target=? AND digest=?",
                   (device,target,digest)).fetchone()
    if not pin:
        return True
    ca=current_ota_ca_fingerprint()
    firebase,host=current_build_host(db,device,cloud)
    return bool(ca and secrets.compare_digest(ca,pin['ca_fingerprint']) and
                (not firebase or host) and host==pin['ping_host'])


def release_registry_allows(db, device, target, digest):
    required=(os.getenv("ASTRA_MANAGED_BUILDER_MODE") == "durable" or
              os.getenv("ASTRA_REQUIRE_RELEASE_REGISTRY") == "1")
    if not required:
        return True
    return bool(db.execute("SELECT 1 FROM ota_release_registry WHERE device=? AND target=? AND digest=?",
                           (device,target,digest)).fetchone())


def check_release_history(db, device, target, digest):
    # Includes pre-upgrade staged releases, even when never queued.
    match = db.execute(
        """SELECT target FROM jobs WHERE device=? AND kind='OTA' AND digest=? AND target<>?
        UNION ALL SELECT substr(detail,1,instr(detail,' · ')-1) FROM audit
        WHERE subject=? AND event='Signed OTA staged' AND detail LIKE '% · '||? AND detail<>? LIMIT 1""",
        (device, digest, target, device, digest, f"{target} · {digest}"),
    ).fetchone()
    if match:
        raise ValueError(
            f"{device}: identical firmware already recorded as {match[0]}. Change ASTRA_FIRMWARE_VERSION, rebuild and sign the new image."
        )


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
    farms = many(db, "SELECT id,name,district,crop FROM active_farms ORDER BY name,id")
    if farm and not any(r["id"] == farm for r in farms):
        raise ValueError("Unknown farm.")
    nodes = many(
        db,
        """SELECT id,farm,seen,mode,vitals,enrolled,
                   id IN (SELECT device FROM firebase_links) AS firebase FROM devices WHERE revoked IS NULL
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
        dict(
            time=start + (i + 1) * step,
            count=count,
            mean=round(total / count, 3) if count else None,
        )
        for i, (total, count) in enumerate(bins)
    ]
    return dict(now=now, farms=farms, nodes=nodes, series=series, step=step)


def research_workbench(db, p, now):
    """Bounded, raw authenticated samples; never infer historic assignments or missing data."""
    farm = text(p, 'farm', 100, True)
    device = text(p, 'device', 100, True)
    days = p.get('days', 7)
    if type(days) is not int or days not in (1, 7, 30):
        raise ValueError('Invalid research time window.')
    farms = many(db, 'SELECT id,name,district,crop FROM active_farms ORDER BY name,id')
    if farm and not any(r['id'] == farm for r in farms):
        raise ValueError('Unknown farm.')
    devices = many(db, "SELECT id,farm FROM devices WHERE revoked IS NULL AND farm IN (SELECT id FROM active_farms) AND (?='' OR farm=?) ORDER BY id", (farm, farm))
    if device and not any(d['id'] == device for d in devices):
        raise ValueError('Unknown device for this farm.')
    # Current registry assignment, not a historical ownership assertion.
    limit = 5000
    if p.get('list_only') is True:
        return dict(farms=farms, devices=devices)
    rows = many(db, """SELECT s.device,d.farm,s.seen,s.mode,s.firmware,s.vitals
        FROM samples s JOIN devices d ON d.id=s.device
        WHERE d.revoked IS NULL AND d.farm IN (SELECT id FROM active_farms)
        AND (?='' OR d.farm=?) AND (?='' OR s.device=?) AND s.seen>=? AND s.seen<=?
        ORDER BY s.seen DESC,s.device LIMIT ?""", (farm, farm, device, device, now-days*86400, now, limit+1))
    truncated = len(rows) > limit
    result = []
    for row in rows[:limit]:
        try:
            v = json.loads(row.pop('vitals') or '{}')
        except (TypeError, ValueError):
            v = {}
        if not isinstance(v, dict):
            v = {}
        for key in SENSORS:
            value = reading(v, key)
            row[key] = value if type(value) in (int, float) and math.isfinite(value) else None
        # Reported relay status is not proof of actual water delivered.
        row['relay'] = v.get('relay') if type(v.get('relay')) is bool else None
        result.append(row)
    return dict(farms=farms, devices=devices, rows=result, truncated=truncated,
                start=now-days*86400, end=now, limit=limit, retained_per_device=288)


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
    if farm and not db.execute("SELECT 1 FROM active_farms WHERE id=? AND owner=?", (farm, owner)).fetchone():
        raise ValueError("Farm unavailable.")
    if category in ("Device replacement", "Device de-enrollment") and not device:
        raise ValueError("Select the device for this request.")
    ticket = uid()
    db.execute(
        "INSERT INTO support VALUES(?,?,?,'',?,'Open',?)",
        (ticket, owner, topic, now, now),
    )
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


def archive_farm(db, farm, now):
    """Retain historical records but retire every device and job in this farm."""
    if not db.execute("INSERT INTO removed_farms VALUES(?,?) ON CONFLICT DO NOTHING", (farm, now)).rowcount:
        return
    db.execute(
        "UPDATE devices SET revoked=?,credential=NULL WHERE farm=? AND revoked IS NULL",
        (now, farm),
    )
    db.execute(
        """UPDATE jobs SET status='Cancelled',updated=?
                  WHERE device IN (SELECT id FROM devices WHERE farm=?)
                    AND status IN ('Queued','Paused','Offered','Received')""",
        (now, farm),
    )
    db.execute(
        """DELETE FROM grants WHERE job IN
                  (SELECT j.id FROM jobs j JOIN devices d ON j.device=d.id WHERE d.farm=?)""",
        (farm,),
    )
    audit(db, "Farm removed", farm)


def store_sample(db, device, now, firmware, mode, vitals):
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


class Fleet:
    def __init__(self, path=None, cloud=None):
        self.cloud = cloud
        self.path = Path(
            path or os.getenv("ASTRA_FLEET_DB") or Path(__file__).with_name("astra-fleet.sqlite3")
        )

    @contextmanager
    def connect(self, write=True):
        url = os.getenv("ASTRA_FLEET_POSTGRES_URL")
        native = os.getenv("ASTRA_EXPERIMENTAL_NATIVE_FLEET", "")
        if native:
            if native != "1" or not url:
                raise sqlite3.OperationalError("Native fleet database is not configured.")
            from native_fleet import transaction
            with transaction(url, ota_reports.freeze_due, write) as db:
                yield db
            return
        if url:
            from postgres_fleet import transaction
            with transaction(url, SCHEMA, ota_reports.freeze_due, write) as db:
                yield db
            return
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(SCHEMA)
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                started_at = int(time.time()) if write else None
                if write:
                    ota_reports.freeze_due(db, started_at)
                yield db
                if write:
                    ota_reports.freeze_due(db, int(time.time()), started_at)
        finally:
            db.close()

    def enrollment_storage(self):
        if os.getenv("ASTRA_EXPERIMENTAL_NATIVE_FLEET") == "1" and os.getenv("ASTRA_FLEET_POSTGRES_URL"):
            return "Native PostgreSQL (experimental)"
        if os.getenv("ASTRA_FLEET_POSTGRES_URL"):
            return "PostgreSQL (experimental)"
        if self.cloud:
            return "Firebase"
        if os.environ.get("RENDER"):
            # A configured path alone does not imply a mounted persistent disk.
            configured = os.environ.get("ASTRA_FLEET_DB", "")
            if not configured or not Path(configured).is_absolute() or self.path != Path(configured):
                return None
            if not any(p != Path("/") and os.path.ismount(p) for p in self.path.resolve().parents):
                return None
            return "Mounted disk"
        return "Local database"

    def backup_core(self, device):
        # Migrate a still-present Core enrollment once, without changing its token.
        with self.connect() as db:
            row = db.execute(
                """SELECT * FROM devices WHERE id=? AND credential IS NOT NULL
                  AND revoked IS NULL AND id NOT IN (SELECT device FROM durable_devices)""",
                (device,),
            ).fetchone()
            if not row:
                return
            farm = db.execute("SELECT * FROM active_farms WHERE id=?", (row["farm"],)).fetchone()
            if not farm:
                return
            self.cloud.enroll(
                device,
                farm,
                row["model"],
                row["credential"],
                row["enrolled"],
                core=True,
                last_seen=row["seen"],
            )
            db.execute("INSERT INTO core_backups VALUES(?)", (device,))

    def restore_removals(self, removals):
        if removals:
            with self.connect() as db:
                for farm, removed in removals.items():
                    archive_farm(db, farm, removed)

    def project(self, device, node, missed):
        """Restore Firebase enrollments and import unseen samples, never replay jobs."""
        farm = node["farm"]
        core = node.get("channel") == "core"
        if core and not node.get("revoked") and not re.fullmatch("[a-f0-9]{64}", node.get("core_hash") or ""):
            raise ValueError("Missing Core credential digest.")
        with self.connect() as db:
            db.execute(
                "INSERT INTO farms VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                tuple(
                    farm.get(k)
                    for k in (
                        "id",
                        "owner",
                        "name",
                        "district",
                        "area",
                        "crop",
                        "updated",
                    )
                ),
            )
            owner = db.execute("SELECT owner FROM farms WHERE id=?", (farm["id"],)).fetchone()
            if not owner or owner["owner"] != farm["owner"]:
                raise ValueError("Firebase farm ownership conflict.")
            row = db.execute(
                """SELECT d.farm,d.model,d.revoked,d.credential,d.seen,l.seq FROM devices d
                                LEFT JOIN firebase_links l ON d.id=l.device WHERE d.id=?""",
                (device,),
            ).fetchone()
            if row and (
                (row["seq"] is None) != core or row["farm"] != farm["id"] or row["model"] != node["model"]
            ):
                raise ValueError("Firebase device identity conflict.")
            if not row:
                db.execute(
                    "INSERT INTO devices(id,farm,model,enrolled) VALUES(?,?,?,?)",
                    (device, farm["id"], node["model"], node["enrolled"]),
                )
            if core:
                if (
                    row
                    and not node.get("revoked")
                    and not row["revoked"]
                    and row["credential"] != node["core_hash"]
                ):
                    raise ValueError("Core credential conflict.")
                db.execute("INSERT INTO core_backups VALUES(?) ON CONFLICT DO NOTHING", (device,))
            elif not row:
                db.execute("INSERT INTO firebase_links VALUES(?,0)", (device,))
            if row and row["revoked"]:
                return
            if db.execute("SELECT 1 FROM removed_farms WHERE id=?", (farm["id"],)).fetchone():
                db.execute(
                    "UPDATE devices SET revoked=?, credential=NULL WHERE id=?",
                    (node.get("revoked") or int(time.time()), device),
                )
                return
            if node.get("revoked"):
                db.execute(
                    "UPDATE devices SET revoked=?, credential=NULL WHERE id=?",
                    (node["revoked"], device),
                )
                return
            if core:
                if not row:
                    db.execute(
                        "UPDATE devices SET credential=?,seen=? WHERE id=?",
                        (node["core_hash"], node.get("last_seen"), device),
                    )
                return
            previous = row["seq"] if row else 0
            latest = node.get("latest")
            if not latest or latest["seq"] <= previous:
                return
            records = [r for r in missed if previous < r["seq"] < latest["seq"]]
            for record in sorted(records, key=lambda r: r["seq"]) + [latest]:
                values = measurement(
                    {
                        **record.get("vitals", {}),
                        "firmware": record["firmware"],
                        "mode": record["mode"],
                    }
                )
                store_sample(db, device, record["seen"], *values)
            db.execute(
                "UPDATE firebase_links SET seq=? WHERE device=?",
                (latest["seq"], device),
            )

    def snapshot(self):
        with self.connect() as db:
            expire_unconfirmed_offers(db, int(time.time()))
            devices = many(
                db,
                """SELECT id,farm,model,enrolled,revoked,seen,firmware,mode,vitals,
                                  id IN (SELECT device FROM firebase_links) AS firebase,
                                  id IN (SELECT device FROM durable_devices) AS backed_up,
                                  (SELECT revision FROM wifi_credential_vault v WHERE v.device=devices.id) AS wifi_sync_revision,
                                  EXISTS(SELECT 1 FROM device_token_vault t WHERE t.device=devices.id) AS wifi_sync_key_present
                                  FROM devices WHERE farm IN (SELECT id FROM active_farms) ORDER BY enrolled DESC""",
            )
            for d in devices:
                d["vitals"] = json.loads(d["vitals"] or "{}")
            from managed_build import MANAGED_BUILDS
            builder_enabled = MANAGED_BUILDS.configured()
            ota_error = ota_configuration_error()
            try:
                credential_vault.decode_key(os.getenv("ASTRA_CREDENTIAL_VAULT_KEY"))
                wifi_sync_enabled = True
            except ValueError:
                wifi_sync_enabled = False
            return dict(
                wifi_sync_enabled=wifi_sync_enabled,
                managed_builder=builder_enabled,
                managed_builder_mode='durable' if os.getenv('ASTRA_MANAGED_BUILDER_MODE')=='durable' else 'local',
                managed_auto_stage=(os.getenv('ASTRA_MANAGED_BUILDER_MODE')=='durable' and os.getenv('ASTRA_MANAGED_AUTO_STAGE')=='1'),
                managed_source_digest=MANAGED_BUILDS.source_digest() if builder_enabled else None,
                firebase=self.cloud.status if self.cloud else None,
                ota_ready=not ota_error,
                shared_ota_experimental=os.getenv("ASTRA_EXPERIMENTAL_SHARED_OTA") == "1",
                ota_error=ota_error,
                ota_key_id=ota_key_id(),
                enrollment_storage=self.enrollment_storage(),
                firebase_ping=bool(self.cloud and self.cloud.host),
                sessions=many(
                    db,
                    "SELECT owner,id,days,started,collected FROM core_sessions ORDER BY started DESC",
                ),
                farms=many(db, "SELECT * FROM active_farms ORDER BY updated DESC"),
                devices=devices,
                jobs=many(
                    db,
                    """SELECT j.*,node.model,d.code AS ota_error,d.source AS ota_source,d.native AS ota_native,
                    t.size AS ota_size,t.modem AS ota_modem,t.bytes AS ota_bytes,t.elapsed AS ota_ms,t.phase AS ota_phase
                    FROM jobs j JOIN devices node ON node.id=j.device LEFT JOIN ota_diagnostics d ON d.job=j.id LEFT JOIN ota_transfer t ON t.job=j.id
                    WHERE j.device IN (SELECT id FROM devices WHERE farm IN (SELECT id FROM active_farms)) ORDER BY j.created DESC""",
                ),
                advice=many(
                    db,
                    "SELECT * FROM advice WHERE farm IN (SELECT id FROM active_farms) ORDER BY issued DESC",
                ),
                support=tickets(db),
                audit=many(db, "SELECT * FROM audit ORDER BY rowid DESC LIMIT 500"),
                now=int(time.time()),
            )

    def setup_check(self, device):
        """Return a non-login fingerprint for a browser-local header comparison."""
        with self.connect(False) as db:
            row = db.execute(
                """SELECT credential, id IN (SELECT device FROM firebase_links) AS firebase
                   FROM devices WHERE id=? AND revoked IS NULL
                   AND farm IN (SELECT id FROM active_farms)""",
                (device,),
            ).fetchone()
        if not row:
            raise ValueError("Choose an active enrollment.")
        digest = row["credential"]
        host = None
        if row["firebase"]:
            if not self.cloud or not self.cloud.host:
                raise ValueError("Restore the Firebase fleet and ping host configuration first.")
            remote = self.cloud.request("GET", "nodes/d_" + device)
            if remote.get("revoked") or remote.get("channel") == "core":
                raise ValueError("Firebase registration is inactive or uses another channel.")
            digest = remote.get("credential")
            host = self.cloud.host
        if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("Missing enrollment credential. Check registry synchronization.")
        # Never return the database digest. This value cannot authenticate a heartbeat.
        fingerprint = hashlib.sha256(f"astra-setup-v1:{device}:{digest}".encode()).hexdigest()
        return dict(fingerprint=fingerprint, ping_host=host)

    def admin(self, p):
        action = p.get("action", "snapshot")
        if action in ("build_preview", "build_start", "build_status", "build_discard", "build_stage", "build_list", "build_start_batch", "build_upload_source", "build_authorize_sign", "build_status_batch"):
            from managed_build import MANAGED_BUILDS
            if action == "build_status_batch":
                if not hasattr(MANAGED_BUILDS, 'status_batch'):
                    raise ValueError("Build batches require durable worker mode.")
                return MANAGED_BUILDS.status_batch(p.get('jobs'))
            if action == "build_authorize_sign":
                if not hasattr(MANAGED_BUILDS, 'authorize_signatures'):
                    raise ValueError("Worker signing requires durable worker mode.")
                return MANAGED_BUILDS.authorize_signatures(p.get('jobs'),p.get('confirm'))
            if action == "build_upload_source":
                if not hasattr(MANAGED_BUILDS, 'upload_source'):
                    raise ValueError("Sketch upload requires durable worker mode.")
                return MANAGED_BUILDS.upload_source(p.get("source_b64"))
            if action == "build_start_batch":
                if not hasattr(MANAGED_BUILDS, 'start_batch'):
                    raise ValueError("Batch builds require the durable worker mode.")
                return MANAGED_BUILDS.start_batch(self, text(p,"target",32), p.get("source_digest"), p.get("devices"))
            if action == "build_list":
                if not hasattr(MANAGED_BUILDS, 'list'):
                    raise ValueError("Build recovery requires the durable worker mode.")
                return MANAGED_BUILDS.list(p.get("cursor"))
            if action == "build_preview":
                return MANAGED_BUILDS.preview(self, p.get("devices"), text(p,"target",32), p.get("source_digest"))
            if action == "build_start":
                return MANAGED_BUILDS.start(self, identifier(p,"device"), text(p,"target",32), p.get("source_digest"),
                                            p.get("approved_revision"),p.get("approved_host"),p.get("approved_ca"))
            job = identifier(p,"job")
            if action == "build_status": return MANAGED_BUILDS.status(job)
            if action == "build_discard": return MANAGED_BUILDS.discard(job)
            return MANAGED_BUILDS.stage(self,job,p.get("signature"))
        if action == "setup_check":
            return self.setup_check(identifier(p, "device"))
        if action == "ota_delivery_detail":
            # Read only the selected delivery, not the full fleet or release URL.
            with self.connect(False) as db:
                row = db.execute("""SELECT j.id,j.device,j.kind,j.target,j.status,j.created,j.updated,
                    d.code AS ota_error,d.source AS ota_source,d.native AS ota_native,
                    t.size AS ota_size,t.modem AS ota_modem,t.bytes AS ota_bytes,
                    t.elapsed AS ota_ms,t.phase AS ota_phase
                    FROM jobs j JOIN devices node ON node.id=j.device
                    LEFT JOIN ota_diagnostics d ON d.job=j.id
                    LEFT JOIN ota_transfer t ON t.job=j.id
                    WHERE j.id=? AND j.kind='OTA'
                    AND node.farm IN (SELECT id FROM active_farms)""",
                    (identifier(p, "job"),)).fetchone()
                if not row:
                    raise ValueError("OTA delivery not found.")
                return {"delivery": dict(row)}
        if action == "ota_report":
            batch = identifier(p, "batch")
            # Frozen snapshots are immutable. Read them without acquiring the
            # fleet-wide writer lock (important for PostgreSQL image storage).
            with self.connect(False) as db:
                row = db.execute("SELECT * FROM ota_report_batches WHERE batch=?", (batch,)).fetchone()
                if not row:
                    raise ValueError("No report is available for this batch. Older batches are not tracked.")
                if row["report"] is not None:
                    return dict(ready=True, report=json.loads(row["report"]))
            # A pending report may have just reached its deadline. A write
            # transaction preserves freeze_due's serialization and notifications.
            with self.connect() as db:
                row = db.execute("SELECT * FROM ota_report_batches WHERE batch=?", (batch,)).fetchone()
                if not row:
                    raise ValueError("No report is available for this batch. Older batches are not tracked.")
                if row["report"] is None:
                    return dict(ready=False, batch=batch, deadline=row["deadline"])
                return dict(ready=True, report=json.loads(row["report"]))
        if action == "research_workbench":
            with self.connect(False) as db:
                return research_workbench(db, p, int(time.time()))
        if action == "analytics":
            with self.connect(False) as db:
                return dict(
                    research(db, p, int(time.time())),
                    firebase=self.cloud.status if self.cloud else None,
                )
        if action == "snapshot":
            return self.snapshot()
        now = int(time.time())
        with self.connect() as db:
            if action == "ota_report_notify":
                batch = identifier(p, "batch")
                if p.get("confirm") != "SEND":
                    raise ValueError("Type SEND to notify affected accounts.")
                row = db.execute("SELECT report FROM ota_report_batches WHERE batch=?", (batch,)).fetchone()
                if not row or row["report"] is None:
                    raise ValueError("Notifications require a completed rollout report.")
                return notify_ota_report(db, batch, json.loads(row["report"]), now)
            if action == "reveal_device_token":
                # Explicit confirmation and an audit record are required even for
                # an authenticated administrator. Hash-only enrollments cannot be recovered.
                if p.get("confirm") != "REVEAL":
                    raise ValueError("Confirm the security disclaimer before revealing a device token.")
                device = identifier(p, "device")
                node = db.execute("""SELECT d.credential,d.farm,d.model,
                    d.id IN (SELECT device FROM firebase_links) AS firebase
                    FROM devices d JOIN active_farms f ON f.id=d.farm
                    WHERE d.id=? AND d.revoked IS NULL""", (device,)).fetchone()
                if not node:
                    raise ValueError("Choose an active enrollment.")
                key = credential_vault.decode_key(os.getenv("ASTRA_CREDENTIAL_VAULT_KEY"))
                token = credential_vault.token_for_worker(db, key, device)
                digest = hashlib.sha256(token.encode("ascii")).hexdigest()
                if node["firebase"]:
                    if not self.cloud:
                        raise ValueError("Device registry is unavailable.")
                    remote = self.cloud.request("GET", "nodes/d_" + device)
                    if (not isinstance(remote, dict) or remote.get("revoked") or
                        remote.get("channel") == "core" or not isinstance(remote.get("credential"), str) or
                        not secrets.compare_digest(remote["credential"], digest) or
                        not isinstance(remote.get("farm"), dict) or remote["farm"].get("id") != node["farm"] or
                        remote.get("model") != node["model"]):
                        raise ValueError("Device registry is unavailable or enrollment changed.")
                elif not node["credential"] or not secrets.compare_digest(node["credential"], digest):
                    raise ValueError("Stored token does not match the active enrollment.")
                audit(db, "Device token revealed", device, "Admin confirmed security disclaimer")
                return {"credential": token}
            if action == "history":
                rows = many(
                    db,
                    "SELECT * FROM samples WHERE device=? ORDER BY seen DESC LIMIT 288",
                    (identifier(p, "device"),),
                )
                for row in rows:
                    row.update(json.loads(row.pop("vitals")))
                return {"samples": rows}
            if action == "remove_farm":
                farm = text(p, "farm")
                record = db.execute("SELECT name FROM active_farms WHERE id=?", (farm,)).fetchone()
                if not record or text(p, "confirm") != record["name"]:
                    raise ValueError("Type the current farm name exactly to confirm.")
                count = db.execute(
                    "SELECT COUNT(*) FROM devices WHERE farm=? AND revoked IS NULL",
                    (farm,),
                ).fetchone()[0]
                if count != p.get("count"):
                    raise ValueError("The device count changed. Refresh the farm list and review again.")
                linked = [
                    r[0]
                    for r in db.execute(
                        """SELECT d.id FROM devices d JOIN durable_devices l ON d.id=l.device WHERE d.farm=? AND d.revoked IS NULL""",
                        (farm,),
                    )
                ]
                if linked and not self.cloud:
                    raise ValueError("Restore Firebase access before removing this farm.")
                archive_farm(db, farm, now)
                if self.cloud:
                    self.cloud.remove_farm(farm, linked, now)
                return {"removed": farm}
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
                assignment = db.execute("SELECT * FROM active_farms WHERE id=?", (farm,)).fetchone()
                if not assignment:
                    raise ValueError("Choose a registered farm.")
                if db.execute("SELECT 1 FROM devices WHERE id=?", (device,)).fetchone():
                    raise ValueError("That ID already exists. Use a new ID for a new enrollment.")
                model = p.get("model", "UNO R4 WiFi")
                if model not in ("UNO R4 WiFi", "ESP32"):
                    raise ValueError("Unsupported device model.")
                if not self.enrollment_storage():
                    raise ValueError(
                        "Enrollment blocked: configure private Firebase storage or mount a persistent disk for ASTRA_FLEET_DB."
                    )
                cloud = self.cloud if self.cloud and self.cloud.host and p.get("channel") != "core" else None
                if p.get("channel") == "firebase" and not cloud:
                    raise ValueError("Configure Firebase before enrollment.")
                vault_key = None
                if model == "UNO R4 WiFi" and os.getenv("ASTRA_CREDENTIAL_VAULT_KEY"):
                    # Validate before any remote enrollment side effect. An absent
                    # vault leaves legacy enrollment usable, but cannot support builds.
                    vault_key = credential_vault.decode_key(os.environ["ASTRA_CREDENTIAL_VAULT_KEY"])
                token = secrets.token_urlsafe(32)
                digest = hashlib.sha256(token.encode()).hexdigest()
                db.execute(
                    "INSERT INTO devices(id,farm,model,credential,enrolled) VALUES(?,?,?,?,?)",
                    (device, farm, model, None if cloud else digest, now),
                )
                if vault_key is not None:
                    credential_vault.put_token(db, vault_key, device, token)
                if cloud:
                    db.execute("INSERT INTO firebase_links VALUES(?,0)", (device,))
                    cloud.enroll(device, assignment, model, digest, now)
                elif self.cloud:
                    self.cloud.enroll(device, assignment, model, digest, now, core=True)
                    db.execute("INSERT INTO core_backups VALUES(?)", (device,))
                audit(db, "Device enrolled", device, farm)
                return {"credential": token, "ping_host": cloud.host if cloud else None}
            if action == "revoke":
                device = identifier(p, "device")
                if not db.execute(
                    "UPDATE devices SET revoked=?,credential=NULL WHERE id=? AND revoked IS NULL",
                    (now, device),
                ).rowcount:
                    raise ValueError("Not an enrolled device.")
                db.execute(
                    "UPDATE jobs SET status='Cancelled',updated=? WHERE device=? AND status IN ('Queued','Paused','Offered','Received')",
                    (now, device),
                )
                audit(db, "Device de-enrolled", device, text(p, "reason", 240))
                if db.execute("SELECT 1 FROM durable_devices WHERE device=?", (device,)).fetchone():
                    if not self.cloud:
                        raise ValueError("Restore Firebase connectivity before revoking this device.")
                    self.cloud.revoke(device, now)
            elif action == "update":
                return self.queue(db, p, now)
            elif action == "retry_ota":
                job_id = identifier(p, "job")
                job = db.execute(
                    "SELECT * FROM jobs WHERE id=? AND kind='OTA' AND status='Failed'",
                    (job_id,),
                ).fetchone()
                if not job:
                    raise ValueError("Only a failed OTA delivery can be reattempted.")
                if p.get("confirm") != "INSTALL":
                    raise ValueError("Type INSTALL to authorize another OTA attempt.")
                result = self.queue(
                    db,
                    {
                        "devices": [job["device"]],
                        "kind": "OTA",
                        "target": job["target"],
                        "digest": job["digest"],
                        "confirm": "INSTALL",
                        "wifi_overrides": p.get("wifi_overrides", {}),
                    },
                    now,
                    retry_batch=job["batch"],
                )
                audit(
                    db,
                    "OTA reattempt authorized",
                    job["device"],
                    job_id + " → " + result["batch"],
                )
                return result
            elif action in ("pause_ota", "resume_ota"):
                job = identifier(p, "job")
                before, after = ("Queued", "Paused") if action == "pause_ota" else ("Paused", "Queued")
                changed = db.execute("""UPDATE jobs SET status=?,updated=?
                    WHERE id=? AND kind='OTA' AND status=?""", (after, now, job, before)).rowcount
                if not changed:
                    raise ValueError("Only a queued OTA can be paused, and only a paused OTA can be resumed. Refresh and review the delivery.")
                audit(db, "OTA paused" if action == "pause_ota" else "OTA resumed", job)
                return {"status": after}
            elif action == "cancel":
                job = identifier(p, "job")
                if not db.execute(
                    "UPDATE jobs SET status='Cancelled',updated=? WHERE id=? AND (status='Queued' OR (kind='OTA' AND status IN ('Paused','Offered')) OR (kind='Firmware' AND status IN ('Received','Offered')))",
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
                    "INSERT INTO ticket_meta VALUES(?,'Setup assistance','','',1) ON CONFLICT DO NOTHING",
                    (ticket,),
                )
                ticket_event(db, ticket, "Admin", message, "Sent", now)
                audit(db, "Setup guidance sent", owner, ticket)
            else:
                raise ValueError("Unknown fleet operation.")
        return {}

    def upload(self, device, target, image, signature, shared=False, expected_revision=None, expected_ping_host=None, expected_ca=None):
        version(target)
        if len(target) > 32:
            raise ValueError("Version must be at most 32 characters.")
        with self.connect() as db:
            node = db.execute(
                "SELECT model,firmware,vitals FROM devices WHERE id=? AND revoked IS NULL",
                (device,),
            ).fetchone()
            if not node:
                raise ValueError("Select an enrolled device.")
            if db.execute("SELECT 1 FROM wifi_store_required WHERE device=?",(device,)).fetchone() and not inspect_wifi_uno(image):
                raise ValueError("This board requires firmware supporting its saved Wi-Fi store.")
            is_common = node["model"] == "UNO R4 WiFi" and inspect_shared_uno(image)
            if is_common and not shared:
                raise ValueError("Common image requires the guarded shared rollout path.")
            if shared:
                if os.getenv("ASTRA_EXPERIMENTAL_SHARED_OTA") != "1":
                    raise ValueError("Experimental common-image rollout is disabled.")
                if node["model"] != "UNO R4 WiFi" or json.loads(node["vitals"] or "{}").get("identity_ready") is not True:
                    raise ValueError(f"{device} has not reported a ready common identity.")
                verify_shared_uno(image)
            if node["firmware"] and reported_ota_version(device, node["firmware"]) >= version(target):
                raise ValueError("Choose a newer major.minor.patch version.")
            if expected_revision is not None:
                stored = db.execute("SELECT revision FROM wifi_credential_vault WHERE device=?",(device,)).fetchone()
                if (stored["revision"] if stored else 0) != expected_revision:
                    raise ValueError("Wi-Fi settings changed during the build. Build again.")
                firebase, current_host = current_build_host(db,device,self.cloud)
                if (firebase and not current_host) or current_host != expected_ping_host:
                    raise ValueError("Device connection host changed during the build. Build again.")
                ca=current_ota_ca_fingerprint()
                if not isinstance(expected_ca,str) or not ca or not secrets.compare_digest(ca,expected_ca):
                    raise ValueError("OTA certificate changed during the build. Build again.")
            check_release_history(db, device, target, hashlib.sha256(image).hexdigest())
            digest = stage_release(device, node["model"], target, image, signature)
            # Storage and fleet DB are independent services. A crash after the
            # object write can leave an orphan; only this committed row makes a
            # new upload eligible for durable-mode queueing.
            db.execute("INSERT INTO ota_release_registry VALUES(?,?,?,?) ON CONFLICT(device,target,digest) DO NOTHING",
                       (device,target,digest,int(time.time())))
            if expected_revision is not None:
                db.execute("INSERT INTO ota_build_bindings VALUES(?,?,?,?) ON CONFLICT(device,target,digest) DO UPDATE SET revision=excluded.revision",(device,target,digest,expected_revision))
                db.execute("INSERT INTO ota_build_runtime_pins VALUES(?,?,?,?,?) ON CONFLICT(device,target,digest) DO UPDATE SET ca_fingerprint=excluded.ca_fingerprint,ping_host=excluded.ping_host",(device,target,digest,expected_ca,expected_ping_host))
            audit(db, "Signed OTA staged", device, f"{target} · {digest}")
            return dict(device=device, target=target, digest=digest, size=len(image))

    @contextmanager
    def managed_build_reader(self, target, allow_missing_wifi=False):
        """One consistent fleet snapshot for a bounded batch; never expose secrets."""
        target_version=version(target)
        key=credential_vault.decode_key(os.getenv("ASTRA_CREDENTIAL_VAULT_KEY"))
        with self.connect(False) as db:
            def read(device):
                device=identifier({"device":device}, "device")
                node=db.execute("""SELECT d.*,d.id IN (SELECT device FROM firebase_links) AS firebase
                    FROM devices d JOIN active_farms f ON f.id=d.farm WHERE d.id=? AND d.revoked IS NULL""",(device,)).fetchone()
                if not node or node["model"] != "UNO R4 WiFi":
                    raise ValueError("Select an enrolled UNO R4 WiFi device.")
                if not node["firmware"] or reported_ota_version(device,node["firmware"]) >= target_version:
                    raise ValueError("Device must report an older firmware version before building.")
                stored=db.execute("SELECT revision FROM wifi_credential_vault WHERE device=?",(device,)).fetchone()
                if not stored and allow_missing_wifi:
                    settings={'revision':0,'ssid':None,'password':None}
                else:
                    settings=credential_vault.get_for_worker(db,key,device)
                token=credential_vault.token_for_worker(db,key,device)
                if not node["firebase"] and (not node["credential"] or not secrets.compare_digest(node["credential"],hashlib.sha256(token.encode()).hexdigest())):
                    raise ValueError("Stored device token no longer matches the enrollment.")
                if node["firebase"] and (not self.cloud or not self.cloud.host):
                    raise ValueError("Firebase ping host is unavailable.")
                return dict(settings, token=token, ping_host=self.cloud.host if node["firebase"] else None)
            yield read

    def managed_build_config(self, device, target, allow_missing_wifi=False):
        """Private worker input; callers must never return or log this object."""
        with self.managed_build_reader(target,allow_missing_wifi=allow_missing_wifi) as read:
            return read(device)

    def sync_wifi_credentials(self, token, p):
        """Authenticated device-only credential update; never include plaintext in results or audit."""
        key = credential_vault.decode_key(os.getenv("ASTRA_CREDENTIAL_VAULT_KEY"))
        if not isinstance(p, dict) or set(p) != {"device", "revision", "ssid", "password"}:
            raise ValueError("Expected device, revision, ssid and password only.")
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise PermissionError("Device credential required.")
        device = identifier(p, "device")
        digest = hashlib.sha256(token.encode("ascii")).hexdigest()
        # Firebase tokens are checked against the current authoritative record,
        # without holding a SQLite write lock during the network request.
        with self.connect(False) as db:
            linked = bool(db.execute("SELECT 1 FROM firebase_links WHERE device=?", (device,)).fetchone())
        remote = None
        if linked:
            if not self.cloud:
                raise PermissionError("Device enrollment invalid or unavailable.")
            remote = self.cloud.request("GET", "nodes/d_" + device)
            if (not isinstance(remote, dict) or remote.get("revoked") or
                not isinstance(remote.get("credential"), str) or
                not secrets.compare_digest(remote["credential"], digest)):
                raise PermissionError("Device enrollment invalid or unavailable.")
        with self.connect() as db:
            node = db.execute("""SELECT d.credential,d.model,d.farm,
                         d.id IN (SELECT device FROM firebase_links) AS firebase
                         FROM devices d JOIN active_farms f ON f.id=d.farm
                         WHERE d.id=? AND d.revoked IS NULL""", (device,)).fetchone()
            if not node or bool(node["firebase"]) != linked:
                raise PermissionError("Device enrollment invalid or unavailable.")
            if linked:
                if (not isinstance(remote.get("farm"), dict) or remote["farm"].get("id") != node["farm"] or
                    remote.get("model") != node["model"]):
                    raise PermissionError("Device enrollment invalid or unavailable.")
            elif not node["credential"] or not secrets.compare_digest(node["credential"], digest):
                raise PermissionError("Device enrollment invalid or unavailable.")
            if node["model"] != "UNO R4 WiFi":
                raise ValueError("Credential sync is supported only for UNO R4 WiFi.")
            revision = credential_vault.put(db, key, device, p.get("revision"), p.get("ssid"), p.get("password"))
            credential_vault.put_token(db, key, device, token)
            audit(db, "Device Wi-Fi credentials synced", device, f"revision {revision}")
            return {"revision": revision}

    def _capture_authenticated_token(self, db, node, token):
        """Store a verified UNO credential once; never affect check-ins if vault is unset."""
        value = os.getenv("ASTRA_CREDENTIAL_VAULT_KEY")
        if (not value or node["model"] != "UNO R4 WiFi" or
            not re.fullmatch(r"[A-Za-z0-9_-]{43}", token)):
            return
        if db.execute("SELECT 1 FROM device_token_vault WHERE device=?", (node["id"],)).fetchone():
            return
        try:
            key = credential_vault.decode_key(value)
        except ValueError:
            return
        credential_vault.put_token(db, key, node["id"], token)

    def poll_ota(self, token, p):
        """Firebase boards poll for releases separately. This never records a heartbeat."""
        if not self.cloud or not token:
            raise PermissionError("Firebase enrollment required.")
        device = identifier(p, "device")
        # Check current revocation and credential against the authoritative registry.
        remote = self.cloud.request("GET", "nodes/d_" + device)
        if remote.get("revoked") or not secrets.compare_digest(
            remote.get("credential", ""), hashlib.sha256(token.encode()).hexdigest()
        ):
            raise PermissionError("Device enrollment invalid.")
        firmware, _, vitals = measurement(p)
        with self.connect() as db:
            node = db.execute(
                """SELECT d.* FROM devices d JOIN firebase_links l ON d.id=l.device
                               WHERE d.id=? AND d.revoked IS NULL""",
                (device,),
            ).fetchone()
            if not node or remote["farm"]["id"] != node["farm"] or remote["model"] != node["model"]:
                raise PermissionError("Device enrollment invalid.")
            self._capture_authenticated_token(db, node, token)
            if p.get("ota_verified") is True:
                return verified_receipt(db, device, p)
            expire_unconfirmed_offers(db, int(time.time()))
            accept_late_ota_failure(db, device, p)
            job = db.execute(
                "SELECT * FROM jobs WHERE device=? AND kind='OTA' AND status IN ('Queued','Paused','Offered','Received')",
                (device,),
            ).fetchone()
            if not job:
                return {}
            return self._ota_offer(db, job, firmware, vitals, p, int(time.time()))

    def queue(self, db, p, now, retry_batch=None):
        kind = text(p, "kind")
        entries = p.get("entries")
        mixed = entries is not None
        per_device = {}
        if mixed:
            if kind != "OTA" or any(k in p for k in ("devices", "target", "digest", "shared")):
                raise ValueError("Device-specific entries cannot be combined with shared targets or releases.")
            if not isinstance(entries, list) or not 1 <= len(entries) <= 500:
                raise ValueError("Select 1–500 device-specific releases.")
            for entry in entries:
                if not isinstance(entry, dict) or set(entry) != {"device", "target", "digest"}:
                    raise ValueError("Each release must specify device, target and reviewed digest.")
                device = identifier(entry, "device")
                target_value = text(entry, "target", 32)
                version(target_value)
                digest_value = entry.get("digest")
                if not isinstance(digest_value, str) or not re.fullmatch(r"[0-9a-f]{64}", digest_value):
                    raise ValueError("Each release needs its reviewed SHA-256 digest.")
                if device in per_device:
                    raise ValueError("Select only one release per device in a batch.")
                per_device[device] = (target_value, digest_value)
            targets = list(per_device)
            target = next(iter(per_device.values()))[0]
        else:
            targets = p.get("devices")
            if (not isinstance(targets, list) or not 1 <= len(targets) <= 500
                or not all(isinstance(i, str) for i in targets)):
                raise ValueError("Select 1–500 devices.")
            target = text(p, "target", 32)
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
        batch = retry_batch or uid()
        overrides = p.get("wifi_overrides", {})
        if not isinstance(overrides, dict) or any(not isinstance(k, str) or type(v) is not int or v < 0 for k, v in overrides.items()):
            raise ValueError("Invalid Wi-Fi revision approvals.")
        if kind == "OTA" and not retry_batch:
            seconds = p.get("report_after_seconds", 86400)
            if type(seconds) is not int or not 3600 <= seconds <= 604800:
                raise ValueError("Report deadline must be between one hour and seven days.")
            report_target = "Multiple versions" if mixed and len({v[0] for v in per_device.values()}) > 1 else target
            ota_reports.start_batch(db, batch, report_target, now, seconds)
        models = set()
        shared = p.get("shared") is True
        verified_common = set()
        if shared and (kind != "OTA" or os.getenv("ASTRA_EXPERIMENTAL_SHARED_OTA") != "1"):
            raise ValueError("Experimental common-image rollout is disabled.")
        if shared and (not isinstance(p.get("digest"), str) or not re.fullmatch(r"[0-9a-f]{64}", p["digest"])):
            raise ValueError("A reviewed common-image digest is required.")
        for device in set(targets):
            if mixed:
                target, expected_digest = per_device[device]
            if db.execute("SELECT 1 FROM firebase_links WHERE device=?", (device,)).fetchone():
                if not self.cloud or kind != "OTA":
                    raise ValueError("Firebase boards require a configured signed OTA channel.")
            node = db.execute("SELECT * FROM devices WHERE id=? AND revoked IS NULL", (device,)).fetchone()
            if not node:
                raise ValueError("A device is missing or de-enrolled. Refresh and retry.")
            if db.execute(
                "SELECT 1 FROM jobs WHERE device=? AND status IN ('Queued','Paused','Offered','Received')",
                (device,),
            ).fetchone():
                raise ValueError(f"{device} already has a pending update.")
            models.add(node["model"])
            if kind in ("Firmware", "OTA") and len(models) > 1:
                raise ValueError("Queue a separate firmware batch for each board model.")
            if kind == "OTA":
                if not json.loads(node["vitals"] or "{}").get("ota"):
                    raise ValueError(f"{device} has not reported OTA support.")
                if shared and (node["model"] != "UNO R4 WiFi" or json.loads(node["vitals"] or "{}").get("identity_ready") is not True):
                    raise ValueError(f"{device} has not reported a ready common identity.")
                if version(target) <= reported_ota_version(device, node["firmware"]):
                    raise ValueError("OTA requires a newer major.minor.patch version.")
                digest, image = verified_release(device, node["model"], target)
                if not release_registry_allows(db,device,target,digest):
                    raise ValueError(f"{device}: release staging was not confirmed. Re-stage the same signed image before queueing.")
                check_release_history(db, device, target, digest)
                if db.execute("SELECT 1 FROM wifi_store_required WHERE device=?",(device,)).fetchone() and not inspect_wifi_uno(image):
                    raise ValueError(f"{device}: firmware does not support its saved Wi-Fi store.")
                if (mixed and expected_digest != digest) or (not mixed and "digest" in p and p["digest"] != digest):
                    raise ValueError("Release changed. Review the signed image again.")
                if node["model"] == "UNO R4 WiFi" and inspect_shared_uno(image) and not shared:
                    raise ValueError("Common image requires the guarded shared rollout path.")
                if shared and digest not in verified_common:
                    verify_shared_uno(image)
                    verified_common.add(digest)
                binding = db.execute("SELECT revision FROM ota_build_bindings WHERE device=? AND target=? AND digest=?",(device,target,digest)).fetchone()
                approved_revision = None
                if binding:
                    current = db.execute("SELECT revision FROM wifi_credential_vault WHERE device=?",(device,)).fetchone()
                    approved_revision = current["revision"] if current else 0
                    if approved_revision != binding["revision"]:
                        if overrides.get(device) != approved_revision:
                            raise ValueError(f"WIFI_CHANGED|{device}|{approved_revision}")
                        audit(db, "OTA stale Wi-Fi override", device, f"{target} · built revision {binding['revision']} · approved revision {approved_revision}")
                if not build_runtime_pins_match(db,device,target,digest,self.cloud):
                    raise ValueError(f"{device}: OTA certificate or device connection changed since the build. Build again.")
                bind_queued_release(device, node["model"], target, digest)
            if kind == "Firmware" and target == node["firmware"]:
                raise ValueError(f"{device} already reports that version.")
            job_id = uid()
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,'Queued',?,?)",
                (job_id, batch, device, kind, target, url, digest, now, now),
            )
            if kind == "OTA":
                ota_reports.add_device(db, job_id, node, now)
                if binding:
                    db.execute("INSERT INTO ota_build_jobs VALUES(?,?)",(job_id,approved_revision))
                db.execute(
                    "INSERT INTO ota_transfer(job,size) VALUES(?,?)",
                    (job_id, len(image)),
                )
                if shared:
                    db.execute("INSERT INTO ota_shared_jobs(job) VALUES(?)", (job_id,))
            audit(db, "Update queued", device, f"{kind} → {target} · {batch}")
        return {"batch": batch}

    def _ota_offer(self, db, job, firmware, vitals, p, now):
        # Download authorization expires quickly, is single use, and is never
        # included in the admin snapshot, job URL, firmware history or audit.
        status = job["status"]
        # A pause is allowed only before any offer, and never implies that an
        # already downloaded image can be recalled or a flash interrupted.
        if status == "Paused":
            return {}
        if firmware == job["target"]:
            status = "Applied"
            db.execute("DELETE FROM ota_diagnostics WHERE job=?", (job["id"],))
        elif status in ("Offered", "Received") and p.get("ack") == job["id"] and p.get("failed") is True:
            status = "Failed"
            save_transfer(db, job, p)
            # The board sees only a generic HTTP error when a ticket or storage
            # check fails. Preserve the more specific server finding.
            if not db.execute("SELECT 1 FROM ota_diagnostics WHERE job=?", (job["id"],)).fetchone():
                code = p.get("ota_error")
                if not isinstance(code, str) or code not in BOARD_OTA_ERRORS:
                    code = "OTA_DEVICE_FAILED"
                ota_diagnostic(db, job, code, "Device", p.get("ota_native"))
        elif status == "Offered" and p.get("ack") == job["id"]:
            # The board has seen this offer and may be starting its download.
            return {}
        elif status == "Received":
            if now - job["updated"] < 1800:
                return {}
            status = "Failed"
            ota_diagnostic(db, job, "OTA_VERSION_MISMATCH", "Server")
        elif not release_registry_allows(db,job["device"],job["target"],job["digest"]):
            db.execute("DELETE FROM grants WHERE job=?",(job["id"],))
            db.execute("UPDATE jobs SET status='Failed',updated=? WHERE id=?",(now,job["id"]))
            ota_diagnostic(db,job,"OTA_STAGING_UNCONFIRMED","Server")
            audit(db,"OTA failed",job["device"],job["id"])
            return {}
        elif db.execute("""SELECT 1 FROM ota_build_jobs b LEFT JOIN wifi_credential_vault w ON w.device=?
                            WHERE b.job=? AND (COALESCE(w.revision,0)<>b.revision)""",
                        (job["device"], job["id"])).fetchone():
            # Never install a staged image with stale Wi-Fi after credentials changed.
            db.execute("DELETE FROM grants WHERE job=?",(job["id"],))
            db.execute("UPDATE jobs SET status='Failed',updated=? WHERE id=?",(now,job["id"]))
            ota_diagnostic(db,job,"OTA_CREDENTIALS_CHANGED","Server")
            audit(db,"OTA failed",job["device"],job["id"])
            return {}
        elif not build_runtime_pins_match(db,job["device"],job["target"],job["digest"],self.cloud):
            db.execute("DELETE FROM grants WHERE job=?",(job["id"],))
            db.execute("UPDATE jobs SET status='Failed',updated=? WHERE id=?",(now,job["id"]))
            ota_diagnostic(db,job,"OTA_BUILD_CONFIG_CHANGED","Server")
            audit(db,"OTA failed",job["device"],job["id"])
            return {}
        elif (db.execute("SELECT 1 FROM ota_shared_jobs WHERE job=?", (job["id"],)).fetchone()
              and (os.getenv("ASTRA_EXPERIMENTAL_SHARED_OTA") != "1" or vitals.get("identity_ready") is not True)):
            # A queued shared release must still report identity readiness at offer time.
            return {}
        elif not vitals.get("ota") or vitals.get("relay") or vitals.get("ble_connected"):
            return {}
        elif reported_ota_version(job["device"], firmware) >= version(job["target"]):
            status = "Failed"
            ota_diagnostic(db, job, "OTA_VERSION_MISMATCH", "Server")
        else:
            status = "Offered"
            db.execute("DELETE FROM ota_diagnostics WHERE job=?", (job["id"],))
        if status != job["status"]:
            db.execute(
                "UPDATE jobs SET status=?,updated=? WHERE id=?",
                (status, now, job["id"]),
            )
            audit(db, "OTA " + status.lower(), job["device"], job["id"])
        if status != "Offered":
            return {}
        ticket = secrets.token_hex(32)
        # A previously issued response may still be in flight. Keep every
        # unexpired ticket valid until the first download atomically claims the
        # job; that transition removes all tickets and prevents a second claim.
        db.execute("DELETE FROM grants WHERE expires<=?", (now,))
        db.execute(
            "INSERT INTO grants VALUES(?,?,?)",
            (hashlib.sha256(ticket.encode()).hexdigest(), job["id"], now + 90),
        )
        db.execute(
            "UPDATE ota_transfer SET modem=? WHERE job=?",
            (vitals.get("ota_modem"), job["id"]),
        )
        transfer = db.execute("SELECT size FROM ota_transfer WHERE job=?", (job["id"],)).fetchone()
        return dict(
            id=job["id"],
            kind="OTA",
            target=job["target"],
            ticket=ticket,
            digest=job["digest"],
            size=transfer["size"] if transfer else 0,
        )

    def download(self, ticket):
        if not re.fullmatch("[0-9a-f]{64}", ticket):
            raise PermissionError()
        now = int(time.time())
        with self.connect() as db:
            row = db.execute(
                """SELECT j.*,d.model,g.expires FROM grants g JOIN jobs j ON j.id=g.job
              JOIN devices d ON d.id=j.device WHERE g.hash=? AND j.status='Offered'
              AND j.kind='OTA' AND d.revoked IS NULL""",
                (hashlib.sha256(ticket.encode()).hexdigest(),),
            ).fetchone()
            if not row:
                raise PermissionError()
            failure = None
            if row["expires"] <= now:
                failure = "OTA_TICKET_EXPIRED"
                db.execute("DELETE FROM grants WHERE hash=?", (hashlib.sha256(ticket.encode()).hexdigest(),))
            elif not release_registry_allows(db,row["device"],row["target"],row["digest"]):
                failure = "OTA_STAGING_UNCONFIRMED"
                db.execute("DELETE FROM grants WHERE job=?",(row["id"],))
                db.execute("UPDATE jobs SET status='Failed',updated=? WHERE id=?",(now,row["id"]))
            elif db.execute("""SELECT 1 FROM ota_build_jobs b LEFT JOIN wifi_credential_vault w ON w.device=?
                               WHERE b.job=? AND (COALESCE(w.revision,0)<>b.revision)""",
                            (row["device"],row["id"])).fetchone():
                failure = "OTA_CREDENTIALS_CHANGED"
                db.execute("DELETE FROM grants WHERE job=?",(row["id"],))
                db.execute("UPDATE jobs SET status='Failed',updated=? WHERE id=?",(now,row["id"]))
            elif not build_runtime_pins_match(db,row["device"],row["target"],row["digest"],self.cloud):
                failure = "OTA_BUILD_CONFIG_CHANGED"
                db.execute("DELETE FROM grants WHERE job=?",(row["id"],))
                db.execute("UPDATE jobs SET status='Failed',updated=? WHERE id=?",(now,row["id"]))
            else:
                try:
                    digest, content = verified_release(row["device"], row["model"], row["target"])
                    if not secrets.compare_digest(digest, row["digest"]):
                        failure = "OTA_VERIFY_FAILED"
                except ReleaseVerificationError:
                    failure = "OTA_VERIFY_FAILED"
                except (OSError, ValueError):
                    failure = "OTA_STORAGE_FAILED"
            if not failure:
                db.execute("DELETE FROM grants WHERE job=?", (row["id"],))
                db.execute("DELETE FROM ota_diagnostics WHERE job=?", (row["id"],))
                db.execute(
                    "UPDATE jobs SET status='Received',updated=? WHERE id=?",
                    (now, row["id"]),
                )
                audit(db, "OTA download requested", row["device"], row["id"])
                return content
            ota_diagnostic(db, row, failure, "Server")
        # Commit the diagnostic before the HTTP handler returns its generic 404.
        raise PermissionError()

    def heartbeat(self, token, p):
        if not isinstance(token, str) or not token:
            raise PermissionError("Device credential required.")
        device = identifier(p, "device")
        digest = hashlib.sha256(token.encode()).hexdigest()
        if (
            self.cloud
            and self.cloud.status["state"] != "Synced"
            and re.fullmatch(r"[a-zA-Z0-9_-]{43}", token)
        ):
            # Never use a token mismatch to replace an existing or retired identity.
            # Release SQLite before doing any network I/O; authenticate again in the
            # write transaction so a concurrent revocation always wins.
            with self.connect(False) as db:
                known = db.execute("SELECT 1 FROM devices WHERE id=?", (device,)).fetchone()
            if not known:
                self.cloud.recover_core(self, device, digest)
        # Retry only PostgreSQL-confirmed rollbacks, and only this transaction:
        # Firebase recovery above may contact another service and is not replayed.
        for attempt in range(40):
            try:
                return self._heartbeat_transaction(device, digest, p, token)
            except sqlite3.OperationalError as error:
                if os.getenv("ASTRA_EXPERIMENTAL_NATIVE_FLEET") != "1":
                    raise
                from native_fleet import SerializationConflict
                if not isinstance(error, SerializationConflict) or attempt == 39:
                    raise
                # Randomized exponential backoff avoids synchronized retries
                # when many boards check in together on PostgreSQL SSI.
                delay=min(.25, .008 * (2 ** min(attempt, 5)))
                time.sleep(delay * (.5 + secrets.randbelow(1000) / 1000))

    def _heartbeat_transaction(self, device, digest, p, token):
        now = int(time.time())
        with self.connect() as db:
            node = db.execute(
                "SELECT * FROM devices WHERE id=? AND credential=? AND revoked IS NULL",
                (device, digest),
            ).fetchone()
            if not node:
                raise PermissionError("Device enrollment invalid.")
            firmware, mode, vitals = measurement(p)
            self._capture_authenticated_token(db, node, token)
            if p.get("ota_verified") is True:
                return verified_receipt(db, device, p)
            level = vitals["diagnostics"]
            store_sample(db, device, now, firmware, mode, vitals)
            expire_unconfirmed_offers(db, now)
            accept_late_ota_failure(db, device, p)
            job = db.execute(
                "SELECT * FROM jobs WHERE device=? AND status IN ('Queued','Paused','Offered','Received')",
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
                        else ("Received" if acknowledged or job["status"] == "Received" else "Offered")
                    )
                )
                if job["status"] != status:
                    db.execute(
                        "UPDATE jobs SET status=?,updated=? WHERE id=?",
                        (status, now, job["id"]),
                    )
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
                if db.execute("SELECT 1 FROM removed_farms WHERE id=?", ("workflow-" + owner,)).fetchone():
                    continue
                count += db.execute(
                    "INSERT INTO farms VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                    (
                        "workflow-" + owner,
                        owner,
                        name,
                        district,
                        area,
                        crop,
                        int(time.time()),
                    ),
                ).rowcount
            if count or skipped:
                audit(
                    db,
                    "Cloud workflows imported",
                    str(count),
                    f"{skipped} invalid rows",
                )
        return count, skipped

    def wifi_provision_packet(self, owner, p):
        """Issue an encrypted packet only for the current owner of this board."""
        import wifi_provisioning
        if set(p)!={'action','device','revision','challenge','ssid','password'}:
            raise ValueError('Expected device, challenge, revision and Wi-Fi settings.')
        device=identifier(p,'device')
        key=credential_vault.decode_key(os.getenv('ASTRA_CREDENTIAL_VAULT_KEY'))
        with self.connect(False) as db:
            node=db.execute("""SELECT d.*, d.id IN (SELECT device FROM firebase_links) AS firebase
                FROM devices d JOIN active_farms f ON f.id=d.farm
                WHERE d.id=? AND d.revoked IS NULL AND f.owner=?""",(device,owner)).fetchone()
            if not node or node['model']!='UNO R4 WiFi':
                raise ValueError('This UNO device is not assigned to your account.')
            token=credential_vault.token_for_worker(db,key,device)
            digest=hashlib.sha256(token.encode('ascii')).hexdigest()
            linked=bool(node['firebase']);farm=node['farm']
            if not linked and (not node['credential'] or not secrets.compare_digest(node['credential'],digest)):
                raise ValueError('Device credential is unavailable.')
        if linked:
            if not self.cloud: raise ValueError('Device registry is unavailable.')
            remote=self.cloud.request('GET','nodes/d_'+device)
            if (not isinstance(remote,dict) or remote.get('revoked') or
                not isinstance(remote.get('credential'),str) or not secrets.compare_digest(remote['credential'],digest) or
                not isinstance(remote.get('farm'),dict) or remote['farm'].get('id')!=farm or remote.get('model')!='UNO R4 WiFi'):
                raise ValueError('Device registry is unavailable or assignment changed.')
        # Serialize against OTA queueing. A previously offered/received release may
        # already be on the board, so fail closed until it reaches a terminal state.
        # Set a conservative permanent compatibility latch before returning bytes:
        # the board may save them even if the phone loses the response.
        with self.connect() as db:
            current=db.execute("""SELECT d.credential,d.farm,d.id IN (SELECT device FROM firebase_links) AS firebase
                FROM devices d JOIN active_farms f ON f.id=d.farm
                WHERE d.id=? AND d.revoked IS NULL AND d.model='UNO R4 WiFi' AND f.owner=?""",(device,owner)).fetchone()
            if not current or current['farm']!=farm or bool(current['firebase'])!=linked:
                raise ValueError('Device assignment changed.')
            if not linked and (not current['credential'] or not secrets.compare_digest(current['credential'],digest)):
                raise ValueError('Device credential is unavailable.')
            result=wifi_provisioning.packet(device,token,p['revision'],p['challenge'],p['ssid'],p['password'])
            if db.execute("SELECT 1 FROM jobs WHERE device=? AND kind='OTA' AND status IN ('Queued','Paused','Offered','Received')",(device,)).fetchone():
                raise ValueError('Wait for the pending firmware update to finish or be safely resolved before changing Wi-Fi.')
            db.execute("INSERT INTO wifi_store_required(device) VALUES(?) ON CONFLICT DO NOTHING",(device,))
            return result

    def member(self, owner, p):
        """Owner comes exclusively from the verified Supabase identity, never the payload."""
        if not owner:
            raise PermissionError("Sign in to access this account.")
        if p.get('action') == 'wifi_provision_packet':
            return self.wifi_provision_packet(owner,p)
        farm = "workflow-" + owner
        now = int(time.time())
        with self.connect() as db:
            action = p.get("action")
            if action == "push_config":
                from push_notifications import public_key
                return {'public_key':public_key()}
            if action == "push_subscribe":
                from push_notifications import subscribe
                return subscribe(db, owner, p.get('subscription'), now)
            if action == "push_unsubscribe":
                from push_notifications import unsubscribe
                return unsubscribe(db, owner, p.get('subscription'))
            removed = bool(db.execute("SELECT 1 FROM removed_farms WHERE id=?", (farm,)).fetchone())
            if removed and action == "sync":
                action = "inbox"
            if removed and action in ("advice", "respond"):
                raise ValueError("Primary farm removed. Contact support.")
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
                assignment = db.execute("SELECT * FROM active_farms WHERE id=?", (farm,)).fetchone()
                if not assignment:
                    raise ValueError("Sync your farm first.")
                last = db.execute(
                    "SELECT * FROM advice WHERE farm=? ORDER BY rowid DESC LIMIT 1",
                    (farm,),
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
                    "INSERT INTO advice VALUES(?,?,?,?,?,NULL,NULL)",
                    (item, farm, crop, message, now),
                )
                return {"advisory": dict(db.execute("SELECT * FROM advice WHERE id=?", (item,)).fetchone())}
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
                "primary_removed": removed,
                "devices": nodes,
                "now": now,
                "farms": many(
                    db,
                    "SELECT id,name FROM active_farms WHERE owner=? ORDER BY name",
                    (owner,),
                ),
                "support": tickets(db, owner),
            }
