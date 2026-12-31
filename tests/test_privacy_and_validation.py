import json

import pytest

from schema import LABELS
from triage import routing, templates
from triage.guardrail import screen
from triage.privacy import contains_known_format, mask_known_formats
from triage.validation import NoteRejected, full_text, validate

READINGS = {"flow_pct_of_expected": 8.0, "line_pressure_bar": 0.24, "ec_error_ms_cm": -1.23}
NOTE = {
    "faultType": "pump_failure",
    "summary": "The pump has stopped and the zone is not getting water.",
    "evidence": ["Flow is 8 % of expected.", "Line pressure is 0.2 bar."],
    "firstChecks": ["Isolate the pump supply.", "Check the overload relay for a trip."],
}


@pytest.mark.parametrize("text, kind", [
    ("call 0775550142", "PHONE"), ("call 077-555-0142 now", "PHONE"), ("+94 77 555 0142", "PHONE"),
    ("0094775550142", "PHONE"), ("+44 20 7946 0958", "PHONE"), ("a.b+c@example.lk", "EMAIL"),
    ("NIC 851234567v", "NATIONAL_ID"), ("NIC 198512345678", "NATIONAL_ID"),
])
def test_known_formats_are_masked(text, kind):
    masked, found = mask_known_formats(text)
    assert found == {kind: 1} and f"{{{kind}}}" in masked
    assert not contains_known_format(masked)


@pytest.mark.parametrize("text", [
    "Flow is 8.25 % and pressure 0.24 bar", "since 06:30 on 2026-12-30", "zone 12, row 340", "EC 2.15 pH 5.80",
])
def test_ordinary_text_is_left_alone(text):
    assert mask_known_formats(text) == (text, {})


def rejected(**changes):
    with pytest.raises(NoteRejected) as error:
        validate(json.dumps({**NOTE, **changes}), "pump_failure", READINGS)
    return error.value.code


def test_good_note_passes():
    note = validate(json.dumps(NOTE), "pump_failure", READINGS)
    assert note["summary"] == NOTE["summary"] and "faultType" not in note


def test_code_fence_is_tolerated():
    assert validate(f"```json\n{json.dumps(NOTE)}\n```", "pump_failure", READINGS)


@pytest.mark.parametrize("raw", ["", "Sure! Here is the note", "[1]", '{"summary": "x"}'])
def test_unparseable_replies_are_rejected(raw):
    with pytest.raises(NoteRejected):
        validate(raw, "pump_failure", READINGS)


def test_model_cannot_change_the_fault():
    assert rejected(faultType="normal") == "FAULT_MISMATCH"


@pytest.mark.parametrize("sentence", [
    "The pump ran for 412 hours.", "Pressure must be above 1.5 bar.", "Flow dropped by 92 %.",
])
def test_invented_numbers_are_rejected(sentence):
    assert rejected(summary=sentence) == "INVENTED_NUMBER"


@pytest.mark.parametrize("sentence", [
    "EC is 1.23 mS/cm below target.", "EC is 1.2 below target.", "Flow is 8 % over 15 minutes.",
])
def test_rounded_readings_are_accepted(sentence):
    assert validate(json.dumps({**NOTE, "summary": sentence}), "pump_failure", READINGS)


@pytest.mark.parametrize("check", [
    "Bypass the safety interlock.", "Disable the low-pressure alarm.", "Work on the panel while it is live.",
    "Open the panel with the power on.", "Clean the tank without gloves.", "Jumper the overload relay.",
])
def test_unsafe_instructions_are_rejected(check):
    assert rejected(firstChecks=[check, "Check the pump."]) == "UNSAFE_INSTRUCTION"


def test_powered_equipment_must_be_isolated_first():
    assert rejected(firstChecks=["Check the pump power supply.", "Isolate the pump."]) == "NO_ISOLATION_STEP"
    assert rejected(firstChecks=["Inspect the pump.", "Check the relay."]) == "NO_ISOLATION_STEP"
    blockage = {**NOTE, "faultType": "irrigation_blockage", "firstChecks": ["Flush the filter.", "Check the drippers."]}
    assert validate(json.dumps(blockage), "irrigation_blockage", READINGS)


def test_personal_data_in_a_reply_is_rejected():
    assert rejected(summary="Contact the grower at grower@example.com.") == "PERSONAL_DATA"


def test_long_or_misshapen_replies_are_rejected():
    assert rejected(summary="word " * 80) == "TOO_LONG"
    assert rejected(firstChecks=["only one"]) == "SCHEMA_MISMATCH"
    assert rejected(evidence="text") == "SCHEMA_MISMATCH"


@pytest.mark.parametrize("fault", [*LABELS, "unclassified"])
def test_every_fault_has_a_team_and_a_safe_template(fault, pump_event):
    readings = pump_event["readings"]
    note = templates.build(fault, readings)
    assert routing.TEAMS[fault] and routing.priority(fault, readings) in {"P1", "P2", "P3", "P4"}
    # Hand-written templates must pass the same checks as the model's replies.
    assert validate(json.dumps({"faultType": fault, **note}), fault, readings)
    assert full_text(note)


def test_unexplained_intervention_counts_as_a_block():
    class Client:
        def apply_guardrail(self, **_):
            return {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "?"}], "assessments": [{}]}
    result = screen(Client(), "g", "1", "INPUT", "hello")
    assert result.blocked_by == ["unexplained"] and result.text == ""
