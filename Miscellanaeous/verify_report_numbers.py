"""Recompute the measured and computed numbers quoted in astra_report.tex and the slides.

Run from anywhere, with 03_Core_OS_App/requirements.txt installed:

    python Miscellanaeous/verify_report_numbers.py

Uses only the committed recording (EXP/), the committed models and the project's own
backend code. It starts no server, needs no hardware and makes no network request.
"""
import contextlib
import csv
import io
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "03_Core_OS_App"
sys.path.insert(0, str(APP))


def read_csv(name):
    with open(ROOT / "EXP" / name, newline="") as f:
        return list(csv.DictReader(f))


def column(rows, name):
    return [float(row[name]) for row in rows]


def kalman(samples, q, r, p=1.0):
    """Same equations as execute_EKF() in the firmware, started at the first sample."""
    x, out, gain = samples[0], [samples[0]], None
    for z in samples[1:]:
        p += q
        gain = p / (p + r)
        x += gain * (z - x)
        p *= 1 - gain
        out.append(x)
    return out, gain


def difference_variance(samples):
    return statistics.variance(b - a for a, b in zip(samples, samples[1:]))


def check_recording():
    raw, clean = read_csv("ASTRA_capture.csv"), read_csv("ASTRA_capture_clean_filtered.csv")
    print("== Recording ==")
    print(f"raw rows {len(raw)}, clean rows {len(clean)}, "
          f"duration {float(raw[-1]['elapsed_s']) / 3600:.1f} h")
    print("dropped rows:", [(r["sample_idx"], r["soil_temp_c"]) for r in raw
                            if float(r["soil_temp_c"]) < -20])
    for name in ("moisture_pct", "soil_temp_c", "air_temp_c", "humidity_pct"):
        values = column(clean, name)
        print(f"{name}: min {min(values)}, max {max(values)}, mean {statistics.mean(values):.1f}")

    points = sorted((int(r["moisture_raw"]), float(r["moisture_pct"])) for r in raw)
    (x0, y0), (x1, y1) = points[0], points[-1]
    slope = (y1 - y0) / (x1 - x0)
    print(f"calibration implied by the recording: 0% at ADC {x0 - y0 / slope:.0f}, "
          f"100% at ADC {x0 + (100 - y0) / slope:.0f}")
    source = (APP / "astra_node_uno_r4_v4" / "astra_node_uno_r4_v4.ino").read_text(encoding="utf-8")
    print("calibration in v4 firmware:",
          dict(re.findall(r"#define (ASTRA_MOISTURE_\w+_RAW) (\d+)", source)))
    firmware_r = float(re.search(r"EKF_R = ([\d.]+)f", source)[1])
    firmware_q = float(re.search(r"EKF_Q = ([\d.]+)f", source)[1])

    print("\n== Kalman filter, replayed offline on the 5-minute recording ==")
    moisture = column(clean, "moisture_pct")
    for label, q, r in (("analysis", 0.01, 0.059), ("firmware", firmware_q, firmware_r)):
        filtered, gain = kalman(moisture, q, r)
        reduction = 1 - difference_variance(filtered) / difference_variance(moisture)
        error = max(abs(a - b) for a, b in zip(filtered, moisture))
        print(f"{label}: Q={q} R={r} steady gain {gain:.3f}, "
              f"difference-variance reduction {reduction:.1%}, largest gap from raw {error:.1f} points")
    return {name: round(statistics.mean(column(clean, name)), 1)
            for name in ("moisture_pct", "soil_temp_c", "air_temp_c")}


def check_ranking(backend, means):
    with contextlib.redirect_stdout(io.StringIO()):
        results = backend.CropPlanningSimplexSolver.optimize_farm_allocation(
            mandi_prices={}, soil_ph=6.5, soil_ec=1600, soil_npk=[80.0, 40.0, 40.0],
            current_moisture=means["moisture_pct"], current_temp=means["air_temp_c"],
            current_soil_temp=means["soil_temp_c"])
    viable = [r for r in results if not r["rejection_reason"]]
    print("\n== Crop ranking: recording means, assumed pH/EC/NPK, no live prices ==")
    print("inputs:", means, "pH 6.5, EC 1600 uS/cm, NPK 80/40/40")
    for rank, r in enumerate(viable, 1):
        print(f"{rank:2} {r['crop_key']:10} soil {r['soil_fitness']:.3f}  "
              f"price {r['price_fitness']:.3f}  score {r['pareto_score']:.3f}")
    by_soil = sorted(viable, key=lambda r: -r["soil_fitness"])
    print("soil fit only:", ", ".join(r["crop_key"] for r in by_soil))
    for r in results:
        if r["rejection_reason"]:
            print("rejected:", r["crop_key"], "-", r["rejection_code"])


def check_irrigation(backend):
    print("\n== Watering logic (software test, threshold 35%) ==")
    cases = (
        ("dry, no rain forecast", 30, 10, None),
        ("dry, rain in 2 h", 30, 80, 2.0),
        ("very dry, rain in 2 h", 21, 80, 2.0),
        ("dry, rain today, time unknown", 30, 80, None),
        ("moist", 45, 10, None),
    )
    for label, moisture, rain, hours in cases:
        engine = backend.WateringDecisionEngine()
        engine.scoped_readings = []  # account-scoped engines do not post to Firebase
        d = engine.tick(moisture_pct=moisture, air_temp_c=30, rain_prob_today=rain,
                        imd_data_is_live=True, hours_to_rain=hours, force_tick=True)
        print(f"{label}: water={d['should_water']} state={d['state']}")


def check_languages():
    def load(path):
        return json.loads(path.read_text(encoding="utf-8"))

    lang = APP / "lang"
    english = load(lang / "en.json")
    codes = "as bn brx doi gom gu hi kn ks mai ml mni mr ne or pa sa sat sd ta te ur".split()
    counts = {c: sum(k in load(lang / f"{c}.json") for k in english) for c in codes}
    complete = [c for c, n in counts.items() if n == len(english)]
    print(f"\n== Interface text ==\n{len(codes)} languages; {len(complete)} have all "
          f"{len(english)} strings; the others:",
          {c: n for c, n in counts.items() if c not in complete})


if __name__ == "__main__":
    recording_means = check_recording()
    import astra_backend
    check_ranking(astra_backend, recording_means)
    check_irrigation(astra_backend)
    check_languages()
