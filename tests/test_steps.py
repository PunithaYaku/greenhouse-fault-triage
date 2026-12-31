"""Run the generated pipeline definition end to end with a folder instead of S3.

This follows the definition the way SageMaker does: it fills in the references
between steps, calls the real Lambda handler and stops at the release gate.
"""

import json
import re
import shutil
import tarfile

import pytest

from conftest import ROOT
from definition import build, load_gate
from local_gate import decide
from run_local import LOCAL_CONFIG
from steps import handler, run_script


class FolderS3:
    def __init__(self, root):
        self.root = root

    def path(self, bucket, key):
        return self.root / bucket / key

    def download_file(self, bucket, key, target):
        shutil.copyfile(self.path(bucket, key), target)

    def upload_file(self, source, bucket, key):
        self.path(bucket, key).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, self.path(bucket, key))


def resolve(value, parameters, outputs):
    if not isinstance(value, dict):
        return value
    reference = value["Get"]
    if reference == "Execution.PipelineExecutionId":
        return "run1"
    if reference.startswith("Parameters."):
        return parameters[reference.removeprefix("Parameters.")]
    step, name = re.fullmatch(r"Steps\.(\w+)\.OutputParameters\['(\w+)'\]", reference).groups()
    return outputs[step][name]


def execute(folder, profile):
    s3 = FolderS3(folder)
    s3.upload_file(ROOT / "data" / "greenhouse_faults.csv", "local-bucket", LOCAL_CONFIG["dataset_key"])
    definition = build({**LOCAL_CONFIG, "model_version": "abc-r1"}, load_gate())
    parameters = {item["Name"]: item["DefaultValue"] for item in definition["Parameters"]}
    parameters["TrainingProfile"] = profile
    outputs = {}
    for step in definition["Steps"][:3]:
        event = {name: resolve(value, parameters, outputs) for name, value in step["Arguments"].items()}
        returned = handler(json.loads(json.dumps(event)), None, s3)
        assert set(returned) == {item["OutputName"] for item in step["OutputParameters"]}
        outputs[step["Name"]] = returned
    return definition, outputs


@pytest.mark.parametrize("profile, expected", [("release", "RegisterModel"), ("degraded", "RejectModel")])
def test_the_definition_runs_from_raw_data_to_the_gate(tmp_path, profile, expected):
    definition, outputs = execute(tmp_path, profile)
    assert decide(definition, outputs["EvaluateModel"])[0] == expected
    assert outputs["TrainModel"]["modelUri"] == "s3://local-bucket/models/run1/model.tar.gz"
    with tarfile.open(tmp_path / "local-bucket" / "models" / "run1" / "model.tar.gz") as archive:
        assert sorted(archive.getnames()) == ["metadata.json", "model.joblib"]
    evaluation = json.loads(
        (tmp_path / "local-bucket" / "evaluation" / "run1" / "evaluation.json").read_text())
    assert (evaluation["modelVersion"], evaluation["trainingProfile"]) == ("abc-r1", profile)


def test_outputs_have_the_types_the_definition_declares(tmp_path):
    definition, outputs = execute(tmp_path, "release")
    kinds = {"String": str, "Float": float}
    for step in definition["Steps"][:3]:
        for item in step["OutputParameters"]:
            assert isinstance(outputs[step["Name"]][item["OutputName"]], kinds[item["OutputType"]])


def test_a_broken_step_stops_the_pipeline(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("site_id\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"(?s)prepare.py failed: .*dataset is empty"):
        run_script("prepare.py", "--input", empty, "--train", tmp_path / "a", "--holdout", tmp_path / "b")
