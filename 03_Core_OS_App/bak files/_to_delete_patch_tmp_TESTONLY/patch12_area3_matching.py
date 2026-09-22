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

old = '''        # Read from ASTRA/DATA/imd_captures/cityforecastloc.json
        city_path = os.path.join(IMD_CAPTURES_DIR, 'cityforecastloc.json')
        target_station = payload.get('region_district', '').lower()
        matched_record = None

        if os.path.exists(city_path):
            try:
                with open(city_path, 'r') as f:
                    loc_data = json.load(f)
                    if isinstance(loc_data, dict) and "data" in loc_data:
                        loc_data = loc_data["data"]
                    if isinstance(loc_data, list):
                        # First pass: look for exact match or "-city" match
                        for row in loc_data:
                            st_name = row.get("Station_Name", "").lower()
                            if st_name == target_station or st_name == f"{target_station}-city":
                                matched_record = row
                                break
                        # Second pass: fallback to substring match if no city match
                        if not matched_record:
                            for row in loc_data:
                                st_name = row.get("Station_Name", "").lower()
                                if target_station in st_name or st_name in target_station:
                                    matched_record = row
                                    break
            except Exception as e:
                print(f"[IMD] Failed to read IMD cityforecastloc.json: {e}")

        if matched_record:'''
new = '''        # Read from ASTRA/DATA/imd_captures/cityforecastloc.json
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

        if matched_record:'''
src = replace_once(src, old, new, "imd_station_matching_block")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] IMD station matching rewired to use state-aware fuzzy resolver.")
