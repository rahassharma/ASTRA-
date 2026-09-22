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

old = '''        else:
            # IMD Data not found in cache. The user STRICTLY forbids Open-Meteo fallback.
            # Using only local device sensor averages.
            rain_prob_today = min(100, int((humidity / 100.0) * 100))
            imd_forecast_days = [{"day_name": "Day 1", "t_max_c": air_temp, "t_min_c": air_temp-10, "rain_prob_percent": rain_prob_today, "rain_volume_mm": 0, "net_water_deficit_mm": 5.0}]

        tds_ppm = float(payload.get('tds_ppm', 800))'''

new = '''        else:
            # IMD Data not found in cache. The user STRICTLY forbids Open-Meteo fallback.
            # Using only local device sensor averages.
            rain_prob_today = min(100, int((humidity / 100.0) * 100))
            imd_forecast_days = [{"day_name": "Day 1", "t_max_c": air_temp, "t_min_c": air_temp-10, "rain_prob_percent": rain_prob_today, "rain_volume_mm": 0, "net_water_deficit_mm": 5.0}]

        # Feed the watering decision engine's endpoints the latest IMD read (rain probability,
        # whether it's a genuine matched station vs synthetic fallback, and an IMD-nowcast-derived
        # hours-to-rain estimate) so /api/watering/* need not re-parse IMD files on every poll.
        try:
            hours_to_rain_estimate = _estimate_hours_to_rain(region_state, region_district)
            LATEST_IMD_SNAPSHOT.update({
                "rain_prob_today": rain_prob_today,
                "imd_data_is_live": imd_data_is_live,
                "region_state": region_state,
                "region_district": region_district,
                "hours_to_rain": hours_to_rain_estimate,
                "updated_at": time.time(),
            })
            WATERING_ENGINE.tick(
                moisture_pct=raw_moisture, air_temp_c=air_temp,
                rain_prob_today=rain_prob_today, imd_data_is_live=imd_data_is_live,
                hours_to_rain=hours_to_rain_estimate, force_tick=True
            )
        except Exception as e:
            print(f"[WateringEngine] Snapshot update / tick from advisory call failed: {e}")

        tds_ppm = float(payload.get('tds_ppm', 800))'''
src = replace_once(src, old, new, "latest_imd_snapshot_update")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] LATEST_IMD_SNAPSHOT + watering engine tick wired into the advisory computation.")
