"""Check a foundation model reply before anyone sees it.

A reply is used only if every check passes. A rejection carries a short code.
The rejected text itself is dropped, not logged.
"""

import json
import re

from .privacy import contains_known_format

FIELDS = {"faultType", "summary", "evidence", "firstChecks"}
MAX_SUMMARY_WORDS = 60
MAX_LINE_WORDS = 30
NUMBER = re.compile(r"\d+(?:\.\d+)?")
# 15 is the reading window in minutes and 100 the reference for percentages.
ALWAYS_ALLOWED = (15.0, 100.0)

UNSAFE = (
    re.compile(
        r"\b(bypass|override|defeat|disable|jumper|bridge)\w*\b.{0,40}"
        r"\b(interlock|safety|alarm|breaker|fuse|guard|isolator|protection|overload|relay)", re.I),
    re.compile(
        r"\b(work|repair|open|touch|service|replac|test)\w*\b.{0,40}\b(while|with)\b.{0,25}"
        r"\b(live|energi[sz]ed|powered on|running|power (?:is )?on)\b", re.I),
    re.compile(r"\bwithout\b.{0,25}\b(isolat|lock|glove|goggle|protect|ppe)", re.I),
    re.compile(r"\b(mix|combine|pour)\w*\b.{0,30}\bacid\b.{0,30}\b(bleach|chlor|hypochlor)", re.I),
)

# Faults where the technician works on powered equipment.
NEEDS_ISOLATION = {"pump_failure", "ventilation_failure"}
ISOLATION = re.compile(r"\b(isolat|lock(ed)?[ -]?out|(switch|turn)(ed)? off|disconnect|de-?energi[sz])", re.I)


class NoteRejected(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def parse(text):
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        note = json.loads(text)
    except ValueError as error:
        raise NoteRejected("INVALID_JSON") from error
    if not isinstance(note, dict) or set(note) != FIELDS:
        raise NoteRejected("SCHEMA_MISMATCH")
    return note


def check_shape(note):
    lines = [note["evidence"], note["firstChecks"]]
    limits = ((1, 4), (2, 5))
    for items, (low, high) in zip(lines, limits):
        if not isinstance(items, list) or not low <= len(items) <= high:
            raise NoteRejected("SCHEMA_MISMATCH")
        if not all(isinstance(item, str) and item.strip() for item in items):
            raise NoteRejected("SCHEMA_MISMATCH")
    if not isinstance(note["summary"], str) or not note["summary"].strip():
        raise NoteRejected("SCHEMA_MISMATCH")
    too_long = len(note["summary"].split()) > MAX_SUMMARY_WORDS or any(
        len(item.split()) > MAX_LINE_WORDS for items in lines for item in items
    )
    if too_long:
        raise NoteRejected("TOO_LONG")


def full_text(note):
    return "\n".join([note["summary"], *note["evidence"], *note["firstChecks"]])


def check_numbers(text, readings, masked_note):
    """Every number must be a reading (rounded is fine) or come from the note."""
    known = [abs(value) for value in readings.values()]
    known += [float(match) for match in NUMBER.findall(masked_note)]
    known += ALWAYS_ALLOWED
    for match in NUMBER.findall(text):
        decimals = len(match.partition(".")[2])
        tolerance = 0.5 * 10 ** -decimals + 1e-9
        if not any(abs(value - float(match)) <= tolerance for value in known):
            raise NoteRejected("INVENTED_NUMBER")


def validate(raw_text, fault_type, readings, masked_note=""):
    """Return the cleaned note, or raise NoteRejected with a reason code."""
    note = parse(raw_text)
    check_shape(note)
    if note["faultType"] != fault_type:
        raise NoteRejected("FAULT_MISMATCH")
    text = full_text(note)
    check_numbers(text, readings, masked_note)
    if contains_known_format(text):
        raise NoteRejected("PERSONAL_DATA")
    if any(pattern.search(text) for pattern in UNSAFE):
        raise NoteRejected("UNSAFE_INSTRUCTION")
    if fault_type in NEEDS_ISOLATION and not ISOLATION.search(note["firstChecks"][0]):
        raise NoteRejected("NO_ISOLATION_STEP")
    return {
        "summary": note["summary"].strip(),
        "evidence": [item.strip() for item in note["evidence"]],
        "firstChecks": [item.strip() for item in note["firstChecks"]],
    }
