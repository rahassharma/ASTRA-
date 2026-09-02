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

old = """        raw_moisture = float(payload.get('raw_moisture', 42.5))
        air_temp = float(payload.get('air_temp', 31.2))
        humidity = float(payload.get('humidity', 64.0))
        lang = payload.get('language', 'en')
        crop = payload.get('crop_type', 'wheat').lower()
        land_size_ha = float(payload.get('land_size_ha', 1.0))
        historical_vwc = payload.get('historical_vwc', [])
        crop_targets = payload.get('crop_targets', {})"""
new = """        # ── Route: /api/compute-full-advisory (explicit path check; everything else -> 404) ──
        if parsed_path != '/api/compute-full-advisory':
            self._send_json_error(404, f"Unknown POST endpoint: {parsed_path}")
            return

        try:
            raw_moisture = self._parse_bounded_float(payload, 'raw_moisture', 42.5, 0.0, 100.0)
            air_temp = self._parse_bounded_float(payload, 'air_temp', 31.2, -10.0, 55.0)
            humidity = self._parse_bounded_float(payload, 'humidity', 64.0, 0.0, 100.0)
            land_size_ha = self._parse_bounded_float(payload, 'land_size_ha', 1.0, 0.01, 10000.0)
        except ValueError as e:
            self._send_json_error(400, str(e))
            return
        lang = payload.get('language', 'en')
        crop = payload.get('crop_type', 'wheat').lower()
        historical_vwc = payload.get('historical_vwc', [])
        crop_targets = payload.get('crop_targets', {})"""
src = replace_once(src, old, new, "compute_full_advisory_path_guard_and_validation")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] /api/compute-full-advisory explicit path check + input validation added; other POST paths now 404.")
