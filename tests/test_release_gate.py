"""The local failure test: a model below the release criteria is not registered.

Both runs use the real training and evaluation scripts, and the decision is read
from the condition step in the generated SageMaker pipeline definition.
"""

import copy
import json

import pytest

from definition import build, load_gate, parameter_name
from local_gate import decide, find_step
from run_local import LOCAL_CONFIG, run

GOOD = {"critical_recall": 0.95, "macro_f1": 0.92, "false_alarm_rate": 0.04}


@pytest.fixture(scope="module")
def definition():
    return build({**LOCAL_CONFIG, "model_version": "test"}, load_gate())


def report(**changes):
    values = {**GOOD, **changes}
    return {"multiclass_classification_metrics": {name: {"value": value} for name, value in values.items()}}


def test_release_model_is_registered(tmp_path):
    outcome, checks = run("release", tmp_path, "test-release")
    assert outcome == "RegisterModel"
    assert all(check["passed"] for check in checks)


def test_degraded_model_is_rejected(tmp_path):
    outcome, checks = run("degraded", tmp_path, "test-degraded")
    failed = {check["metric"] for check in checks if not check["passed"]}
    assert outcome == "RejectModel"
    assert "critical_recall" in failed


@pytest.mark.parametrize("metric, value", [
    ("critical_recall", 0.899), ("macro_f1", 0.849), ("false_alarm_rate", 0.101),
])
def test_one_missed_limit_is_enough_to_reject(definition, metric, value):
    assert decide(definition, report())[0] == "RegisterModel"
    assert decide(definition, report(**{metric: value}))[0] == "RejectModel"


def test_values_exactly_on_the_limit_pass(definition):
    limits = {metric: rule["threshold"] for metric, rule in load_gate().items()}
    assert decide(definition, report(**limits))[0] == "RegisterModel"


def test_registration_is_only_reachable_through_the_gate(definition):
    assert [step["Name"] for step in definition["Steps"]] == [
        "PrepareData", "TrainModel", "EvaluateModel", "CheckReleaseGate"]
    gate = find_step(definition["Steps"], "CheckReleaseGate")["Arguments"]
    assert [step["Type"] for step in gate["IfSteps"]] == ["RegisterModel"]
    assert [step["Type"] for step in gate["ElseSteps"]] == ["Fail"]
    outside = copy.deepcopy(definition)
    find_step(outside["Steps"], "CheckReleaseGate")["Arguments"]["IfSteps"] = []
    assert '"RegisterModel"' not in json.dumps(outside)


def test_new_versions_wait_for_a_person(definition):
    gate = find_step(definition["Steps"], "CheckReleaseGate")["Arguments"]
    assert gate["IfSteps"][0]["Arguments"]["ModelApprovalStatus"] == "PendingManualApproval"


def test_thresholds_come_from_the_versioned_file(definition):
    defaults = {item["Name"]: item["DefaultValue"] for item in definition["Parameters"]}
    for metric, rule in load_gate().items():
        assert defaults[parameter_name(metric)] == rule["threshold"]
        assert rule["why"], "every limit needs a written reason"
