"""Crop ranking rules: which factors count, how much, and why a crop got its score.

Everything here is a pure function of its inputs, so each decision can be repeated and tested.
The reasoning behind the weights is in CROP_DECISION_MODEL.md.

A crop goes through two steps:
  1. Limits. A crop outside its viable range on any measured factor, or outside its sowing
     season, is not recommended. A good price cannot buy its way past this step.
  2. Score. Every measured factor gives fit (0 to 1) x weight points. The points add up to the
     score out of 100, so the farmer can see where each point came from. A factor that was not
     measured is left out and its weight is shared among the others. It is never guessed.
"""
import calendar
import datetime
import math

MODEL_VERSION = "2.0"

# Points out of 100. See CROP_DECISION_MODEL.md for the reason behind each one.
WEIGHTS = {
    "season": 20,
    "income": 18,
    "salinity": 12,
    "ph": 12,
    "moisture": 10,
    "soil_temp": 10,
    "water_need": 10,
    "nutrients": 8,
}
SOIL_FACTORS = ("moisture", "soil_temp", "salinity", "ph", "nutrients")
# A crop is judged only when at least two of the three soil sensors gave a usable reading.
SENSOR_FACTORS = ("moisture", "soil_temp", "salinity")
MIN_SENSOR_FACTORS = 2

# How far outside the ideal band a crop can still survive.
MARGINS = {"moisture": 15.0, "soil_temp": 8.0, "air_temp": 12.0, "ph": 0.5}

# Physically possible sensor values. Anything else (for example -127 C, which a DS18B20 reports
# when it is unplugged, or 85 C, its power-on value) is treated as "not measured".
PLAUSIBLE = {
    "moisture": (0.0, 100.0),
    "soil_temp": (-10.0, 55.0),
    "air_temp": (-10.0, 55.0),
    "salinity": (1.0, 20000.0),  # 0 means the probe has no contact with moist soil
    "ph": (3.0, 11.0),
    "n": (0.0, 2000.0),
    "p": (0.0, 500.0),
    "k": (0.0, 3000.0),
}

# Soil Health Card rating limits, kg/ha: (low below, high above). Source: ICAR-IISS.
NUTRIENT_LIMITS = {"n": (280.0, 560.0), "p": (10.0, 25.0), "k": (120.0, 280.0)}

# Usual sowing or transplanting months (1 = January) that hold in every state that grows the
# crop. Core_UI.html holds the same tables for offline use; test_crop_decision.py fails if the
# two differ. These are broad windows and should be checked with the local KVK.
SOWING_MONTHS = {
    "wheat": [10, 11, 12], "rice": [5, 6, 7], "maize": [6, 7], "cotton": [4, 5, 6, 7],
    "potato": [9, 10, 11], "tomato": [1, 2, 6, 7, 9, 10, 11], "sugarcane": [1, 2, 3, 9, 10],
    "bajra": [6, 7], "jowar": [6, 7], "mustard": [9, 10, 11], "gram": [10, 11],
    "pigeonpea": [6, 7], "groundnut": [6, 7], "soybean": [6, 7],
    "onion": [1, 5, 6, 8, 9, 10, 11, 12], "garlic": [9, 10, 11], "chilli": [1, 2, 5, 6, 9, 10],
    "sunflower": [1, 2, 6, 7], "turmeric": [4, 5, 6], "cumin": [10, 11, 12],
    "coriander": [10, 11], "banana": [2, 3, 6, 7, 9, 10], "barley": [10, 11, 12],
    "moong": [2, 3, 4, 6, 7], "urad": [2, 3, 6, 7],
}
# Extra sowing months in states that raise a second crop, for example winter groundnut, which
# is sown in the warm states but not in Jammu.
SOUTH = ["Andhra Pradesh", "Karnataka", "Kerala", "Puducherry", "Tamil Nadu", "Telangana"]
REGIONAL_SOWING = {
    "rice": [([1, 11, 12], SOUTH + ["Assam", "Odisha", "Tripura", "West Bengal"])],
    "cotton": [([8, 9], ["Tamil Nadu", "Puducherry"])],
    "groundnut": [([1, 2, 11, 12], SOUTH + ["Goa", "Gujarat", "Maharashtra", "Odisha", "West Bengal"])],
    "maize": [([10, 11], SOUTH + ["Bihar", "Maharashtra", "Odisha", "West Bengal"]),
              ([1, 2], ["Bihar", "Haryana", "Punjab", "Uttar Pradesh", "Uttarakhand"])],
    "jowar": [([9, 10], ["Andhra Pradesh", "Gujarat", "Karnataka", "Maharashtra", "Tamil Nadu", "Telangana"])],
    "bajra": [([2, 3], ["Gujarat", "Maharashtra", "Rajasthan", "Tamil Nadu", "Uttar Pradesh"])],
    "sunflower": [([10, 11], ["Andhra Pradesh", "Karnataka", "Maharashtra", "Tamil Nadu", "Telangana"])],
}
SEASON_GRACE_DAYS = 15  # monsoon onset, altitude and variety move the window by about this much
SEASON_GRACE_FIT = 0.5

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def today_in_india():
    return datetime.datetime.now(IST).date()


def usable(name, value):
    """The reading as a float, or None when it is missing or physically impossible."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    lo, hi = PLAUSIBLE[name]
    return number if math.isfinite(number) and lo <= number <= hi else None


def clean_readings(raw):
    """Usable soil readings only. An all-zero set means no sensor has reported yet."""
    raw = raw if isinstance(raw, dict) else {}
    readings = {name: usable(name, raw.get(name)) for name in ("moisture", "soil_temp", "air_temp", "salinity", "ph")}
    if readings["salinity"] is None and not readings["moisture"] and not readings["soil_temp"]:
        readings["moisture"] = readings["soil_temp"] = None
    npk = {name: usable(name, raw.get(name)) for name in NUTRIENT_LIMITS}
    readings["npk"] = npk if all(v is not None for v in npk.values()) else None
    return readings


def sowing_months(crop, state=""):
    months = SOWING_MONTHS.get(crop)
    if not months:
        return []
    extra = [m for more, states in REGIONAL_SOWING.get(crop, []) if state in states for m in more]
    return sorted(set(months) | set(extra))


def season_fit(crop, day, state=""):
    """1 in the sowing season, 0.5 within 15 days of it, 0 outside, None when unknown."""
    months = sowing_months(crop, state)
    if not months:
        return None
    if day.month in months:
        return 1.0
    after = day.day                                                      # days since last month ended
    before = calendar.monthrange(day.year, day.month)[1] - day.day + 1   # days until next month starts
    if (day.month - 2) % 12 + 1 in months and after <= SEASON_GRACE_DAYS:
        return SEASON_GRACE_FIT
    if day.month % 12 + 1 in months and before <= SEASON_GRACE_DAYS:
        return SEASON_GRACE_FIT
    return 0.0


def band_fit(value, lo, hi, margin):
    """1 inside the ideal band, falling in a straight line to 0 at the survival limit."""
    gap = max(lo - value, value - hi, 0.0)
    return max(0.0, 1.0 - gap / margin)


def salinity_fit(value, limit):
    """1 up to half the crop's limit, then down to 0 at the limit. The probe is not calibrated
    against lab ECe, so the upper half of the range is treated as a warning zone."""
    return max(0.0, min(1.0, 2.0 * (1.0 - value / limit))) if limit > 0 else 0.0


def nutrient_fit(npk, need, highest_need):
    """How well the tested soil supplies this crop. Poor soil costs a hungry crop more."""
    shortfall = 0.0
    for i, name in enumerate(("n", "p", "k")):
        low, high = NUTRIENT_LIMITS[name]
        supply = 0.5 * npk[name] / low if npk[name] < low else 0.5 + 0.5 * (npk[name] - low) / (high - low)
        shortfall += (1.0 - min(1.0, supply)) * min(1.0, need[i] / highest_need[i])
    return 1.0 - shortfall / 3.0


def references(database):
    """Fixed yardsticks taken from the whole crop table, so one crop's score never changes
    because another crop was accepted or rejected."""
    return {
        "best_profit": max(c["yield"] * c["mandi_price"] - c["seeds"] - c["fertilizer"] - c["elec"] - c["labor"]
                           for c in database.values()),
        "kc_low": min(c["kc"] for c in database.values()),
        "kc_high": max(c["kc"] for c in database.values()),
        "npk": [max(c["npk_opt"][i] for c in database.values()) for i in range(3)],
    }


def limit_failures(crop, info, readings, season):
    """Every reason not to grow this crop now, soil reasons first."""
    failures = []

    def fail(code, text, **params):
        failures.append({"code": code, "text": text, "params": dict(params, crop=crop)})

    if sum(readings[f] is not None for f in SENSOR_FACTORS) < MIN_SENSOR_FACTORS:
        fail("insufficient_data", f"Not enough sensor readings to judge {info['name']}")
    ph, ec = readings["ph"], readings["salinity"]
    lo, hi = info["ph_range"]
    if ph is not None and not lo - MARGINS["ph"] <= ph <= hi + MARGINS["ph"]:
        fail("ph_out_of_range", f"Soil pH {ph} outside viable range ({lo}-{hi})", ph=ph, min=lo, max=hi)
    if ec is not None and ec < info["ec_min"]:
        fail("ec_below_minimum", f"Soil EC {ec:g} uS/cm is below the minimum ({info['ec_min']:g} uS/cm) for "
             f"{info['name']} -- check sensor contact or soil nutrient status", ec=round(ec), min=round(info["ec_min"]))
    elif ec is not None and ec >= info["ec_limit"]:
        fail("salinity_exceeds_limit", f"Soil EC {ec:g} uS/cm exceeds crop tolerance ({info['ec_limit']} uS/cm)",
             ec=round(ec), limit=info["ec_limit"])
    for name, key, code, label, unit in (
            ("moisture", "moisture_opt", "moisture_out_of_range", "Soil moisture", "%"),
            ("soil_temp", "temp_opt", "soil_temp_out_of_range", "Soil temperature", "°C"),
            ("air_temp", "temp_opt", "air_temp_out_of_range", "Air temperature", "°C")):
        value = readings[name]
        lo, hi = info[key]
        if value is not None and not lo - MARGINS[name] <= value <= hi + MARGINS[name]:
            fail(code, f"{label} {value:g}{unit} outside viable range for {info['name']} ({lo:g}-{hi:g}{unit} optimal)",
                 value=round(value, 1), min=lo, max=hi)
    if season["fit"] == 0.0:
        fail("out_of_season", f"{info['name']} is outside its sowing season", months=season["months"])
    return failures


def score(crop, info, readings, season, profit_ha, price_is_live, refs):
    """The full explanation for one crop: status, score, and one row per factor."""
    ph_lo, ph_hi = info["ph_range"]
    water_m3 = info["kc"] * 4500.0
    kc_span = max(refs["kc_high"] - refs["kc_low"], 0.01)
    # name: (value, ideal, fit, evidence)
    rows = {
        "season": (season["months"], None, season["fit"], "calendar"),
        "income": (round(profit_ha), [None, round(refs["best_profit"])],
                   max(0.0, min(1.0, profit_ha / refs["best_profit"])), "live" if price_is_live else "estimate"),
        "water_need": (round(water_m3), None,
                       max(0.0, min(1.0, 1.0 - (info["kc"] - refs["kc_low"]) / kc_span)), "estimate"),
    }
    value = readings["moisture"]
    rows["moisture"] = (value, info["moisture_opt"], None if value is None else
                        band_fit(value, *info["moisture_opt"], MARGINS["moisture"]), "measured")
    value = readings["soil_temp"]
    rows["soil_temp"] = (value, info["temp_opt"], None if value is None else
                         band_fit(value, *info["temp_opt"], MARGINS["soil_temp"]), "measured")
    value = readings["salinity"]
    rows["salinity"] = (value, [info["ec_min"], info["ec_limit"] / 2], None if value is None else
                        0.0 if value < info["ec_min"] else salinity_fit(value, info["ec_limit"]), "measured")
    value = readings["ph"]
    rows["ph"] = (value, [ph_lo, ph_hi], None if value is None else
                  band_fit(value, ph_lo, ph_hi, MARGINS["ph"]), "soil_test")
    value = readings["npk"]
    rows["nutrients"] = (value and [value["n"], value["p"], value["k"]], None, None if value is None else
                         nutrient_fit(value, info["npk_opt"], refs["npk"]), "soil_test")

    known = sum(WEIGHTS[name] for name, row in rows.items() if row[2] is not None)
    factors, total = [], 0.0
    for name in WEIGHTS:
        value, ideal, fit, evidence = rows[name]
        most = 100.0 * WEIGHTS[name] / known if fit is not None else 0.0
        total += (fit or 0.0) * most
        factors.append({
            "factor": name, "value": round(value, 1) if isinstance(value, float) else value, "ideal": ideal,
            "fit": None if fit is None else round(fit, 3), "weight": WEIGHTS[name],
            "points": round((fit or 0.0) * most, 1), "max_points": round(most, 1),
            "evidence": evidence if fit is not None else "missing",
        })
    failures = limit_failures(crop, info, readings, season)
    codes = [f["code"] for f in failures]
    status = ("insufficient_data" if "insufficient_data" in codes else "not_suitable" if codes
              else "caution" if season["fit"] == SEASON_GRACE_FIT else "recommended")
    return {"status": status, "score": round(total, 1), "evidence_pct": known,
            "factors": factors, "failures": failures, "soil_fitness": soil_fitness(factors)}


def soil_fitness(factors):
    """0-1 fit of the measured soil factors alone (used once a crop is already growing)."""
    rows = [f for f in factors if f["factor"] in SOIL_FACTORS and f["fit"] is not None]
    weight = sum(f["weight"] for f in rows)
    return round(sum(f["fit"] * f["weight"] for f in rows) / weight, 3) if weight else 0.0


def price_is_believable(price, usual):
    """Reject zero prices and unit mistakes (Rs/kg reported as Rs/quintal is 100 times off)."""
    try:
        return math.isfinite(price) and usual / 10.0 <= price <= usual * 10.0
    except TypeError:
        return False
