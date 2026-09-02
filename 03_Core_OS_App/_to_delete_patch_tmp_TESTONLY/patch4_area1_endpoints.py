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

# 1. Add a JSON-error helper + a small range-validated float parser next to _set_cors_headers.
old_a = """    def _set_cors_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')"""
new_a = """    def _set_cors_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')

    def _send_json_error(self, code, message):
        \"\"\"Send a clean {"error": message} JSON response instead of letting an exception propagate.\"\"\"
        try:
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"error": message}).encode('utf-8'))
        except Exception as e:
            print(f"[API] Failed to send error response: {e}")

    def _parse_bounded_float(self, payload, field, default, lo, hi):
        \"\"\"Parse payload[field] as float, validating it falls within [lo, hi].
        Raises ValueError with a farmer-readable message on bad/missing/out-of-range input.\"\"\"
        raw = payload.get(field, default)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"'{field}' must be a number, got {raw!r}")
        if not (lo <= value <= hi):
            raise ValueError(f"'{field}' value {value} is outside the valid range [{lo}, {hi}]")
        return value"""
src = replace_once(src, old_a, new_a, "handler_json_error_helper")

# 2. /api/sensor-reading: validate ranges, wrap in try/except, return 400 on bad input.
old_b = """        # ── Route: /api/sensor-reading ────────────────────────────────────────
        if parsed_path == '/api/sensor-reading':
            moisture = float(payload.get('moisture_pct', 45))
            soil_temp = float(payload.get('soil_temp_c', 21))
            air_temp = float(payload.get('air_temp_c', 25))
            humidity = float(payload.get('humidity_pct', 60))
            READINGS_30MIN.append({'moisture_pct': moisture, 'soil_temp_c': soil_temp, 'air_temp_c': air_temp, 'humidity_pct': humidity, 'timestamp': time.time()})
            if ACTIVE_SESSION:
                ACTIVE_SESSION.add_reading(moisture, soil_temp, air_temp, humidity)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            response = {"status": "SUCCESS", "message": "Reading stored", "buffer_count": len(READINGS_30MIN), "session_progress": ACTIVE_SESSION.get_summary() if ACTIVE_SESSION else None}
            self.wfile.write(json.dumps(response).encode('utf-8'))
            return"""
new_b = """        # ── Route: /api/sensor-reading ────────────────────────────────────────
        if parsed_path == '/api/sensor-reading':
            try:
                moisture = self._parse_bounded_float(payload, 'moisture_pct', 45, 0.0, 100.0)
                soil_temp = self._parse_bounded_float(payload, 'soil_temp_c', 21, -10.0, 55.0)
                air_temp = self._parse_bounded_float(payload, 'air_temp_c', 25, -10.0, 55.0)
                humidity = self._parse_bounded_float(payload, 'humidity_pct', 60, 0.0, 100.0)
            except ValueError as e:
                self._send_json_error(400, str(e))
                return
            READINGS_30MIN.append({'moisture_pct': moisture, 'soil_temp_c': soil_temp, 'air_temp_c': air_temp, 'humidity_pct': humidity, 'timestamp': time.time()})
            if ACTIVE_SESSION:
                ACTIVE_SESSION.add_reading(moisture, soil_temp, air_temp, humidity)
            WATERING_ENGINE.tick(moisture_pct=moisture, air_temp_c=air_temp)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            response = {"status": "SUCCESS", "message": "Reading stored", "buffer_count": len(READINGS_30MIN), "session_progress": ACTIVE_SESSION.get_summary() if ACTIVE_SESSION else None}
            self.wfile.write(json.dumps(response).encode('utf-8'))
            return"""
src = replace_once(src, old_b, new_b, "sensor_reading_route")

# 3. /api/analysis-start: validate 'days', wrap in try/except.
old_c = """        # ── Route: /api/analysis-start ────────────────────────────────────────
        if parsed_path == '/api/analysis-start':
            days = int(payload.get('days', 5))
            if days < 1 or days > 7:
                days = 5
            ACTIVE_SESSION = AnalysisSession('session_' + str(int(time.time())), target_days=days)"""
new_c = """        # ── Route: /api/analysis-start ────────────────────────────────────────
        if parsed_path == '/api/analysis-start':
            try:
                days = int(payload.get('days', 5))
            except (TypeError, ValueError):
                self._send_json_error(400, f"'days' must be an integer, got {payload.get('days')!r}")
                return
            if days < 1 or days > 7:
                self._send_json_error(400, f"'days' must be between 1 and 7 (farmer picks a 1-7 day run), got {days}")
                return
            ACTIVE_SESSION = AnalysisSession('session_' + str(int(time.time())), target_days=days)"""
src = replace_once(src, old_c, new_c, "analysis_start_route")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] Area 1 endpoint validation patched.")
