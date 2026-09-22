#!/usr/bin/env python3
"""Surgical patch script - Area 1: soil profiling cadence + persistence + pre-existing global bug fix.
Reads astra_backend.py, applies exact string replacements, writes back. Aborts if any anchor
is not found exactly once (so we never silently corrupt the file)."""
import sys

PATH = "astra_backend.py"

with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

def replace_once(src, old, new, label):
    n = src.count(old)
    if n != 1:
        print(f"[ABORT] anchor '{label}' found {n} times (expected 1)")
        sys.exit(1)
    return src.replace(old, new, 1)

# ---------------------------------------------------------------------------
# 1. Module-level constant + comment update near READINGS_30MIN
# ---------------------------------------------------------------------------
old1 = """# Buffer for 30-minute rolling analysis (6 readings @ 5-min intervals)
READINGS_30MIN = deque(maxlen=6)
LAST_ANALYSIS_TIME = time.time()"""
new1 = """# Buffer for 30-minute rolling analysis (6 readings @ 5-min intervals)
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

def _session_meta_path(session_id):
    return os.path.join(SOIL_DATA_DIR, f"session_{session_id}_meta.json")

def _session_day_path(session_id, day_n):
    return os.path.join(SOIL_DATA_DIR, f"session_{session_id}_day{day_n}.json")"""
src = replace_once(src, old1, new1, "readings_30min_block")

# ---------------------------------------------------------------------------
# 2. AnalysisSession: cadence formula + persistence hooks
# ---------------------------------------------------------------------------
old2a = '''    def __init__(self, session_id, target_days=5):
        self.session_id = session_id
        self.target_days = target_days
        self.start_time = time.time()
        self.readings = []
        self.target_readings = target_days * 288  # 288 readings/day @ 5-min intervals'''
new2a = '''    def __init__(self, session_id, target_days=5, start_time=None):
        self.session_id = session_id
        self.target_days = target_days
        self.start_time = start_time if start_time is not None else time.time()
        self.readings = []
        self.target_readings = target_days * 25  # 25 readings/day @ 30-min intervals (SAMPLE_INTERVAL_SECONDS)'''
src = replace_once(src, old2a, new2a, "AnalysisSession_init")

old2 = '''    def add_reading(self, moisture, soil_temp, air_temp, humidity):
        self.readings.append({'moisture_pct': moisture, 'soil_temp_c': soil_temp, 'air_temp_c': air_temp, 'humidity_pct': humidity, 'timestamp': time.time()})'''
new2 = '''    def add_reading(self, moisture, soil_temp, air_temp, humidity, persist=True):
        reading = {'moisture_pct': moisture, 'soil_temp_c': soil_temp, 'air_temp_c': air_temp, 'humidity_pct': humidity, 'timestamp': time.time()}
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
    '''
src = replace_once(src, old2, new2, "AnalysisSession_class")

# ---------------------------------------------------------------------------
# 3. Startup resume helper (module-level function, placed right after ACTIVE_SESSION = None)
# ---------------------------------------------------------------------------
old3 = "ACTIVE_SESSION = None\n"
new3 = """ACTIVE_SESSION = None

def _resume_active_session_from_disk():
    \"\"\"On backend startup, look for the most recently-touched incomplete analysis
    session on disk and rehydrate it into ACTIVE_SESSION instead of starting from zero.\"\"\"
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
"""
src = replace_once(src, old3, new3, "active_session_none")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)

print("[OK] Area 1 (part A: session/persistence) patched.")
