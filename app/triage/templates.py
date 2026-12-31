"""Fixed handover notes, used whenever the foundation model cannot be used.

The wording is written by hand and only real readings are filled in, so a
ticket always has something safe and useful on it.
"""

NOTES = {
    "pump_failure": (
        "Likely pump failure. This zone may not be getting water.",
        ("flow_pct_of_expected", "line_pressure_bar", "pump_current_pct_of_rated"),
        ("Isolate and lock out the pump supply before opening the panel.",
         "Check the overload relay and breaker for a trip.",
         "Check the pump for a jam or for running dry.",
         "Set up backup irrigation if the crop is wilting."),
    ),
    "irrigation_blockage": (
        "Likely blockage in the irrigation line. The crop is getting less water than planned.",
        ("flow_pct_of_expected", "line_pressure_bar", "moisture_change_pct"),
        ("Check and clean the main filter.",
         "Compare the pressure before and after the filter.",
         "Flush the drip lines and look for blocked emitters.",
         "Confirm that the zone valve opens fully."),
    ),
    "dosing_fault": (
        "Likely nutrient dosing fault. The feed is away from its EC or pH target.",
        ("ec_error_ms_cm", "ph_error"),
        ("Wear gloves and eye protection near acid and fertiliser.",
         "Take a manual EC and pH sample.",
         "Check the stock tank levels and dosing lines.",
         "Check the EC and pH probes against a reference solution."),
    ),
    "ventilation_failure": (
        "Likely ventilation failure. The zone is warmer than its setpoint.",
        ("temp_above_setpoint_c", "vent_command_pct", "fan_current_pct_of_rated"),
        ("Isolate and lock out the fan supply, then check the breaker and belt.",
         "Open the manual vents if the crop is overheating.",
         "Check that the vents move when commanded."),
    ),
    "sensor_fault": (
        "Likely sensor or radio fault. Do not rely on the moisture reading until it is checked.",
        ("stuck_samples_pct", "missing_samples_pct", "substrate_moisture_pct"),
        ("Take a manual substrate moisture reading.",
         "Check the probe cable and connector.",
         "Check the radio link and node battery."),
    ),
    "normal": (
        "No fault found in this window. No visit is needed.",
        ("flow_pct_of_expected", "temp_above_setpoint_c"),
        ("Keep monitoring the zone.",
         "Review again if the grower reports a problem."),
    ),
    "unclassified": (
        "The fault classifier did not answer, so the cause is unknown. A person needs to look at the readings.",
        ("flow_pct_of_expected", "line_pressure_bar", "temp_above_setpoint_c"),
        ("Check irrigation flow and pressure first.",
         "Check the air temperature and vents.",
         "Review the readings with the duty engineer."),
    ),
}

READABLE = {
    "flow_pct_of_expected": "Flow is {} % of expected",
    "line_pressure_bar": "Line pressure is {} bar",
    "pump_current_pct_of_rated": "Pump current is {} % of rated",
    "moisture_change_pct": "Moisture changed by {} % after irrigation",
    "ec_error_ms_cm": "EC is {} mS/cm from target",
    "ph_error": "pH is {} from target",
    "temp_above_setpoint_c": "Air is {} C above setpoint",
    "vent_command_pct": "Vents are commanded to {} %",
    "fan_current_pct_of_rated": "Fan current is {} % of rated",
    "stuck_samples_pct": "{} % of samples did not change",
    "missing_samples_pct": "{} % of samples are missing",
    "substrate_moisture_pct": "Substrate moisture reads {} %",
}


def build(fault_type, readings):
    summary, evidence, checks = NOTES[fault_type]
    return {
        "summary": summary,
        "evidence": [READABLE[name].format(f"{readings[name]:g}") for name in evidence],
        "firstChecks": list(checks),
    }
