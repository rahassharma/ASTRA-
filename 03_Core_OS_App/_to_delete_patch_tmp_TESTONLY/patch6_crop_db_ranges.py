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

# Add moisture_opt / temp_opt optimal-range fields to every crop entry (additive keys only,
# nothing existing removed). Ranges are agronomic estimates for North Indian cropping systems,
# reusing the same numbers already implicit in fast_crop_score() where that function covers a crop.
ADDITIONS = {
    "wheat":     '"moisture_opt": [20.0, 50.0], "temp_opt": [15.0, 25.0]',
    "rice":      '"moisture_opt": [40.0, 80.0], "temp_opt": [25.0, 35.0]',
    "cotton":    '"moisture_opt": [25.0, 60.0], "temp_opt": [25.0, 35.0]',
    "tomato":    '"moisture_opt": [50.0, 75.0], "temp_opt": [18.0, 27.0]',
    "sugarcane": '"moisture_opt": [50.0, 80.0], "temp_opt": [25.0, 35.0]',
    "maize":     '"moisture_opt": [25.0, 55.0], "temp_opt": [20.0, 30.0]',
    "potato":    '"moisture_opt": [35.0, 65.0], "temp_opt": [15.0, 25.0]',
    "mustard":   '"moisture_opt": [20.0, 45.0], "temp_opt": [10.0, 25.0]',
    "gram":      '"moisture_opt": [20.0, 45.0], "temp_opt": [15.0, 30.0]',
    "groundnut": '"moisture_opt": [30.0, 55.0], "temp_opt": [22.0, 32.0]',
    "soybean":   '"moisture_opt": [30.0, 60.0], "temp_opt": [22.0, 32.0]',
    "onion":     '"moisture_opt": [35.0, 65.0], "temp_opt": [15.0, 25.0]',
    "garlic":    '"moisture_opt": [35.0, 60.0], "temp_opt": [12.0, 24.0]',
    "chilli":    '"moisture_opt": [35.0, 65.0], "temp_opt": [20.0, 30.0]',
    "sunflower": '"moisture_opt": [25.0, 55.0], "temp_opt": [18.0, 30.0]',
    "bajra":     '"moisture_opt": [15.0, 40.0], "temp_opt": [25.0, 35.0]',
    "jowar":     '"moisture_opt": [15.0, 40.0], "temp_opt": [25.0, 35.0]',
}

# Each crop line ends with `"npk_opt": [n, p, k]},` -- insert the new keys right before the
# closing `},` of that specific line. We anchor on the unique full original line text.
ORIGINAL_LINES = {
    "wheat": '    "wheat": {"name": "Wheat (गेहूं)", "yield": 48.0, "seeds": 3500, "fertilizer": 6200, "elec": 4100, "labor": 12500, "kc": 1.15, "mandi_price": 2275, "ph_range": [6.0, 7.5], "salinity_limit": 4000, "npk_opt": [120, 60, 40]},',
    "rice": '    "rice": {"name": "Rice (Paddy / चावल)", "yield": 54.0, "seeds": 4200, "fertilizer": 8500, "elec": 14200, "labor": 18000, "kc": 1.4, "mandi_price": 2183, "ph_range": [5.5, 7.0], "salinity_limit": 2000, "npk_opt": [100, 50, 50]},',
    "cotton": '    "cotton": {"name": "Cotton (कपास)", "yield": 22.0, "seeds": 5800, "fertilizer": 9200, "elec": 5500, "labor": 16500, "kc": 0.85, "mandi_price": 6620, "ph_range": [5.8, 8.0], "salinity_limit": 5000, "npk_opt": [120, 60, 60]},',
    "tomato": '    "tomato": {"name": "Tomato (टमाटर)", "yield": 260.0, "seeds": 12000, "fertilizer": 24000, "elec": 8500, "labor": 35000, "kc": 1.2, "mandi_price": 1400, "ph_range": [6.0, 6.8], "salinity_limit": 1500, "npk_opt": [150, 100, 100]},',
    "sugarcane": '    "sugarcane": {"name": "Sugarcane (गन्ना)", "yield": 820.0, "seeds": 18000, "fertilizer": 28000, "elec": 22000, "labor": 45000, "kc": 1.35, "mandi_price": 340, "ph_range": [6.5, 7.5], "salinity_limit": 3000, "npk_opt": [250, 100, 120]},',
    "maize": '    "maize": {"name": "Maize (मक्का)", "yield": 42.0, "seeds": 3200, "fertilizer": 5800, "elec": 3800, "labor": 11000, "kc": 1.05, "mandi_price": 2090, "ph_range": [5.8, 7.0], "salinity_limit": 1500, "npk_opt": [120, 60, 40]},',
    "potato": '    "potato": {"name": "Potato (आलू)", "yield": 240.0, "seeds": 28000, "fertilizer": 18000, "elec": 7200, "labor": 26000, "kc": 1.1, "mandi_price": 1200, "ph_range": [5.0, 6.5], "salinity_limit": 1200, "npk_opt": [120, 80, 100]},',
    "mustard": '    "mustard": {"name": "Mustard (सरसों)", "yield": 19.0, "seeds": 1800, "fertilizer": 4500, "elec": 2900, "labor": 8500, "kc": 0.75, "mandi_price": 5450, "ph_range": [6.0, 7.5], "salinity_limit": 3500, "npk_opt": [80, 40, 40]},',
    "gram": '    "gram": {"name": "Gram / Chickpea (चना)", "yield": 18.0, "seeds": 2400, "fertilizer": 3200, "elec": 2100, "labor": 7800, "kc": 0.7, "mandi_price": 5335, "ph_range": [6.0, 7.5], "salinity_limit": 1200, "npk_opt": [20, 60, 20]},',
    "groundnut": '    "groundnut": {"name": "Groundnut (मूंगफली)", "yield": 24.0, "seeds": 6500, "fertilizer": 7100, "elec": 4600, "labor": 14000, "kc": 0.95, "mandi_price": 6377, "ph_range": [6.0, 6.5], "salinity_limit": 1500, "npk_opt": [30, 50, 40]},',
    "soybean": '    "soybean": {"name": "Soybean (सोयाबीन)", "yield": 21.0, "seeds": 3800, "fertilizer": 5200, "elec": 3100, "labor": 9500, "kc": 0.9, "mandi_price": 4600, "ph_range": [6.0, 6.8], "salinity_limit": 2500, "npk_opt": [40, 60, 40]},',
    "onion": '    "onion": {"name": "Onion (प्याज)", "yield": 210.0, "seeds": 14000, "fertilizer": 19000, "elec": 6800, "labor": 29000, "kc": 1.05, "mandi_price": 1300, "ph_range": [6.0, 7.0], "salinity_limit": 1200, "npk_opt": [100, 50, 50]},',
    "garlic": '    "garlic": {"name": "Garlic (लहसुन)", "yield": 85.0, "seeds": 32000, "fertilizer": 22000, "elec": 7500, "labor": 38000, "kc": 1.0, "mandi_price": 4000, "ph_range": [6.0, 7.5], "salinity_limit": 1500, "npk_opt": [100, 50, 50]},',
    "chilli": '    "chilli": {"name": "Red Chilli (लाल मिर्च)", "yield": 28.0, "seeds": 15000, "fertilizer": 26000, "elec": 9200, "labor": 42000, "kc": 1.15, "mandi_price": 6000, "ph_range": [6.0, 6.8], "salinity_limit": 1500, "npk_opt": [120, 60, 60]},',
    "sunflower": '    "sunflower": {"name": "Sunflower (सूरजमुखी)", "yield": 16.0, "seeds": 2900, "fertilizer": 4800, "elec": 3400, "labor": 9000, "kc": 0.85, "mandi_price": 6760, "ph_range": [6.0, 7.5], "salinity_limit": 3000, "npk_opt": [80, 40, 40]},',
    "bajra": '    "bajra": {"name": "Bajra (बाजरा)", "yield": 20.0, "seeds": 1200, "fertilizer": 3000, "elec": 2000, "labor": 6000, "kc": 0.65, "mandi_price": 2500, "ph_range": [6.0, 8.0], "salinity_limit": 4000, "npk_opt": [60, 30, 20]},',
    "jowar": '    "jowar": {"name": "Jowar (ज्वार)", "yield": 18.0, "seeds": 1500, "fertilizer": 3500, "elec": 2200, "labor": 6500, "kc": 0.70, "mandi_price": 3180, "ph_range": [6.0, 8.0], "salinity_limit": 4000, "npk_opt": [60, 30, 20]},',
}

assert set(ADDITIONS.keys()) == set(ORIGINAL_LINES.keys()), "crop key sets must match"

for crop_key, orig_line in ORIGINAL_LINES.items():
    assert orig_line.rstrip().endswith("},"), f"{crop_key} line does not end as expected"
    new_line = orig_line.rstrip()[:-2] + ", " + ADDITIONS[crop_key] + "},"
    src = replace_once(src, orig_line, new_line, f"crop_db_{crop_key}")

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("[OK] moisture_opt/temp_opt added to all 17 crops in CROP_AGMARKNET_DATABASE.")
