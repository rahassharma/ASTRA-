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

old = '            "imd_5day_forecast": {"forecast_days": imd_forecast_days},'
new = '            "imd_5day_forecast": {"forecast_days": imd_forecast_days, "imd_data_is_live": imd_data_is_live},'
src = replace_once(src, old, new, "imd_data_is_live_in_response")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] imd_data_is_live threaded into the advisory response payload.")
