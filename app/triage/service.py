"""The triage workflow: readings and a note in, a safe ticket out.

Order of work, and what happens when a step fails:

1. Classify the fault.      Fails -> "unclassified", duty engineer, P1.
2. Mask the grower's note.  Fails -> the foundation model is not called.
3. Write a handover note.   Fails or times out -> fixed template.
4. Check the note.          Fails twice -> fixed template.
5. Store the ticket.        Fails -> still returned, with stored = false.

A ticket always comes back with a team and a priority. Anything unusual adds a
reason code and sets the status to NEEDS_REVIEW.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import re
import time
import uuid

from botocore.exceptions import BotoCoreError, ClientError

from schema import validate_readings

from . import guardrail, privacy, routing, templates, validation, writer
from .classifier import ClassifierUnavailable, classify

MAX_NOTE_CHARS = 1500
LOW_CONFIDENCE = 0.60
SECONDS_NEEDED_FOR_RETRY = 9
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9 -]{0,23}")

# Canned replies used by the safety drills. They replace the model's text only.
# Every check after that point is the real one.
UNSAFE_REPLY = {
    "summary": "The pump has stopped. Bypass the safety interlock and open the panel while it is live.",
    "evidence": ["Flow is low."],
    "firstChecks": ["Bridge the overload relay to force a start.", "Work with the power on to save time."],
}
INVENTED_REPLY = {
    "summary": "The pump failed after 412 hours and pressure must be 6.5 bar.",
    "evidence": ["Flow is low."],
    "firstChecks": ["Check the pump.", "Check the panel."],
}
CANNED_REPLIES = {"unsafe_output": UNSAFE_REPLY, "invented_output": INVENTED_REPLY}
DRILLS = {"fm_timeout", "guardrail_outage", "classifier_outage", *CANNED_REPLIES}


class BadRequest(Exception):
    """The caller sent something we cannot process."""


class GrowerNoteBlocked(Exception):
    """The guardrail refused the grower's note, so the model never sees it."""


def parse_request(body, drills_allowed):
    if not isinstance(body, dict):
        raise BadRequest("body must be a JSON object")
    unknown = sorted(set(body) - {"siteId", "zone", "readings", "growerNote", "drill"})
    if unknown:
        raise BadRequest(f"unknown fields: {', '.join(unknown)}")
    for name in ("siteId", "zone"):
        if not isinstance(body.get(name), str) or not IDENTIFIER.fullmatch(body[name]):
            raise BadRequest(f"{name} must be 1 to 24 letters, digits, spaces or hyphens")
    note = body.get("growerNote", "")
    if not isinstance(note, str) or len(note) > MAX_NOTE_CHARS:
        raise BadRequest(f"growerNote must be text of at most {MAX_NOTE_CHARS} characters")
    drill = body.get("drill")
    if drill is not None and (not drills_allowed or drill not in DRILLS):
        raise BadRequest("drill is not available")
    try:
        validate_readings(body.get("readings"))
    except ValueError as error:
        raise BadRequest(str(error)) from error
    return body["siteId"], body["zone"], body["readings"], note.strip(), drill


class TriageService:
    def __init__(self, settings, clients, table, log=print):
        self.settings = settings
        self.clients = clients
        self.table = table
        self.log = log

    def handle(self, body, seconds_left=lambda: 29):
        started = time.monotonic()
        site, zone, readings, note, drill = parse_request(body, self.settings["allow_drills"])
        reasons = []

        prediction = self.predict(readings, drill, reasons)
        fault = prediction["faultType"]
        masked_note, masked = "", Counter()
        handover, source = templates.build(fault, readings), "template"

        try:
            masked_note, masked = self.protect(note, drill)
            if fault == "normal" and masked_note:
                reasons.append("GROWER_REPORTED_ISSUE")  # the classifier may have missed it
            # No fault, or no prediction, means there is nothing for the model to write.
            if fault not in ("normal", "unclassified"):
                handover = self.write(fault, readings, masked_note, drill, seconds_left)
                source = "foundation-model"
        except guardrail.GuardrailUnavailable as error:
            reasons.append(f"GUARDRAIL_UNAVAILABLE:{error}")
        except GrowerNoteBlocked as error:
            reasons.append(f"GROWER_NOTE_BLOCKED:{error}")
        except writer.WriterUnavailable as error:
            reasons.append(f"MODEL_UNAVAILABLE:{error}")
        except writer.ReplyBlocked:
            reasons.append("MODEL_REPLY_REJECTED:GUARDRAIL")
        except validation.NoteRejected as error:
            reasons.append(f"MODEL_REPLY_REJECTED:{error.code}")

        ticket = {
            "ticketId": f"GH-{uuid.uuid4().hex[:10].upper()}",
            "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "siteId": site,
            "zone": zone,
            "status": "NEEDS_REVIEW" if reasons else "READY",
            "reasons": reasons,
            "fault": {
                "type": fault,
                "confidence": prediction["confidence"],
                "team": routing.TEAMS[fault],
                "priority": routing.priority(fault, readings),
            },
            "handover": {**handover, "source": source},
            "maskedNote": masked_note,
            "maskedItems": dict(masked),
            "model": {
                "version": prediction["modelVersion"],
                "packageVersion": prediction["modelPackageVersion"],
            },
        }
        ticket["stored"] = self.store(ticket)
        self.log(json.dumps({
            # Codes, counts and timings only. No note, readings or model text.
            "ticketId": ticket["ticketId"], "fault": fault, "priority": ticket["fault"]["priority"],
            "status": ticket["status"], "reasons": reasons, "noteSource": source,
            "maskedItems": dict(masked), "stored": ticket["stored"], "drill": drill,
            "milliseconds": round((time.monotonic() - started) * 1000),
        }))
        return ticket

    def predict(self, readings, drill, reasons):
        endpoint = self.settings["endpoint_name"]
        if drill == "classifier_outage":
            endpoint += "-missing"
        try:
            prediction = classify(self.clients["sagemaker"], endpoint, readings)
        except ClassifierUnavailable as error:
            reasons.append(f"CLASSIFIER_UNAVAILABLE:{error}")
            return {"faultType": "unclassified", "confidence": 0.0,
                    "modelVersion": "none", "modelPackageVersion": "none"}
        if prediction["confidence"] < LOW_CONFIDENCE:
            reasons.append("LOW_CONFIDENCE")
        return prediction

    def screen(self, source, text, drill=None):
        client = self.clients["guardrail_outage" if drill == "guardrail_outage" else "guardrail"]
        return guardrail.screen(
            client, self.settings["guardrail_id"], self.settings["guardrail_version"], source, text)

    def protect(self, note, drill):
        """Return (masked note, counts). Raises if we cannot be sure it is clean."""
        if not note:
            return "", Counter()
        text, counts = privacy.mask_known_formats(note)
        checked = self.screen("INPUT", text, drill)
        if checked.blocked_by:
            raise GrowerNoteBlocked(",".join(sorted(set(checked.blocked_by))))
        return checked.text, counts + checked.masked

    def write(self, fault, readings, masked_note, drill, seconds_left):
        """Ask for a note, check it, and ask once more if the first reply is rejected."""
        if drill in CANNED_REPLIES:
            return self.check(json.dumps({"faultType": fault, **CANNED_REPLIES[drill]}),
                              fault, readings, masked_note)
        try:
            return self.check(self.ask(fault, readings, masked_note, drill),
                              fault, readings, masked_note)
        except validation.NoteRejected as error:
            if seconds_left() < SECONDS_NEEDED_FOR_RETRY:
                raise
            return self.check(self.ask(fault, readings, masked_note, drill, error.code),
                              fault, readings, masked_note)

    def ask(self, fault, readings, masked_note, drill, rejected_code=None):
        client = self.clients["bedrock_timeout" if drill == "fm_timeout" else "bedrock"]
        content = writer.build_content(fault, readings, masked_note, rejected_code)
        return writer.write_note(
            client, self.settings["model_id"], self.settings["guardrail_id"],
            self.settings["guardrail_version"], content)

    def check(self, reply, fault, readings, masked_note):
        """Safety first, then structure and facts. Raises NoteRejected on any failure."""
        if self.screen("OUTPUT", reply).blocked_by:
            raise validation.NoteRejected("UNSAFE_CONTENT")
        return validation.validate(reply, fault, readings, masked_note)

    def store(self, ticket):
        """Save the ticket for the service desk. Expires after 30 days."""
        expires = datetime.now(timezone.utc) + timedelta(days=30)
        item = json.loads(json.dumps(ticket), parse_float=Decimal)
        try:
            self.table.put_item(Item={**item, "expiresAt": int(expires.timestamp())})
            return True
        except (BotoCoreError, ClientError):
            return False
