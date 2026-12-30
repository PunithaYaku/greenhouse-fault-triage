"""Generate the synthetic greenhouse fault dataset.

Nothing here comes from a real site, customer or controller. The fault patterns
are simplified engineering relationships, for example a clogged filter lowers
flow while line pressure rises. Faults have a random severity, so mild ones
overlap with normal operation and the classes are not perfectly separable.

    python data/generate_data.py            # rewrites data/greenhouse_faults.csv
"""

import argparse
import csv
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ml"))

from schema import FEATURES, GROUP_COLUMN, LABEL_COLUMN  # noqa: E402

SEED = 268432
SITES = 40
WINDOWS_PER_SITE = 75
MIX = {
    "normal": 0.40,
    "irrigation_blockage": 0.14,
    "pump_failure": 0.12,
    "dosing_fault": 0.12,
    "sensor_fault": 0.11,
    "ventilation_failure": 0.11,
}


def clip(name, value):
    low, high = FEATURES[name]
    return round(min(max(value, low), high), 2)


def site_profile(rng):
    """Each site has its own climate, pressure and calibration offsets."""
    return {
        "climate": rng.gauss(0, 2.0),
        "humidity": rng.gauss(0, 5.0),
        "pressure": rng.gauss(2.0, 0.25),
        "flow_bias": rng.gauss(0, 4.0),
        "current_bias": rng.gauss(0, 4.0),
        "ec_bias": rng.gauss(0, 0.06),
        "ph_bias": rng.gauss(0, 0.06),
    }


def normal_window(rng, site):
    above = rng.gauss(0.8, 1.2)
    return {
        "air_temp_c": 27 + site["climate"] + above + rng.gauss(0, 2.0),
        "air_humidity_pct": 72 + site["humidity"] + rng.gauss(0, 6.0),
        "temp_above_setpoint_c": above,
        "vent_command_pct": 35 + 14 * above + rng.gauss(0, 10),
        "fan_current_pct_of_rated": 82 + rng.gauss(0, 8),
        "substrate_moisture_pct": 58 + rng.gauss(0, 6),
        "moisture_change_pct": 4.5 + rng.gauss(0, 1.3),
        "flow_pct_of_expected": 100 + site["flow_bias"] + rng.gauss(0, 6),
        "line_pressure_bar": site["pressure"] + rng.gauss(0, 0.12),
        "pump_current_pct_of_rated": 88 + site["current_bias"] + rng.gauss(0, 5),
        "ec_error_ms_cm": site["ec_bias"] + rng.gauss(0, 0.12),
        "ph_error": site["ph_bias"] + rng.gauss(0, 0.13),
        "stuck_samples_pct": abs(rng.gauss(0, 4)),
        "missing_samples_pct": abs(rng.gauss(0, 2.5)),
    }


def apply_fault(rng, row, fault):
    # Severity 0.15 is an early fault that is easy to miss, 1.0 a complete one.
    severity = rng.uniform(0.15, 1.0)
    if fault == "irrigation_blockage":
        row["flow_pct_of_expected"] *= 1 - 0.80 * severity
        row["line_pressure_bar"] *= 1 + 0.65 * severity
        row["pump_current_pct_of_rated"] *= 1 - 0.18 * severity
        row["moisture_change_pct"] *= 1 - 0.90 * severity
        row["substrate_moisture_pct"] -= 12 * severity
    elif fault == "pump_failure":
        if rng.random() < 0.55:  # worn, or tripped and not running
            row["pump_current_pct_of_rated"] *= 1 - 0.95 * severity
        else:  # jammed rotor draws high current
            row["pump_current_pct_of_rated"] *= 1 + 2.2 * severity
        row["flow_pct_of_expected"] *= 1 - 0.98 * severity
        row["line_pressure_bar"] *= 1 - 0.95 * severity
        row["moisture_change_pct"] *= 1 - 1.05 * severity
        row["substrate_moisture_pct"] -= 14 * severity
    elif fault == "dosing_fault":
        sign = rng.choice((-1, 1))
        row["ec_error_ms_cm"] += sign * 1.5 * severity
        row["ph_error"] += rng.choice((-1, 1)) * 1.2 * severity * rng.uniform(0.3, 1)
    elif fault == "sensor_fault":
        if rng.random() < 0.6:  # frozen moisture probe
            row["stuck_samples_pct"] += 85 * severity
            row["moisture_change_pct"] *= 1 - severity
        else:  # loose cable or radio link
            row["missing_samples_pct"] += 70 * severity
        row["substrate_moisture_pct"] += rng.choice((-1, 1)) * 18 * severity
    elif fault == "ventilation_failure":
        rise = 8.5 * severity
        row["temp_above_setpoint_c"] += rise
        row["air_temp_c"] += rise
        row["air_humidity_pct"] += 10 * severity
        row["vent_command_pct"] += 55 * severity
        row["fan_current_pct_of_rated"] *= 1 - 0.9 * severity
    return row


def generate(seed=SEED, sites=SITES, windows=WINDOWS_PER_SITE):
    rng = random.Random(seed)
    names, weights = zip(*MIX.items())
    rows = []
    for number in range(1, sites + 1):
        site = site_profile(rng)
        for _ in range(windows):
            fault = rng.choices(names, weights)[0]
            row = normal_window(rng, site)
            if fault != "normal":
                row = apply_fault(rng, row, fault)
            clean = {name: clip(name, row[name]) for name in FEATURES}
            rows.append({GROUP_COLUMN: f"site-{number:02d}", **clean, LABEL_COLUMN: fault})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default = Path(__file__).with_name("greenhouse_faults.csv")
    parser.add_argument("--output", type=Path, default=default)
    args = parser.parse_args()
    rows = generate()
    with args.output.open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} synthetic windows from {SITES} made-up sites to {args.output}")


if __name__ == "__main__":
    main()
