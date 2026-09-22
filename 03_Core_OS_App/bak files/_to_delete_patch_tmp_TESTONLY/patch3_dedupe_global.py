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

old = "        if parsed_path == '/api/analysis-start':\n            global ACTIVE_SESSION\n            days = int(payload.get('days', 5))"
new = "        if parsed_path == '/api/analysis-start':\n            days = int(payload.get('days', 5))"
src = replace_once(src, old, new, "remove_dup_global_in_analysis_start")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] removed redundant inner global statement.")
