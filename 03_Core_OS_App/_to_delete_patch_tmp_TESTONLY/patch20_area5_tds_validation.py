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

old = """        tds_ppm = float(payload.get('tds_ppm', 800))
        # NPK is currently missing from payload, use a mock optimal for the field for now."""
new = """        try:
            tds_ppm = self._parse_bounded_float(payload, 'tds_ppm', 800, 0.0, 20000.0)
        except ValueError as e:
            self._send_json_error(400, str(e))
            return
        # NPK is currently missing from payload, use a mock optimal for the field for now."""
src = replace_once(src, old, new, "tds_ppm_validation")

# Remove the pre-existing redundant re-assignment further down that silently clobbered the
# validated float tds_ppm with the raw (possibly-string, unvalidated) payload value again.
old_dup = """        soilTemp_min, soilTemp_max = crop_targets.get('soilTemp', [15, 30])
        tds_ppm = payload.get('tds_ppm', 800)

        advisories = {"""
new_dup = """        soilTemp_min, soilTemp_max = crop_targets.get('soilTemp', [15, 30])
        # NOTE: tds_ppm is already parsed & range-validated above; the old code re-read the raw
        # (unvalidated) payload value here, silently discarding that validation. Removed.

        advisories = {"""
src = replace_once(src, old_dup, new_dup, "remove_duplicate_tds_ppm_reassignment")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] tds_ppm validated (0-20000 ppm).")
