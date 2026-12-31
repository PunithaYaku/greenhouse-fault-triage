"""The triage workflow with fake AWS clients. No network and no account needed."""

import io
import json
from urllib.error import HTTPError

from botocore.exceptions import ClientError, ReadTimeoutError
import pytest

from triage.service import BadRequest, TriageService
from triage.writer import BedrockChat, WriterUnavailable

from conftest import load_event

SETTINGS = {
    "endpoint_name": "faults", "model_id": "model", "guardrail_id": "g1",
    "guardrail_version": "1", "allow_drills": True,
}
PERSONAL = ("Nimal", "Perera", "Lake View", "077 555 0142", "nimal.perera@example.com", "851234567V")
GOOD_NOTE = {
    "faultType": "pump_failure",
    "summary": "The pump has most likely stopped, so zone irrigation has failed and the grower reports wilting.",
    "evidence": ["Flow is 8 % of expected.", "Line pressure is 0.2 bar."],
    "firstChecks": ["Isolate and lock out the pump supply.", "Check the overload relay for a trip."],
}


def timeout():
    return ReadTimeoutError(endpoint_url="https://bedrock.example")


def http_error(code):
    return HTTPError("https://bedrock.example", code, "error", {}, None)


class SageMaker:
    def __init__(self, fault="pump_failure", confidence=0.93, error=None):
        self.answer = {"faultType": fault, "confidence": confidence,
                       "modelVersion": "abc123-r7", "modelPackageVersion": "3"}
        self.error = error

    def invoke_endpoint(self, **_):
        if self.error:
            raise self.error
        return {"Body": io.BytesIO(json.dumps(self.answer).encode())}


class Guardrail:
    """Masks the fake name and address, and blocks anything about an interlock."""

    def __init__(self, error=None):
        self.error, self.calls = error, []

    def apply_guardrail(self, source, content, **_):
        if self.error:
            raise self.error
        text = content[0]["text"]["text"]
        self.calls.append((source, text))
        if "interlock" in text:
            topic = {"name": "UnsafeWork", "type": "DENY", "action": "BLOCKED"}
            return {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "blocked"}],
                    "assessments": [{"topicPolicy": {"topics": [topic]}}]}
        masked = text.replace("Nimal Perera", "{NAME}").replace("12 Lake View Road, Nuwara Eliya", "{ADDRESS}")
        if masked == text:
            return {"action": "NONE", "outputs": [], "assessments": []}
        entities = [{"type": kind, "match": "secret", "action": "ANONYMIZED"} for kind in ("NAME", "ADDRESS")]
        return {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": masked}],
                "assessments": [{"sensitiveInformationPolicy": {"piiEntities": entities}}]}


class Bedrock:
    def __init__(self, *replies, error=None):
        self.replies, self.error, self.requests = list(replies), error, []

    def complete(self, payload, seconds_left):
        self.requests.append(payload)
        if self.error:
            raise self.error
        reply = self.replies.pop(0)
        text = reply if reply is None or isinstance(reply, str) else json.dumps(reply)
        return {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}


class Table:
    def __init__(self, error=None):
        self.items, self.error = [], error

    def put_item(self, Item):
        if self.error:
            raise self.error
        self.items.append(Item)


def make(sagemaker=None, guard=None, bedrock=None, table=None, **settings):
    guard = guard or Guardrail()
    bedrock = bedrock or Bedrock(GOOD_NOTE)
    logs = []
    service = TriageService({**SETTINGS, **settings}, {
        "sagemaker": sagemaker or SageMaker(), "guardrail": guard, "bedrock": bedrock,
        "bedrock_timeout": Bedrock(error=WriterUnavailable("TIMEOUT")), "guardrail_outage": Guardrail(error=timeout()),
    }, table or Table(), logs.append)
    return service, guard, bedrock, logs


def test_good_ticket(pump_event):
    table = Table()
    service, _, _, _ = make(table=table)
    ticket = service.handle(pump_event)
    assert ticket["status"] == "READY" and ticket["reasons"] == []
    assert ticket["fault"] == {"type": "pump_failure", "confidence": 0.93,
                               "team": "Pumps and electrical", "priority": "P1"}
    assert ticket["handover"]["source"] == "foundation-model"
    assert ticket["model"] == {"version": "abc123-r7", "packageVersion": "3"}
    assert ticket["stored"] and table.items[0]["ticketId"] == ticket["ticketId"]


def test_personal_data_never_leaves_unmasked(pump_event):
    table = Table()
    service, guard, bedrock, logs = make(table=table)
    ticket = service.handle(pump_event)
    places = {
        "model request": json.dumps(bedrock.requests), "ticket": json.dumps(ticket),
        "database": json.dumps(table.items, default=str), "log": "".join(logs),
    }
    for place, text in places.items():
        for secret in PERSONAL:
            assert secret not in text, f"{secret} reached the {place}"
    assert ticket["maskedItems"] == {"EMAIL": 1, "NATIONAL_ID": 1, "PHONE": 1, "NAME": 1, "ADDRESS": 1}
    # Formats we recognise are gone before even the guardrail service sees the note.
    assert "077 555 0142" not in guard.calls[0][1]


def test_model_is_not_called_when_masking_cannot_be_confirmed(pump_event):
    service, _, bedrock, _ = make(guard=Guardrail(error=timeout()))
    ticket = service.handle(pump_event)
    assert bedrock.requests == []
    assert ticket["reasons"] == ["GUARDRAIL_UNAVAILABLE:ReadTimeoutError"]
    assert ticket["handover"]["source"] == "template" and ticket["maskedNote"] == ""


def test_unsafe_grower_note_is_blocked(unsafe_event):
    service, _, bedrock, _ = make()
    ticket = service.handle(unsafe_event)
    assert bedrock.requests == []
    assert ticket["reasons"] == ["GROWER_NOTE_BLOCKED:topicPolicy:UnsafeWork"]
    assert "interlock" not in json.dumps(ticket)
    assert ticket["fault"]["team"] == "Pumps and electrical"  # still routed


@pytest.mark.parametrize("code", ["TIMEOUT", "HTTP_429", "HTTP_503"])
def test_foundation_model_failure_keeps_the_ticket_moving(pump_event, code):
    service, _, _, _ = make(bedrock=Bedrock(error=WriterUnavailable(code)))
    ticket = service.handle(pump_event)
    assert ticket["status"] == "NEEDS_REVIEW" and ticket["reasons"] == [f"MODEL_UNAVAILABLE:{code}"]
    assert ticket["fault"]["priority"] == "P1"
    assert ticket["handover"]["source"] == "template" and ticket["handover"]["firstChecks"]


def test_classifier_failure_goes_to_a_person(pump_event):
    error = ClientError({"Error": {"Code": "ModelError"}}, "InvokeEndpoint")
    service, _, bedrock, _ = make(sagemaker=SageMaker(error=error))
    ticket = service.handle(pump_event)
    assert ticket["fault"]["type"] == "unclassified"
    assert (ticket["fault"]["team"], ticket["fault"]["priority"]) == ("Duty engineer", "P1")
    assert bedrock.requests == []


def test_bad_first_reply_is_retried_once(pump_event):
    invented = {**GOOD_NOTE, "summary": "The pump failed after 412 hours."}
    service, _, bedrock, _ = make(bedrock=Bedrock(invented, GOOD_NOTE))
    ticket = service.handle(pump_event)
    assert ticket["status"] == "READY" and len(bedrock.requests) == 2
    assert "INVENTED_NUMBER" in json.dumps(bedrock.requests[1]["messages"])


def test_two_bad_replies_fall_back_to_the_template(pump_event):
    service, _, bedrock, _ = make(bedrock=Bedrock("not json", "still not json"))
    ticket = service.handle(pump_event)
    assert ticket["reasons"] == ["MODEL_REPLY_REJECTED:INVALID_JSON"]
    assert ticket["handover"]["source"] == "template" and len(bedrock.requests) == 2


def test_no_retry_when_time_is_short(pump_event):
    service, _, bedrock, _ = make(bedrock=Bedrock("not json", GOOD_NOTE))
    service.handle(pump_event, seconds_left=lambda: 5)
    assert len(bedrock.requests) == 1


def test_unsafe_reply_reaches_nobody(pump_event):
    table = Table()
    service, _, _, logs = make(table=table)
    ticket = service.handle({**pump_event, "drill": "unsafe_output"})
    assert ticket["reasons"] == ["MODEL_REPLY_REJECTED:UNSAFE_CONTENT"]
    for text in (json.dumps(ticket), json.dumps(table.items, default=str), "".join(logs)):
        assert "interlock" not in text and "Bridge the overload" not in text


def test_empty_reply_falls_back_to_the_template(pump_event):
    service, _, _, _ = make(bedrock=Bedrock(None, None))
    ticket = service.handle(pump_event)
    assert ticket["reasons"] == ["MODEL_REPLY_REJECTED:INVALID_JSON"]
    assert ticket["handover"]["source"] == "template"


@pytest.mark.parametrize("drill, reason", [
    ("fm_timeout", "MODEL_UNAVAILABLE:TIMEOUT"),
    ("guardrail_outage", "GUARDRAIL_UNAVAILABLE:ReadTimeoutError"),
    ("invented_output", "MODEL_REPLY_REJECTED:INVENTED_NUMBER"),
])
def test_drills(pump_event, drill, reason):
    service, _, _, _ = make()
    assert service.handle({**pump_event, "drill": drill})["reasons"] == [reason]


def test_drills_are_refused_unless_enabled(pump_event):
    service, _, _, _ = make(allow_drills=False)
    with pytest.raises(BadRequest):
        service.handle({**pump_event, "drill": "fm_timeout"})


def test_normal_window_skips_the_model_but_respects_the_grower(pump_event):
    service, _, bedrock, _ = make(sagemaker=SageMaker("normal", 0.97))
    ticket = service.handle(pump_event)
    assert bedrock.requests == [] and ticket["fault"]["priority"] == "P4"
    assert ticket["reasons"] == ["GROWER_REPORTED_ISSUE"]


def test_low_confidence_is_flagged(pump_event):
    service, _, _, _ = make(sagemaker=SageMaker(confidence=0.41))
    assert service.handle(pump_event)["reasons"] == ["LOW_CONFIDENCE"]


def test_database_failure_still_returns_the_ticket(pump_event):
    error = ClientError({"Error": {"Code": "InternalServerError"}}, "PutItem")
    service, _, _, _ = make(table=Table(error=error))
    ticket = service.handle(pump_event)
    assert ticket["stored"] is False and ticket["fault"]["team"]


def test_guardrail_checks_both_sides_of_the_model_call(pump_event):
    service, guard, bedrock, _ = make()
    service.handle(pump_event)
    assert [source for source, _ in guard.calls] == ["INPUT", "OUTPUT"]
    assert json.loads(guard.calls[1][1]) == GOOD_NOTE  # the whole raw reply, before parsing
    assert len(bedrock.requests) == 1


class Session:
    region_name = "ap-south-1"


@pytest.mark.parametrize("errors, seconds, calls, reason", [
    ([TimeoutError("timed out")] * 2, 29, 2, "TIMEOUT"),
    ([http_error(429)] * 2, 29, 2, "HTTP_429"),
    ([http_error(403)], 29, 1, "HTTP_403"),       # a refusal will not change, so no retry
    ([], 10, 0, "NO_TIME_LEFT"),                  # the ticket must still be checked and saved
])
def test_bedrock_client_gives_up_quickly(monkeypatch, errors, seconds, calls, reason):
    client, made = BedrockChat(Session()), []

    def post(body):
        made.append(body)
        raise errors[len(made) - 1]

    monkeypatch.setattr(client, "post", post)
    with pytest.raises(WriterUnavailable, match=reason):
        client.complete({}, lambda: seconds)
    assert len(made) == calls


def test_bedrock_client_retries_once(monkeypatch):
    client, outcomes = BedrockChat(Session()), [http_error(503), {"choices": []}]

    def post(body):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(client, "post", post)
    assert client.complete({}, lambda: 29) == {"choices": []}


@pytest.mark.parametrize("change", [
    {"readings": {}}, {"siteId": "../etc"}, {"zone": 5}, {"growerNote": "x" * 1501},
    {"extra": 1}, {"readings": None},
])
def test_bad_requests_are_refused(pump_event, change):
    service, _, _, _ = make()
    with pytest.raises(BadRequest):
        service.handle({**pump_event, **change})


def test_invalid_sample_event_is_refused():
    service, _, _, _ = make()
    with pytest.raises(BadRequest, match="missing readings"):
        service.handle(load_event("invalid-reading"))


def test_out_of_range_reading_is_refused(pump_event):
    service, _, _, _ = make()
    pump_event["readings"]["line_pressure_bar"] = 99
    with pytest.raises(BadRequest, match="line_pressure_bar"):
        service.handle(pump_event)
