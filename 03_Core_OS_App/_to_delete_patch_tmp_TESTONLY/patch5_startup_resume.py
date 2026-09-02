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

old = """def run_server(start_port=8000):
    # Start 12-hour IMD auto-refresh loop
    threading.Thread(target=_scheduled_imd_refresh, daemon=True).start()"""
new = """def run_server(start_port=8000):
    # Recover any in-progress multi-day soil analysis session from disk (crash/restart survival)
    _resume_active_session_from_disk()

    # Start 12-hour IMD auto-refresh loop
    threading.Thread(target=_scheduled_imd_refresh, daemon=True).start()"""
src = replace_once(src, old, new, "run_server_resume_hook")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] startup resume hook added.")
