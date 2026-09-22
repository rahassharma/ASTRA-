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

old = """        profitability_matrix = CropPlanningSimplexSolver.optimize_farm_allocation(
            total_land_ha=land_size_ha,
            mandi_prices=mandi_prices,
            soil_ph=6.5, # Assume 6.5 neutral for now
            soil_salinity=tds_ppm,
            soil_npk=mock_soil_npk,
            imd_forecast=imd_forecast_days
        )"""
new = """        profitability_matrix = CropPlanningSimplexSolver.optimize_farm_allocation(
            total_land_ha=land_size_ha,
            mandi_prices=mandi_prices,
            soil_ph=6.5, # Assume 6.5 neutral for now
            soil_salinity=tds_ppm,
            soil_npk=mock_soil_npk,
            imd_forecast=imd_forecast_days,
            current_moisture=raw_moisture,
            current_temp=air_temp
        )"""
src = replace_once(src, old, new, "optimize_farm_allocation_callsite")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] call site now passes current soil moisture/temp for pareto scoring.")
