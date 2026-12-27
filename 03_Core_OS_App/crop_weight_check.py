"""How much does the crop ranking depend on the exact weights in crop_decision.py?

    python crop_weight_check.py

Changes every weight at random by up to 25%, many times, over a range of field conditions, and
reports how often the first recommendation stays the same. Uses baseline prices and yields, so
the result is repeatable. It tests stability, not whether the weights are right for a real farm.
"""
import datetime
import itertools
import random

import crop_decision as cd
from astra_backend import CROP_AGMARKNET_DATABASE as CROPS

TRIALS = 200


def ranking(readings, day, state, refs):
    rows = []
    for key, info in CROPS.items():
        season = {"months": [], "fit": cd.season_fit(key, day, state)}
        profit = info["yield"] * info["mandi_price"] - sum(info[c] for c in ("seeds", "fertilizer", "elec", "labor"))
        d = cd.score(key, info, readings, season, profit, False, refs)
        if d["status"] == "recommended":
            rows.append((d["score"], key))
    return [key for _, key in sorted(rows, reverse=True)]


def main():
    rng, refs, base = random.Random(1), cd.references(CROPS), dict(cd.WEIGHTS)
    fields = []
    for moisture, soil_temp, ec, month, state in itertools.product(
            (25, 45, 60), (18, 28), (800, 1600), (2, 6, 10), ("Punjab", "Maharashtra", "Tamil Nadu")):
        readings = cd.clean_readings({"moisture": moisture, "soil_temp": soil_temp, "salinity": ec, "ph": 6.8})
        fields.append((readings, datetime.date(2026, month, 15), state, refs))
    usual = [ranking(*f) for f in fields]
    pairs = [(f, u) for f, u in zip(fields, usual) if len(u) >= 2]
    same = in_top3 = total = 0
    try:
        for _ in range(TRIALS):
            cd.WEIGHTS.update({k: w * rng.uniform(0.75, 1.25) for k, w in base.items()})
            for f, u in pairs:
                now = ranking(*f)
                total += 1
                same += now[0] == u[0]
                in_top3 += u[0] in now[:3]
    finally:
        cd.WEIGHTS.update(base)
    print(f"{len(pairs)} field conditions with at least two recommended crops, {TRIALS} random weight sets")
    print(f"first choice unchanged: {same / total:.0%}; still in the top three: {in_top3 / total:.0%}")


if __name__ == "__main__":
    main()
