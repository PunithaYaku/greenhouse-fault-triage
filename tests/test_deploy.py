"""Deployment rules: only approved versions go live, and rollback picks the right one."""

import copy

import pytest

import deploy_model
from deploy_app import build_package
from deploy_model import Blocked, VerificationFailed, check_package, choose, verify

from conftest import ROOT

ACCOUNT, REGION = "123456789012", "us-east-1"
PACKAGE = {
    "ModelPackageVersion": 3,
    "ModelApprovalStatus": "Approved",
    "ModelPackageStatus": "Completed",
    "CustomerMetadataProperties": {"ModelVersion": "abc123-r7.1"},
    "InferenceSpecification": {"Containers": [{
        "Image": f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/greenhouse-triage@sha256:{'a' * 64}",
        "ModelDataUrl": f"s3://greenhouse-triage-{ACCOUNT}-{REGION}/models/job/output/model.tar.gz",
    }]},
}


def test_approved_package_is_accepted():
    parameters = check_package(PACKAGE, ACCOUNT, REGION)
    assert parameters["ModelPackageVersion"] == "3" and parameters["ModelVersion"] == "abc123-r7.1"


@pytest.mark.parametrize("field, value", [
    ("ModelApprovalStatus", "PendingManualApproval"),
    ("ModelApprovalStatus", "Rejected"),
    ("ModelPackageStatus", "Failed"),
])
def test_unapproved_package_is_blocked(field, value):
    with pytest.raises(Blocked, match=value):
        check_package({**PACKAGE, field: value}, ACCOUNT, REGION)


@pytest.mark.parametrize("field, value", [
    ("Image", "docker.io/someone/else@sha256:" + "a" * 64),
    ("Image", f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/greenhouse-triage:latest"),
    ("ModelDataUrl", "s3://another-bucket/models/model.tar.gz"),
])
def test_foreign_or_unpinned_assets_are_blocked(field, value):
    package = copy.deepcopy(PACKAGE)
    package["InferenceSpecification"]["Containers"][0][field] = value
    with pytest.raises(Blocked):
        check_package(package, ACCOUNT, REGION)


@pytest.mark.parametrize("wanted, live, expected", [
    ("latest", None, 5), ("latest", 5, 5), ("2", 5, 2),
    ("previous", 5, 3), ("previous", 4, 3), ("previous", 3, 1),
])
def test_version_choice(wanted, live, expected):
    # Versions 2 and 4 exist but were never approved.
    assert choose(wanted, live, [5, 3, 1]) == expected


@pytest.mark.parametrize("wanted, live", [("previous", None), ("previous", 1), ("newest", 3), ("0", 3)])
def test_impossible_choices_are_blocked(wanted, live):
    with pytest.raises(Blocked):
        choose(wanted, live, [5, 3, 1])


class Session:
    region_name = REGION

    def __init__(self, status="InService"):
        self.status = status

    def client(self, _):
        return self

    def describe_endpoint(self, **_):
        return {"EndpointStatus": self.status}


def answer_with(monkeypatch, unsigned=403, version="3"):
    def post(_url, _body, session=None, *_, **__):
        if session is None:
            return unsigned, {}
        return 200, {"faultType": "pump_failure", "confidence": 0.9,
                     "modelVersion": "abc123-r7.1", "modelPackageVersion": version}
    monkeypatch.setattr(deploy_model, "post_json", post)


def test_verification_needs_the_right_version_and_a_refused_anonymous_call(monkeypatch):
    parameters = check_package(PACKAGE, ACCOUNT, REGION)
    answer_with(monkeypatch)
    assert verify(Session(), parameters)["modelPackageVersion"] == "3"
    answer_with(monkeypatch, version="2")
    with pytest.raises(VerificationFailed, match="expected"):
        verify(Session(), parameters)
    answer_with(monkeypatch, unsigned=200)
    with pytest.raises(VerificationFailed, match="unsigned"):
        verify(Session(), parameters)
    answer_with(monkeypatch)
    with pytest.raises(VerificationFailed, match="Failed"):
        verify(Session("Failed"), parameters)


def test_function_package_is_reproducible():
    assert build_package() == build_package()


def test_only_the_release_workflows_can_reach_the_release_role():
    workflows = {path.name: path.read_text() for path in (ROOT / ".github" / "workflows").glob("*.yml")}
    assert "greenhouse-triage-build" in workflows["model-pipeline.yml"]
    assert "greenhouse-triage-release" not in workflows["model-pipeline.yml"]
    assert "greenhouse-triage-build" not in workflows["deploy-model.yml"] + workflows["deploy-app.yml"]
    assert "role-to-assume" not in workflows["ci.yml"]
