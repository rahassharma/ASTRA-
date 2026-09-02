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

old = "    def do_POST(self):\n        content_length = int(self.headers.get('Content-Length', 0))"
new = "    def do_POST(self):\n        global ACTIVE_SESSION\n        content_length = int(self.headers.get('Content-Length', 0))"
src = replace_once(src, old, new, "do_POST_global_decl")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] global ACTIVE_SESSION declaration fix applied.")
