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

# 1. Signature: add current_moisture / current_temp (optional, backward-compatible defaults).
old_sig = """    def optimize_farm_allocation(total_land_ha: float = 5.0, water_budget_m3: float = 25000.0,
                                  mandi_prices: Optional[Dict[str, Any]] = None,
                                  soil_ph: float = 6.5, soil_salinity: float = 800,
                                  soil_npk: List[float] = [80.0, 40.0, 40.0],
                                  imd_forecast: List[Dict[str, Any]] = None) -> List[Dict[str, Any]]:"""
new_sig = """    def optimize_farm_allocation(total_land_ha: float = 5.0, water_budget_m3: float = 25000.0,
                                  mandi_prices: Optional[Dict[str, Any]] = None,
                                  soil_ph: float = 6.5, soil_salinity: float = 800,
                                  soil_npk: List[float] = [80.0, 40.0, 40.0],
                                  imd_forecast: List[Dict[str, Any]] = None,
                                  current_moisture: float = 45.0, current_temp: float = 25.0) -> List[Dict[str, Any]]:"""
src = replace_once(src, old_sig, new_sig, "optimize_farm_allocation_signature")

# 2. Rejected-crop dict: add zeroed pareto fields so shape is consistent for the UI/sort.
old_rej = """                    "predicted_yield_qtl_ha": 0,
                    "risk_penalty_pct": 0,
                    "rejection_reason": rejection
                })
                continue"""
new_rej = """                    "predicted_yield_qtl_ha": 0,
                    "risk_penalty_pct": 0,
                    "soil_fitness": 0.0,
                    "price_fitness": 0.0,
                    "pareto_score": 0.0,
                    "rejection_reason": rejection
                })
                continue"""
src = replace_once(src, old_rej, new_rej, "rejected_crop_pareto_fields")

# 3. Compute soil_fitness for viable crops right after the hard-filter passes (Step 1 -> Step 2 boundary).
old_step2_start = """            # ==========================================
            # STEP 2: Yield Prediction Scoring
            # ==========================================
            # Predict yield using True ML Random Forest"""
new_step2_start = """            # Continuous 0-1 agronomic suitability (Pareto balance input) -- NOT just pass/fail.
            soil_fitness = _compute_soil_fitness(info, soil_ph, soil_salinity, current_moisture, current_temp)

            # ==========================================
            # STEP 2: Yield Prediction Scoring
            # ==========================================
            # Predict yield using True ML Random Forest"""
src = replace_once(src, old_step2_start, new_step2_start, "soil_fitness_computation")

# 4. results.append for viable crops: add placeholder fields (filled in after the loop once max price is known).
old_append = '''            results.append({
                "crop_key": key,
                "crop_name": info["name"],
                "mandi_price_rs_qtl": round(projected_price, 0),
                "price_source": price_source,
                "market_name": market_name,
                "profit_rs_per_ha": round(profit_ha, 0),
                "allocable_ha": round(allocable_ha, 2),
                "total_net_profit_rs": round(total_net_profit, 0),
                "water_req_m3_ha": round(water_m3_ha, 0),
                "predicted_yield_qtl_ha": round(predicted_yield, 2),
                "risk_penalty_pct": round(weather_penalty * 100, 1),
                "rejection_reason": None
            })'''
new_append = '''            results.append({
                "crop_key": key,
                "crop_name": info["name"],
                "mandi_price_rs_qtl": round(projected_price, 0),
                "price_source": price_source,
                "market_name": market_name,
                "profit_rs_per_ha": round(profit_ha, 0),
                "allocable_ha": round(allocable_ha, 2),
                "total_net_profit_rs": round(total_net_profit, 0),
                "water_req_m3_ha": round(water_m3_ha, 0),
                "predicted_yield_qtl_ha": round(predicted_yield, 2),
                "risk_penalty_pct": round(weather_penalty * 100, 1),
                "soil_fitness": round(soil_fitness, 3),
                "price_fitness": 0.0,       # filled in below, needs max price across all viable crops
                "pareto_score": 0.0,        # filled in below
                "_raw_price_for_pareto": projected_price,
                "rejection_reason": None
            })'''
src = replace_once(src, old_append, new_append, "results_append_pareto_fields")

old_sort = 'results.sort(key=lambda x: x["total_net_profit_rs"], reverse=True)\n        return results'
new_sort = '''# ==========================================
        # STEP 5: Pareto Balance (soil suitability vs price) -- PRIMARY recommendation order.
        # Existing financial fields (total_net_profit_rs, predicted_yield_qtl_ha, etc.) are kept
        # untouched for display; pareto_score decides display ORDER, not what's shown.
        # ==========================================
        viable = [r for r in results if r["rejection_reason"] is None]
        max_price = max((r["_raw_price_for_pareto"] for r in viable), default=0.0)
        for r in viable:
            price_fitness = (r["_raw_price_for_pareto"] / max_price) if max_price > 0 else 0.0
            price_fitness = max(0.0, min(1.0, price_fitness))
            pareto_score = math.sqrt(max(0.0, r["soil_fitness"]) * price_fitness)
            r["price_fitness"] = round(price_fitness, 3)
            r["pareto_score"] = round(pareto_score, 3)
            del r["_raw_price_for_pareto"]

        results.sort(key=lambda x: x["pareto_score"], reverse=True)
        return results'''
src = replace_once(src, old_sort, new_sort, "results_sort_pareto")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] Pareto scoring wired into optimize_farm_allocation.")
