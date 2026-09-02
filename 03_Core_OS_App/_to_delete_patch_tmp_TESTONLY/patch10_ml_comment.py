#!/usr/bin/env python3
import sys
PATH = "ml_engine.py"
with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

def replace_once(src, old, new, label):
    n = src.count(old)
    if n != 1:
        print(f"[ABORT] anchor '{label}' found {n} times (expected 1)")
        sys.exit(1)
    return src.replace(old, new, 1)

old = """    def _generate_synthetic_data(self, crop_key, info, n_samples=2000):
        opt_n, opt_p, opt_k = info.get("npk_opt", [100, 50, 50])
        base_yield = info["yield"]"""
new = """    def _generate_synthetic_data(self, crop_key, info, n_samples=2000):
        # NOTE: honesty comment (not a functional change) -- this training data is synthetic,
        # generated around the baseline agronomic figures in CROP_AGMARKNET_DATABASE, not
        # measured field data. The Random Forest learns the *shape* of NPK/weather response
        # around that baseline; it is not trained on real yield records.
        opt_n, opt_p, opt_k = info.get("npk_opt", [100, 50, 50])
        base_yield = info["yield"]"""
src = replace_once(src, old, new, "ml_synthetic_data_comment")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] honesty comment added to ml_engine.py.")
