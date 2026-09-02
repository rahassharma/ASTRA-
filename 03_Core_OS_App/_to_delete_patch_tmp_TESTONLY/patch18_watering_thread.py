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

old = """    # Start 12-hour IMD auto-refresh loop
    threading.Thread(target=_scheduled_imd_refresh, daemon=True).start()"""
new = """    # Start 12-hour IMD auto-refresh loop
    threading.Thread(target=_scheduled_imd_refresh, daemon=True).start()

    # Start the watering decision engine's background ticker (resolves WAIT_RECHECK /
    # ASK_FARMER deadlines in real time even without HTTP traffic).
    threading.Thread(target=_watering_engine_background_ticker, daemon=True).start()"""
src = replace_once(src, old, new, "watering_ticker_thread_start")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] watering engine background ticker thread started in run_server().")
