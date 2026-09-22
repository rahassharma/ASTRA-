#!/usr/bin/env python3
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

old = '''# ==================================================================================================
# MODULE 8: ASTRASERVER — MULTI-THREADED REUSABLE REST API GATEWAY
# ==================================================================================================

class ReusableHTTPServer(HTTPServer):
    allow_reuse_address = True'''

new = '''# ==================================================================================================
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
        self._lock = threading.Lock()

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
            if ACTIVE_SESSION and len(ACTIVE_SESSION.readings) >= 2:
                recent = ACTIVE_SESSION.readings[-6:]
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

            if moisture_pct >= self.MOISTURE_THRESHOLD:
                self.state = "idle"
                self.pending_deadline = None
                self._record_decision(False, f"Soil moisture {moisture_pct:.1f}% is at/above the {self.MOISTURE_THRESHOLD:.0f}% threshold.", 0.9)
                return self.last_decision

            rain_expected = bool(rain_prob_today is not None and rain_prob_today > 50)
            live_conf_bonus = 0.15 if imd_data_is_live else -0.15  # be more conservative on the synthetic fallback

            if not rain_expected:
                self.state = "idle"
                self.pending_deadline = None
                conf = max(0.3, min(0.95, 0.75 + live_conf_bonus))
                self._record_decision(True, f"Moisture {moisture_pct:.1f}% is below threshold and no rain is expected today.", conf)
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
# MODULE 8: ASTRASERVER — MULTI-THREADED REUSABLE REST API GATEWAY
# ==================================================================================================

class ReusableHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    allow_reuse_address = True
    daemon_threads = True'''

src = replace_once(src, old, new, "watering_engine_and_module8_header")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] WateringDecisionEngine + nowcast helpers inserted; ReusableHTTPServer made multi-threaded (Area 5 partial).")
