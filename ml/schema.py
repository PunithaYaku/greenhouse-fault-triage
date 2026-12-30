"""Shared contract for the greenhouse fault classifier.

One place defines the features, their plausible ranges and the fault labels, so
data preparation, training, evaluation and serving cannot drift apart.
"""

# Feature name -> (minimum, maximum) accepted value. Each row is a 15-minute
# summary taken around one irrigation event in one greenhouse zone.
FEATURES = {
    "air_temp_c": (-5.0, 60.0),
    "air_humidity_pct": (0.0, 100.0),
    "temp_above_setpoint_c": (-15.0, 30.0),
    "vent_command_pct": (0.0, 100.0),
    "fan_current_pct_of_rated": (0.0, 400.0),
    "substrate_moisture_pct": (0.0, 100.0),
    "moisture_change_pct": (-30.0, 40.0),
    "flow_pct_of_expected": (0.0, 250.0),
    "line_pressure_bar": (0.0, 10.0),
    "pump_current_pct_of_rated": (0.0, 700.0),
    "ec_error_ms_cm": (-6.0, 6.0),
    "ph_error": (-5.0, 5.0),
    "stuck_samples_pct": (0.0, 100.0),
    "missing_samples_pct": (0.0, 100.0),
}

LABELS = (
    "dosing_fault",
    "irrigation_blockage",
    "normal",
    "pump_failure",
    "sensor_fault",
    "ventilation_failure",
)

# Missing one of these can stop irrigation. In a soilless crop that is damage
# within hours, so the release gate looks at their recall separately.
CRITICAL_LABELS = ("irrigation_blockage", "pump_failure")

LABEL_COLUMN = "fault_type"
GROUP_COLUMN = "site_id"


def validate_readings(readings):
    """Return the readings as an ordered list of floats, or raise ValueError."""
    if not isinstance(readings, dict):
        raise ValueError("readings must be a JSON object")
    missing = [name for name in FEATURES if name not in readings]
    if missing:
        raise ValueError(f"missing readings: {', '.join(missing)}")
    unknown = sorted(set(readings) - set(FEATURES))
    if unknown:
        raise ValueError(f"unknown readings: {', '.join(unknown)}")

    values = []
    for name, (low, high) in FEATURES.items():
        value = readings[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a number")
        if not low <= value <= high:  # also rejects NaN
            raise ValueError(f"{name} must be between {low} and {high}")
        values.append(float(value))
    return values
