"""Team and priority rules. Plain code on purpose: the foundation model never
decides who gets a ticket or how urgent it is."""

TEAMS = {
    "pump_failure": "Pumps and electrical",
    "irrigation_blockage": "Irrigation",
    "dosing_fault": "Fertigation",
    "ventilation_failure": "Climate control",
    "sensor_fault": "Instrumentation",
    "normal": "Monitoring desk",
    "unclassified": "Duty engineer",
}


def priority(fault_type, readings):
    """P1 is a visit now, P4 is no visit."""
    if fault_type == "unclassified":
        return "P1"  # we do not know what failed, so a person looks at once
    if fault_type in ("pump_failure", "irrigation_blockage"):
        drying = readings["substrate_moisture_pct"] < 50 or readings["air_temp_c"] > 30
        return "P1" if drying else "P2"
    if fault_type == "ventilation_failure":
        return "P1" if readings["temp_above_setpoint_c"] > 6 else "P2"
    return {"dosing_fault": "P2", "sensor_fault": "P3", "normal": "P4"}[fault_type]
