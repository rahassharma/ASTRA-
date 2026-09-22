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

old = """        elif path in ['/api/v1/vernacular/languages', '/api/languages']:
            res = {"languages": SCHEDULED_LANGUAGES_MASTER}
        else:"""
new = """        elif path in ['/api/v1/vernacular/languages', '/api/languages']:
            res = {"languages": SCHEDULED_LANGUAGES_MASTER}
        elif path == '/api/watering/decision':
            # Safe-to-poll status read -- does NOT force a fresh tick, just reports current engine state.
            res = WATERING_ENGINE.get_status()
        else:"""
src = replace_once(src, old, new, "watering_get_route")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] GET /api/watering/decision route added.")
