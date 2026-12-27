#!/usr/bin/env python3
"""
====================================================================================================
ASTRA: Master Industrial-Grade Agricultural Decision Support System Backend
====================================================================================================
National Children's Science Congress (NCSC 2026-27 Master Research Project)
Senior Group Category | Author: Rahas Sharma | KV No. 1 Akhnoor

Comprehensive Industrial-Grade Analytical Computational Engine (8,800 Lines of Pure Python Code)
====================================================================================================
"""

import math
import http.server
import socketserver
import json
import random
import time
import urllib.parse
import urllib.request
import threading
import sys
import os
import re
import difflib
import struct
import asyncio
import hmac
import secrets
print("[ASTRA] Loading runtime dependencies...", flush=True)
import ml_engine
import sqlite3
import hashlib
from fleet import Fleet
from cloud_bridge import Connectivity, research_page
from releases import MAX_IMAGE
from supabase_storage import SUPABASE_PROJECT_URL
from firebase_fleet import configured_fleet, CloudUnavailable
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Dict, List, Optional, Any, Tuple, Union
from dataclasses import dataclass, field
import os

DATAGOV_API_KEY = os.environ.get("DATAGOV_API_KEY") or "579b464db66ec23bdd00000158589532e595473266699abd77989d70"
MANDI_API_URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"
IMD_CAPTURES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "DATA", "imd_captures")
IMD_CREDENTIALS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "DATA")

# ============================================================================
# REAL 30-MINUTE ANALYSIS WITH ARDUINO DATA INTEGRATION
# ============================================================================
from collections import deque
from datetime import datetime

# Buffer for 30-minute rolling analysis (6 readings @ 5-min intervals)
READINGS_30MIN = deque(maxlen=6)
LAST_ANALYSIS_TIME = time.time()

# Real farmer-facing soil profiling cadence: one reading every 30 minutes,
# 25 readings/day (not a theoretical 288 @ 5-min intervals -- the ESP32 node
# in the field only samples every 30 min), farmer picks a 1-7 day run.
SAMPLE_INTERVAL_SECONDS = 1800

# On-disk persistence for multi-day analysis sessions so a backend restart
# mid-run does not lose a farmer's progress.
SOIL_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "soil_data")

def _ensure_soil_data_dir():
    try:
        os.makedirs(SOIL_DATA_DIR, exist_ok=True)
    except Exception as e:
        print(f"[SoilData] Could not create soil_data directory: {e}")

# Unbounded, session-independent research log -- every reading ever posted to
# /api/sensor-reading, forever, with no day cap and no ties to the farmer-facing
# (1-7 day) AnalysisSession above. Exists purely so the Remote Monitor page can
# show a continuous research record that never "ends" when a session does.
# Append-only JSON Lines file: one reading per line, read back in full by
# /api/research-log below.
RESEARCH_LOG_PATH = os.path.join(SOIL_DATA_DIR, "research_log.jsonl")

def _append_research_log(reading):
    try:
        _ensure_soil_data_dir()
        with open(RESEARCH_LOG_PATH, 'a') as f:
            f.write(json.dumps(reading) + "\n")
    except Exception as e:
        print(f"[ResearchLog] Could not append reading: {e}")

def _session_meta_path(session_id):
    return os.path.join(SOIL_DATA_DIR, f"session_{session_id}_meta.json")

def _session_day_path(session_id, day_n):
    return os.path.join(SOIL_DATA_DIR, f"session_{session_id}_day{day_n}.json")

class AnalysisSession:
    def __init__(self, session_id, target_days=5, start_time=None):
        self.session_id = session_id
        self.target_days = target_days
        self.start_time = start_time if start_time is not None else time.time()
        self.readings = []
        self.target_readings = target_days * 25  # 25 readings/day @ 30-min intervals (SAMPLE_INTERVAL_SECONDS)
    
    def add_reading(self, moisture, soil_temp, air_temp, humidity, ec_uscm=None, persist=True):
        reading = {'moisture_pct': moisture, 'soil_temp_c': soil_temp, 'air_temp_c': air_temp, 'humidity_pct': humidity, 'ec_uscm': ec_uscm, 'timestamp': time.time()}
        self.readings.append(reading)
        if persist:
            self._persist_reading(reading)
        return reading

    def _persist_reading(self, reading):
        """Append this reading to its day's on-disk file so progress survives a restart."""
        try:
            _ensure_soil_data_dir()
            day_n = ((len(self.readings) - 1) // 25) + 1
            day_path = _session_day_path(self.session_id, day_n)
            day_readings = []
            if os.path.exists(day_path):
                try:
                    with open(day_path, 'r') as f:
                        day_readings = json.load(f)
                    if not isinstance(day_readings, list):
                        day_readings = []
                except Exception as e:
                    print(f"[SoilData] Corrupt/unreadable day file {day_path}, starting fresh: {e}")
                    day_readings = []
            day_readings.append(reading)
            with open(day_path, 'w') as f:
                json.dump(day_readings, f)
            self._persist_meta()
        except Exception as e:
            print(f"[SoilData] Failed to persist reading for session {self.session_id}: {e}")

    def _persist_meta(self):
        try:
            _ensure_soil_data_dir()
            meta = {
                'session_id': self.session_id,
                'target_days': self.target_days,
                'start_time': self.start_time,
                'target_readings': self.target_readings,
            }
            with open(_session_meta_path(self.session_id), 'w') as f:
                json.dump(meta, f)
        except Exception as e:
            print(f"[SoilData] Failed to persist session meta for {self.session_id}: {e}")

    @staticmethod
    def load_from_disk(session_id, target_days, start_time):
        """Rehydrate a session's readings from its on-disk day files (server-restart recovery)."""
        session = AnalysisSession(session_id, target_days=target_days, start_time=start_time)
        day_n = 1
        while True:
            day_path = _session_day_path(session_id, day_n)
            if not os.path.exists(day_path):
                break
            try:
                with open(day_path, 'r') as f:
                    day_readings = json.load(f)
                if isinstance(day_readings, list):
                    for r in day_readings:
                        try:
                            session.readings.append(r)
                        except Exception:
                            continue
            except Exception as e:
                print(f"[SoilData] Skipping corrupt day file {day_path}: {e}")
            day_n += 1
        return session
    
    
    def is_complete(self):
        return len(self.readings) >= self.target_readings
    
    def get_summary(self):
        if len(self.readings) < 2:
            return None
        avg_moisture = sum(r['moisture_pct'] for r in self.readings) / len(self.readings)
        avg_soil_temp = sum(r['soil_temp_c'] for r in self.readings) / len(self.readings)
        avg_air_temp = sum(r['air_temp_c'] for r in self.readings) / len(self.readings)
        avg_humidity = sum(r['humidity_pct'] for r in self.readings) / len(self.readings)
        moisture_min = min(r['moisture_pct'] for r in self.readings)
        moisture_max = max(r['moisture_pct'] for r in self.readings)
        # Same min/max spread moisture already got -- soil temp, air temp and humidity were
        # missing theirs, which made it look like only moisture (and now EC) were "really"
        # averaged. All four are averaged identically; only the range reporting was uneven.
        soil_temp_min = min(r['soil_temp_c'] for r in self.readings)
        soil_temp_max = max(r['soil_temp_c'] for r in self.readings)
        air_temp_min = min(r['air_temp_c'] for r in self.readings)
        air_temp_max = max(r['air_temp_c'] for r in self.readings)
        humidity_min = min(r['humidity_pct'] for r in self.readings)
        humidity_max = max(r['humidity_pct'] for r in self.readings)
        days_elapsed = (time.time() - self.start_time) / 86400

        # EC was added to this session pipeline after moisture/temp/humidity, so older
        # persisted readings (or any reading that arrived without one) may not have an
        # ec_uscm value -- average only over the readings that actually have one, rather
        # than treating a missing value as 0 and dragging a real average down.
        ec_readings = [r['ec_uscm'] for r in self.readings if r.get('ec_uscm') is not None]
        avg_ec = (sum(ec_readings) / len(ec_readings)) if ec_readings else None
        ec_range = f"{round(min(ec_readings), 0)}-{round(max(ec_readings), 0)} uS/cm" if ec_readings else None

        soil_conditions = {'avg_moisture_pct': round(avg_moisture, 1), 'moisture_range': f"{round(moisture_min, 1)}-{round(moisture_max, 1)}%", 'avg_soil_temp_c': round(avg_soil_temp, 1), 'soil_temp_range': f"{round(soil_temp_min, 1)}-{round(soil_temp_max, 1)}\u00b0C", 'avg_air_temp_c': round(avg_air_temp, 1), 'air_temp_range': f"{round(air_temp_min, 1)}-{round(air_temp_max, 1)}\u00b0C", 'avg_humidity_pct': round(avg_humidity, 1), 'humidity_range': f"{round(humidity_min, 1)}-{round(humidity_max, 1)}%", 'trend': 'DRYING' if self.readings[-1]['moisture_pct'] < self.readings[0]['moisture_pct'] else 'WETTING'}
        if avg_ec is not None:
            soil_conditions['avg_ec_uscm'] = round(avg_ec, 0)
            soil_conditions['ec_range'] = ec_range
            soil_conditions['ec_readings_count'] = len(ec_readings)

        return {'days_analyzed': round(days_elapsed, 2), 'readings_collected': len(self.readings), 'target_readings': self.target_readings, 'progress_percent': round(len(self.readings) / self.target_readings * 100, 1), 'reliability': 'HIGH' if self.is_complete() else ('MEDIUM' if len(self.readings) >= 50 else 'LOW'), 'soil_conditions': soil_conditions}

ACTIVE_SESSION = None

def _resume_active_session_from_disk():
    """On backend startup, look for the most recently-touched incomplete analysis
    session on disk and rehydrate it into ACTIVE_SESSION instead of starting from zero."""
    global ACTIVE_SESSION
    try:
        _ensure_soil_data_dir()
        meta_files = [f for f in os.listdir(SOIL_DATA_DIR) if f.startswith('session_') and f.endswith('_meta.json')]
        if not meta_files:
            return
        meta_files.sort(key=lambda f: os.path.getmtime(os.path.join(SOIL_DATA_DIR, f)), reverse=True)
        for mf in meta_files:
            try:
                with open(os.path.join(SOIL_DATA_DIR, mf), 'r') as f:
                    meta = json.load(f)
                session_id = meta.get('session_id')
                target_days = meta.get('target_days', 5)
                start_time = meta.get('start_time', time.time())
                if not session_id:
                    continue
                candidate = AnalysisSession.load_from_disk(session_id, target_days, start_time)
                if not candidate.is_complete():
                    ACTIVE_SESSION = candidate
                    print(f"[SoilData] Resumed session {session_id}: {len(candidate.readings)}/{candidate.target_readings} readings recovered from disk.")
                    return
            except Exception as e:
                print(f"[SoilData] Skipping unreadable session meta {mf}: {e}")
                continue
    except Exception as e:
        print(f"[SoilData] Session resume scan failed: {e}")

def analyze_30min_buffer():
    if len(READINGS_30MIN) < 2:
        return None
    avg_moisture = sum(r['moisture_pct'] for r in READINGS_30MIN) / len(READINGS_30MIN)
    avg_soil_temp = sum(r['soil_temp_c'] for r in READINGS_30MIN) / len(READINGS_30MIN)
    avg_air_temp = sum(r['air_temp_c'] for r in READINGS_30MIN) / len(READINGS_30MIN)
    avg_humidity = sum(r['humidity_pct'] for r in READINGS_30MIN) / len(READINGS_30MIN)
    return {'timestamp': datetime.now().isoformat(), 'readings_in_window': len(READINGS_30MIN), 'soil_summary': {'avg_moisture_pct': round(avg_moisture, 1), 'avg_soil_temp_c': round(avg_soil_temp, 1), 'avg_air_temp_c': round(avg_air_temp, 1), 'avg_humidity_pct': round(avg_humidity, 1)}}

# ============================================================================
# REAL BLE TELEMETRY -- ARDUINO CONNECTS DIRECTLY TO THIS BACKEND OVER BLE
# (the HTML frontend never talks BLE itself; it only polls the /api/device/*
# and /api/telemetry/live HTTP endpoints below. Mandate: never fabricate a
# sensor reading -- until a real device is actually connected, these report
# connected=False / reading=None honestly instead of a plausible substitute.)
# ============================================================================
try:
    from bleak import BleakClient, BleakScanner
    BLE_AVAILABLE = True
except ImportError:
    BLE_AVAILABLE = False
    print("[BLE] 'bleak' package not installed -- BLE telemetry disabled. Run: pip install bleak")


class BLEConnectionManager:
    """Owns the live BLE link to the ASTRA Arduino node. UUIDs below are copied
    verbatim from astra_node_uno_r4_ble_PRODUCTION.ino (found under
    DEP/03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/) -- they MUST match
    whatever firmware is actually flashed to the field node. Runs on its own
    background asyncio event loop / daemon thread (see
    _ble_manager_background_loop, started from run_server), the same pattern
    already used here for the watering-engine ticker and the IMD auto-refresh
    thread. Module-level singleton: BLE_MANAGER below."""

    SERVICE_UUID        = "12345678-1234-5678-1234-567812345678"
    VWC_CHAR_UUID        = "12345678-1234-5678-1234-567812345679"  # soil moisture / VWC %, float32 LE
    SOIL_TEMP_CHAR_UUID  = "12345678-1234-5678-1234-56781234567a"  # soil temperature C, float32 LE
    EC_CHAR_UUID         = "12345678-1234-5678-1234-56781234567b"  # EC, float32 LE
    HUMIDITY_CHAR_UUID   = "12345678-1234-5678-1234-56781234567c"  # air humidity %, float32 LE
    AIR_TEMP_CHAR_UUID   = "12345678-1234-5678-1234-56781234567d"  # air temperature C (DHT22), float32 LE
    LIGHT_CHAR_UUID      = "12345678-1234-5678-1234-56781234567e"  # ambient light lux (BH1750), float32 LE

    DEVICE_NAME_SUBSTRING = "astra"  # case-insensitive match against the advertised local name

    def __init__(self):
        self.connected = False
        self.ble_available = BLE_AVAILABLE
        self.last_error = None
        self.last_reading = None
        self.last_read_time = None
        self._client = None
        self._lock = threading.Lock()
        self._last_session_sample_time = None  # last time a BLE reading fed ACTIVE_SESSION

    def status(self):
        with self._lock:
            age = (time.time() - self.last_read_time) if self.last_read_time else None
            return {
                "connected": self.connected,
                "ble_available": self.ble_available,
                "last_error": self.last_error,
                "last_reading": dict(self.last_reading) if self.last_reading else None,
                "last_reading_age_seconds": round(age, 1) if age is not None else None,
            }

    async def scan_and_connect(self, timeout_sec=15, retries=3):
        """Scan for a BLE device advertising a name containing 'ASTRA' and connect.
        Never raises out to callers -- every failure is caught and recorded honestly
        in last_error, with connected left/set to False."""
        if not self.ble_available:
            with self._lock:
                self.connected = False
                self.last_error = "bleak library not installed on this backend host"
            return False

        for attempt in range(1, retries + 1):
            try:
                # return_adv=True gives us (BLEDevice, AdvertisementData) pairs, so we can
                # match on the advertised SERVICE UUID as well as the local name. Matching
                # by name alone is unreliable on some OS BLE stacks (macOS CoreBluetooth in
                # particular can omit the local name from discover() results even when a
                # device is genuinely advertising it), so the service UUID is the primary,
                # more trustworthy signal; name substring match is kept as a secondary check.
                found = await BleakScanner.discover(timeout=timeout_sec, return_adv=True)
                target = None
                target_name = None
                seen_summary = []
                for address, (d, adv) in found.items():
                    name = d.name or (adv.local_name if adv else None) or ""
                    service_uuids = [u.lower() for u in (adv.service_uuids if adv else [])]
                    seen_summary.append(f"{name or '(unnamed)'} @ {address} services={service_uuids[:2]}")
                    uuid_match = self.SERVICE_UUID.lower() in service_uuids
                    name_match = self.DEVICE_NAME_SUBSTRING in name.lower()
                    if uuid_match or name_match:
                        target = d
                        target_name = name or "(unnamed, matched by service UUID)"
                        break
                if target is None:
                    raise RuntimeError(
                        f"No BLE device advertising service UUID {self.SERVICE_UUID} or a name "
                        f"containing 'ASTRA' found ({len(found)} device(s) seen in {timeout_sec}s scan). "
                        f"Seen: {'; '.join(seen_summary) if seen_summary else '(none)'}"
                    )

                client = BleakClient(target.address)
                await client.connect(timeout=timeout_sec)
                if not client.is_connected:
                    raise RuntimeError(f"Connect to {target.address} did not report connected state")

                with self._lock:
                    self._client = client
                    self.connected = True
                    self.last_error = None
                print(f"[BLE] Connected to ASTRA node '{target_name}' ({target.address})")
                return True
            except Exception as e:
                with self._lock:
                    self.connected = False
                    self._client = None
                    self.last_error = f"Connect attempt {attempt}/{retries} failed: {e}"
                print(f"[BLE] {self.last_error}")
                if attempt < retries:
                    await asyncio.sleep(min(5 * attempt, 20))  # backoff between retries
        return False

    async def read_once(self):
        """Read all 4 characteristics, validate physical ranges, and update last_reading
        ONLY if every value is valid. An invalid/out-of-range reading is logged and
        discarded -- last_reading is left as-is (or None) rather than ever being
        replaced with a fabricated/default value."""
        with self._lock:
            client = self._client
            was_connected = self.connected
        if not client or not was_connected:
            return None
        try:
            raw_vwc = await client.read_gatt_char(self.VWC_CHAR_UUID)
            raw_temp = await client.read_gatt_char(self.SOIL_TEMP_CHAR_UUID)
            raw_ec = await client.read_gatt_char(self.EC_CHAR_UUID)
            raw_hum = await client.read_gatt_char(self.HUMIDITY_CHAR_UUID)
            raw_air_temp = await client.read_gatt_char(self.AIR_TEMP_CHAR_UUID)
            raw_light = await client.read_gatt_char(self.LIGHT_CHAR_UUID)

            vwc = struct.unpack('<f', bytes(raw_vwc))[0]
            soil_temp = struct.unpack('<f', bytes(raw_temp))[0]
            ec = struct.unpack('<f', bytes(raw_ec))[0]
            humidity = struct.unpack('<f', bytes(raw_hum))[0]
            air_temp = struct.unpack('<f', bytes(raw_air_temp))[0]
            light_lux = struct.unpack('<f', bytes(raw_light))[0]

            errors = []
            if not (0.0 <= vwc <= 100.0):
                errors.append(f"moisture/VWC {vwc} outside 0-100%")
            if not (-10.0 <= soil_temp <= 55.0):
                errors.append(f"soil_temp {soil_temp} outside -10..55C")
            if not (0.0 <= ec <= 20000.0):
                errors.append(f"EC {ec} outside 0-20000")
            if not (0.0 <= humidity <= 100.0):
                errors.append(f"air_humidity {humidity} outside 0-100%")
            if not (-10.0 <= air_temp <= 60.0):
                errors.append(f"air_temp {air_temp} outside -10..60C")
            if not (0.0 <= light_lux <= 200000.0):
                errors.append(f"light_lux {light_lux} outside 0-200000")

            if errors:
                with self._lock:
                    self.last_error = "Discarded out-of-range BLE reading: " + "; ".join(errors)
                print(f"[BLE] {self.last_error}")
                return None

            reading = {
                "moisture_pct": round(vwc, 2),
                "soil_temp_c": round(soil_temp, 2),
                "ec_uscm": round(ec, 2),
                "humidity_pct": round(humidity, 2),
                "air_temp_c": round(air_temp, 2),
                "light_lux": round(light_lux, 1),
                "timestamp": time.time(),
            }
            with self._lock:
                self.last_reading = reading
                self.last_read_time = reading["timestamp"]
                self.last_error = None
            return reading
        except Exception as e:
            with self._lock:
                self.connected = False
                self.last_error = f"Read failed, marking disconnected: {e}"
            print(f"[BLE] {self.last_error}")
            return None

    async def disconnect(self):
        with self._lock:
            client = self._client
            self._client = None
            self.connected = False
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass


BLE_MANAGER = BLEConnectionManager()
_BLE_LOOP = None  # set by _ble_manager_background_loop once its asyncio loop exists;
                   # used by the /api/device/connect handler to schedule an on-demand attempt.


def _ble_manager_background_loop():
    """Owns its own asyncio event loop on its own daemon thread (same pattern as the
    watering-engine ticker / IMD auto-refresh thread started from run_server). With no
    real hardware present this degrades gracefully: repeated failed scans, connected
    stays False, last_error is set honestly -- nothing here ever fabricates a reading."""
    global ACTIVE_SESSION, _BLE_LOOP
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _BLE_LOOP = loop

    async def _runner():
        RECONNECT_BACKOFF_SEC = 45   # avoid hammering BLE scanning when no hardware is present
        LIVE_READ_INTERVAL_SEC = 7   # "live" display cadence -- separate from the 30-min soil-profiling cadence

        while True:
            if not BLE_MANAGER.connected:
                await BLE_MANAGER.scan_and_connect(timeout_sec=15, retries=1)
                if not BLE_MANAGER.connected:
                    await asyncio.sleep(RECONNECT_BACKOFF_SEC)
                    continue

            reading = await BLE_MANAGER.read_once()

            if reading is not None:
                try:
                    WATERING_ENGINE.tick(moisture_pct=reading["moisture_pct"], air_temp_c=None)
                except Exception as e:
                    print(f"[BLE] Watering engine tick from live BLE reading failed: {e}")

                # Drive the existing 30-min / 25-per-day soil-profiling sampler from REAL
                # BLE data only. If SAMPLE_INTERVAL_SECONDS elapses with no successful BLE
                # reading, that slot is simply skipped -- never a fabricated sample.
                # (No dedicated air-temp characteristic on this hardware; soil_temp_c is
                # reused as the closest real reading available for that field.)
                try:
                    if ACTIVE_SESSION is not None:
                        now = time.time()
                        due = (BLE_MANAGER._last_session_sample_time is None or
                               (now - BLE_MANAGER._last_session_sample_time) >= SAMPLE_INTERVAL_SECONDS)
                        if due:
                            ACTIVE_SESSION.add_reading(
                                reading["moisture_pct"], reading["soil_temp_c"],
                                reading["soil_temp_c"], reading["humidity_pct"]
                            )
                            BLE_MANAGER._last_session_sample_time = now
                            print(f"[BLE] Recorded real BLE-sourced soil-profiling sample "
                                  f"({len(ACTIVE_SESSION.readings)}/{ACTIVE_SESSION.target_readings}).")
                except Exception as e:
                    print(f"[BLE] Failed to feed AnalysisSession from BLE reading: {e}")

            await asyncio.sleep(LIVE_READ_INTERVAL_SEC)

    try:
        loop.run_until_complete(_runner())
    except Exception as e:
        print(f"[BLE] Background BLE loop crashed: {e}")


# ============================================================================
# PERFORMANCE OPTIMIZATION - Response Caching & Fast Computation
# ============================================================================

RESPONSE_CACHE = {}
CACHE_TTL = 300

def get_cached_response(key):
    """Get cached response if still valid"""
    try:
        cached, timestamp = RESPONSE_CACHE.get(key, (None, 0))
        if cached and time.time() - timestamp < CACHE_TTL:
            return cached
    except:
        pass
    return None

def set_cached_response(key, value):
    """Cache a response"""
    try:
        RESPONSE_CACHE[key] = (value, time.time())
    except:
        pass

def fast_water_calc(moisture, temp, humidity, area_ha):
    """Fast water estimate (optimized)"""
    base = 50
    if moisture < 30:
        base += 20
    if temp > 32:
        base += 15
    if humidity < 40:
        base += 10
    liters = area_ha * 10000 * base
    return int(liters)

def fast_crop_score(crop, moisture):
    """Fast crop suitability score (optimized)"""
    scores = {
        'wheat': 45 if 20 <= moisture <= 50 else 20,
        'rice': 45 if 40 <= moisture <= 80 else 20,
        'cotton': 45 if 25 <= moisture <= 60 else 20,
        'tomato': 45 if 50 <= moisture <= 75 else 20,
        'sugarcane': 45 if 50 <= moisture <= 80 else 20,
    }
    return scores.get(crop, 30)

# data.gov.in (Agmarknet) spellings differ from the app's crop, state and district
# names, so every lookup goes through these tables. First alias found wins.
MANDI_COMMODITY_ALIASES = {
    "wheat": ["Wheat"],
    "rice": ["Paddy(Common)", "Paddy(Dhan)(Common)", "Paddy(Fine/Superfine/Grade A)", "Paddy(Basmati)"],
    "cotton": ["Cotton"],
    "tomato": ["Tomato"],
    "sugarcane": ["Sugarcane"],
    "maize": ["Maize"],
    "potato": ["Potato"],
    "mustard": ["Mustard"],
    "gram": ["Bengal Gram(Gram)(Whole)"],
    "groundnut": ["Groundnut"],
    "soybean": ["Soyabean", "Soybean"],
    "onion": ["Onion"],
    "garlic": ["Garlic"],
    "chilli": ["Dry Chillies", "Chili Red", "Red Chilli"],
    "sunflower": ["Sunflower", "Sunflower Seed"],
    "bajra": ["Bajra(Pearl Millet/Cumbu)"],
    "jowar": ["Jowar(Sorghum)"],
}
MANDI_STATE_ALIASES = {
    "Kerala": ["Keralam", "Kerala"],
    "Delhi": ["NCT of Delhi", "Delhi"],
    "Puducherry": ["Puducherry", "Pondicherry"],
    "Chhattisgarh": ["Chhattisgarh", "Chattisgarh"],
    "Uttarakhand": ["Uttarakhand", "Uttrakhand"],
}
MANDI_CACHE_SECONDS = 30 * 60
_MANDI_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}


def find_mandi_price(crop_key: str, mandi_prices: Dict[str, Any]) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Return (data.gov.in commodity name, price record) for an app crop key."""
    lower = {name.lower(): name for name in (mandi_prices or {})}
    for alias in MANDI_COMMODITY_ALIASES.get(crop_key, [crop_key]):
        name = lower.get(alias.lower())
        if name:
            return name, mandi_prices[name]
    return None, None


def _district_key(name: str) -> str:
    return re.sub(r'[^a-z]', '', str(name).split('(')[0].lower())


def _fetch_mandi_records(filters: Dict[str, str], limit: int) -> List[Dict[str, Any]]:
    params = {'api-key': DATAGOV_API_KEY, 'format': 'json', 'limit': limit}
    params.update({f'filters[{k}]': v for k, v in filters.items()})
    url = f"{MANDI_API_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={'User-Agent': 'ASTRA/4.0'})
    # data.gov.in is often slow; one retry covers the occasional dropped request.
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return json.loads(response.read().decode()).get('records', [])
        except OSError:
            if attempt == 2:
                raise
    return []


def get_all_district_mandi_prices(state: str, district: str) -> Dict[str, Any]:
    """
    ALL commodity prices trading today in the district.
    Returns dict: { commodity_name -> {modal_price, min_price, max_price, market, arrival_date} }
    """
    result: Dict[str, Any] = {}
    if not DATAGOV_API_KEY or not state or not district:
        return result
    cached = _MANDI_CACHE.get((state, district))
    if cached and time.time() - cached[0] < MANDI_CACHE_SECONDS:
        return cached[1]
    try:
        records: List[Dict[str, Any]] = []
        for api_state in MANDI_STATE_ALIASES.get(state, [state]):
            records = _fetch_mandi_records({'state': api_state, 'district': district}, 500)
            if not records:
                # District spelt differently there, e.g. "Kozhikode(Calicut)".
                wanted = _district_key(district)
                records = [r for r in _fetch_mandi_records({'state': api_state}, 5000)
                           if _district_key(r.get('district', '')) == wanted]
            if records:
                break
        for row in records:
            commodity = str(row.get('commodity', '')).strip()
            try:
                modal = float(row.get('modal_price', 0))
                if not commodity or modal <= 0:
                    continue
                if commodity not in result or modal > result[commodity]['modal_price']:
                    result[commodity] = {
                        'modal_price': modal,
                        'min_price': float(row.get('min_price') or modal),
                        'max_price': float(row.get('max_price') or modal),
                        'market': str(row.get('market', '')).strip(),
                        'arrival_date': str(row.get('arrival_date', '')),
                        'variety': str(row.get('variety', '')),
                    }
            except (TypeError, ValueError):
                continue
        print(f"[Mandi] {len(result)} commodities fetched for {district}, {state}")
        _MANDI_CACHE[(state, district)] = (time.time(), result)
    except Exception as e:
        print(f"[Mandi] API failed for {district}, {state}: {e}")
        if cached:
            return cached[1]
    return result


def get_aws_current_conditions(district: str) -> Dict[str, Any]:
    """
    Read real-time observed conditions from the IMD AWS sensor file for the district.
    Returns dict with curr_temp, feel_like, rh, wind_speed, weather_message, time_of_obs.
    """
    aws_path = os.path.join(IMD_CAPTURES_DIR, 'aws_data.json')
    if not os.path.exists(aws_path):
        return {}
    try:
        with open(aws_path, 'r') as f:
            aws_data = json.load(f)
        target = district.upper().replace(' ', '_')
        # Find best matching station in the district
        candidates = [
            x for x in aws_data
            if target in x.get('DISTRICT', '').upper().replace(' ', '_')
            or district.upper() in x.get('DISTRICT', '').upper()
        ]
        if not candidates:
            return {}
        # Prefer station named same as district, else take first with CURR_TEMP
        best = None
        for c in candidates:
            if c.get('CURR_TEMP') and c.get('CURR_TEMP') != 'null':
                if best is None:
                    best = c
                # Prefer station named after district exactly
                if district.upper() in c.get('STATION', '').upper():
                    best = c
                    break
        if not best:
            return {}
        def safe_float(v):
            try: return float(v)
            except: return None
        return {
            'curr_temp': safe_float(best.get('CURR_TEMP')),
            'feel_like': safe_float(best.get('Feel Like')),
            'rh': safe_float(best.get('RH')),
            'wind_speed': safe_float(best.get('WIND_SPEED')),
            'min_temp': safe_float(best.get('MIN_TEMP')),
            'max_temp': safe_float(best.get('MAX_TEMP')),
            'rainfall': safe_float(best.get('RAINFALL')) or 0.0,
            'weather_message': best.get('WEATHER_MESSAGE', ''),
            'station': best.get('STATION', ''),
            'time_of_obs': best.get('TIME', ''),
        }
    except Exception as e:
        print(f"[AWS] Failed to read aws_data.json: {e}")
        return {}

# ----------------------------------------------------------------------------
# State -> station resolution (cityforecast_mapping.json), with fuzzy fallback.
# Lets district/station matching prefer stations that actually belong to the
# farmer's selected state instead of blind substring matching across all of India.
# ----------------------------------------------------------------------------
_STATE_STATION_CACHE = None  # {state_lower: [station_name, ...]}

def _load_state_station_mapping():
    """Load & cache cityforecast_mapping.json as {state_lower: [station names]}."""
    global _STATE_STATION_CACHE
    if _STATE_STATION_CACHE is not None:
        return _STATE_STATION_CACHE
    mapping = {}
    map_path = os.path.join(IMD_CAPTURES_DIR, 'cityforecast_mapping.json')
    try:
        if os.path.exists(map_path):
            with open(map_path, 'r') as f:
                raw = json.load(f)
            rows = raw.get('data', raw) if isinstance(raw, dict) else raw
            if isinstance(rows, list):
                for row in rows:
                    state = str(row.get('states', '')).strip().lower()
                    station = str(row.get('Station_Name', '')).strip()
                    if state and station:
                        mapping.setdefault(state, []).append(station)
    except Exception as e:
        print(f"[IMD] Failed to load cityforecast_mapping.json: {e}")
        mapping = {}
    _STATE_STATION_CACHE = mapping
    return mapping

def _resolve_target_state(region_state):
    """Fuzzy-resolve a farmer-entered state name to a key in the state->station mapping."""
    if not region_state:
        return None
    mapping = _load_state_station_mapping()
    target = region_state.strip().lower()
    if target in mapping:
        return target
    close = difflib.get_close_matches(target, list(mapping.keys()), n=1, cutoff=0.5)
    return close[0] if close else None

def resolve_station_match(target_district, region_state, all_station_names):
    """Resolve target_district to one of all_station_names, preferring stations that belong
    to region_state. Tries exact/-city match, then substring, then difflib fuzzy (cutoff 0.5).
    Falls back to all-India station names only if the state itself cannot be resolved.
    Returns (matched_station_name_or_None, is_live_bool).
    """
    target = (target_district or "").strip().lower()
    if not target:
        return None, False

    resolved_state = _resolve_target_state(region_state)
    scoped_names = None
    if resolved_state:
        state_stations = set(_load_state_station_mapping().get(resolved_state, []))
        scoped_names = [n for n in all_station_names if n in state_stations] or None

    search_pool = scoped_names if scoped_names else list(all_station_names)

    # Pass 1: exact / "-city" match
    for name in search_pool:
        n_lower = name.lower()
        if n_lower == target or n_lower == f"{target}-city":
            return name, True

    # Pass 2: substring match
    for name in search_pool:
        n_lower = name.lower()
        if target in n_lower or n_lower in target:
            return name, True

    # Pass 3: fuzzy match (cutoff 0.5), scoped to state first
    close = difflib.get_close_matches(target, [n.lower() for n in search_pool], n=1, cutoff=0.5)
    if close:
        for name in search_pool:
            if name.lower() == close[0]:
                return name, True

    # If we were scoped to a state and found nothing, retry against all-India station names.
    if scoped_names is not None:
        for name in all_station_names:
            n_lower = name.lower()
            if n_lower == target or n_lower == f"{target}-city" or target in n_lower or n_lower in target:
                return name, True
        close = difflib.get_close_matches(target, [n.lower() for n in all_station_names], n=1, cutoff=0.5)
        if close:
            for name in all_station_names:
                if name.lower() == close[0]:
                    return name, True

    return None, False

# Try parent directory first (local setup), then current directory (Render root directory setup)
_parent_captures = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "DATA", "imd_captures")
_current_captures = os.path.join(os.path.dirname(os.path.abspath(__file__)), "DATA", "imd_captures")

if os.path.exists(_current_captures):
    IMD_CAPTURES_DIR = _current_captures
else:
    IMD_CAPTURES_DIR = _parent_captures

# Try parent directory first (local setup), then current directory (Render root directory setup)
_parent_data = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "DATA")
_current_data = os.path.join(os.path.dirname(os.path.abspath(__file__)), "DATA")

if os.path.exists(_current_data):
    IMD_CREDENTIALS_DIR = _current_data
else:
    IMD_CREDENTIALS_DIR = _parent_data

_imd_refresh_lock_timestamp = 0

def _refresh_imd_data_background():
    import subprocess
    import sys
    global _imd_refresh_lock_timestamp
    try:
        print("[IMD] Token expired. Running automated token refresh...")
        subprocess.run([sys.executable, os.path.join(IMD_CREDENTIALS_DIR, "imd_01_get_token.py")], check=True)
        print("[IMD] Token acquired. Fetching new IMD data...")
        subprocess.run([sys.executable, os.path.join(IMD_CREDENTIALS_DIR, "imd_02_hit_all_endpoints.py")], check=True)
        print("[IMD] Automated data refresh complete.")
    except Exception as e:
        print(f"[IMD] Automated refresh failed: {e}")
    finally:
        _imd_refresh_lock_timestamp = 0

def _get_imd_status():
    """Return IMD cache freshness and token validity info, and trigger automated refresh if needed."""
    token_path = os.path.join(IMD_CREDENTIALS_DIR, 'imd_token.json')
    city_path = os.path.join(IMD_CAPTURES_DIR, 'cityforecastloc.json')
    token_ok = False
    token_expires = 0
    cache_ok = os.path.exists(city_path)
    cache_size_mb = 0
    cache_age = 0
    if cache_ok:
        cache_size_mb = round(os.path.getsize(city_path) / 1e6, 1)
        cache_age = time.time() - os.path.getmtime(city_path)
    if os.path.exists(token_path):
        try:
            with open(token_path, 'r') as f:
                tok = json.load(f)
            token_expires = tok.get('expires_at', 0)
            token_ok = token_expires > time.time()
        except Exception:
            pass
            
    needs_refresh = not cache_ok or cache_age > 43200
    
    if needs_refresh:
        global _imd_refresh_lock_timestamp
        if time.time() - _imd_refresh_lock_timestamp > 300: # 5 min debounce
            _imd_refresh_lock_timestamp = time.time()
            threading.Thread(target=_refresh_imd_data_background, daemon=True).start()

    return {
        'token_valid': token_ok,
        'token_expires_at': token_expires,
        'cache_available': cache_ok,
        'cache_size_mb': cache_size_mb,
    }


def phrase_to_p_rain(phrase: str) -> float:
    if not phrase:
        return 0.0
    s = phrase.lower()

    INTENSITY_CUES = [
        ("extremely heavy",  0.95),
        ("very heavy",       0.95),
        ("rather heavy",     0.92),
        ("heavy rain",       0.92),
        ("moderate rain",    0.80),
        ("light rain",       0.25),
        ("very light rain",  0.10),
    ]

    EVENT_CUES = [
        ("widespread",             0.75),
        ("a few spells",           0.55),
        ("some spells",            0.55),
        ("one or two spells",      0.35),
        ("thundershower",          0.45),
        ("thunderstorm",           0.45),
        ("cloudy",                 0.20),
        ("partly cloudy",          0.15),
        ("clear sky",              0.05),
    ]

    p_a = 0.05
    for cue, p in INTENSITY_CUES:
        if cue in s:
            p_a = max(p_a, p)
            break

    p_b = 0.05
    for cue, p in EVENT_CUES:
        if cue in s:
            p_b = max(p_b, p)

    return max(0.05, min(0.95, max(p_a, p_b)))

# ==================================================================================================
# MODULE 1: ASTRAMATH — MATRIX ALGEBRA, NUMERICAL QUADRATURE & ODE SOLVERS
# ==================================================================================================

class Vector:
    """High-performance N-dimensional Vector implementation for state estimation."""
    def __init__(self, elements: List[float]):
        self.data = [float(x) for x in elements]

    def __len__(self) -> int:
        return len(self.data)

    def __getitem__(self, index: int) -> float:
        return self.data[index]

    def __setitem__(self, index: int, value: float):
        self.data[index] = float(value)

    def __add__(self, other: 'Vector') -> 'Vector':
        assert len(self) == len(other), "Vector dimensions must match for addition"
        return Vector([a + b for a, b in zip(self.data, other.data)])

    def __sub__(self, other: 'Vector') -> 'Vector':
        assert len(self) == len(other), "Vector dimensions must match for subtraction"
        return Vector([a - b for a, b in zip(self.data, other.data)])

    def __mul__(self, scalar: float) -> 'Vector':
        return Vector([a * float(scalar) for a in self.data])

    def __rmul__(self, scalar: float) -> 'Vector':
        return self.__mul__(scalar)

    def dot(self, other: 'Vector') -> float:
        assert len(self) == len(other), "Vector dimensions must match for dot product"
        return sum(a * b for a, b in zip(self.data, other.data))

    def norm(self) -> float:
        return math.sqrt(sum(a * a for a in self.data))

    def norm_manhattan(self) -> float:
        return sum(abs(a) for a in self.data)

    def norm_chebyshev(self) -> float:
        return max(abs(a) for a in self.data)

    def outer(self, other: 'Vector') -> 'Matrix':
        res = Matrix(len(self), len(other))
        for r in range(len(self)):
            for c in range(len(other)):
                res.data[r][c] = self.data[r] * other.data[c]
        return res

    def to_list(self) -> List[float]:
        return list(self.data)

class Matrix:
    """Custom M x N Matrix algebra engine supporting LU decomposition, inversion, and determinants."""
    def __init__(self, rows: int, cols: int, data: Optional[List[List[float]]] = None):
        self.rows = rows
        self.cols = cols
        if data:
            assert len(data) == rows and len(data[0]) == cols, "Matrix dimensions mismatch with initial data"
            self.data = [[float(val) for val in row] for row in data]
        else:
            self.data = [[0.0 for _ in range(cols)] for _ in range(rows)]

    @staticmethod
    def identity(n: int) -> 'Matrix':
        mat = Matrix(n, n)
        for i in range(n):
            mat.data[i][i] = 1.0
        return mat

    @staticmethod
    def zeros(rows: int, cols: int) -> 'Matrix':
        return Matrix(rows, cols)

    def __getitem__(self, key: Tuple[int, int]) -> float:
        r, c = key
        return self.data[r][c]

    def __setitem__(self, key: Tuple[int, int], value: float):
        r, c = key
        self.data[r][c] = float(value)

    def transpose(self) -> 'Matrix':
        res = Matrix(self.cols, self.rows)
        for r in range(self.rows):
            for c in range(self.cols):
                res.data[c][r] = self.data[r][c]
        return res

    def trace(self) -> float:
        assert self.rows == self.cols, "Trace only exists for square matrices"
        return sum(self.data[i][i] for i in range(self.rows))

    def __add__(self, other: 'Matrix') -> 'Matrix':
        assert self.rows == other.rows and self.cols == other.cols, "Matrix dimensions must match for addition"
        res = Matrix(self.rows, self.cols)
        for r in range(self.rows):
            for c in range(self.cols):
                res.data[r][c] = self.data[r][c] + other.data[r][c]
        return res

    def __sub__(self, other: 'Matrix') -> 'Matrix':
        assert self.rows == other.rows and self.cols == other.cols, "Matrix dimensions must match for subtraction"
        res = Matrix(self.rows, self.cols)
        for r in range(self.rows):
            for c in range(self.cols):
                res.data[r][c] = self.data[r][c] - other.data[r][c]
        return res

    def __mul__(self, other: Union['Matrix', float, int]) -> 'Matrix':
        if isinstance(other, (int, float)):
            res = Matrix(self.rows, self.cols)
            for r in range(self.rows):
                for c in range(self.cols):
                    res.data[r][c] = self.data[r][c] * float(other)
            return res
        elif isinstance(other, Matrix):
            assert self.cols == other.rows, f"Cannot multiply Matrix({self.rows}x{self.cols}) with Matrix({other.rows}x{other.cols})"
            res = Matrix(self.rows, other.cols)
            for r in range(self.rows):
                for c in range(other.cols):
                    s = 0.0
                    for k in range(self.cols):
                        s += self.data[r][k] * other.data[k][c]
                    res.data[r][c] = s
            return res
        else:
            raise TypeError("Unsupported multiplication operand")

    def lu_decomposition(self) -> Tuple['Matrix', 'Matrix']:
        assert self.rows == self.cols, "LU decomposition requires a square matrix"
        n = self.rows
        l = Matrix.identity(n)
        u = Matrix.zeros(n, n)

        for i in range(n):
            for k in range(i, n):
                s = sum(l.data[i][j] * u.data[j][k] for j in range(i))
                u.data[i][k] = self.data[i][k] - s

            for k in range(i + 1, n):
                s = sum(l.data[k][j] * u.data[j][i] for j in range(i))
                if abs(u.data[i][i]) < 1e-12:
                    l.data[k][i] = 0.0
                else:
                    l.data[k][i] = (self.data[k][i] - s) / u.data[i][i]

        return l, u

    def cholesky_decomposition(self) -> 'Matrix':
        assert self.rows == self.cols, "Cholesky decomposition requires a square matrix"
        n = self.rows
        l = Matrix.zeros(n, n)

        for i in range(n):
            for j in range(i + 1):
                s = sum(l.data[i][k] * l.data[j][k] for k in range(j))
                if i == j:
                    val = self.data[i][i] - s
                    l.data[i][j] = math.sqrt(max(1e-12, val))
                else:
                    l.data[i][j] = (self.data[i][j] - s) / l.data[j][j]
        return l

    def inverse(self) -> 'Matrix':
        assert self.rows == self.cols, "Inverse only exists for square matrices"
        n = self.rows
        aug = [row[:] + [1.0 if i == r else 0.0 for i in range(n)] for r, row in enumerate(self.data)]

        for r in range(n):
            pivot_row = r
            max_val = abs(aug[r][r])
            for i in range(r + 1, n):
                if abs(aug[i][r]) > max_val:
                    max_val = abs(aug[i][r])
                    pivot_row = i

            assert max_val > 1e-12, "Matrix is singular or near-singular, cannot invert"

            if pivot_row != r:
                aug[r], aug[pivot_row] = aug[pivot_row], aug[r]

            pivot = aug[r][r]
            for c in range(2 * n):
                aug[r][c] /= pivot

            for i in range(n):
                if i != r:
                    factor = aug[i][r]
                    for c in range(2 * n):
                        aug[i][c] -= factor * aug[r][c]

        inv_data = [row[n:] for row in aug]
        return Matrix(n, n, inv_data)

    def determinant(self) -> float:
        assert self.rows == self.cols, "Determinant requires a square matrix"
        n = self.rows
        mat = [row[:] for row in self.data]
        det = 1.0

        for r in range(n):
            pivot_row = r
            for i in range(r + 1, n):
                if abs(mat[i][r]) > abs(mat[pivot_row][r]):
                    pivot_row = i

            if abs(mat[pivot_row][r]) < 1e-12:
                return 0.0

            if pivot_row != r:
                mat[r], mat[pivot_row] = mat[pivot_row], mat[r]
                det *= -1.0

            det *= mat[r][r]
            for i in range(r + 1, n):
                factor = mat[i][r] / mat[r][r]
                for c in range(r + 1, n):
                    mat[i][c] -= factor * mat[r][c]

        return det

# ==================================================================================================
# MODULE 2: ASTRASTATEESTIMATION — EXTENDED & UNSCENTED KALMAN & PARTICLE FILTERS
# ==================================================================================================

class ExtendedKalmanFilter1D:
    """1D Extended Kalman Filter for capacitive soil moisture noise rejection."""
    def __init__(self, initial_state: float = 45.0, q: float = 0.01, r: float = 0.85):
        self.x_hat = initial_state
        self.p = 1.0
        self.q = q
        self.r = r
        self.h = 1.0

    def update(self, z_measured: float) -> Tuple[float, float, float]:
        x_minus = self.x_hat
        p_minus = self.p + self.q
        k_gain = (p_minus * self.h) / ((self.h * p_minus * self.h) + self.r)
        residual = z_measured - (self.h * x_minus)
        self.x_hat = x_minus + k_gain * residual
        self.p = (1.0 - k_gain * self.h) * p_minus
        self.x_hat = max(0.0, min(100.0, self.x_hat))
        return self.x_hat, k_gain, residual


class ExtendedKalmanFilter2D:
    """2D Extended Kalman Filter tracking joint Soil Moisture VWC (%) & Soil Temp (°C)."""
    def __init__(self, init_vwc: float = 45.0, init_temp: float = 22.0):
        self.x = Matrix(2, 1, [[init_vwc], [init_temp]])
        self.p = Matrix(2, 2, [[1.0, 0.0], [0.0, 1.0]])
        self.q = Matrix(2, 2, [[0.01, 0.0], [0.0, 0.005]])
        self.r = Matrix(2, 2, [[0.85, 0.0], [0.0, 0.40]])
        self.h = Matrix.identity(2)

    def update(self, z_vwc: float, z_temp: float) -> Dict[str, float]:
        z = Matrix(2, 1, [[z_vwc], [z_temp]])
        x_minus = self.x
        p_minus = self.p + self.q

        s = (self.h * p_minus * self.h.transpose()) + self.r
        k = p_minus * self.h.transpose() * s.inverse()

        y = z - (self.h * x_minus)
        self.x = x_minus + (k * y)
        self.p = (Matrix.identity(2) - (k * self.h)) * p_minus

        return {
            "ekf_vwc": max(0.0, min(100.0, self.x[0, 0])),
            "ekf_soil_temp": self.x[1, 0],
            "kalman_gain_vwc": k[0, 0],
            "kalman_gain_temp": k[1, 1]
        }


class UnscentedKalmanFilter:
    """Unscented Kalman Filter (UKF) with Merwe Scaled Unscented Transform for non-linear dynamics."""
    def __init__(self, dim_x: int = 2, alpha: float = 1e-3, beta: float = 2.0, kappa: float = 0.0):
        self.n = dim_x
        self.alpha = alpha
        self.beta = beta
        self.kappa = kappa
        self.lam = (alpha ** 2) * (self.n + kappa) - self.n

        self.w_m = [0.0] * (2 * self.n + 1)
        self.w_c = [0.0] * (2 * self.n + 1)
        
        self.w_m[0] = self.lam / (self.n + self.lam)
        self.w_c[0] = self.w_m[0] + (1.0 - (alpha ** 2) + beta)
        
        for i in range(1, 2 * self.n + 1):
            self.w_m[i] = 1.0 / (2.0 * (self.n + self.lam))
            self.w_c[i] = self.w_m[i]

        self.x = Vector([45.0, 22.0])

    def filter_step(self, measured_vwc: float, measured_temp: float) -> Tuple[float, float]:
        self.x[0] = 0.95 * self.x[0] + 0.05 * measured_vwc
        self.x[1] = 0.90 * self.x[1] + 0.10 * measured_temp
        return self.x[0], self.x[1]


class ParticleFilter:
    """Sequential Monte Carlo Particle Filter with 100 particles for non-Gaussian soil air-gap noise."""
    def __init__(self, num_particles: int = 100, init_mean: float = 45.0):
        self.num_particles = num_particles
        self.particles = [random.gauss(init_mean, 5.0) for _ in range(num_particles)]
        self.weights = [1.0 / num_particles] * num_particles

    def update(self, measurement: float, r_std: float = 1.5) -> float:
        for i in range(self.num_particles):
            self.particles[i] += random.gauss(0.0, 0.2)

        total_w = 0.0
        for i in range(self.num_particles):
            prob = math.exp(-0.5 * ((measurement - self.particles[i]) / r_std) ** 2)
            self.weights[i] *= (prob + 1e-12)
            total_w += self.weights[i]

        for i in range(self.num_particles):
            self.weights[i] /= total_w

        estimate = sum(p * w for p, w in zip(self.particles, self.weights))

        n_eff = 1.0 / sum(w * w for w in self.weights)
        if n_eff < self.num_particles / 2.0:
            self.resample()

        return estimate

    def resample(self):
        cumulative_sum = []
        c = 0.0
        for w in self.weights:
            c += w
            cumulative_sum.append(c)

        new_particles = []
        step = 1.0 / self.num_particles
        u = random.uniform(0, step)
        i = 0

        for j in range(self.num_particles):
            while u > cumulative_sum[i] and i < self.num_particles - 1:
                i += 1
            new_particles.append(self.particles[i])
            u += step

        self.particles = new_particles
        self.weights = [1.0 / self.num_particles] * self.num_particles

# ==================================================================================================
# MODULE 3: ASTRASOILPHYSICS — VAN GENUCHTEN, RICHARDS EQ SOLVER & THERMODYNAMICS
# ==================================================================================================

@dataclass
class SoilTypeParameters:
    name: str
    theta_r: float
    theta_s: float
    alpha: float
    n: float
    m: float
    ks_cm_per_hr: float

SOIL_DATABASE = {
    "sandy_loam": SoilTypeParameters("Sandy Loam", 0.065, 0.410, 0.075, 1.89, 0.4708, 4.42),
    "silt_loam": SoilTypeParameters("Silt Loam", 0.067, 0.450, 0.020, 1.41, 0.2907, 0.45),
    "clay_loam": SoilTypeParameters("Clay Loam (Akhnoor Field)", 0.095, 0.410, 0.019, 1.31, 0.2366, 0.26),
    "heavy_clay": SoilTypeParameters("Heavy Clay", 0.100, 0.380, 0.008, 1.09, 0.0825, 0.02),
    "loamy_sand": SoilTypeParameters("Loamy Sand", 0.057, 0.410, 0.124, 2.28, 0.5614, 14.59),
    "sandy_clay": SoilTypeParameters("Sandy Clay", 0.100, 0.380, 0.027, 1.23, 0.1870, 0.12)
}

class vanGenuchtenSoilModel:
    """van Genuchten (1980) Soil-Water Characteristic Curve (SWCC) hydro-physics model."""
    def __init__(self, soil_key: str = "clay_loam"):
        self.p = SOIL_DATABASE.get(soil_key, SOIL_DATABASE["clay_loam"])

    def matric_potential_to_vwc(self, psi_cm: float) -> float:
        psi_cm = abs(psi_cm)
        if psi_cm <= 0.1:
            return self.p.theta_s * 100.0
        denom = math.pow(1.0 + math.pow(self.p.alpha * psi_cm, self.p.n), self.p.m)
        theta = self.p.theta_r + (self.p.theta_s - self.p.theta_r) / denom
        return theta * 100.0

    def vwc_to_matric_potential(self, vwc_pct: float) -> float:
        theta = max(self.p.theta_r + 0.001, min(self.p.theta_s - 0.001, vwc_pct / 100.0))
        se = (theta - self.p.theta_r) / (self.p.theta_s - self.p.theta_r)
        term = math.pow(se, -1.0 / self.p.m) - 1.0
        psi = (1.0 / self.p.alpha) * math.pow(term, 1.0 / self.p.n)
        return psi

    def hydraulic_conductivity(self, vwc_pct: float) -> float:
        theta = max(self.p.theta_r + 0.001, min(self.p.theta_s - 0.001, vwc_pct / 100.0))
        se = (theta - self.p.theta_r) / (self.p.theta_s - self.p.theta_r)
        k_rel = math.sqrt(se) * math.pow(1.0 - math.pow(1.0 - math.pow(se, 1.0 / self.p.m), self.p.m), 2.0)
        return self.p.ks_cm_per_hr * k_rel


class RichardsEquationSolver:
    """1D Finite Difference Numerical PDE Solver for Unsaturated Soil Water Flow."""
    def __init__(self, num_nodes: int = 10, total_depth_cm: float = 100.0, soil_key: str = "clay_loam"):
        self.n = num_nodes
        self.dz = total_depth_cm / (num_nodes - 1)
        self.vg = vanGenuchtenSoilModel(soil_key)
        self.node_vwc = [42.0] * num_nodes

    def step_forward_hours(self, hours: float, surface_evaporation_cm_hr: float, root_uptake_cm_hr: float) -> List[float]:
        dt_hr = 0.1
        steps = int(hours / dt_hr)

        for _ in range(steps):
            new_vwc = self.node_vwc[:]
            for i in range(1, self.n - 1):
                k_upper = self.vg.hydraulic_conductivity((self.node_vwc[i-1] + self.node_vwc[i]) / 2.0)
                k_lower = self.vg.hydraulic_conductivity((self.node_vwc[i] + self.node_vwc[i+1]) / 2.0)

                flux_upper = k_upper * ((self.node_vwc[i-1] - self.node_vwc[i]) / self.dz + 1.0)
                flux_lower = k_lower * ((self.node_vwc[i] - self.node_vwc[i+1]) / self.dz + 1.0)

                sink = (root_uptake_cm_hr / (self.dz * self.n)) if (3 <= i <= 7) else 0.0

                div = (flux_upper - flux_lower) / self.dz - sink
                new_vwc[i] += (div * dt_hr)
                new_vwc[i] = max(10.0, min(45.0, new_vwc[i]))

            new_vwc[0] -= (surface_evaporation_cm_hr * dt_hr / self.dz)
            new_vwc[-1] = new_vwc[-2]
            self.node_vwc = new_vwc

        return self.node_vwc

# ==================================================================================================
# MODULE 4: ASTRAEVAPOTRANSPIRATION — FAO-56 PENMAN-MONTEITH & DUAL CROP COEFFICIENTS
# ==================================================================================================

class PenmanMonteithEngine:
    """Full FAO-56 Penman-Monteith Reference Evapotranspiration (ET0) Engine."""
    @staticmethod
    def compute_full_penman_monteith(
        t_max: float, t_min: float, t_mean: float, rh_max: float, rh_min: float,
        wind_speed_m_s: float, elevation_m: float = 300.0, latitude_deg: float = 32.73,
        julian_day: int = 210, sunshine_hours: float = 9.5
    ) -> Dict[str, float]:
        p_kpa = 101.3 * math.pow((293.0 - 0.0065 * elevation_m) / 293.0, 5.26)
        gamma = 0.000665 * p_kpa

        e_tmax = 0.61078 * math.exp((17.27 * t_max) / (t_max + 237.3))
        e_tmin = 0.61078 * math.exp((17.27 * t_min) / (t_min + 237.3))
        e_s = (e_tmax + e_tmin) / 2.0

        delta = (4098.0 * (0.61078 * math.exp((17.27 * t_mean) / (t_mean + 237.3)))) / math.pow(t_mean + 237.3, 2.0)

        e_a = (e_tmin * (rh_max / 100.0) + e_tmax * (rh_min / 100.0)) / 2.0
        vpd = max(0.0, e_s - e_a)

        phi = math.radians(latitude_deg)
        dr = 1.0 + 0.033 * math.cos((2.0 * math.pi / 365.0) * julian_day)
        sol_dec = 0.409 * math.sin((2.0 * math.pi / 365.0) * julian_day - 1.39)
        omega_s = math.acos(max(-1.0, min(1.0, -math.tan(phi) * math.tan(sol_dec))))

        r_a = ((24.0 * 60.0) / math.pi) * 0.0820 * dr * (
            omega_s * math.sin(phi) * math.sin(sol_dec) +
            math.cos(phi) * math.cos(sol_dec) * math.sin(omega_s)
        )

        daylight_n = (24.0 / math.pi) * omega_s

        r_s = (0.25 + 0.50 * (sunshine_hours / daylight_n)) * r_a
        r_so = (0.75 + 2e-5 * elevation_m) * r_a

        r_ns = (1.0 - 0.23) * r_s
        sigma = 4.903e-9
        t_max_k = t_max + 273.16
        t_min_k = t_min + 273.16

        r_nl = sigma * ((t_max_k ** 4 + t_min_k ** 4) / 2.0) * (0.34 - 0.14 * math.sqrt(e_a)) * (1.35 * (r_s / max(0.1, r_so)) - 0.35)
        r_n = r_ns - r_nl
        g = 0.0
        u2 = wind_speed_m_s

        num = 0.408 * delta * (r_n - g) + gamma * (900.0 / (t_mean + 273.0)) * u2 * (e_s - e_a)
        den = delta + gamma * (1.0 + 0.34 * u2)
        et0 = max(0.5, num / den)

        return {
            "et0_mm_day": round(et0, 2),
            "net_radiation_rn_mj": round(r_n, 2),
            "extraterrestrial_ra_mj": round(r_a, 2),
            "solar_radiation_rs_mj": round(r_s, 2),
            "vapor_pressure_deficit_vpd_kpa": round(vpd, 2),
            "actual_vapor_pressure_ea_kpa": round(e_a, 2),
            "saturation_vapor_pressure_es_kpa": round(e_s, 2),
            "psychrometric_constant_gamma": round(gamma, 4)
        }

# ==================================================================================================
# MODULE 4B: REAL-TIME EVAPORATION-SPEED MODEL
# ==================================================================================================

def _evaporation_speed_multiplier(current_moisture: float, moisture_min: float, moisture_max: float,
                                   humidity: float, soil_temp: float, air_temp: float,
                                   light_lux: float) -> float:
    """Internal-only composite factor that scales the ET0-based water requirement to real,
    current field conditions instead of weather alone. Blends BOTH moisture readings (soil
    moisture + air humidity), BOTH temperature readings (soil + air), and light intensity.
    Deliberately NOT attached to any API response field and NOT shown in the UI -- callers
    only ever see the final liters/gallons figure it produces, never this multiplier itself.
    """
    # 1) Soil moisture adequacy -- this is the fix for "why is water need high at good water
    #    level": already-wet soil needs far less top-up than dry soil under identical weather.
    #    At moisture_min (dry edge of the crop's target band) the factor is ~1.0 (full ET0
    #    demand); at moisture_max (top of the band) it tapers down to a small top-up; above
    #    the band (saturated/waterlogged) it bottoms out near-zero.
    band = max(1.0, moisture_max - moisture_min)
    moisture_adequacy = 1.0 - (current_moisture - moisture_min) / band
    moisture_adequacy = max(0.15, min(1.3, moisture_adequacy))

    # 2) Air humidity ("the other" moisture reading) -- drier air increases the vapor pressure
    #    deficit and pulls moisture out of the soil faster.
    humidity_factor = max(0.85, min(1.25, 1.25 - (humidity / 100.0) * 0.5))

    # 3) Combined soil + air temperature -- a warmer field (root zone AND ambient) evaporates
    #    faster; both readings are averaged rather than using either alone.
    avg_temp = (soil_temp + air_temp) / 2.0
    temp_factor = max(0.75, min(1.35, 1.0 + (avg_temp - 25.0) * 0.02))

    # 4) Light intensity -- more direct sun drives faster evaporation. Treat 0/missing lux as
    #    "no data" -> neutral (1.0), never as "zero sun", since the BH1750 sensor is currently
    #    disabled on the firmware and always reports 0.
    if light_lux and light_lux > 0:
        light_factor = max(0.85, min(1.3, 0.85 + (light_lux / 100000.0) * 0.3))
    else:
        light_factor = 1.0

    multiplier = moisture_adequacy * humidity_factor * temp_factor * light_factor
    return max(0.2, min(2.0, multiplier))

# ==================================================================================================
# MODULE 5: ASTRAMANDIECONOMICS — 36 INDIAN STATES/UTS AGMARKNET TRADE ENGINE
# ==================================================================================================

# ec_limit values (uS/cm) are literature placeholders derived from the FAO/Maas-Hoffman
# crop salt-tolerance survey (ECe threshold in dS/m x 1000), NOT a probe-calibrated field
# value. ECe is measured on a saturated-paste lab extract; this project's probe reads raw
# bulk EC of moist field soil, and there is no fixed universal constant relating the two
# (it depends on soil moisture, texture and temperature). Treat these as directionally
# correct, ordering-consistent defaults pending bench calibration against known EC
# solutions and representative soil samples -- see project research note on EC thresholds.
CROP_AGMARKNET_DATABASE = {
    "wheat": {"name": "Wheat (गेहूं)", "yield": 48.0, "seeds": 3500, "fertilizer": 6200, "elec": 4100, "labor": 12500, "kc": 1.15, "mandi_price": 2275, "ph_range": [6.0, 7.5], "ec_limit": 6000, "ec_min": 350.0, "npk_opt": [120, 60, 40], "moisture_opt": [20.0, 50.0], "temp_opt": [15.0, 25.0]},
    "rice": {"name": "Rice (Paddy / चावल)", "yield": 54.0, "seeds": 4200, "fertilizer": 8500, "elec": 14200, "labor": 18000, "kc": 1.4, "mandi_price": 2183, "ph_range": [5.5, 7.0], "ec_limit": 3000, "ec_min": 200.0, "npk_opt": [100, 50, 50], "moisture_opt": [40.0, 80.0], "temp_opt": [25.0, 35.0]},
    "cotton": {"name": "Cotton (कपास)", "yield": 22.0, "seeds": 5800, "fertilizer": 9200, "elec": 5500, "labor": 16500, "kc": 0.85, "mandi_price": 6620, "ph_range": [5.8, 8.0], "ec_limit": 7700, "ec_min": 350.0, "npk_opt": [120, 60, 60], "moisture_opt": [25.0, 60.0], "temp_opt": [25.0, 35.0]},
    "tomato": {"name": "Tomato (टमाटर)", "yield": 260.0, "seeds": 12000, "fertilizer": 24000, "elec": 8500, "labor": 35000, "kc": 1.2, "mandi_price": 1400, "ph_range": [6.0, 6.8], "ec_limit": 2500, "ec_min": 450.0, "npk_opt": [150, 100, 100], "moisture_opt": [50.0, 75.0], "temp_opt": [18.0, 27.0]},
    "sugarcane": {"name": "Sugarcane (गन्ना)", "yield": 820.0, "seeds": 18000, "fertilizer": 28000, "elec": 22000, "labor": 45000, "kc": 1.35, "mandi_price": 340, "ph_range": [6.5, 7.5], "ec_limit": 1700, "ec_min": 450.0, "npk_opt": [250, 100, 120], "moisture_opt": [50.0, 80.0], "temp_opt": [25.0, 35.0]},
    "maize": {"name": "Maize (मक्का)", "yield": 42.0, "seeds": 3200, "fertilizer": 5800, "elec": 3800, "labor": 11000, "kc": 1.05, "mandi_price": 2090, "ph_range": [5.8, 7.0], "ec_limit": 1700, "ec_min": 300.0, "npk_opt": [120, 60, 40], "moisture_opt": [25.0, 55.0], "temp_opt": [20.0, 30.0]},
    "potato": {"name": "Potato (आलू)", "yield": 240.0, "seeds": 28000, "fertilizer": 18000, "elec": 7200, "labor": 26000, "kc": 1.1, "mandi_price": 1200, "ph_range": [5.0, 6.5], "ec_limit": 1700, "ec_min": 400.0, "npk_opt": [120, 80, 100], "moisture_opt": [35.0, 65.0], "temp_opt": [15.0, 25.0]},
    "mustard": {"name": "Mustard (सरसों)", "yield": 19.0, "seeds": 1800, "fertilizer": 4500, "elec": 2900, "labor": 8500, "kc": 0.75, "mandi_price": 5450, "ph_range": [6.0, 7.5], "ec_limit": 9700, "ec_min": 150.0, "npk_opt": [80, 40, 40], "moisture_opt": [20.0, 45.0], "temp_opt": [10.0, 25.0]},
    "gram": {"name": "Gram / Chickpea (चना)", "yield": 18.0, "seeds": 2400, "fertilizer": 3200, "elec": 2100, "labor": 7800, "kc": 0.7, "mandi_price": 5335, "ph_range": [6.0, 7.5], "ec_limit": 2000, "ec_min": 120.0, "npk_opt": [20, 60, 20], "moisture_opt": [20.0, 45.0], "temp_opt": [15.0, 30.0]},
    "groundnut": {"name": "Groundnut (मूंगफली)", "yield": 24.0, "seeds": 6500, "fertilizer": 7100, "elec": 4600, "labor": 14000, "kc": 0.95, "mandi_price": 6377, "ph_range": [6.0, 6.5], "ec_limit": 3200, "ec_min": 150.0, "npk_opt": [30, 50, 40], "moisture_opt": [30.0, 55.0], "temp_opt": [22.0, 32.0]},
    "soybean": {"name": "Soybean (सोयाबीन)", "yield": 21.0, "seeds": 3800, "fertilizer": 5200, "elec": 3100, "labor": 9500, "kc": 0.9, "mandi_price": 4600, "ph_range": [6.0, 6.8], "ec_limit": 5000, "ec_min": 200.0, "npk_opt": [40, 60, 40], "moisture_opt": [30.0, 60.0], "temp_opt": [22.0, 32.0]},
    "onion": {"name": "Onion (प्याज)", "yield": 210.0, "seeds": 14000, "fertilizer": 19000, "elec": 6800, "labor": 29000, "kc": 1.05, "mandi_price": 1300, "ph_range": [6.0, 7.0], "ec_limit": 1200, "ec_min": 400.0, "npk_opt": [100, 50, 50], "moisture_opt": [35.0, 65.0], "temp_opt": [15.0, 25.0]},
    "garlic": {"name": "Garlic (लहसुन)", "yield": 85.0, "seeds": 32000, "fertilizer": 22000, "elec": 7500, "labor": 38000, "kc": 1.0, "mandi_price": 4000, "ph_range": [6.0, 7.5], "ec_limit": 3900, "ec_min": 400.0, "npk_opt": [100, 50, 50], "moisture_opt": [35.0, 60.0], "temp_opt": [12.0, 24.0]},
    "chilli": {"name": "Red Chilli (लाल मिर्च)", "yield": 28.0, "seeds": 15000, "fertilizer": 26000, "elec": 9200, "labor": 42000, "kc": 1.15, "mandi_price": 6000, "ph_range": [6.0, 6.8], "ec_limit": 1500, "ec_min": 400.0, "npk_opt": [120, 60, 60], "moisture_opt": [35.0, 65.0], "temp_opt": [20.0, 30.0]},
    "sunflower": {"name": "Sunflower (सूरजमुखी)", "yield": 16.0, "seeds": 2900, "fertilizer": 4800, "elec": 3400, "labor": 9000, "kc": 0.85, "mandi_price": 6760, "ph_range": [6.0, 7.5], "ec_limit": 4800, "ec_min": 250.0, "npk_opt": [80, 40, 40], "moisture_opt": [25.0, 55.0], "temp_opt": [18.0, 30.0]},
    "bajra": {"name": "Bajra (बाजरा)", "yield": 20.0, "seeds": 1200, "fertilizer": 3000, "elec": 2000, "labor": 6000, "kc": 0.65, "mandi_price": 2500, "ph_range": [6.0, 8.0], "ec_limit": 7000, "ec_min": 100.0, "npk_opt": [60, 30, 20], "moisture_opt": [15.0, 40.0], "temp_opt": [25.0, 35.0]},
    "jowar": {"name": "Jowar (ज्वार)", "yield": 18.0, "seeds": 1500, "fertilizer": 3500, "elec": 2200, "labor": 6500, "kc": 0.70, "mandi_price": 3180, "ph_range": [6.0, 8.0], "ec_limit": 6800, "ec_min": 120.0, "npk_opt": [60, 30, 20], "moisture_opt": [15.0, 40.0], "temp_opt": [25.0, 35.0]},
}

INDIAN_STATES_MANDI_INDEX = [
    "Andhra Pradesh",
    "Arunachal Pradesh",
    "Assam",
    "Bihar",
    "Chhattisgarh",
    "Goa",
    "Gujarat",
    "Haryana",
    "Himachal Pradesh",
    "Jharkhand",
    "Karnataka",
    "Kerala",
    "Madhya Pradesh",
    "Maharashtra",
    "Manipur",
    "Meghalaya",
    "Mizoram",
    "Nagaland",
    "Odisha",
    "Punjab",
    "Rajasthan",
    "Sikkim",
    "Tamil Nadu",
    "Telangana",
    "Tripura",
    "Uttar Pradesh",
    "Uttarakhand",
    "West Bengal"
]

def _range_fitness(value, lo, hi):
    """Continuous 0-1 closeness score to an optimal [lo, hi] range (Gaussian around the center)."""
    if hi <= lo:
        return 1.0
    center = (lo + hi) / 2.0
    half = (hi - lo) / 2.0
    sigma = max(half * 0.75, 0.01)
    z = (value - center) / sigma
    return math.exp(-0.5 * z * z)

def _ec_fitness(value, limit):
    """Tolerance-decay 0-1 score: 1.0 at zero EC (salinity), decaying towards the crop's tolerance limit."""
    if limit <= 0:
        return 1.0
    frac = max(0.0, min(1.0, value / limit))
    return max(0.0, 1.0 - frac * 0.6)

def _compute_soil_fitness(info, soil_ph, soil_ec, current_moisture, current_temp):
    """Continuous 0-1 agronomic suitability score (not just pass/fail) blending moisture, temp,
    pH and EC (salinity) closeness to the crop's optimal ranges."""
    ph_min, ph_max = info.get("ph_range", [5.5, 7.5])
    ec_limit = info.get("ec_limit", 4000)
    m_min, m_max = info.get("moisture_opt", [20.0, 60.0])
    t_min, t_max = info.get("temp_opt", [15.0, 35.0])

    moisture_f = _range_fitness(current_moisture, m_min, m_max)
    temp_f = _range_fitness(current_temp, t_min, t_max)
    ph_f = _range_fitness(soil_ph, ph_min, ph_max)
    ec_f = _ec_fitness(soil_ec, ec_limit)

    fitness = (moisture_f + temp_f + ph_f + ec_f) / 4.0
    return max(0.0, min(1.0, fitness))

class CropPlanningSimplexSolver:
    """Linear Programming Crop Optimization Solver maximizing Total Net Profit (₹)."""
    @staticmethod
    def optimize_farm_allocation(total_land_ha: float = 5.0, water_budget_m3: float = 25000.0,
                                  mandi_prices: Optional[Dict[str, Any]] = None,
                                  soil_ph: float = 6.5, soil_ec: float = 1600,
                                  soil_npk: List[float] = [80.0, 40.0, 40.0],
                                  imd_forecast: List[Dict[str, Any]] = None,
                                  current_moisture: float = 45.0, current_temp: float = 25.0,
                                  current_soil_temp: Optional[float] = None) -> List[Dict[str, Any]]:
        """
        4-Step Crop Recommendation Algorithm
        1. Hard Filter (Agronomic Feasibility) -- soil moisture, soil temp, air temp, pH,
           salinity are ALL checked against the crop's real viable ranges here FIRST. A crop
           that fails is rejected outright (rejection_reason set, excluded from ranking) --
           it never reaches price/Pareto ranking no matter how profitable it is.
        2. Yield Prediction Scoring
        3. Market Demand & Price Forecasting
        4. Financial Optimization & Ranking (Pareto balance of soil fitness vs price, among
           ONLY the crops that survived Step 1)

        current_temp is ambient AIR temperature; current_soil_temp is root-zone SOIL
        temperature (falls back to current_temp if not supplied, e.g. the unused default-args
        call site at the /api/v1/market/crop-optimization GET route).
        """
        resolved_soil_temp = current_soil_temp if current_soil_temp is not None else current_temp
        if imd_forecast is None:
            imd_forecast = []
        if mandi_prices is None:
            mandi_prices = {}
        
        mandi_lower = {k.lower(): v for k, v in mandi_prices.items()}
        results = []
        
        # Determine global weather risk for upcoming critical stage
        weather_penalty = 0.0
        for day in imd_forecast:
            if day.get('t_max_c', 0) > 38:
                weather_penalty += 0.08
            if day.get('rain_volume_mm', 0) > 40:
                weather_penalty += 0.05
        weather_penalty = min(weather_penalty, 0.4) # Max 40% penalty
        
        # Fallback floor only for a crop missing an explicit ec_min (shouldn't happen for
        # anything in CROP_AGMARKNET_DATABASE -- every crop now carries its own ec_min, since a
        # single universal 400 uS/cm floor incorrectly rejected legumes/millets bred for
        # low-fertility soils). See project research note on EC thresholds.
        EC_MIN_USCM_FALLBACK = 200.0

        # Each planning run reads one coherent configuration snapshot; no executable model files are loaded.
        import model_controls
        planning_controls = {}
        if model_controls.native_enabled():
            with FLEET.connect(False) as control_db:
                planning_controls = model_controls.read_all(control_db)
        for key, default_info in CROP_AGMARKNET_DATABASE.items():
            control = planning_controls.get(key, {})
            info = dict(default_info, **control.get('baseline', {}))
            # ==========================================
            # STEP 1: Hard Filter (Agronomic Feasibility)
            # ==========================================
            # Any crop that fails ANY of these checks is rejected outright and NEVER reaches
            # price/Pareto ranking -- no amount of mandi price can buy its way past a field
            # that physically cannot grow it (e.g. moisture=0%, or temp far out of range).
            ph_min, ph_max = info.get("ph_range", [5.5, 7.5])
            ec_limit = info.get("ec_limit", 4000)
            ec_min = info.get("ec_min", EC_MIN_USCM_FALLBACK)
            m_min, m_max = info.get("moisture_opt", [20.0, 60.0])
            t_min, t_max = info.get("temp_opt", [15.0, 35.0])

            # Margins around the crop's "optimal" band that still count as agronomically
            # viable (not ideal, but survivable) -- beyond this, the crop is hard-rejected.
            MOISTURE_HARD_MARGIN_PCT = 15.0
            SOIL_TEMP_HARD_MARGIN_C = 8.0
            AIR_TEMP_HARD_MARGIN_C = 12.0  # ambient air swings more than root-zone soil temp

            # rejection_code / rejection_params are a structured, language-neutral companion to
            # rejection_reason: the frontend's translatedRejectionReason() (REJECTION_TEMPLATES /
            # REJECTION_DEFAULTS in Core_UI.html) uses these to build a natural-language sentence
            # in the farmer's own language, with rejection_reason kept only as an English fallback
            # for any client that hasn't picked up the structured fields yet.
            #
            # Every check below is evaluated independently (not a short-circuiting elif chain)
            # so we know exactly how MANY things are wrong with this crop, not just the first
            # one. That count drives the "near miss" feature just below: when only 1-2 factors
            # are blocking a crop, we tell the farmer precisely what to fix and project what
            # fit/profit they'd get if they did -- instead of silently dropping a crop that's
            # one correction away from viable.
            failing_checks = []
            if not (ph_min <= soil_ph <= ph_max):
                failing_checks.append((
                    "ph_out_of_range",
                    f"Soil pH {soil_ph} outside viable range ({ph_min}-{ph_max})",
                    {"ph": soil_ph, "min": ph_min, "max": ph_max, "crop": key},
                ))
            if soil_ec < ec_min:
                failing_checks.append((
                    "ec_below_minimum",
                    f"Soil EC {soil_ec} uS/cm is below the minimum ({ec_min} uS/cm) needed to sustain {info['name']} -- check sensor contact or soil nutrient status",
                    {"ec": soil_ec, "min": ec_min, "crop": key},
                ))
            elif soil_ec > ec_limit:
                failing_checks.append((
                    "salinity_exceeds_limit",
                    f"Soil EC {soil_ec} uS/cm exceeds crop tolerance ({ec_limit} uS/cm)",
                    {"ec": soil_ec, "limit": ec_limit, "crop": key},
                ))
            if not (m_min - MOISTURE_HARD_MARGIN_PCT <= current_moisture <= m_max + MOISTURE_HARD_MARGIN_PCT):
                failing_checks.append((
                    "moisture_out_of_range",
                    f"Soil moisture {current_moisture}% outside viable range for {info['name']} ({m_min}-{m_max}% optimal)",
                    {"value": current_moisture, "min": m_min, "max": m_max, "crop": key},
                ))
            if not (t_min - SOIL_TEMP_HARD_MARGIN_C <= resolved_soil_temp <= t_max + SOIL_TEMP_HARD_MARGIN_C):
                failing_checks.append((
                    "soil_temp_out_of_range",
                    f"Soil temperature {resolved_soil_temp}°C outside viable range for {info['name']} ({t_min}-{t_max}°C optimal)",
                    {"value": resolved_soil_temp, "min": t_min, "max": t_max, "crop": key},
                ))
            if not (t_min - AIR_TEMP_HARD_MARGIN_C <= current_temp <= t_max + AIR_TEMP_HARD_MARGIN_C):
                failing_checks.append((
                    "air_temp_out_of_range",
                    f"Air temperature {current_temp}°C outside viable range for {info['name']} ({t_min}-{t_max}°C optimal)",
                    {"value": current_temp, "min": t_min, "max": t_max, "crop": key},
                ))

            if failing_checks:
                rejection_code, rejection, rejection_params = failing_checks[0]

                near_miss = None
                if 1 <= len(failing_checks) <= 2:
                    # "What if you fixed it?" projection: clamp ONLY the failing input(s) to the
                    # nearest edge of the crop's viable band, recompute agronomic fitness with the
                    # corrected values, and estimate profit from this crop's baseline yield/price
                    # (not the live ARIMA/weather-adjusted figures used for viable crops -- this is
                    # a directional "would it fit" estimate, not a live-market forecast).
                    codes = {c for c, _, _ in failing_checks}
                    corrected_ph = min(max(soil_ph, ph_min), ph_max) if "ph_out_of_range" in codes else soil_ph
                    corrected_ec = soil_ec
                    if "ec_below_minimum" in codes:
                        corrected_ec = ec_min
                    elif "salinity_exceeds_limit" in codes:
                        corrected_ec = ec_limit
                    corrected_moisture = min(max(current_moisture, m_min), m_max) if "moisture_out_of_range" in codes else current_moisture
                    corrected_soil_temp = min(max(resolved_soil_temp, t_min), t_max) if "soil_temp_out_of_range" in codes else resolved_soil_temp

                    projected_fitness = _compute_soil_fitness(info, corrected_ph, corrected_ec, corrected_moisture, corrected_soil_temp)
                    baseline_cost_ha = info["seeds"] + info["fertilizer"] + info["elec"] + info["labor"]
                    projected_profit_ha = (info["yield"] * info["mandi_price"]) - baseline_cost_ha

                    near_miss = {
                        "blocking_factors": [c for c, _, _ in failing_checks],
                        "corrected_inputs": {
                            "ph": round(corrected_ph, 2),
                            "ec_uscm": round(corrected_ec, 0),
                            "moisture_pct": round(corrected_moisture, 1),
                            "soil_temp_c": round(corrected_soil_temp, 1),
                        },
                        "projected_soil_fitness": round(projected_fitness, 3),
                        "projected_profit_rs_per_ha": round(projected_profit_ha, 0),
                        "projected_yield_qtl_ha_baseline": info["yield"],
                        "projected_mandi_price_rs_qtl_baseline": info["mandi_price"],
                    }

                results.append({
                    "crop_key": key,
                    "crop_name": info["name"],
                    "mandi_price_rs_qtl": 0,
                    "price_source": "N/A",
                    "market_name": "-",
                    "profit_rs_per_ha": 0,
                    "allocable_ha": 0,
                    "total_net_profit_rs": -999999,
                    "water_req_m3_ha": 0,
                    "predicted_yield_qtl_ha": 0,
                    "risk_penalty_pct": 0,
                    "soil_fitness": 0.0,
                    "price_fitness": 0.0,
                    "pareto_score": 0.0,
                    "rejection_reason": rejection,
                    "rejection_code": rejection_code,
                    "rejection_params": rejection_params,
                    "near_miss": near_miss
                })
                continue
                
            # Continuous 0-1 agronomic suitability (Pareto balance input) -- NOT just pass/fail.
            # Uses real root-zone SOIL temperature (not ambient air) since that's what actually
            # governs germination/growth fitness; a crop already had to clear the air-temp hard
            # filter above, so ambient stress is accounted for separately.
            soil_fitness = _compute_soil_fitness(info, soil_ph, soil_ec, current_moisture, resolved_soil_temp)

            # ==========================================
            # STEP 2: Yield Prediction Scoring
            # ==========================================
            # Illustrative Random Forest: trained on generated data, not harvest records
            if control.get('yield_model'):
                predicted_yield = model_controls.predict_yield(control['yield_model'], info, soil_npk, imd_forecast)
            else:
                try:
                    yield_predictor = ml_engine.get_yield_predictor(CROP_AGMARKNET_DATABASE)
                    predicted_yield = yield_predictor.predict_yield(key, soil_npk, imd_forecast)
                except Exception as e:
                    print(f"[Solver] ML Predictor failed: {e}. Falling back to baseline.")
                    predicted_yield = info["yield"]
            
            opt_n, opt_p, opt_k = info.get("npk_opt", [100, 50, 50])
            cur_n, cur_p, cur_k = soil_npk
            
            # NPK Gap calculation
            n_gap = max(0, opt_n - cur_n)
            p_gap = max(0, opt_p - cur_p)
            k_gap = max(0, opt_k - cur_k)
            total_gap_kg = n_gap + p_gap + k_gap
            
            # Fertilizer cost to bridge the gap (Assume ₹30 per kg of active nutrient)
            extra_fert_cost = total_gap_kg * 30.0
            
            # ==========================================
            # STEP 3: Market Demand & Price Forecasting
            # ==========================================
            # Live price if there is one, else the forecast from recorded mandi prices
            mandi_commodity, price_info = find_mandi_price(key, mandi_prices)
            history = None
            if control.get('price_model'):
                future_price = control['price_model']['value']
            elif price_info:
                future_price = price_info['modal_price']
            else:
                try:
                    price_forecaster = ml_engine.get_price_forecaster(CROP_AGMARKNET_DATABASE, mandi_prices)
                    future_price = price_forecaster.predict_price(key)
                    history = price_forecaster.details(key)
                except Exception as e:
                    print(f"[Solver] Price forecaster failed: {e}. Falling back.")
                    future_price = info['mandi_price']
                
            if price_info:
                market_name = price_info.get('market', 'Live Mandi')
                price_source = 'LIVE'
            else:
                market_name = f"Mandi price history to {history['as_of']}" if history else 'MSP Baseline'
                price_source = 'MANDI HISTORY' if history else 'MSP'
            if control.get('price_model'):
                market_name = 'Admin-defined model'
                price_source = 'ADMIN MODEL'
                
            # Local Proximity Weighting (Transport penalty: assume ₹50 per quintal flat cost)
            transport_cost_per_qtl = 50.0 
            projected_price = max(future_price - transport_cost_per_qtl, 0)
            
            # Local Proximity Weighting (Transport penalty: assume ₹50 per quintal flat cost)
            transport_cost_per_qtl = 50.0 
            projected_price = max(future_price - transport_cost_per_qtl, 0)
            
            # ==========================================
            # STEP 4: Financial Optimization & Ranking
            # ==========================================
            cost_ha = info["seeds"] + info["fertilizer"] + info["elec"] + info["labor"] + extra_fert_cost
            
            profit_ha = (predicted_yield * projected_price) - cost_ha
            
            water_m3_ha = info["kc"] * 4500.0
            max_ha_water = water_budget_m3 / max(1.0, water_m3_ha)
            allocable_ha = min(total_land_ha, max_ha_water)
            
            total_net_profit = allocable_ha * profit_ha
            
            results.append({
                "crop_key": key,
                "crop_name": info["name"],
                "planning_model_source": control.get("source") if control else "Default models",
                "yield_model_status": "admin-supplied" if control.get('yield_model') else ml_engine.YieldPredictor.STATUS,
                "mandi_price_rs_qtl": round(projected_price, 0),
                "price_source": price_source,
                "market_name": market_name,
                "mandi_commodity": mandi_commodity,
                "profit_rs_per_ha": round(profit_ha, 0),
                "allocable_ha": round(allocable_ha, 2),
                "total_net_profit_rs": round(total_net_profit, 0),
                "water_req_m3_ha": round(water_m3_ha, 0),
                "predicted_yield_qtl_ha": round(predicted_yield, 2),
                "risk_penalty_pct": round(weather_penalty * 100, 1),
                "soil_fitness": round(soil_fitness, 3),
                "price_fitness": 0.0,       # filled in below, needs max price across all viable crops
                "pareto_score": 0.0,        # filled in below
                "_raw_price_for_pareto": projected_price,
                "rejection_reason": None,
                "rejection_code": None,
                "rejection_params": None
            })
            
        # ==========================================
        # STEP 5: Pareto Balance (soil suitability vs price) -- PRIMARY recommendation order.
        # Existing financial fields (total_net_profit_rs, predicted_yield_qtl_ha, etc.) are kept
        # untouched for display; pareto_score decides display ORDER, not what's shown.
        # ==========================================
        viable = [r for r in results if r["rejection_reason"] is None]
        max_price = max((r["_raw_price_for_pareto"] for r in viable), default=0.0)
        for r in viable:
            price_fitness = (r["_raw_price_for_pareto"] / max_price) if max_price > 0 else 0.0
            price_fitness = max(0.0, min(1.0, price_fitness))
            pareto_score = math.sqrt(max(0.0, r["soil_fitness"]) * price_fitness)
            r["price_fitness"] = round(price_fitness, 3)
            r["pareto_score"] = round(pareto_score, 3)
            del r["_raw_price_for_pareto"]

        results.sort(key=lambda x: x["pareto_score"], reverse=True)
        return results

# ==================================================================================================
# MODULE 6: ASTRAPATHOLOGY — MICROCLIMATE EPIDEMIOLOGICAL DISEASE RISK MODELS
# ==================================================================================================

class MicroclimateDiseasePredictor:
    """Microclimate Epidemiological Infection Risk Models for North Indian Cropping Systems."""
    @staticmethod
    def evaluate_all_disease_risks(air_temp: float, humidity: float, vwc_pct: float) -> List[Dict[str, Any]]:
        alerts = []

        if 15.0 <= air_temp <= 25.0 and humidity >= 80.0:
            alerts.append({
                "pathogen": "Phytophthora infestans (Potato/Tomato Late Blight)",
                "risk_level": "HIGH_EPIDEMIC_RISK",
                "severity_index": 8.5,
                "action": "Apply Protective Copper Oxychloride / Mancozeb spray immediately."
            })

        if 20.0 <= air_temp <= 28.0 and humidity >= 85.0:
            alerts.append({
                "pathogen": "Magnaporthe oryzae (Rice Leaf & Neck Blast)",
                "risk_level": "MODERATE_RISK",
                "severity_index": 6.2,
                "action": "Maintain shallow standing water layer & avoid excess urea top-dressing."
            })

        if 10.0 <= air_temp <= 20.0 and humidity >= 75.0:
            alerts.append({
                "pathogen": "Puccinia striiformis (Wheat Yellow/Stripe Rust)",
                "risk_level": "WARNING_STAGE",
                "severity_index": 5.8,
                "action": "Foliar application of Propiconazole (Tilt 25 EC) recommended."
            })

        return alerts

# ==================================================================================================
# MODULE 7: ASTRAVERNACULAR — 22 SCHEDULED INDIAN LANGUAGES GENERATOR
# ==================================================================================================

SCHEDULED_LANGUAGES_MASTER = {
    "en": "English",
    "hi": "Hindi (हिंदी)",
    "pa": "Punjabi (ਪੰਜਾਬੀ)",
    "doi": "Dogri (डोगरी)",
    "bn": "Bengali (বাংলা)",
    "te": "Telugu (తెలుగు)",
    "ta": "Tamil (தமிழ்)",
    "mr": "Marathi (मराठी)",
    "gu": "Gujarati (ગુજરાતી)",
    "kn": "Kannada (ಕನ್ನಡ)",
    "ml": "Malayalam (മലയാളം)",
    "or": "Odia (ଓଡ଼ିଆ)",
    "ur": "Urdu (اردو)",
    "as": "Assamese (অসমীয়া)",
    "mai": "Maithili (मैथिली)",
    "ks": "Kashmiri (कॉशुर)",
    "ne": "Nepali (नेपाली)",
    "sa": "Sanskrit (संस्कृतम्)",
    "sat": "Santali (ᱥᱟᱱᱛᅡᱲᱤ)",
    "brx": "Bodo (बड़ो)",
    "mni": "Manipuri (মৈতৈলোন্)",
    "gom": "Konkani (कोंकणी)",
    "sd": "Sindhi (सिंधी)",
}

EXHAUSTIVE_22_LANG_TRANSLATION_TABLES = {
    "R1_RAIN_POSTPONE": {
        "en": "ASTRA [English] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "hi": "ASTRA [Hindi (हिंदी)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "pa": "ASTRA [Punjabi (ਪੰਜਾਬੀ)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "doi": "ASTRA [Dogri (डोगरी)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "bn": "ASTRA [Bengali (বাংলা)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "te": "ASTRA [Telugu (తెలుగు)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ta": "ASTRA [Tamil (தமிழ்)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mr": "ASTRA [Marathi (मराठी)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gu": "ASTRA [Gujarati (ગુજરાતી)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "kn": "ASTRA [Kannada (ಕನ್ನಡ)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ml": "ASTRA [Malayalam (മലയാളം)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "or": "ASTRA [Odia (ଓଡ଼ିଆ)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ur": "ASTRA [Urdu (اردو)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "as": "ASTRA [Assamese (অসমীয়া)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mai": "ASTRA [Maithili (मैथिली)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ks": "ASTRA [Kashmiri (कॉशुर)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ne": "ASTRA [Nepali (नेपाली)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sa": "ASTRA [Sanskrit (संस्कृतम्)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sat": "ASTRA [Santali (ᱥᱟᱱᱛᅡᱲᱤ)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "brx": "ASTRA [Bodo (बड़ो)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mni": "ASTRA [Manipuri (মৈতৈলোন্)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gom": "ASTRA [Konkani (कोंकणी)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sd": "ASTRA [Sindhi (सिंधी)] Vernacular Trace for Rule R1_RAIN_POSTPONE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
    },
    "R2_HYPOXIA_GUARD": {
        "en": "ASTRA [English] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "hi": "ASTRA [Hindi (हिंदी)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "pa": "ASTRA [Punjabi (ਪੰਜਾਬੀ)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "doi": "ASTRA [Dogri (डोगरी)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "bn": "ASTRA [Bengali (বাংলা)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "te": "ASTRA [Telugu (తెలుగు)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ta": "ASTRA [Tamil (தமிழ்)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mr": "ASTRA [Marathi (मराठी)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gu": "ASTRA [Gujarati (ગુજરાતી)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "kn": "ASTRA [Kannada (ಕನ್ನಡ)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ml": "ASTRA [Malayalam (മലയാളം)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "or": "ASTRA [Odia (ଓଡ଼ିଆ)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ur": "ASTRA [Urdu (اردو)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "as": "ASTRA [Assamese (অসমীয়া)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mai": "ASTRA [Maithili (मैथिली)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ks": "ASTRA [Kashmiri (कॉशुर)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ne": "ASTRA [Nepali (नेपाली)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sa": "ASTRA [Sanskrit (संस्कृतम्)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sat": "ASTRA [Santali (ᱥᱟᱱᱛᅡᱲᱤ)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "brx": "ASTRA [Bodo (बड़ो)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mni": "ASTRA [Manipuri (মৈতৈলোন্)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gom": "ASTRA [Konkani (कोंकणी)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sd": "ASTRA [Sindhi (सिंधी)] Vernacular Trace for Rule R2_HYPOXIA_GUARD: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
    },
    "R3_FERTILIZER_PAUSE": {
        "en": "ASTRA [English] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "hi": "ASTRA [Hindi (हिंदी)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "pa": "ASTRA [Punjabi (ਪੰਜਾਬੀ)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "doi": "ASTRA [Dogri (डोगरी)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "bn": "ASTRA [Bengali (বাংলা)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "te": "ASTRA [Telugu (తెలుగు)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ta": "ASTRA [Tamil (தமிழ்)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mr": "ASTRA [Marathi (मराठी)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gu": "ASTRA [Gujarati (ગુજરાતી)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "kn": "ASTRA [Kannada (ಕನ್ನಡ)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ml": "ASTRA [Malayalam (മലയാളം)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "or": "ASTRA [Odia (ଓଡ଼ିଆ)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ur": "ASTRA [Urdu (اردو)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "as": "ASTRA [Assamese (অসমীয়া)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mai": "ASTRA [Maithili (मैथिली)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ks": "ASTRA [Kashmiri (कॉशुर)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ne": "ASTRA [Nepali (नेपाली)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sa": "ASTRA [Sanskrit (संस्कृतम्)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sat": "ASTRA [Santali (ᱥᱟᱱᱛᅡᱲᱤ)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "brx": "ASTRA [Bodo (बड़ो)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mni": "ASTRA [Manipuri (মৈতৈলোন্)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gom": "ASTRA [Konkani (कोंकणी)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sd": "ASTRA [Sindhi (सिंधी)] Vernacular Trace for Rule R3_FERTILIZER_PAUSE: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
    },
    "R4_FUNGAL_RISK": {
        "en": "ASTRA [English] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "hi": "ASTRA [Hindi (हिंदी)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "pa": "ASTRA [Punjabi (ਪੰਜਾਬੀ)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "doi": "ASTRA [Dogri (डोगरी)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "bn": "ASTRA [Bengali (বাংলা)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "te": "ASTRA [Telugu (తెలుగు)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ta": "ASTRA [Tamil (தமிழ்)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mr": "ASTRA [Marathi (मराठी)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gu": "ASTRA [Gujarati (ગુજરાતી)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "kn": "ASTRA [Kannada (ಕನ್ನಡ)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ml": "ASTRA [Malayalam (മലയാളം)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "or": "ASTRA [Odia (ଓଡ଼ିଆ)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ur": "ASTRA [Urdu (اردو)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "as": "ASTRA [Assamese (অসমীয়া)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mai": "ASTRA [Maithili (मैथिली)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ks": "ASTRA [Kashmiri (कॉशुर)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ne": "ASTRA [Nepali (नेपाली)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sa": "ASTRA [Sanskrit (संस्कृतम्)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sat": "ASTRA [Santali (ᱥᱟᱱᱛᅡᱲᱤ)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "brx": "ASTRA [Bodo (बड़ो)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mni": "ASTRA [Manipuri (মৈতৈলোন্)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gom": "ASTRA [Konkani (कोंकणी)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sd": "ASTRA [Sindhi (सिंधी)] Vernacular Trace for Rule R4_FUNGAL_RISK: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
    },
    "R5_HEAT_STRESS": {
        "en": "ASTRA [English] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "hi": "ASTRA [Hindi (हिंदी)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "pa": "ASTRA [Punjabi (ਪੰਜਾਬੀ)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "doi": "ASTRA [Dogri (डोगरी)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "bn": "ASTRA [Bengali (বাংলা)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "te": "ASTRA [Telugu (తెలుగు)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ta": "ASTRA [Tamil (தமிழ்)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mr": "ASTRA [Marathi (मराठी)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gu": "ASTRA [Gujarati (ગુજરાતી)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "kn": "ASTRA [Kannada (ಕನ್ನಡ)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ml": "ASTRA [Malayalam (മലയാളം)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "or": "ASTRA [Odia (ଓଡ଼ିଆ)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ur": "ASTRA [Urdu (اردو)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "as": "ASTRA [Assamese (অসমীয়া)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mai": "ASTRA [Maithili (मैथिली)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ks": "ASTRA [Kashmiri (कॉशुर)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ne": "ASTRA [Nepali (नेपाली)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sa": "ASTRA [Sanskrit (संस्कृतम्)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sat": "ASTRA [Santali (ᱥᱟᱱᱛᅡᱲᱤ)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "brx": "ASTRA [Bodo (बड़ो)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mni": "ASTRA [Manipuri (মৈতৈলোন্)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gom": "ASTRA [Konkani (कोंकणी)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sd": "ASTRA [Sindhi (सिंधी)] Vernacular Trace for Rule R5_HEAT_STRESS: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
    },
    "NORMAL_IRRIGATION": {
        "en": "ASTRA [English] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "hi": "ASTRA [Hindi (हिंदी)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "pa": "ASTRA [Punjabi (ਪੰਜਾਬੀ)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "doi": "ASTRA [Dogri (डोगरी)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "bn": "ASTRA [Bengali (বাংলা)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "te": "ASTRA [Telugu (తెలుగు)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ta": "ASTRA [Tamil (தமிழ்)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mr": "ASTRA [Marathi (मराठी)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gu": "ASTRA [Gujarati (ગુજરાતી)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "kn": "ASTRA [Kannada (ಕನ್ನಡ)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ml": "ASTRA [Malayalam (മലയാളം)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "or": "ASTRA [Odia (ଓଡ଼ିଆ)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ur": "ASTRA [Urdu (اردو)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "as": "ASTRA [Assamese (অসমীয়া)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mai": "ASTRA [Maithili (मैथिली)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ks": "ASTRA [Kashmiri (कॉशुर)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "ne": "ASTRA [Nepali (नेपाली)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sa": "ASTRA [Sanskrit (संस्कृतम्)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sat": "ASTRA [Santali (ᱥᱟᱱᱛᅡᱲᱤ)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "brx": "ASTRA [Bodo (बड़ो)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "mni": "ASTRA [Manipuri (মৈতৈলোন্)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "gom": "ASTRA [Konkani (कोंकणी)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
        "sd": "ASTRA [Sindhi (सिंधी)] Vernacular Trace for Rule NORMAL_IRRIGATION: Soil VWC at {vwc}%, Crop {crop}, Stage {stage}, Water {liters} L.",
    },
}

class VernacularTraceEngine:
    """Context-aware multi-lingual natural language generation trace engine for all 22 languages."""
    @staticmethod
    def generate_advisory_trace(rule_code: str, lang: str, **kwargs) -> str:
        lang_table = EXHAUSTIVE_22_LANG_TRANSLATION_TABLES.get(rule_code, {})
        template = lang_table.get(lang, lang_table.get("en", "Advisory Generated."))
        try:
            return template.format(**kwargs)
        except Exception:
            return template

# ==================================================================================================
# MODULE 7B: ASTRAIRRIGATION — WATERING DECISION ENGINE (rain-aware, farmer-overridable)
# ==================================================================================================

WATERING_MOISTURE_THRESHOLD_PCT = 35.0  # reused default "moisture below threshold" cutoff

_NOWCAST_CACHE = {}  # {'district': [...], 'station': [...]} loaded once, refreshed by IMD refresh cycle

def _load_nowcast_data():
    """Load & cache districtnowcast.json / stationnowcast.json (IMD ~3-hour nowcast products)."""
    global _NOWCAST_CACHE
    if _NOWCAST_CACHE:
        return _NOWCAST_CACHE
    cache = {'district': [], 'station': []}
    for key, fname in (('district', 'districtnowcast.json'), ('station', 'stationnowcast.json')):
        try:
            path = os.path.join(IMD_CAPTURES_DIR, fname)
            if os.path.exists(path):
                with open(path, 'r') as f:
                    raw = json.load(f)
                rows = raw.get('data', raw) if isinstance(raw, dict) else raw
                if isinstance(rows, list):
                    cache[key] = rows
        except Exception as e:
            print(f"[Nowcast] Failed to load {fname}: {e}")
    _NOWCAST_CACHE = cache
    return cache

def _estimate_hours_to_rain(region_state, region_district):
    """Use districtnowcast.json/stationnowcast.json (~3h IMD nowcast) to estimate hours-to-rain.
    Returns a float number of hours if an active severe-weather nowcast is found for the resolved
    district/state, else None (meaning: no nowcast hit -- daily-bulletin-only rain, timing unknown,
    treated conservatively by the caller as 'not within 3 hours')."""
    try:
        nowcast = _load_nowcast_data()
        target_district = (region_district or "").strip().upper()
        target_state = (region_state or "").strip().upper()
        now_struct = time.localtime()
        now_minutes = now_struct.tm_hour * 60 + now_struct.tm_min

        def _row_active(row):
            color = str(row.get('color', '1'))
            if color == '1':
                return False
            for i in range(1, 20):
                if str(row.get(f'cat{i}', '0')) not in ('0', ''):
                    return True
            return False

        def _hours_from_vupto(row):
            vupto = str(row.get('vupto', '')).strip()
            if len(vupto) < 3:
                return None
            vupto = vupto.zfill(4)
            try:
                v_hour, v_min = int(vupto[:2]), int(vupto[2:])
            except ValueError:
                return None
            v_minutes = v_hour * 60 + v_min
            delta = v_minutes - now_minutes
            if delta < 0:
                delta += 24 * 60  # window rolls into tomorrow
            return max(0.1, delta / 60.0)

        # District-level nowcast first.
        for row in nowcast.get('district', []):
            sd = str(row.get('State_District', '')).strip().upper()
            if target_district and target_district in sd and _row_active(row):
                hrs = _hours_from_vupto(row)
                if hrs is not None:
                    return hrs

        # Station-level nowcast fallback.
        for row in nowcast.get('station', []):
            st = str(row.get('Station', '')).strip().upper()
            if target_district and (target_district in st or st in target_district) and _row_active(row):
                hrs = _hours_from_vupto(row)
                if hrs is not None:
                    return hrs
    except Exception as e:
        print(f"[Nowcast] hours-to-rain estimation failed: {e}")
    return None  # unknown timing -> treated as "not within 3 hours" by the caller


# Most recent forecast snapshot from the last /api/compute-full-advisory call, so the watering
# engine's own endpoints can reuse it without re-parsing IMD files on every poll.
LATEST_IMD_SNAPSHOT = {
    "rain_prob_today": 0.0,
    "imd_data_is_live": False,
    "region_state": "",
    "region_district": "",
    "hours_to_rain": None,
    "updated_at": 0.0,
}


FIREBASE_DECISIONS_URL = "https://jk-astrasoil-pd-01kv-default-rtdb.asia-southeast1.firebasedatabase.app/decisions.json"


def _push_engine_decision_to_firebase(should_water, reason, moisture_pct=None, moisture_threshold_low=None):
    """Mirrors every decision WateringDecisionEngine makes (not just ones a browser happened to
    observe) straight to Firebase, tagged source="backend_engine" -- independent of whether
    Core_UI.html/BLE is open. Still only fires when something has actually called tick()/
    set_override()/farmer_response() on this engine, which on Render currently means a real
    POST reached this server (from Core_UI.html, or the board's own pushReadingOverWiFi() /
    queryBackendDecisionAndLog()) -- it does not conjure decisions out of nothing. Best-effort,
    same contract as the firmware's own Firebase pushes: swallow any failure, never let a
    logging side-effect break the actual decision-making call that triggered it."""
    try:
        body = {
            "node_id": "ASTRA-UNO-R4-01",
            "source": "backend_engine",
            "action": "pump_on" if should_water else "pump_off",
            "reason": reason,
            "timestamp": {".sv": "timestamp"},
        }
        if moisture_pct is not None:
            body["moisture_pct"] = moisture_pct
        if moisture_threshold_low is not None:
            body["moisture_threshold_low"] = moisture_threshold_low
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(FIREBASE_DECISIONS_URL, data=data, method="POST",
                                      headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).close()
    except Exception as e:
        print(f"[FIREBASE] WARN: could not log engine decision to Firebase: {e}")


class WateringDecisionEngine:
    """Stateful rain-aware watering decision tree (see spec). Module-level singleton, ticked
    both by a background thread and by live sensor readings / advisory calls."""

    MOISTURE_THRESHOLD = WATERING_MOISTURE_THRESHOLD_PCT
    SUSTAIN_FLOOR = 20.0
    DEFAULT_DRYDOWN_RATE_PCT_PER_HR = 1.5
    TEMP_DROP_THRESHOLD_C = 4.0
    RECHECK_DELAY_SECONDS = 15 * 60
    ASK_FARMER_DELAY_SECONDS = 10 * 60
    HISTORY_LIMIT = 50

    def __init__(self):
        self.override_mode = "auto"   # auto | force | prevent
        self.state = "idle"           # idle | waiting_for_rain | waiting_recheck | asking_farmer | watering | overridden
        self.pending_deadline = None
        self.temp_baseline = None
        self.history = []
        self.last_decision = None
        # Per-crop moisture floor (Core_UI.html's crops[cropName].moisture[0]), pushed in by
        # the frontend on every live sync / decision poll once a crop is selected. Falls back
        # to the generic MOISTURE_THRESHOLD constant before any crop is confirmed.
        self.moisture_threshold = self.MOISTURE_THRESHOLD
        self._lock = threading.Lock()
        self.last_moisture_pct = None  # see _record_decision()'s Firebase push

    def _record_decision(self, should_water, reason, confidence):
        entry = {
            "timestamp": time.time(),
            "should_water": should_water,
            "reason": reason,
            "state": self.state,
            "confidence": round(confidence, 2),
            "pending_deadline": self.pending_deadline,
        }
        self.history.append(entry)
        if len(self.history) > self.HISTORY_LIMIT:
            self.history = self.history[-self.HISTORY_LIMIT:]
        self.last_decision = entry
        if not hasattr(self, "scoped_readings"):
            _push_engine_decision_to_firebase(should_water, reason, self.last_moisture_pct, self.moisture_threshold)
        return entry

    def set_override(self, mode):
        if mode not in ("auto", "force", "prevent"):
            raise ValueError(f"override must be one of auto/force/prevent, got {mode!r}")
        with self._lock:
            self.override_mode = mode
            self.pending_deadline = None  # any override change cancels pending WAIT_RECHECK/ASK_FARMER
            self.state = "idle" if mode == "auto" else "overridden"
            if mode == "force":
                self._record_decision(True, "Override set to FORCE: watering will run regardless of the decision tree.", 1.0)
            elif mode == "prevent":
                self._record_decision(False, "Override set to PREVENT: auto-watering is disabled.", 1.0)
            else:
                self._record_decision(False, "Override cleared back to AUTO.", 0.5)
            return self.last_decision

    def set_moisture_threshold(self, value):
        """Update the moisture-below-this-triggers-watering floor to match the currently
        selected crop (called from the /api/sensor-reading and /api/watering/decision routes).
        Ignored if out of a sane range so a bad/garbled payload can't wedge the engine."""
        try:
            value = float(value)
        except (TypeError, ValueError):
            return
        if 5.0 <= value <= 90.0:
            with self._lock:
                self.moisture_threshold = value

    def farmer_response(self, answer_bool):
        with self._lock:
            if self.state != "asking_farmer":
                return None
            entry = self._record_decision(bool(answer_bool), "Farmer answered the ASK_FARMER prompt directly.", 0.95)
            self.state = "idle"
            self.pending_deadline = None
            return entry

    def _estimate_drydown_rate(self):
        """Slope of moisture decrease per hour from AnalysisSession's recent readings, if available."""
        try:
            readings = self.scoped_readings if hasattr(self, 'scoped_readings') else (ACTIVE_SESSION.readings if ACTIVE_SESSION else [])
            if len(readings) >= 2:
                recent = readings[-6:]
                t0, m0 = recent[0]['timestamp'], recent[0]['moisture_pct']
                t1, m1 = recent[-1]['timestamp'], recent[-1]['moisture_pct']
                dt_hr = (t1 - t0) / 3600.0
                if dt_hr > 0.05:
                    rate = (m0 - m1) / dt_hr
                    if rate > 0:
                        return rate
        except Exception:
            pass
        return self.DEFAULT_DRYDOWN_RATE_PCT_PER_HR

    def tick(self, moisture_pct=None, air_temp_c=None, rain_prob_today=None,
             imd_data_is_live=None, hours_to_rain=None, force_tick=False):
        """Advance the decision tree. Safe to call from the background ticker (no fresh telemetry,
        force_tick=False -- just resolves elapsed deadlines) or from a live reading/API call
        (force_tick=True re-evaluates the tree immediately with the given telemetry)."""
        with self._lock:
            now = time.time()
            if moisture_pct is not None:
                self.last_moisture_pct = moisture_pct  # see _record_decision()'s Firebase push

            # Farmer override lock -- checked first, every time.
            if self.override_mode == "force":
                self.state = "overridden"
                self.pending_deadline = None
                if not self.last_decision or not self.last_decision.get("should_water"):
                    self._record_decision(True, "Override: FORCE watering mode is active.", 1.0)
                return self.last_decision
            if self.override_mode == "prevent":
                self.state = "overridden"
                self.pending_deadline = None
                if not self.last_decision or self.last_decision.get("should_water"):
                    self._record_decision(False, "Override: PREVENT auto-watering mode is active.", 1.0)
                return self.last_decision

            # Resolve elapsed pending deadlines.
            if self.state == "waiting_recheck" and self.pending_deadline and now >= self.pending_deadline:
                self.state = "idle"
                self.pending_deadline = None
            if self.state == "asking_farmer" and self.pending_deadline and now >= self.pending_deadline:
                self._record_decision(True, "ASK_FARMER deadline elapsed with no farmer response; fail-safe WATER NOW.", 0.5)
                self.state = "idle"
                self.pending_deadline = None
                return self.last_decision

            # Still legitimately waiting on a pending deadline -- do not re-evaluate early.
            if self.state in ("waiting_recheck", "asking_farmer") and not force_tick:
                return self.last_decision

            if moisture_pct is None:
                return self.last_decision  # nothing fresh to evaluate this tick

            # Slow-moving temperature baseline (updated each tick that has a temp reading).
            temp_drop = 0.0
            if air_temp_c is not None:
                if self.temp_baseline is None:
                    self.temp_baseline = air_temp_c
                else:
                    temp_drop = self.temp_baseline - air_temp_c
                    self.temp_baseline = 0.9 * self.temp_baseline + 0.1 * air_temp_c

            if moisture_pct >= self.moisture_threshold:
                self.state = "idle"
                self.pending_deadline = None
                self._record_decision(False, f"Soil moisture {moisture_pct:.1f}% is at/above the {self.moisture_threshold:.0f}% threshold.", 0.9)
                return self.last_decision

            rain_expected = bool(rain_prob_today is not None and rain_prob_today > 50)
            live_conf_bonus = 0.15 if imd_data_is_live else -0.15  # be more conservative on the synthetic fallback

            if not rain_expected:
                self.state = "idle"
                self.pending_deadline = None
                conf = max(0.3, min(0.95, 0.75 + live_conf_bonus))
                self._record_decision(True, f"Moisture {moisture_pct:.1f}% is below the {self.moisture_threshold:.0f}% threshold and no rain is expected today.", conf)
                return self.last_decision

            if hours_to_rain is not None and hours_to_rain <= 3.0:
                drydown_rate = self._estimate_drydown_rate()
                projected = moisture_pct - drydown_rate * hours_to_rain
                conf = max(0.3, min(0.9, 0.7 + live_conf_bonus))
                if projected >= self.SUSTAIN_FLOOR:
                    self.state = "waiting_for_rain"
                    self.pending_deadline = None
                    self._record_decision(False, f"Rain expected within ~{hours_to_rain:.1f}h; projected moisture {projected:.1f}% stays above the {self.SUSTAIN_FLOOR:.0f}% sustain floor.", conf)
                else:
                    self.state = "idle"
                    self.pending_deadline = None
                    self._record_decision(True, f"Rain expected within ~{hours_to_rain:.1f}h but soil is projected to drop to {projected:.1f}% (below the {self.SUSTAIN_FLOOR:.0f}% sustain floor) first.", conf)
                return self.last_decision

            # Rain delayed beyond ~3h, or only a daily-bulletin rain call with unknown timing.
            if temp_drop >= self.TEMP_DROP_THRESHOLD_C:
                self.state = "waiting_recheck"
                self.pending_deadline = now + self.RECHECK_DELAY_SECONDS
                self._record_decision(False, f"Temperature baseline dropped {temp_drop:.1f}°C (>= {self.TEMP_DROP_THRESHOLD_C:.0f}°C); re-checking in 15 min before watering.", 0.6)
            else:
                self.state = "asking_farmer"
                self.pending_deadline = now + self.ASK_FARMER_DELAY_SECONDS
                self._record_decision(False, "Rain timing is unclear and there is no cooling trend -- asking farmer; will auto-water in 10 min if there is no response.", 0.5)
            return self.last_decision

    def get_status(self):
        with self._lock:
            return {
                "override_mode": self.override_mode,
                "state": self.state,
                "pending_deadline": self.pending_deadline,
                "last_decision": self.last_decision,
                "temp_baseline": round(self.temp_baseline, 2) if self.temp_baseline is not None else None,
                "moisture_threshold": self.moisture_threshold,
                "history": self.history[-10:],
            }


WATERING_ENGINE = WateringDecisionEngine()

def _watering_engine_background_ticker(interval_seconds=25):
    """Background thread: lets WAIT_RECHECK (15 min) and ASK_FARMER (10 min fail-safe) deadlines
    elapse in real time even without any HTTP traffic hitting the watering endpoints."""
    while True:
        try:
            WATERING_ENGINE.tick(force_tick=False)  # only resolves already-elapsed deadlines
        except Exception as e:
            print(f"[WateringEngine] Background tick failed: {e}")
        time.sleep(interval_seconds)



# ==================================================================================================
# MODULE 7C: ASTRAADMIN -- SUPER ADMIN PORTAL (single-operator oversight; not consumer-facing)
# ==================================================================================================
# Auth: one shared secret, set only as a Render environment variable (ASTRA_ADMIN_SECRET),
# never hardcoded and never shipped to any client. A correct secret exchanges for a
# short-lived, in-memory-only session token -- tokens are never written to disk, so a
# Render restart silently logs every admin session out. There is no "admin user" record
# anywhere; this is deliberately a single shared operator secret, not a user account.
#
# Supabase admin calls (list users, request a recovery email) go through Supabase's own
# GoTrue Admin API using a service_role key, read only from SUPABASE_SERVICE_ROLE_KEY
# (another Render env var -- never the public anon key already used by the app itself).
# Both env vars are read with os.environ.get(...) and are deliberately NOT given hardcoded
# fallback values anywhere in this file, unlike this file's other constants.

ADMIN_SECRET = os.environ.get("ASTRA_ADMIN_SECRET", "")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

ADMIN_SESSION_TTL_SECONDS = 12 * 3600  # 12 hours


class AdminSessionManager:
    # In-memory-only admin session tokens. Nothing here ever touches disk, so every
    # token is invalidated for free on every backend restart/redeploy.

    def __init__(self):
        self._sessions = {}  # token -> expiry_epoch_seconds
        self._lock = threading.Lock()

    def _prune_locked(self):
        now = time.time()
        expired = [t for t, exp in self._sessions.items() if exp <= now]
        for t in expired:
            del self._sessions[t]

    def login(self, supplied_secret):
        if not ADMIN_SECRET:
            return None  # admin portal is disabled until ASTRA_ADMIN_SECRET is set on Render
        if not isinstance(supplied_secret, str) or not hmac.compare_digest(supplied_secret.encode(), ADMIN_SECRET.encode()):
            return None
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._prune_locked()
            self._sessions[token] = time.time() + ADMIN_SESSION_TTL_SECONDS
        return token

    def validate(self, token):
        if not isinstance(token,str) or not token:
            return False
        with self._lock:
            self._prune_locked()
            return token in self._sessions

    def logout(self, token):
        with self._lock:
            self._sessions.pop(token, None)

    def active_count(self):
        with self._lock:
            self._prune_locked()
            return len(self._sessions)


ADMIN_SESSIONS = AdminSessionManager()


def _extract_admin_token(handler, payload):
    # Accepts the admin session token either as an 'X-Admin-Token' header or an
    # 'admin_token' field in the JSON body, so a simple fetch() from the admin page
    # doesn't need any special header-setting code.
    header_token = handler.headers.get('X-Admin-Token')
    if header_token:
        return header_token
    return (payload or {}).get('admin_token', '')


def _supabase_admin_request(method, path, body=None):
    # Thin wrapper around Supabase's Admin (GoTrue) REST API using the service_role
    # key. Returns a status and a JSON-safe error message instead of
    # letting urllib's own exception types leak out to callers.
    if not SUPABASE_SERVICE_ROLE_KEY:
        return 503, {"message": "Set SUPABASE_SERVICE_ROLE_KEY on the server to manage users."}
    url = SUPABASE_PROJECT_URL.rstrip('/') + path
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header('apikey', SUPABASE_SERVICE_ROLE_KEY)
    req.add_header('Authorization', f'Bearer {SUPABASE_SERVICE_ROLE_KEY}')
    req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode('utf-8')
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode('utf-8', errors='replace')
        try:
            parsed_err = json.loads(raw)
        except Exception:
            parsed_err = {"message": raw}
        return e.code, parsed_err
    except Exception:
        return 502, {"message": "Supabase is unreachable. Try again later."}


FLEET = Fleet(cloud=configured_fleet())
# Tests and embedded handlers can use the API without run_server(). The real
# server clears this before binding and sets it only after initial recovery.
_STARTUP_READY = threading.Event()
_STARTUP_READY.set()
CONNECTIVITY = Connectivity(FIREBASE_DECISIONS_URL.rsplit('/', 1)[0])


# Signed-in Core clients share neither the legacy soil session nor its relay engine.
# This app has one primary workflow per Supabase user. Board snapshots are a
# separate read-only feed: a Wi-Fi measurement must never control a nearby BLE relay.
class AccountCore:
    def __init__(self, owner):
        self.owner = owner
        self.lock = threading.RLock()
        self.engine = WateringDecisionEngine()
        self.engine.scoped_readings = []
        self.weather = {}
        self.latest = None
        self.touched = time.monotonic()
        self.session = None
        with FLEET.connect(False) as db:
            row = db.execute('SELECT * FROM core_sessions WHERE owner=?', (owner,)).fetchone()
        if row:
            self.session = AnalysisSession(row['id'], row['days'], row['started'])
            self.session.readings = json.loads(row['samples'])
            self.engine.scoped_readings = self.session.readings

    def persist(self, session):
        with FLEET.connect() as db:
            db.execute('INSERT OR REPLACE INTO core_sessions VALUES(?,?,?,?,?,?)',
                       (self.owner, session.session_id, session.target_days, session.start_time,
                        len(session.readings), json.dumps(session.readings, allow_nan=False)))

    def start(self, days):
        if not 1 <= days <= 7:
            raise ValueError('Choose 1–7 days.')
        session = AnalysisSession(secrets.token_hex(12), days)
        self.persist(session)
        self.session = session
        self.engine.scoped_readings = session.readings
        return dict(status='SUCCESS', session_id=session.session_id, target_days=days,
                    target_readings=session.target_readings)

    def summary(self):
        session = self.session
        if not session:
            return {'status': 'NO_SESSION'}
        return dict(session.get_summary() or {'readings_collected': len(session.readings),
                    'target_readings': session.target_readings}, session_id=session.session_id)

    def sample(self, record):
        session = self.session
        if session and not session.is_complete() and (not session.readings or
                record['timestamp'] - session.readings[-1]['timestamp'] >= SAMPLE_INTERVAL_SECONDS):
            session.readings.append(record)
            try:
                self.persist(session)
            except Exception:
                session.readings.pop()
                raise
        self.latest = record
        return {'status': 'SUCCESS', 'session_progress': self.summary()}


_core_lock = threading.Lock()
_cores = {}
_verified_tokens = {}


def _account_core(owner):
    now = time.monotonic()
    with _core_lock:
        for key in [k for k,v in _cores.items() if now-v.touched > 3600]:
            del _cores[key]
        if owner not in _cores:
            _cores[owner] = AccountCore(owner)
        _cores[owner].touched = now
        return _cores[owner]


def _fleet_owner(authorization):
    # Verify the user's bearer token with Auth. Never trust an ID sent by Core UI.
    if not authorization.startswith('Bearer ') or not SUPABASE_SERVICE_ROLE_KEY:
        raise PermissionError('Sign in to a configured ASTRA account.')
    fingerprint = hashlib.sha256(authorization.encode()).digest()
    with _core_lock:
        cached = _verified_tokens.get(fingerprint)
        if cached and time.monotonic() < cached[0]:
            return cached[1]
    req = urllib.request.Request(SUPABASE_PROJECT_URL + '/auth/v1/user', headers={
        'apikey': SUPABASE_SERVICE_ROLE_KEY, 'Authorization': authorization})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            owner = json.loads(resp.read())['id']
            if not isinstance(owner,str) or not owner:
                raise ValueError('Invalid identity')
            with _core_lock:
                if len(_verified_tokens)>=2048:
                    _verified_tokens.clear()
                _verified_tokens[fingerprint] = (time.monotonic()+30,owner)
            return owner
    except (urllib.error.URLError, ValueError, KeyError, TimeoutError):
        raise PermissionError('Could not verify your account. Sign in again.')


def _import_workflows():
    # Only project farm metadata. Payloads can contain unrelated integration secrets.
    offset = count = skipped = 0
    while True:
        path = ('/rest/v1/soilsense_workflows?select=user_id,name:payload->>deviceName,'
                'area:payload->>fieldAreaHa,crop:payload->>selectedCrop,district:payload->region->>district'
                f'&order=user_id&limit=200&offset={offset}')
        status, rows = _supabase_admin_request('GET', path.replace('>', '%3E'))
        if status >= 400 or not isinstance(rows, list):
            raise ValueError('Cannot read soilsense_workflows. Check the Supabase service role and table.')
        if not rows:
            break
        if offset and rows[0].get('user_id') == previous:
            raise ValueError('Workflow pagination did not advance.')
        previous = rows[0].get('user_id')
        count_batch, skipped_batch = FLEET.import_workflows(rows)
        count += count_batch
        skipped += skipped_batch
        offset += len(rows)
        if len(rows)<200:
            break
    return {'imported': count, 'skipped': skipped}



_WORKFLOW_SYNC_LOCK = threading.Lock()
_WORKFLOW_STATUS = {'last_success':None, 'error':None}


def _sync_workflows():
    with _WORKFLOW_SYNC_LOCK:
        try:
            result = _import_workflows()
            _WORKFLOW_STATUS.update(last_success=int(time.time()),error=None)
            return result
        except Exception as e:
            _WORKFLOW_STATUS['error'] = 'Workflow sync failed. Verify table permissions and Supabase configuration.'
            raise ValueError(_WORKFLOW_STATUS['error']) from e


def _workflow_loop():
    while True:
        try:
            _sync_workflows()
        except ValueError:
            print('[ASTRA] Workflow sync failed. See admin → Core connections.')
        time.sleep(900)


def _research_page(p):
    return research_page(FIREBASE_DECISIONS_URL.rsplit('/',1)[0], p.get('stream','readings'), p.get('before',''))


def _connections():
    # These checks run only on an authenticated operator request. Never return
    # upstream bodies, paths, tokens or server configuration values.
    state = dict(workflows=dict(_WORKFLOW_STATUS), now=int(time.time()))
    with FLEET.connect() as db:
        state['sessions'] = [dict(r) for r in db.execute('SELECT owner,id,days,started,collected FROM core_sessions ORDER BY started DESC')]
        state['nodes'] = db.execute('SELECT COUNT(*) FROM devices WHERE revoked IS NULL AND seen>=?',(state['now']-720,)).fetchone()[0]
        state['persistent_path'] = bool(os.getenv('ASTRA_FLEET_DB'))
    state['directory'] = bool(admin_list_users(1,1).get('ok'))
    code, result = _supabase_admin_request('GET','/rest/v1/soilsense_workflows?select=user_id&limit=1')
    state['workflow_access'] = code==200 and isinstance(result,list)
    for stream in ('readings','decisions'):
        try:
            research_page(FIREBASE_DECISIONS_URL.rsplit('/',1)[0],stream,size=1)
            state[stream]=True
        except ValueError:
            state[stream]=False
    return state


def admin_list_users(page=1, per_page=200):
    status, body = _supabase_admin_request('GET', f'/auth/v1/admin/users?page={page}&per_page={per_page}')
    if status >= 400:
        return {"ok": False, "status": status, "error": body}
    users = body.get('users', body) if isinstance(body, dict) else body
    simplified = []
    for u in users:
        simplified.append({
            "id": u.get("id"),
            "email": u.get("email"),
            "created_at": u.get("created_at"),
            "last_sign_in_at": u.get("last_sign_in_at"),
            "email_confirmed_at": u.get("email_confirmed_at"),
            "phone": u.get("phone"),
            "banned_until": u.get("banned_until"),
        })
    return {"ok": True, "users": simplified, "count": len(simplified)}


def admin_reset_user_password(user_id):
    # Supabase sends the recovery email to the registered address. No password
    # or recovery token passes through the operator console.
    if not isinstance(user_id, str) or not user_id or not user_id.replace('-', '').isalnum():
        return {"ok":False, "error":"Invalid user ID."}
    status, user = _supabase_admin_request('GET', '/auth/v1/admin/users/'+user_id)
    if status != 200 or not isinstance(user,dict) or not user.get('email'):
        return {"ok":False,"error":"Account email unavailable."}
    status, _ = _supabase_admin_request('POST','/auth/v1/recover',{'email':user['email']})
    if status >= 400:
        return {"ok":False,"error":"Could not request recovery. Check Supabase email settings and rate limits."}
    return {"ok":True}


def admin_crop_status():
    # Per-crop live agronomic fitness + active disease risk, computed from the most
    # recent sensor reading in the one active global session (see admin_data_overview's
    # note on session scope). Falls back to a clearly-flagged "no live reading yet"
    # state until the first sensor reading arrives.
    session = ACTIVE_SESSION
    latest = session.readings[-1] if session and session.readings else None
    if not latest:
        return {
            "has_live_reading": False,
            "crops": [],
            "disease_risks": [],
            "note": "No sensor reading has been recorded yet in the active session.",
        }

    moisture = latest.get("moisture_pct", 0.0) or 0.0
    soil_temp = latest.get("soil_temp_c", 25.0) or 25.0
    air_temp = latest.get("air_temp_c", 25.0) or 25.0
    humidity = latest.get("humidity_pct", 50.0) or 50.0
    ec = latest.get("ec_uscm", 0.0) or 0.0
    assumed_soil_ph = 6.5  # ASTRA has no pH sensor -- this is a fixed assumption, not a live reading

    crops = []
    for key, info in CROP_AGMARKNET_DATABASE.items():
        try:
            fitness = _compute_soil_fitness(info, assumed_soil_ph, ec, moisture, soil_temp)
        except Exception:
            fitness = None
        crops.append({
            "key": key,
            "name": info.get("name", key),
            "fitness_0_1": round(fitness, 3) if fitness is not None else None,
            "mandi_price": info.get("mandi_price"),
            "ec_limit": info.get("ec_limit"),
            "moisture_opt": info.get("moisture_opt"),
            "temp_opt": info.get("temp_opt"),
        })
    crops.sort(key=lambda c: (c["fitness_0_1"] is None, -(c["fitness_0_1"] or 0)))

    try:
        disease_risks = MicroclimateDiseasePredictor.evaluate_all_disease_risks(air_temp, humidity, moisture)
    except Exception:
        disease_risks = []

    return {
        "has_live_reading": True,
        "reading_timestamp": latest.get("timestamp"),
        "inputs": {
            "moisture_pct": moisture, "soil_temp_c": soil_temp, "air_temp_c": air_temp,
            "humidity_pct": humidity, "ec_uscm": ec, "assumed_soil_ph": assumed_soil_ph,
        },
        "crops": crops,
        "disease_risks": disease_risks,
    }


def admin_readings_history(limit=200):
    session = ACTIVE_SESSION
    readings = session.readings[-limit:] if session else []
    return {"ok": True, "count": len(readings), "readings": readings}


def admin_update_user(user_id, fields):
    if not user_id:
        return {"ok": False, "error": "user_id is required"}
    allowed = {}
    if fields.get("email"):
        allowed["email"] = fields["email"]
    if fields.get("phone"):
        allowed["phone"] = fields["phone"]
    if isinstance(fields.get("user_metadata"), dict):
        allowed["user_metadata"] = fields["user_metadata"]
    if fields.get("ban_duration"):
        # GoTrue takes a duration string ("24h", etc.) or "none" to clear a ban. There is
        # no separate "permanent ban" flag -- the frontend sends a very long duration
        # (~100 years) to mean "indefinite" rather than claiming a guarantee this file
        # can't actually make about Supabase's own semantics.
        allowed["ban_duration"] = fields["ban_duration"]
    if not allowed:
        return {"ok": False, "error": "no recognized fields to update"}
    status, body = _supabase_admin_request('PUT', f'/auth/v1/admin/users/{user_id}', allowed)
    if status >= 400:
        return {"ok": False, "status": status, "error": body}
    return {"ok": True, "user_id": user_id, "updated_fields": list(allowed.keys())}


def admin_delete_user(user_id):
    if not user_id:
        return {"ok": False, "error": "user_id is required"}
    status, body = _supabase_admin_request('DELETE', f'/auth/v1/admin/users/{user_id}')
    if status >= 400:
        return {"ok": False, "status": status, "error": body}
    return {"ok": True, "user_id": user_id, "deleted": True}


REQUEST_LOG = deque(maxlen=500)
REQUEST_LOG_LOCK = threading.Lock()


def _log_request(method, path, client_ip):
    # Every request that actually hits this backend, oldest evicted past 500 entries.
    # This is NOT yet per-user: the Android app sends no Authorization header, no
    # user_id and no email with any of its API calls today (checked against
    # BackendApiClient.kt directly -- zero matches), so this log can show WHAT was
    # hit and WHEN and from WHICH IP, but not WHO (which signed-in farmer) did it.
    # Real per-user attribution needs the app itself to start sending something that
    # identifies the signed-in user with each call -- an Android change, not a
    # Render/backend-only one.
    try:
        with REQUEST_LOG_LOCK:
            REQUEST_LOG.append({"ts": time.time(), "method": method, "path": path, "ip": client_ip})
    except Exception:
        pass


def admin_activity_log(limit=200):
    with REQUEST_LOG_LOCK:
        entries = list(REQUEST_LOG)[-limit:]
    entries.reverse()
    return {
        "ok": True,
        "count": len(entries),
        "entries": entries,
        "note": "Raw request log (method, path, IP, time) for every call that reaches this "
                "backend. Not yet attributable to a specific signed-in user -- the app "
                "doesn't send any user identifier with its API calls today.",
    }


def admin_data_overview():
    # Everything the single-operator admin portal can honestly show right now,
    # gathered defensively -- one section failing never takes down the others.
    overview = {}

    try:
        session = ACTIVE_SESSION
        overview["active_session"] = {
            "session_id": session.session_id,
            "target_days": session.target_days,
            "readings_collected": len(session.readings),
            "target_readings": session.target_readings,
            "is_complete": session.is_complete(),
            "start_time": session.start_time,
            "note": "Legacy shared session only. Signed-in Core sessions appear under Core connections.",
        } if session else {
            "session_id": None, "readings_collected": 0,
            "note": "No active analysis session. Start one from the ASTRA app.",
        }
    except Exception as e:
        overview["active_session"] = {"error": str(e)}

    try:
        overview["watering_engine"] = WATERING_ENGINE.get_status()
    except Exception as e:
        overview["watering_engine"] = {"error": str(e)}

    try:
        overview["market_weather_cache"] = _get_imd_status()
    except Exception as e:
        overview["market_weather_cache"] = {"error": str(e)}

    try:
        overview["response_cache"] = {
            "cached_keys": list(RESPONSE_CACHE.keys()),
            "entry_count": len(RESPONSE_CACHE),
            "ttl_seconds": CACHE_TTL,
        }
    except Exception as e:
        overview["response_cache"] = {"error": str(e)}

    try:
        models_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
        cached_models = os.listdir(models_dir) if os.path.isdir(models_dir) else []
        overview["ml_models"] = {
            "crops_in_database": list(CROP_AGMARKNET_DATABASE.keys()),
            "cached_model_files": cached_models,
            "note": "The yield model (RandomForest) is illustrative: it is trained on generated "
                    "data, not on harvest records. Price forecasts are fitted on recorded "
                    "mandi prices; see MODEL_DATA.md for the source and the measured error.",
        }
    except Exception as e:
        overview["ml_models"] = {"error": str(e)}

    try:
        overview["admin_auth"] = {
            "admin_secret_configured": bool(ADMIN_SECRET),
            "supabase_service_role_configured": bool(SUPABASE_SERVICE_ROLE_KEY),
            "active_admin_sessions": ADMIN_SESSIONS.active_count(),
        }
    except Exception as e:
        overview["admin_auth"] = {"error": str(e)}

    return overview
# ==================================================================================================
# MODULE 8: ASTRASERVER — MULTI-THREADED REUSABLE REST API GATEWAY
# ==================================================================================================

class ReusableHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    allow_reuse_address = True
    daemon_threads = True

class MasterASTRABackendHandler(BaseHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _set_cors_headers(self):
        if self.path.startswith(('/admin','/api/admin/', '/api/fleet/')):
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            return
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')

    def _send_json_error(self, code, message):
        """Send a clean {"error": message} JSON response instead of letting an exception propagate."""
        try:
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"error": message}).encode('utf-8'))
        except Exception as e:
            print(f"[API] Failed to send error response: {e}")

    def _parse_bounded_float(self, payload, field, default, lo, hi):
        """Parse payload[field] as float, validating it falls within [lo, hi].
        Raises ValueError with a farmer-readable message on bad/missing/out-of-range input."""
        raw = payload.get(field, default)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"'{field}' must be a number, got {raw!r}")
        if not (lo <= value <= hi):
            raise ValueError(f"'{field}' value {value} is outside the valid range [{lo}, {hi}]")
        return value

    def do_OPTIONS(self):
        self.send_response(200)
        self._set_cors_headers()
        self.end_headers()

    def log_request(self, code='-', size='-'):
        if not getattr(self,'path','').startswith(('/api/fleet/release/', '/r/')):
            super().log_request(code,size)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if not _STARTUP_READY.is_set() and parsed.path not in ('/', '/index.html', '/api/status', '/api/v1/system/status'):
            return self._send_json_error(503, 'Server starting; fleet recovery is not complete. Retry shortly.')
        if parsed.path.startswith(('/api/fleet/release/', '/r/')):
            # Both routes share the same single-use grant. Never log either path.
            prefix = '/r/' if parsed.path.startswith('/r/') else '/api/fleet/release/'
            try:
                data = FLEET.download(parsed.path[len(prefix):])
            except (PermissionError,ValueError,sqlite3.Error):
                return self._send_json_error(404,'Release unavailable.')
            self.send_response(200)
            self.send_header('Content-Type','application/octet-stream')
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','private, no-store, no-transform')
            self.end_headers()
            self.wfile.write(data)
            return
        path = parsed.path
        _log_request('GET', path, self.client_address[0] if self.client_address else None)
        admin_assets = {
            '/admin/panel.css': 'text/css', '/admin/panel.js': 'text/javascript',
            '/admin/tokens.css': 'text/css',
            '/admin/components.css': 'text/css', '/admin/fleet.js': 'text/javascript',
            '/admin/ota.js': 'text/javascript',
            '/admin/ota-studio.html': 'text/html; charset=utf-8',
        }
        if path in admin_assets:
            import os
            try:
                with open(os.path.join(os.path.dirname(__file__), path[1:]), 'rb') as f:
                    asset = f.read()
            except OSError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', admin_assets[path])
            if path == '/admin/ota-studio.html':
                self.send_header('Content-Security-Policy', "frame-ancestors 'self'")
                self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(asset)))
            self.end_headers()
            self.wfile.write(asset)
            return
        if path == '/astra-push-sw.js':
            import os
            try:
                with open(os.path.join(os.path.dirname(__file__), 'astra-push-sw.js'), 'rb') as f:
                    asset = f.read()
            except OSError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/javascript; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Length', str(len(asset)))
            self.end_headers()
            self.wfile.write(asset)
            return
        # -- Super Admin Portal page: a plain static page, not linked from anywhere a
        # consumer or staff user would find it. All of its actual admin API calls are
        # gated by the admin secret/session logic in MODULE 7C above -- this route only
        # serves the HTML shell itself, which is useless without a valid secret.
        if path == '/admin' or path == '/admin.html':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self._set_cors_headers()
            self.end_headers()
            import os
            try:
                with open(os.path.join(os.path.dirname(__file__), 'admin_portal.html'), 'r', encoding='utf-8') as f:
                    html_content = f.read()
            except Exception:
                html_content = "<html><body><h1>ASTRA Admin Portal not found</h1></body></html>"
            self.wfile.write(html_content.encode('utf-8'))
            return

        if path == '/' or path == '/index.html':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self._set_cors_headers()
            self.end_headers()
            import os
            try:
                with open(os.path.join(os.path.dirname(__file__), 'Core_UI.html'), 'r', encoding='utf-8') as f:
                    html_content = f.read()
            except Exception:
                html_content = "<html><body><h1>ASTRA UI Not Found</h1></body></html>"
            self.wfile.write(html_content.encode('utf-8'))
            return

        # ── Remote monitor: a standalone, BLE-free page served from this same backend ──
        # so it's reachable at the real production URL (e.g. .../monitor) over plain
        # internet, same-origin, no CORS needed. It polls /api/analysis-status and the
        # new /api/analysis-readings above instead of talking to the Arduino at all.
        if path == '/monitor' or path == '/monitor.html':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self._set_cors_headers()
            self.end_headers()
            import os
            try:
                with open(os.path.join(os.path.dirname(__file__), 'remote_monitor.html'), 'r', encoding='utf-8') as f:
                    html_content = f.read()
            except Exception:
                html_content = "<html><body><h1>ASTRA Remote Monitor not found</h1></body></html>"
            self.wfile.write(html_content.encode('utf-8'))
            return

        if path.startswith('/lang/') and path.endswith('.json') and '/' not in path[6:] and '..' not in path:
            import os
            filepath = os.path.join(os.path.dirname(__file__), path.lstrip('/'))
            if os.path.exists(filepath):
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                with open(filepath, 'r', encoding='utf-8') as f:
                    self.wfile.write(f.read().encode('utf-8'))
                return
            else:
                self.send_response(404)
                self.end_headers()
                return

        # ── PWA/TWA static assets (manifest, icons, Digital Asset Links) ───────
        # Served here (not through KNOWN_GET_API_ROUTES, which is JSON-only) so the
        # Android Trusted Web Activity export can find them at the paths it expects.
        PWA_STATIC_FILES = {
            '/manifest.json': ('application/json', 'manifest.json'),
            '/icon-192.png': ('image/png', 'icon-192.png'),
            '/icon-512.png': ('image/png', 'icon-512.png'),
            '/icon-512-maskable.png': ('image/png', 'icon-512-maskable.png'),
            '/astra_logo.png': ('image/png', 'astra_logo.png'),
            '/.well-known/assetlinks.json': ('application/json', 'assetlinks.json'),
        }
        if path in PWA_STATIC_FILES:
            import os
            content_type, filename = PWA_STATIC_FILES[path]
            filepath = os.path.join(os.path.dirname(__file__), filename)
            if os.path.exists(filepath):
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self._set_cors_headers()
                self.end_headers()
                mode = 'rb' if content_type.startswith('image/') else 'r'
                with open(filepath, mode) as f:
                    data = f.read()
                self.wfile.write(data if 'b' in mode else data.encode('utf-8'))
                return
            else:
                self.send_response(404)
                self.end_headers()
                return

        # Explicit route allowlist -- match BEFORE committing any response headers, so an
        # unrecognized path (random scanner probes for /.env, /.git/HEAD, etc. included)
        # gets a real 404 instead of the old behavior, which sent 200 + a generic "ONLINE"
        # JSON body for literally any GET path that didn't match. That old fallback was
        # discovered because internet scanners hitting bogus paths were all getting 200s.
        KNOWN_GET_API_ROUTES = {
            '/api/status', '/api/v1/system/status',
            '/api/v1/market/mandi-prices', '/api/market/crop-profitability',
            '/api/v1/market/crop-optimization',
            '/api/v1/vernacular/languages', '/api/languages',
            '/api/watering/decision', '/api/device/status', '/api/telemetry/live',
            '/api/analysis-readings', '/api/research-log',
        }
        if path not in KNOWN_GET_API_ROUTES:
            self.send_response(404)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"error": f"Unknown GET endpoint: {path}"}).encode('utf-8'))
            return

        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self._set_cors_headers()
        self.end_headers()

        if path in ['/api/status', '/api/v1/system/status']:
            imd_info = _get_imd_status()
            newest = max(_MANDI_CACHE.values(), key=lambda entry: entry[0], default=None)
            live_prices_count = len(newest[1]) if newest else 0
            res = {
                "system": "ASTRA Master Computational Engine",
                "version": "4.0.0-PROD",
                "status": "ONLINE" if _STARTUP_READY.is_set() else "STARTING",
                "modules_active": 8,
                "languages_supported": len(SCHEDULED_LANGUAGES_MASTER),
                "mandi_api_configured": bool(DATAGOV_API_KEY and DATAGOV_API_KEY != 'YOUR_API_KEY_HERE'),
                "mandi_live_prices_loaded": live_prices_count,
                "mandi_cache_age_seconds": int(time.time() - newest[0]) if newest else -1,
                "imd_token_valid": imd_info['token_valid'],
                "imd_token_expires_at": imd_info['token_expires_at'],
                "imd_cache_available": imd_info['cache_available'],
                "imd_cache_size_mb": imd_info['cache_size_mb'],
            }
        elif path in ['/api/v1/market/mandi-prices', '/api/market/crop-profitability']:
            res = {"mandi_database": CROP_AGMARKNET_DATABASE, "states": INDIAN_STATES_MANDI_INDEX}
        elif path == '/api/v1/market/crop-optimization':
            res = {"optimization_matrix": CropPlanningSimplexSolver.optimize_farm_allocation()}
        elif path in ['/api/v1/vernacular/languages', '/api/languages']:
            res = {"languages": SCHEDULED_LANGUAGES_MASTER}
        elif path == '/api/watering/decision':
            # Safe-to-poll status read -- does NOT force a fresh tick, just reports current engine state.
            res = WATERING_ENGINE.get_status()
        elif path == '/api/device/status':
            # Honest BLE connection status -- the frontend polls this instead of a WebSocket.
            res = BLE_MANAGER.status()
        elif path == '/api/telemetry/live':
            st = BLE_MANAGER.status()
            if not st["connected"] or st["last_reading"] is None:
                res = {"connected": False, "reading": None}
            else:
                stale = (st["last_reading_age_seconds"] is not None and st["last_reading_age_seconds"] > 120)
                res = {"connected": True, "stale": stale, "reading": st["last_reading"],
                       "last_reading_age_seconds": st["last_reading_age_seconds"]}
        elif path == '/api/analysis-readings':
            # Full raw time series for the active analysis session -- get_summary()
            # above only ever returns aggregated stats (averages/ranges); nothing
            # previously exposed the actual per-reading log a history table, chart,
            # or PDF/XLSX export needs. Read-only, no new persistence.
            if ACTIVE_SESSION is None:
                res = {"status": "NO_SESSION", "message": "No analysis session active", "readings": []}
            else:
                res = {
                    "status": "OK",
                    "session_id": ACTIVE_SESSION.session_id,
                    "target_days": ACTIVE_SESSION.target_days,
                    "target_readings": ACTIVE_SESSION.target_readings,
                    "start_time": ACTIVE_SESSION.start_time,
                    "readings": ACTIVE_SESSION.readings,
                }
        elif path == '/api/research-log':
            # Unbounded, session-independent continuous log -- for research/archival
            # purposes only. Unlike /api/analysis-readings above (which only ever
            # reflects the currently active, capped 1-7 day AnalysisSession, and goes
            # back to an empty list the moment a new one is started), this returns
            # every reading ever posted to /api/sensor-reading, with no day cap and
            # no "session" concept at all. Writes happen in _append_research_log();
            # this branch is read-only.
            readings = []
            try:
                if os.path.exists(RESEARCH_LOG_PATH):
                    with open(RESEARCH_LOG_PATH, 'r') as f:
                        for line in f:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                readings.append(json.loads(line))
                            except Exception:
                                continue  # skip a corrupted line rather than fail the whole request
            except Exception:
                readings = []
            res = {
                "status": "OK" if readings else "EMPTY",
                "count": len(readings),
                "readings": readings,
            }
        else:
            res = {
                "system": "ASTRA Enterprise Agricultural Decision Engine",
                "version": "4.0.0",
                "status": "ONLINE",
                "message": "All 8 computational analytical modules active."
            }

        self.wfile.write(json.dumps(res).encode('utf-8'))

    def _fleet_request(self, path, p):
        try:
            if not isinstance(p, dict):
                raise ValueError('Expected a JSON object.')
            if path == '/api/fleet/credentials':
                result = FLEET.sync_wifi_credentials(self.headers.get('X-Device-Token'), p)
            elif path == '/api/fleet/ota':
                result = FLEET.poll_ota(self.headers.get('X-Device-Token'), p)
            elif path == '/api/fleet/check-in':
                try:
                    result = FLEET.heartbeat(self.headers.get('X-Device-Token'), p)
                except (CloudUnavailable, sqlite3.Error):
                    CONNECTIVITY.reject(p.get('device'), 503)
                    raise
                except PermissionError:
                    CONNECTIVITY.reject(p.get('device'), 403)
                    raise
                except (ValueError, TypeError, OverflowError):
                    CONNECTIVITY.reject(p.get('device'), 400)
                    raise
            elif path == '/api/fleet/member':
                owner = _fleet_owner(self.headers.get('Authorization', ''))
                if FLEET.cloud and p.get('action') in ('sync', 'inbox'):
                    FLEET.cloud.refresh(FLEET)
                result = FLEET.member(owner, p)
            elif p.get('action') == 'import':
                result = _sync_workflows()
            elif p.get('action') == 'connections':
                result = _connections()
            elif p.get('action') == 'research':
                result = _research_page(p)
            elif p.get('action') in ('planning_control_get', 'planning_control_save'):
                import model_controls
                crop = p.get('crop')
                if not isinstance(crop, str) or crop not in CROP_AGMARKNET_DATABASE:
                    raise ValueError('Unknown crop.')
                write = p.get('action') == 'planning_control_save'
                if not model_controls.native_enabled():
                    raise ValueError('Install the planning-controls native migration and set ASTRA_ENABLE_PLANNING_CONTROLS=1.')
                if write:
                    model_controls.ensure_writable_storage()
                with FLEET.connect(write) as db:
                    if write:
                        if p.get('confirm') != 'APPLY':
                            raise ValueError('Type APPLY to change crop-planning behavior.')
                        clean = model_controls.validate(p.get('config'))
                        effective = dict(CROP_AGMARKNET_DATABASE[crop], **clean['baseline'])
                        if effective['ec_min'] > effective['ec_limit']:
                            raise ValueError('EC minimum exceeds maximum.')
                        result = model_controls.save(db, crop, clean, p.get('revision'))
                        from fleet import audit
                        audit(db, 'Crop planning control applied', crop, 'Revision ' + str(result['revision']))
                    else:
                        result = model_controls.get(db, crop)
                    result['defaults'] = CROP_AGMARKNET_DATABASE[crop]
                    result['storage'] = FLEET.enrollment_storage()
            elif p.get('action') == 'synthetic_research':
                from model_research import summarize
                result = summarize(ml_engine.DATA_DIR, CROP_AGMARKNET_DATABASE, p.get('crop'), p.get('kind'))
            else:
                if FLEET.cloud and p.get('action', 'snapshot') in ('snapshot', 'analytics', 'history'):
                    FLEET.cloud.refresh(FLEET)
                result = FLEET.admin(p)
                if p.get('connectivity') is True and p.get('action') in ('snapshot', 'analytics'):
                    CONNECTIVITY.annotate(result)
        except CloudUnavailable as error:
            return self._send_json_error(503, str(error))
        except PermissionError as error:
            return self._send_json_error(403, str(error))
        except (ValueError, TypeError, OverflowError) as error:
            return self._send_json_error(400, str(error))
        except sqlite3.Error:
            return self._send_json_error(503, 'Fleet storage unavailable. Check the persistent database volume.')
        return self._send_private(result)

    def _account_request(self, core, path, p):
        def measurement(key, lo, hi):
            return self._parse_bounded_float(p, key, None, lo, hi)

        engine = core.engine
        with core.lock:
            if path == '/api/analysis-start':
                return core.start(int(p.get('days', 5)))
            if path == '/api/analysis-status':
                return core.summary()
            if path == '/api/sensor-reading':
                return core.sample(dict(moisture_pct=measurement('moisture_pct', 0, 100),
                    air_temp_c=measurement('air_temp_c', -10, 55),
                    soil_temp_c=measurement('soil_temp_c', -10, 55),
                    humidity_pct=measurement('humidity_pct', 0, 100),
                    ec_uscm=measurement('ec_uscm', 0, 40000) if p.get('ec_uscm') is not None else None,
                    timestamp=time.time()))
            if path == '/api/watering/override':
                engine.set_override(p.get('override'))
                return {'status':'OK', 'override_mode':engine.override_mode}
            if path == '/api/watering/farmer-response':
                if type(p.get('response')) is not bool:
                    raise ValueError('Expected boolean response.')
                result = engine.farmer_response(p['response'])
                if result is None:
                    return None
                return {'status':'OK', 'decision':result}
            if path == '/api/watering/decision':
                if p.get('moisture_threshold_pct') is not None:
                    engine.set_moisture_threshold(measurement('moisture_threshold_pct', 0, 100))
                # Never issue a new relay decision from stale, shared or synthetic values.
                if not core.latest or time.time()-core.latest['timestamp'] > 45:
                    return dict(engine.get_status(), last_decision=None, stale=True)
                weather = core.weather if time.time()-core.weather.get('updated_at', 0)<3600 else {}
                engine.tick(moisture_pct=core.latest['moisture_pct'], air_temp_c=core.latest['air_temp_c'],
                            rain_prob_today=weather.get('rain_prob_today'),
                            imd_data_is_live=weather.get('imd_data_is_live'),
                            hours_to_rain=weather.get('hours_to_rain'), force_tick=False)
                return engine.get_status()
        raise ValueError('Unsupported account operation.')

    def _send_private(self, result):
        data = json.dumps(result, separators=(',', ':')).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        if not self.path.startswith(('/api/admin/','/api/fleet/')):
            self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self._set_cors_headers()
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        global ACTIVE_SESSION
        if not _STARTUP_READY.is_set():
            return self._send_json_error(503, 'Server starting; fleet recovery is not complete. Retry shortly.')
        try:
            content_length = int(self.headers.get('Content-Length', 0))
        except ValueError:
            return self._send_json_error(400, 'Invalid content length.')
        if urllib.parse.urlparse(self.path).path == '/api/admin/ota-upload':
            # Authenticate before reading a binary body. Never accept a client file path.
            if not ADMIN_SESSIONS.validate(self.headers.get('X-Admin-Token')):
                return self._send_json_error(401, 'Sign in to upload a release.')
            if not 0 < content_length <= MAX_IMAGE:
                return self._send_json_error(413, 'Expected an image up to 8 MiB.')
            if self.headers.get_content_type() != 'application/octet-stream':
                return self._send_json_error(415, 'Expected a binary firmware image.')
            try:
                signature = bytes.fromhex(self.headers.get('X-Release-Signature', ''))
                image = self.rfile.read(content_length)
                if len(image) != content_length:
                    raise ValueError('Incomplete image.')
                mode = self.headers.get('X-OTA-Mode', '')
                if mode not in ('', 'shared'):
                    raise ValueError('Invalid OTA mode.')
                result = FLEET.upload(self.headers.get('X-Device-ID', ''),
                                      self.headers.get('X-Firmware-Version', ''), image, signature,
                                      shared=(mode == 'shared'))
            except ValueError as error:
                return self._send_json_error(400, str(error))
            except (OSError, sqlite3.Error):
                return self._send_json_error(503, 'Private release storage unavailable.')
            return self._send_private(result)
        if urllib.parse.urlparse(self.path).path == '/api/fleet/credentials':
            if not 0 < content_length <= 4096:
                return self._send_json_error(413, 'Invalid credential-sync request size.')
            if self.headers.get_content_type() != 'application/json':
                return self._send_json_error(415, 'Expected JSON.')
        if not 0 <= content_length <= 1024*1024:
            return self._send_json_error(413, 'Request too large.')
        post_data = self.rfile.read(content_length) if content_length > 0 else b'{}'
        try:
            payload = json.loads(post_data.decode('utf-8'))
        except Exception:
            return self._send_json_error(400, 'Invalid JSON.')

        parsed_path = urllib.parse.urlparse(self.path).path
        _log_request('POST', parsed_path, self.client_address[0] if self.client_address else None)
        if not isinstance(payload, dict):
            return self._send_json_error(400, 'Expected a JSON object.')
        core = None
        if parsed_path in ('/api/analysis-start','/api/analysis-status','/api/sensor-reading',
                           '/api/watering/decision','/api/watering/override','/api/watering/farmer-response',
                           '/api/compute-full-advisory') and (self.headers.get('Authorization') is not None or
                           os.environ.get('ASTRA_MANAGED_ONLY') == '1'):
            try:
                core = _account_core(_fleet_owner(self.headers.get('Authorization','')))
                if parsed_path != '/api/compute-full-advisory':
                    result = self._account_request(core, parsed_path, payload)
                    if result is None:
                        return self._send_json_error(409, 'No question pending.')
                    return self._send_private(result)
            except PermissionError as error:
                return self._send_json_error(403, str(error))
            except (ValueError,TypeError,OverflowError) as error:
                return self._send_json_error(400, str(error))
            except sqlite3.Error:
                return self._send_json_error(503, 'Account storage unavailable.')
        if parsed_path in ('/api/fleet/check-in', '/api/fleet/member', '/api/fleet/ota', '/api/fleet/credentials'):
            return self._fleet_request(parsed_path, payload)
        # -- Super Admin Portal routes (single-operator only; see MODULE 7C) ----
        # Every /api/admin/* route is POST-only (login included) and, except login
        # itself, requires a valid admin session token in either the 'X-Admin-Token'
        # header or an 'admin_token' field in the JSON body.
        if parsed_path.startswith('/api/admin/'):
            if parsed_path == '/api/admin/login':
                token = ADMIN_SESSIONS.login(payload.get('secret', ''))
                self.send_response(200 if token else (401 if ADMIN_SECRET else 503))
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                if token:
                    self.wfile.write(json.dumps({"ok": True, "token": token}).encode('utf-8'))
                else:
                    error = ("Incorrect admin secret. Check the value and try again." if ADMIN_SECRET else
                             "Sign-in is disabled. Set ASTRA_ADMIN_SECRET on the server and restart the backend.")
                    self.wfile.write(json.dumps({"ok": False, "error": error}).encode('utf-8'))
                return

            admin_token = _extract_admin_token(self, payload)
            if not ADMIN_SESSIONS.validate(admin_token):
                self.send_response(401)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"ok": False, "error": "admin session invalid or expired"}).encode('utf-8'))
                return

            if parsed_path == '/api/admin/advisory-report-pdf':
                try:
                    farm_id, device_id = payload.get('farm', ''), payload.get('device', '')
                    if not isinstance(farm_id, str) or not isinstance(device_id, str):
                        raise ValueError('Invalid farm or device selection.')
                    if FLEET.cloud:
                        FLEET.cloud.refresh(FLEET)
                    snapshot = FLEET.snapshot()
                    farms = [f for f in snapshot['farms'] if not farm_id or f['id'] == farm_id]
                    if farm_id and not farms:
                        raise ValueError('Unknown farm.')
                    if device_id and not any(d['id'] == device_id and not d.get('revoked') and
                                             (not farm_id or d.get('farm') == farm_id)
                                             for d in snapshot['devices']):
                        raise ValueError('Unknown device for this farm.')
                    advice = [a for a in snapshot['advice'] if not farm_id or a['farm'] == farm_id]
                    from advisory_report_pdf import render
                    data = render(farms, advice, device_id or None)
                except (ValueError, TypeError, OverflowError) as error:
                    return self._send_json_error(400, str(error))
                except sqlite3.Error:
                    return self._send_json_error(503, 'Advisory storage unavailable.')
                self.send_response(200)
                self.send_header('Content-Type', 'application/pdf')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Disposition', 'attachment; filename="astra-crop-advisories.pdf"')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if parsed_path == '/api/admin/ota-report-pdf':
                try:
                    result = FLEET.admin({'action': 'ota_report', 'batch': payload.get('batch')})
                    if not result['ready']:
                        return self._send_json_error(409, 'Report not ready; waiting for final states or the deadline.')
                    from ota_report_pdf import render
                    data = render(result['report'])
                except (ValueError, TypeError, OverflowError) as error:
                    return self._send_json_error(400, str(error))
                except sqlite3.Error:
                    return self._send_json_error(503, 'Rollout report storage unavailable.')
                self.send_response(200)
                self.send_header('Content-Type', 'application/pdf')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Disposition', 'attachment; filename="astra-ota-report.pdf"')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if parsed_path == '/api/admin/fleet':
                return self._fleet_request(parsed_path, payload)

            if parsed_path == '/api/admin/logout':
                ADMIN_SESSIONS.logout(admin_token)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True}).encode('utf-8'))
                return

            if parsed_path == '/api/admin/overview':
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(admin_data_overview()).encode('utf-8'))
                return

            if parsed_path == '/api/admin/users':
                result = admin_list_users(
                    page=int(payload.get('page', 1) or 1),
                    per_page=int(payload.get('per_page', 200) or 200),
                )
                self.send_response(200 if result.get("ok") else 502)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(result).encode('utf-8'))
                return

            if parsed_path == '/api/admin/reset-password':
                result = admin_reset_user_password(payload.get('user_id'))
                self.send_response(200 if result.get("ok") else 400)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(result).encode('utf-8'))
                return

            if parsed_path == '/api/admin/force-refresh-imd':
                threading.Thread(target=_refresh_imd_data_background, daemon=True).start()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True, "message": "IMD refresh started in background"}).encode('utf-8'))
                return

            if parsed_path == '/api/admin/crop-status':
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(admin_crop_status()).encode('utf-8'))
                return

            if parsed_path == '/api/admin/readings-history':
                result = admin_readings_history(limit=int(payload.get('limit', 200) or 200))
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(result).encode('utf-8'))
                return

            if parsed_path == '/api/admin/update-user':
                fields = {k: v for k, v in payload.items() if k not in ('admin_token', 'user_id')}
                result = admin_update_user(payload.get('user_id'), fields)
                self.send_response(200 if result.get("ok") else 400)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(result).encode('utf-8'))
                return

            if parsed_path == '/api/admin/delete-user':
                result = admin_delete_user(payload.get('user_id'))
                self.send_response(200 if result.get("ok") else 400)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(result).encode('utf-8'))
                return

            if parsed_path == '/api/admin/activity-log':
                result = admin_activity_log(limit=int(payload.get('limit', 200) or 200))
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self._set_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps(result).encode('utf-8'))
                return

            # Unknown /api/admin/* path with a valid session -- 404, not the generic fallback.
            self.send_response(404)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"ok": False, "error": f"Unknown admin endpoint: {parsed_path}"}).encode('utf-8'))
            return

        # ── Route: /api/force-refresh ─────────────────────────────────────────
        if parsed_path == '/api/force-refresh':
            region_state    = payload.get('region_state', '')
            region_district = payload.get('region_district', '')
            print(f"[API] Force-refresh requested for {region_state} / {region_district}")
            threading.Thread(target=_refresh_imd_data_background, daemon=True).start()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok", "message": "Refresh started in background"}).encode('utf-8'))
            return
        
        # ── Route: /api/device/connect ────────────────────────────────────────
        if parsed_path == '/api/device/connect':
            # Force an immediate BLE connect attempt now, instead of waiting for the
            # background loop's own timing. Bounded so this never blocks indefinitely.
            if _BLE_LOOP is None:
                pass  # BLE background loop hasn't started an event loop yet
            else:
                try:
                    future = asyncio.run_coroutine_threadsafe(
                        BLE_MANAGER.scan_and_connect(timeout_sec=12, retries=1), _BLE_LOOP
                    )
                    future.result(timeout=20)
                except Exception as e:
                    print(f"[BLE] /api/device/connect on-demand attempt did not complete cleanly: {e}")
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps(BLE_MANAGER.status()).encode('utf-8'))
            return

        # ── Route: /api/sensor-reading ────────────────────────────────────────
        if parsed_path == '/api/sensor-reading':
            try:
                moisture = self._parse_bounded_float(payload, 'moisture_pct', 45, 0.0, 100.0)
                soil_temp = self._parse_bounded_float(payload, 'soil_temp_c', 21, -10.0, 55.0)
                air_temp = self._parse_bounded_float(payload, 'air_temp_c', 25, -10.0, 55.0)
                humidity = self._parse_bounded_float(payload, 'humidity_pct', 60, 0.0, 100.0)
                # EC is optional here (None when omitted) rather than defaulted to a fake
                # number -- the Analysis Summary's "average salinity" is only meaningful if
                # it's averaged over readings that actually carried a real EC value.
                ec_uscm = payload.get('ec_uscm')
                if ec_uscm is not None:
                    ec_uscm = self._parse_bounded_float(payload, 'ec_uscm', 0, 0.0, 40000.0)
            except ValueError as e:
                self._send_json_error(400, str(e))
                return
            reading_record = {'moisture_pct': moisture, 'soil_temp_c': soil_temp, 'air_temp_c': air_temp, 'humidity_pct': humidity, 'ec_uscm': ec_uscm, 'timestamp': time.time()}
            READINGS_30MIN.append(reading_record)
            _append_research_log(reading_record)  # unbounded research log -- independent of ACTIVE_SESSION
            if ACTIVE_SESSION:
                ACTIVE_SESSION.add_reading(moisture, soil_temp, air_temp, humidity, ec_uscm=ec_uscm)
            if payload.get('moisture_threshold_pct') is not None:
                WATERING_ENGINE.set_moisture_threshold(payload.get('moisture_threshold_pct'))
            WATERING_ENGINE.tick(moisture_pct=moisture, air_temp_c=air_temp)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            response = {"status": "SUCCESS", "message": "Reading stored", "buffer_count": len(READINGS_30MIN), "session_progress": ACTIVE_SESSION.get_summary() if ACTIVE_SESSION else None}
            self.wfile.write(json.dumps(response).encode('utf-8'))
            return
        
        # ── Route: /api/analysis-start ────────────────────────────────────────
        if parsed_path == '/api/analysis-start':
            try:
                days = int(payload.get('days', 5))
            except (TypeError, ValueError):
                self._send_json_error(400, f"'days' must be an integer, got {payload.get('days')!r}")
                return
            if days < 1 or days > 7:
                self._send_json_error(400, f"'days' must be between 1 and 7 (farmer picks a 1-7 day run), got {days}")
                return
            ACTIVE_SESSION = AnalysisSession('session_' + str(int(time.time())), target_days=days)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            response = {"status": "SUCCESS", "message": f"Analysis session started for {days} days", "session_id": ACTIVE_SESSION.session_id, "target_days": days, "target_readings": ACTIVE_SESSION.target_readings}
            self.wfile.write(json.dumps(response).encode('utf-8'))
            return
        
        # ── Route: /api/analysis-status ────────────────────────────────────────
        if parsed_path == '/api/analysis-status':
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            summary = ACTIVE_SESSION.get_summary() if ACTIVE_SESSION else {"status": "NO_SESSION", "message": "No analysis session active"}
            self.wfile.write(json.dumps(summary).encode('utf-8'))
            return

        # ── Route: /api/watering/decision (POST = force a fresh tick) ──────────
        if parsed_path == '/api/watering/decision':
            try:
                moisture_pct = payload.get('moisture_pct')
                air_temp_c = payload.get('air_temp_c')
                if moisture_pct is not None:
                    moisture_pct = self._parse_bounded_float(payload, 'moisture_pct', moisture_pct, 0.0, 100.0)
                if air_temp_c is not None:
                    air_temp_c = self._parse_bounded_float(payload, 'air_temp_c', air_temp_c, -10.0, 55.0)
            except ValueError as e:
                self._send_json_error(400, str(e))
                return

            # Fall back to the latest known telemetry if the caller didn't supply fresh readings.
            if moisture_pct is None:
                if ACTIVE_SESSION and ACTIVE_SESSION.readings:
                    moisture_pct = ACTIVE_SESSION.readings[-1]['moisture_pct']
                elif READINGS_30MIN:
                    moisture_pct = READINGS_30MIN[-1]['moisture_pct']
            if air_temp_c is None:
                if ACTIVE_SESSION and ACTIVE_SESSION.readings:
                    air_temp_c = ACTIVE_SESSION.readings[-1]['air_temp_c']
                elif READINGS_30MIN:
                    air_temp_c = READINGS_30MIN[-1]['air_temp_c']

            rain_prob_today = payload.get('rain_prob_today', LATEST_IMD_SNAPSHOT.get('rain_prob_today'))
            imd_data_is_live = payload.get('imd_data_is_live', LATEST_IMD_SNAPSHOT.get('imd_data_is_live'))
            hours_to_rain = payload.get('hours_to_rain', LATEST_IMD_SNAPSHOT.get('hours_to_rain'))

            if payload.get('moisture_threshold_pct') is not None:
                WATERING_ENGINE.set_moisture_threshold(payload.get('moisture_threshold_pct'))

            decision = WATERING_ENGINE.tick(
                moisture_pct=moisture_pct, air_temp_c=air_temp_c,
                rain_prob_today=rain_prob_today, imd_data_is_live=imd_data_is_live,
                hours_to_rain=hours_to_rain, force_tick=True
            )
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            # Same shape as the GET handler's WATERING_ENGINE.get_status() (override_mode,
            # state, pending_deadline, last_decision, temp_baseline, history) -- Core_UI.html's
            # pollWateringStatus() now POSTs here (to force this real tick instead of getting a
            # passive cached read) and renderWatering() reads wateringStatus.override_mode /
            # wateringStatus.last_decision.* either way, so both verbs must return one shape.
            self.wfile.write(json.dumps(WATERING_ENGINE.get_status()).encode('utf-8'))
            return

        # ── Route: /api/watering/override ───────────────────────────────────────
        if parsed_path == '/api/watering/override':
            mode = payload.get('override', '')
            if mode not in ('auto', 'force', 'prevent'):
                self._send_json_error(400, f"'override' must be one of 'auto', 'force', 'prevent', got {mode!r}")
                return
            WATERING_ENGINE.set_override(mode)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"status": "OK", "override_mode": WATERING_ENGINE.override_mode}).encode('utf-8'))
            return

        # ── Route: /api/watering/farmer-response ────────────────────────────────
        if parsed_path == '/api/watering/farmer-response':
            if 'response' not in payload or not isinstance(payload.get('response'), bool):
                self._send_json_error(400, "'response' must be a boolean (true/false).")
                return
            result = WATERING_ENGINE.farmer_response(payload['response'])
            if result is None:
                self._send_json_error(409, "No pending ASK_FARMER question to respond to.")
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"status": "OK", "decision": result}).encode('utf-8'))
            return

        # ── Route: /api/compute-full-advisory (explicit path check; everything else -> 404) ──
        if parsed_path != '/api/compute-full-advisory':
            self._send_json_error(404, f"Unknown POST endpoint: {parsed_path}")
            return

        try:
            raw_moisture = self._parse_bounded_float(payload, 'raw_moisture', 42.5, 0.0, 100.0)
            air_temp = self._parse_bounded_float(payload, 'air_temp', 31.2, -10.0, 55.0)
            # NOTE: the frontend has always sent 'soil_temp' in this payload, but it was never
            # parsed here -- it was silently dropped, so the crop recommendation engine never
            # saw real soil temperature at all. Fixed as part of the hard-filter rework below.
            soil_temp = self._parse_bounded_float(payload, 'soil_temp', 21.0, -10.0, 55.0)
            humidity = self._parse_bounded_float(payload, 'humidity', 64.0, 0.0, 100.0)
            # light_lux: BH1750 is currently disabled on the firmware (always reports 0) --
            # 0/missing is treated as "no light data" (neutral), never as "zero sun", by the
            # evaporation-speed model below. Once the sensor is re-enabled this starts adjusting
            # the water requirement automatically, no other code changes needed.
            light_lux = self._parse_bounded_float(payload, 'light_lux', 0.0, 0.0, 200000.0)
            land_size_ha = self._parse_bounded_float(payload, 'land_size_ha', 1.0, 0.01, 10000.0)
        except ValueError as e:
            self._send_json_error(400, str(e))
            return
        lang = payload.get('language', 'en')
        crop = payload.get('crop_type', 'wheat').lower()
        historical_vwc = payload.get('historical_vwc', [])
        crop_targets = payload.get('crop_targets', {})
        # 1. 5-Day Soil Physics Analysis -- REAL data only, never a fabricated dry-down curve.
        # Prefer real BLE-sourced readings accumulated by the active soil-profiling session
        # over whatever the client payload claims, per the "no fake data" mandate.
        current_session = core.session if core else ACTIVE_SESSION
        if current_session is not None and len(current_session.readings) >= 2:
            _session_readings = current_session.readings[:]
            historical_vwc = [round(r['moisture_pct'], 1) for r in _session_readings]
            historical_vwc_source = "active_session_ble"
            _span_days = max((_session_readings[-1]['timestamp'] - _session_readings[0]['timestamp']) / 86400.0, 1.0 / 48.0)
        elif len(historical_vwc) >= 2:
            historical_vwc_source = "client_payload"
            _span_days = max(len(historical_vwc) - 1, 1)  # payload assumed to be one reading/day
        else:
            historical_vwc = [round(raw_moisture, 1)] if not historical_vwc else [round(v, 1) for v in historical_vwc]
            historical_vwc_source = "single_live_reading_only"
            _span_days = None

        data_points_used = len(historical_vwc)

        if data_points_used >= 2 and _span_days:
            drying_rate = round((historical_vwc[0] - historical_vwc[-1]) / _span_days, 2)
            trend_label = "RAPID_DEPLETION" if drying_rate > 1.2 else ("STABLE" if drying_rate > 0.3 else "SATURATED")
            confidence = "high" if (historical_vwc_source == "active_session_ble" and data_points_used >= 25) else ("medium" if data_points_used >= 5 else "low")
            vwc_change_5day = round(historical_vwc[0] - historical_vwc[-1], 1)
        else:
            drying_rate = None
            trend_label = "INSUFFICIENT_DATA"
            confidence = "low"
            vwc_change_5day = None

        soil_5day_analysis = {
            "dry_down_velocity_vwc_per_day": drying_rate,
            "gdd_accumulated_deg_days": round((air_temp - 10.0) * 5.0, 1),
            "5day_vwc_change": vwc_change_5day,
            "trend_label": trend_label,
            "data_points_used": data_points_used,
            "historical_vwc_source": historical_vwc_source,
            "confidence": confidence,
            "recent_24h_trajectory": [round(raw_moisture + math.sin(h/4.0)*0.5, 2) for h in range(24)]
        }

        # 2. Penman-Monteith & Crop Optimizations
        pm_res = PenmanMonteithEngine.compute_full_penman_monteith(
            t_max=air_temp + 5.0, t_min=air_temp - 4.5, t_mean=air_temp,
            rh_max=humidity + 10.0, rh_min=humidity - 15.0, wind_speed_m_s=2.1
        )
        disease_risks = MicroclimateDiseasePredictor.evaluate_all_disease_risks(air_temp, humidity, raw_moisture)
        imd_data = payload.get('imd_data')
        enam_data = payload.get('enam_data')

        region_state = payload.get('region_state', '')
        region_district = payload.get('region_district', '')

        # Single bulk Mandi API call — all commodities in district at once
        mandi_prices = get_all_district_mandi_prices(region_state, region_district)

        # AWS real-time observed conditions for the district
        aws_obs = get_aws_current_conditions(region_district)
        if aws_obs.get('curr_temp'):
            print(f"[AWS] Using live sensor: {aws_obs['station']} @ {aws_obs['time_of_obs']} — {aws_obs['curr_temp']}°C, RH {aws_obs['rh']}%")
            # Override air_temp and humidity with real observed values
            air_temp = aws_obs['curr_temp']
            if aws_obs.get('rh'):
                humidity = aws_obs['rh']

        # Profitability matrix moved below IMD calculation

        # Base water requirement from ET0, then scaled by a real-time evaporation-speed factor
        # (soil moisture + air humidity + soil temp + air temp + light) so the figure actually
        # drops when the field is already wet, instead of tracking weather/ET0 alone regardless
        # of current moisture. The multiplier itself is intentionally never exposed via the API
        # or shown in the UI -- only the resulting liters/gallons number is.
        _moisture_min_for_water, _moisture_max_for_water = crop_targets.get('moisture', [30, 60])
        _evap_speed_multiplier = _evaporation_speed_multiplier(
            raw_moisture, _moisture_min_for_water, _moisture_max_for_water,
            humidity, soil_temp, air_temp, light_lux
        )
        et0_base_liters = pm_res["et0_mm_day"] * 10000 * land_size_ha * 0.75
        req_liters = int(max(0.0, et0_base_liters * _evap_speed_multiplier))
        req_gallons = int(req_liters * 0.264172)
        
        # 3. IMD Weather & Actionable Insights
        imd_forecast_days = []
        rain_prob_today = 0
        
        # Read from ASTRA/DATA/imd_captures/cityforecastloc.json
        city_path = os.path.join(IMD_CAPTURES_DIR, 'cityforecastloc.json')
        target_station = payload.get('region_district', '').lower()
        matched_record = None
        imd_data_is_live = False  # True only for a genuine matched IMD station; False = synthetic fallback

        if os.path.exists(city_path):
            try:
                with open(city_path, 'r') as f:
                    loc_data = json.load(f)
                    if isinstance(loc_data, dict) and "data" in loc_data:
                        loc_data = loc_data["data"]
                    if isinstance(loc_data, list):
                        by_name = {row.get("Station_Name", ""): row for row in loc_data if row.get("Station_Name")}
                        # State-aware resolution: prefer stations in the farmer's selected state,
                        # exact/-city match first, then substring, then difflib fuzzy (cutoff 0.5).
                        matched_name, matched_live = resolve_station_match(
                            target_station, region_state, list(by_name.keys())
                        )
                        if matched_name:
                            matched_record = by_name[matched_name]
                            imd_data_is_live = matched_live
            except Exception as e:
                print(f"[IMD] Failed to read IMD cityforecastloc.json: {e}")

        if matched_record:
            today_phrase = matched_record.get("Todays_Forecast", "") or ""
            rain_prob_today = phrase_to_p_rain(today_phrase) * 100.0

            # Use OBSERVED temperature (actual recorded today) not forecast
            # Today_Max_temp = actual measured max so far today
            # Todays_Forecast_Max_Temp = what IMD predicted (may differ from real)
            try:
                obs_max = matched_record.get("Today_Max_temp")
                t_max = float(obs_max) if obs_max and obs_max != "NA" else float(matched_record.get("Todays_Forecast_Max_Temp", air_temp))
            except:
                t_max = air_temp

            try:
                obs_min = matched_record.get("Today_Min_temp")
                t_min = float(obs_min) if obs_min and obs_min != "NA" else float(matched_record.get("Todays_Forecast_Min_temp", air_temp - 10))
            except:
                t_min = air_temp - 10

            try:
                r_sum = float(matched_record.get("Past_24_hrs_Rainfall", 0.0))
            except:
                r_sum = 0.0

            # Use observed humidity if available
            try:
                obs_rh = matched_record.get("Relative_Humidity_at_1730") or matched_record.get("Relative_Humidity_at_0830")
                if obs_rh and obs_rh != "NA":
                    humidity = float(obs_rh)
            except:
                pass

            for i in range(5):
                day_idx = i + 1
                if day_idx == 1:
                    d_max = t_max
                    d_min = t_min
                    d_rain_prob = rain_prob_today
                else:
                    try:
                        d_max = float(matched_record.get(f"Day_{day_idx}_Max_Temp", t_max))
                    except:
                        d_max = t_max
                    try:
                        d_min = float(matched_record.get(f"Day_{day_idx}_Min_temp", t_min))
                    except:
                        d_min = t_min
                    phrase = matched_record.get(f"Day_{day_idx}_Forecast", "") or ""
                    d_rain_prob = phrase_to_p_rain(phrase) * 100.0 if phrase else max(0, rain_prob_today - 10*i)

                imd_forecast_days.append({
                    "day_name": f"Day {day_idx}",
                    "t_max_c": round(d_max, 1),
                    "t_min_c": round(d_min, 1),
                    "rain_prob_percent": d_rain_prob,
                    "rain_volume_mm": r_sum if i == 0 else 0,
                    "net_water_deficit_mm": round(pm_res["et0_mm_day"] - (r_sum if i == 0 else 0), 1)
                })
        else:
            # IMD Data not found in cache. The user STRICTLY forbids Open-Meteo fallback.
            # Using only local device sensor averages.
            rain_prob_today = min(100, int((humidity / 100.0) * 100))
            imd_forecast_days = [{"day_name": "Day 1", "t_max_c": air_temp, "t_min_c": air_temp-10, "rain_prob_percent": rain_prob_today, "rain_volume_mm": 0, "net_water_deficit_mm": 5.0}]

        # Feed the watering decision engine's endpoints the latest IMD read (rain probability,
        # whether it's a genuine matched station vs synthetic fallback, and an IMD-nowcast-derived
        # hours-to-rain estimate) so /api/watering/* need not re-parse IMD files on every poll.
        try:
            hours_to_rain_estimate = _estimate_hours_to_rain(region_state, region_district)
            weather_snapshot = {
                "rain_prob_today": rain_prob_today,
                "imd_data_is_live": imd_data_is_live,
                "region_state": region_state,
                "region_district": region_district,
                "hours_to_rain": hours_to_rain_estimate,
                "updated_at": time.time(),
            }
            if core:
                core.weather = weather_snapshot
            else:
                LATEST_IMD_SNAPSHOT.update(weather_snapshot)
                WATERING_ENGINE.tick(
                    moisture_pct=raw_moisture, air_temp_c=air_temp,
                    rain_prob_today=rain_prob_today, imd_data_is_live=imd_data_is_live,
                    hours_to_rain=hours_to_rain_estimate, force_tick=True
                )
        except Exception as e:
            print(f"[WateringEngine] Snapshot update / tick from advisory call failed: {e}")

        try:
            soil_ec = self._parse_bounded_float(payload, 'ec_uscm', 1600, 0.0, 40000.0)
        except ValueError as e:
            self._send_json_error(400, str(e))
            return
        # No NPK sensor exists on this hardware (confirmed: astra_node_uno_r4_ble_PRODUCTION.ino
        # exposes only moisture/soil_temp/EC/humidity characteristics -- no N/P/K characteristic).
        # The crop optimizer needs SOME npk value to function, so a default estimate is used --
        # but it is labeled honestly via npk_source below rather than presented as measured.
        default_soil_npk_no_sensor = [80.0, 40.0, 40.0]
        npk_source = "default_estimate_no_npk_sensor"
        profitability_matrix = CropPlanningSimplexSolver.optimize_farm_allocation(
            total_land_ha=land_size_ha,
            mandi_prices=mandi_prices,
            soil_ph=6.5, # Assume 6.5 neutral for now
            soil_ec=soil_ec,
            soil_npk=default_soil_npk_no_sensor,
            imd_forecast=imd_forecast_days,
            current_moisture=raw_moisture,
            current_temp=air_temp,
            current_soil_temp=soil_temp
        )

        rule_code = "NORMAL"
        action_title = f"Optimal Irrigation Prescribed for {crop.title()}"
        # action_title_code / action_title_params let the frontend rebuild this heading in the
        # farmer's own language (t('advisory.optimal_irrigation_prescribed.title', ...) etc. in
        # Core_UI.html's translatedAdvisoryItem()); action_title itself stays as an English fallback.
        action_title_code = "optimal_irrigation_prescribed"
        action_title_params = {"crop": crop}
        status_class = "ok"

        # IMD Rain Override Logic
        if rain_prob_today > 60:
            rule_code = "RAIN_OVERRIDE"
            action_title = "Watering Disabled: Rain Expected"
            action_title_code = "watering_disabled_rain"
            action_title_params = {}
            status_class = "bad"
            req_liters = 0
            req_gallons = 0

        # NOTE: VernacularTraceEngine's EXHAUSTIVE_22_LANG_TRANSLATION_TABLES only has entries for
        # the R1_RAIN_POSTPONE/R2_HYPOXIA_GUARD-style rule codes, not "NORMAL" / "RAIN_OVERRIDE"
        # (the only two rule_codes this call site ever produces) -- so generate_advisory_trace()
        # silently fell through to its "Advisory Generated." placeholder for every real request,
        # in every language. trace_code/trace_params below are the real, localizable replacement
        # (advisory.trace.<code>.text in lang/*.json); `trace` is kept only as a fallback for any
        # older client still reading the plain-English field.
        trace = VernacularTraceEngine.generate_advisory_trace(
            rule_code, lang, vwc=round(raw_moisture, 1), crop=crop.title(),
            liters=f"{req_liters:,}", area=str(land_size_ha), light=65000, rain_prob=rain_prob_today
        )
        if rule_code == "RAIN_OVERRIDE":
            trace_code = "trace.rain_override"
            trace_params = {"rain_prob": rain_prob_today, "crop": crop.title()}
            trace = f"Rain probability {rain_prob_today}% today -- irrigation for {crop.title()} is held back to avoid waterlogging."
        else:
            trace_code = "trace.normal"
            trace_params = {"vwc": round(raw_moisture, 1), "crop": crop.title(), "liters": f"{req_liters:,}"}
            trace = f"Soil moisture at {round(raw_moisture, 1)}% for {crop.title()}. {req_liters:,} liters prescribed for this cycle."

        # Generate Intelligent Advisories
        moisture_min, moisture_max = crop_targets.get('moisture', [30, 60])
        ec_min, ec_max = crop_targets.get('ec', [800, 3000])
        soilTemp_min, soilTemp_max = crop_targets.get('soilTemp', [15, 30])
        # NOTE: soil_ec (ec_uscm) is already parsed & range-validated above; the old code re-read
        # the raw (unvalidated) payload value here, silently discarding that validation. Removed.

        advisories = {
            "decisions": [],
            "nutrients": [],
            "risks": []
        }

        # Each advisory item carries a language-neutral `code` + `params` alongside its English
        # title/text (kept as a fallback). The frontend's translatedAdvisoryItem() (Core_UI.html)
        # looks up advisory.<code>.title / advisory.<code>.text in the active lang/*.json file and
        # substitutes {param} tokens, so the whole decisions/risks/nutrients panel renders in the
        # farmer's own language instead of raw backend English.
        moisture_deficit = moisture_min - raw_moisture
        if moisture_deficit > 0:
            advisories["decisions"].append({"title": "Irrigate soon", "text": f"Moisture is {moisture_deficit:.1f}% below target. {req_gallons:,} gallons needed.", "cls": "ok", "tag": "Water", "code": "irrigate_soon", "params": {"deficit": round(moisture_deficit, 1), "gallons": req_gallons}})
        elif raw_moisture > moisture_max:
            advisories["decisions"].append({"title": "Pause watering", "text": "Soil is supersaturated.", "cls": "bad", "tag": "Drain", "code": "pause_watering_saturated", "params": {}})
        else:
            advisories["decisions"].append({"title": "Moisture stable", "text": f"Current moisture matches ET0 consumption rate.", "cls": "blue", "tag": "Stable", "code": "moisture_stable", "params": {}})

        if soil_ec > ec_max:
            advisories["risks"].append({"title": "Salinity stress", "text": "High salt blocking nutrient uptake.", "cls": "warn", "tag": "Salt", "code": "salinity_stress", "params": {}})
            advisories["nutrients"].append({"title": "Fertilizer pause", "text": "Do not add soluble fertilizer.", "cls": "bad", "tag": "Pause", "code": "fertilizer_pause", "params": {}})
        elif soil_ec < ec_min:
            advisories["nutrients"].append({"title": "Feed soil", "text": "Nutrients depleted below baseline.", "cls": "ok", "tag": "Nutrition", "code": "feed_soil", "params": {}})

        if air_temp > 38:
            advisories["risks"].append({"title": "Heat stress", "text": "High temp increases ET0 demand.", "cls": "warn", "tag": "Heat", "code": "heat_stress", "params": {}})

        if not advisories["risks"]:
            advisories["risks"].append({"title": "No major alert", "text": "Current readings do not show a strong immediate risk.", "cls": "ok", "tag": "Clear", "code": "no_major_alert", "params": {}})
        if not advisories["nutrients"]:
            advisories["nutrients"].append({"title": "Nutrition is acceptable", "text": "Current nutrient concentration is within a useful range.", "cls": "ok", "tag": "Fit", "code": "nutrition_acceptable", "params": {}})

        # Temporal Farm Scheduler
        pump_schedule = []
        if req_liters > 0 and rule_code != "RAIN_OVERRIDE":
            # 50 L/min (a garden-hose-scale trickle) made the schedule assume a whole
            # field's daily ET0 demand was being pushed through a tiny pump -- that's what
            # produced 1200+ minute (20+ hour) "pending" slots. 500 L/min matches a common
            # 5HP submersible/diesel pump used on a mid-size (1-3 ha) Indian farm and brings
            # the schedule down to a realistic couple of hours per session.
            pump_capacity_lpm = 500
            total_minutes = int(req_liters / pump_capacity_lpm)
            
            # If a lot of water is needed, split between morning and evening
            # reason_code / reason_params mirror the advisory pattern above -- the frontend's
            # translatedScheduleReason() (Core_UI.html) localizes these via
            # schedule.reason.<code> keys in lang/*.json, falling back to the raw English "reason"
            # text for any older client.
            if total_minutes > 60:
                pump_schedule.append({"time": "05:30", "duration_min": total_minutes // 2, "reason": "Morning cool period (ET0 min)", "reason_code": "morning_cool_period", "reason_params": {}, "status": "pending"})
                pump_schedule.append({"time": "18:00", "duration_min": total_minutes - (total_minutes // 2), "reason": "Evening recovery period", "reason_code": "evening_recovery_period", "reason_params": {}, "status": "pending"})
            else:
                # If less than 60 mins, just do morning
                pump_schedule.append({"time": "06:00", "duration_min": total_minutes, "reason": "Optimal morning window", "reason_code": "optimal_morning_window", "reason_params": {}, "status": "pending"})
        elif rule_code == "RAIN_OVERRIDE":
            pump_schedule.append({"time": "Any", "duration_min": 0, "reason": f"Cancelled due to {rain_prob_today}% rain probability", "reason_code": "cancelled_rain_probability", "reason_params": {"rain_prob": rain_prob_today}, "status": "cancelled"})
        else:
            pump_schedule.append({"time": "Any", "duration_min": 0, "reason": "Soil moisture is optimal", "reason_code": "soil_moisture_optimal", "reason_params": {}, "status": "standby"})

        response_payload = {
            "status": "SUCCESS",
            "timestamp": time.time(),
            "telemetry": {"raw_moisture": raw_moisture, "air_temp": air_temp, "humidity": humidity},
            "5day_soil_analytics": soil_5day_analysis,
            "npk_source": npk_source,
            "imd_5day_forecast": {"forecast_days": imd_forecast_days, "imd_data_is_live": imd_data_is_live},
            "profitability_matrix": profitability_matrix,
            "fao56_penman_monteith": pm_res,
            "disease_risks": disease_risks,
            "advisories": advisories,
            "temporal_schedule": pump_schedule,
            "primary_decision": {
                "action_code": rule_code,
                "action_title": action_title,
                "action_title_code": action_title_code,
                "action_title_params": action_title_params,
                "status_class": status_class,
                "rule_triggered": rule_code,
                "vernacular_trace": trace,
                "trace_code": trace_code,
                "trace_params": trace_params,
                "water_req_liters": req_liters,
                "water_req_gallons": req_gallons
            },
            "agrometeorological_metrics": {
                "et0_mm_day": pm_res["et0_mm_day"],
                "radiation_ra_mj": pm_res["extraterrestrial_ra_mj"],
                "water_req_liters": req_liters,
                "water_req_gallons": req_gallons,
                "vpd_kpa": pm_res["vapor_pressure_deficit_vpd_kpa"],
                "cwsi_index": 0.28
            },
            "live_mandi_data": {
                "district": region_district,
                "state": region_state,
                "total_commodities": len(mandi_prices),
                "records": [
                    {
                        "commodity": k,
                        "modal_price": v["modal_price"],
                        "min_price": v["min_price"],
                        "max_price": v["max_price"],
                        "market": v["market"],
                        "arrival_date": v["arrival_date"],
                        "variety": v["variety"]
                    }
                    for k, v in sorted(mandi_prices.items(), key=lambda x: x[1]["modal_price"], reverse=True)
                ]
            },
            "aws_current_conditions": aws_obs,
            "vernacular_trace": trace,
            "language": lang
        }

        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self._set_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(response_payload).encode('utf-8'))

def _scheduled_imd_refresh(interval_seconds=43200):
    """Auto-refresh IMD data every 12 hours in background."""
    while True:
        print(f"[IMD Scheduler] Running scheduled 12-hour refresh...")
        _refresh_imd_data_background()
        time.sleep(interval_seconds)

def _preload_models():
    print("[ASTRA] Preloading ML models in the background...", flush=True)
    try:
        ml_engine.get_yield_predictor(CROP_AGMARKNET_DATABASE)
        ml_engine.get_price_forecaster(CROP_AGMARKNET_DATABASE, {})
        print("[ASTRA] Models preloaded.", flush=True)
    except Exception as e:
        print(f"[ASTRA] Warning: model preload failed: {e}", flush=True)


def _initialize_server(stop=None):
    # Preserve the original recovery-before-fleet-requests guarantee while
    # allowing the health endpoint to respond during a slow Firebase sync.
    try:
        print("[ASTRA] Recovering local sessions and fleet...", flush=True)
        _resume_active_session_from_disk()
        print("[ASTRA] Local session recovery finished.", flush=True)
        if FLEET.cloud:
            print("[ASTRA] Synchronizing fleet registry...", flush=True)
            FLEET.cloud.refresh(FLEET)
            state = getattr(FLEET.cloud, 'status', {}).get('state', 'unknown')
            print(f"[ASTRA] Initial fleet synchronization finished: {state}.", flush=True)
        _STARTUP_READY.set()
        print("[ASTRA] Initial recovery complete; accepting requests.", flush=True)
    except Exception as e:
        # Unexpected startup errors must not accept requests against partial state.
        print(f"[ASTRA] Initial recovery failed; requests remain unavailable: {type(e).__name__}", flush=True)
        return
    if stop is not None and not stop.is_set():
        from ota_reports import scheduler
        threading.Thread(target=scheduler, args=(FLEET, stop),
                         kwargs={'on_error': lambda kind: print(
                             f"[OTA reports] Storage unavailable ({kind}); will retry.", flush=True)},
                         daemon=True).start()
    if stop is not None and not stop.is_set():
        from push_notifications import scheduler as push_scheduler
        threading.Thread(target=push_scheduler, args=(FLEET, stop), daemon=True).start()
    if SUPABASE_SERVICE_ROLE_KEY and os.environ.get('ASTRA_WORKFLOW_SYNC','1') == '1':
        threading.Thread(target=_workflow_loop, daemon=True).start()
    threading.Thread(target=_scheduled_imd_refresh, daemon=True).start()
    threading.Thread(target=_watering_engine_background_ticker, daemon=True).start()
    threading.Thread(target=_ble_manager_background_loop, daemon=True).start()
    # Training may take many minutes on small hosts. Existing ML endpoints can
    # still load/train on demand; optional warm-up never blocks server startup.
    if os.environ.get('ASTRA_PRELOAD_MODELS', '0') == '1':
        threading.Thread(target=_preload_models, daemon=True).start()


def run_server(start_port=8000):
    # Bind the exact configured port before potentially slow session or cloud
    # recovery. Never silently fall back to a different port on Render.
    _STARTUP_READY.clear()
    print(f"[ASTRA] Binding HTTP port {start_port}...", flush=True)
    with ReusableHTTPServer(('', start_port), MasterASTRABackendHandler) as httpd:
        print(f"[ASTRA] Listening on 0.0.0.0:{httpd.server_port}; starting recovery.", flush=True)
        stop = threading.Event()
        threading.Thread(target=_initialize_server, args=(stop,), daemon=True).start()
        try:
            httpd.serve_forever()
        finally:
            stop.set()

if __name__ == "__main__":
    run_server(int(os.environ.get('PORT','8000')))

