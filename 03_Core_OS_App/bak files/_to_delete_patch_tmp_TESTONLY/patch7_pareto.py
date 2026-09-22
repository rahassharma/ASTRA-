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

# ---------------------------------------------------------------------------
# 1. Module-level fitness helpers, inserted right before the solver class.
# ---------------------------------------------------------------------------
old1 = "class CropPlanningSimplexSolver:\n    \"\"\"Linear Programming Crop Optimization Solver maximizing Total Net Profit (₹).\"\"\""
new1 = '''def _range_fitness(value, lo, hi):
    """Continuous 0-1 closeness score to an optimal [lo, hi] range (Gaussian around the center)."""
    if hi <= lo:
        return 1.0
    center = (lo + hi) / 2.0
    half = (hi - lo) / 2.0
    sigma = max(half * 0.75, 0.01)
    z = (value - center) / sigma
    return math.exp(-0.5 * z * z)

def _salinity_fitness(value, limit):
    """Tolerance-decay 0-1 score: 1.0 at zero salinity, decaying towards the crop's tolerance limit."""
    if limit <= 0:
        return 1.0
    frac = max(0.0, min(1.0, value / limit))
    return max(0.0, 1.0 - frac * 0.6)

def _compute_soil_fitness(info, soil_ph, soil_salinity, current_moisture, current_temp):
    """Continuous 0-1 agronomic suitability score (not just pass/fail) blending moisture, temp,
    pH and salinity closeness to the crop's optimal ranges."""
    ph_min, ph_max = info.get("ph_range", [5.5, 7.5])
    salinity_limit = info.get("salinity_limit", 2000)
    m_min, m_max = info.get("moisture_opt", [20.0, 60.0])
    t_min, t_max = info.get("temp_opt", [15.0, 35.0])

    moisture_f = _range_fitness(current_moisture, m_min, m_max)
    temp_f = _range_fitness(current_temp, t_min, t_max)
    ph_f = _range_fitness(soil_ph, ph_min, ph_max)
    salinity_f = _salinity_fitness(soil_salinity, salinity_limit)

    fitness = (moisture_f + temp_f + ph_f + salinity_f) / 4.0
    return max(0.0, min(1.0, fitness))

class CropPlanningSimplexSolver:
    """Linear Programming Crop Optimization Solver maximizing Total Net Profit (₹)."""'''
src = replace_once(src, old1, new1, "solver_class_header_plus_helpers")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] fitness helper functions inserted.")
