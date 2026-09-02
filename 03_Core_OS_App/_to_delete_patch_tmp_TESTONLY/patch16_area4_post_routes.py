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

old = '''        # ── Route: /api/analysis-status ────────────────────────────────────────
        if parsed_path == '/api/analysis-status':
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            summary = ACTIVE_SESSION.get_summary() if ACTIVE_SESSION else {"status": "NO_SESSION", "message": "No analysis session active"}
            self.wfile.write(json.dumps(summary).encode('utf-8'))
            return

        raw_moisture = float(payload.get('raw_moisture', 42.5))'''

new = '''        # ── Route: /api/analysis-status ────────────────────────────────────────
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

            decision = WATERING_ENGINE.tick(
                moisture_pct=moisture_pct, air_temp_c=air_temp_c,
                rain_prob_today=rain_prob_today, imd_data_is_live=imd_data_is_live,
                hours_to_rain=hours_to_rain, force_tick=True
            )
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self._set_cors_headers()
            self.end_headers()
            status = WATERING_ENGINE.get_status()
            response = {
                "should_water": decision.get("should_water") if decision else None,
                "reason": decision.get("reason") if decision else "No decision yet -- no telemetry available.",
                "state": status["state"],
                "confidence": decision.get("confidence") if decision else None,
                "pending_deadline": status["pending_deadline"],
            }
            self.wfile.write(json.dumps(response).encode('utf-8'))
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

        raw_moisture = float(payload.get('raw_moisture', 42.5))'''
src = replace_once(src, old, new, "watering_post_routes")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] POST /api/watering/decision, /api/watering/override, /api/watering/farmer-response added.")
