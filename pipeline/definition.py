"""Build the SageMaker Pipelines definition for one model version.

    PrepareData -> TrainModel -> EvaluateModel -> CheckReleaseGate
                                                    |-- pass: RegisterModel (PendingManualApproval)
                                                    `-- fail: RejectModel   (execution fails, nothing registered)

Plain JSON instead of the SageMaker SDK keeps the file reviewable and lets the
local test read the exact gate that runs in the cloud. Emitting the native JSON
from Python is adapted from the workshop repository. The Lambda steps, the data
step, the three-part gate, the training profile and the lineage metadata are new.
"""

import argparse
import json
from pathlib import Path

GATE_FILE = Path(__file__).resolve().parents[1] / "ml" / "release_gate.json"
METRICS = "multiclass_classification_metrics"


def parameter_name(metric):
    return "Gate" + "".join(part.capitalize() for part in metric.split("_"))


def lambda_step(name, config, step, inputs, outputs):
    """One call of ml/steps.py. Its return value becomes the step's outputs."""
    return {
        "Name": name,
        "Type": "Lambda",
        "FunctionArn": config["step_function"],
        "Arguments": {
            "step": step,
            "bucket": config["bucket"],
            "executionId": {"Get": "Execution.PipelineExecutionId"},
            **inputs,
        },
        "OutputParameters": [
            {"OutputName": output, "OutputType": kind} for output, kind in outputs.items()
        ],
    }


def output_of(step, name):
    return {"Get": f"Steps.{step}.OutputParameters['{name}']"}


def build(config, gate):
    prepare = lambda_step(
        "PrepareData", config, "prepare",
        {"datasetKey": config["dataset_key"]},
        {"trainKey": "String", "holdoutKey": "String"},
    )
    train = lambda_step(
        "TrainModel", config, "train",
        {
            "trainKey": output_of("PrepareData", "trainKey"),
            "modelVersion": config["model_version"],
            "trainingProfile": {"Get": "Parameters.TrainingProfile"},
        },
        {"modelKey": "String", "modelUri": "String"},
    )
    evaluate = lambda_step(
        "EvaluateModel", config, "evaluate",
        {
            "modelKey": output_of("TrainModel", "modelKey"),
            "holdoutKey": output_of("PrepareData", "holdoutKey"),
        },
        {**{metric: "Float" for metric in gate}, "reportUri": "String"},
    )

    register = {
        "Name": "RegisterModel",
        "Type": "RegisterModel",
        "Arguments": {
            "ModelPackageGroupName": config["package_group"],
            "ModelPackageDescription": f"Greenhouse fault classifier {config['model_version']}",
            "ModelApprovalStatus": "PendingManualApproval",
            "SkipModelValidation": "All",
            "CustomerMetadataProperties": {
                "ModelVersion": config["model_version"],
                "GitCommit": config["git_commit"],
                "DatasetSha256": config["dataset_sha256"],
            },
            "InferenceSpecification": {
                "Containers": [{
                    "Image": config["serving_image"],
                    "ModelDataUrl": output_of("TrainModel", "modelUri"),
                }],
                "SupportedContentTypes": ["application/json"],
                "SupportedResponseMIMETypes": ["application/json"],
                "SupportedRealtimeInferenceInstanceTypes": ["ml.t2.medium", "ml.m5.large"],
            },
            "ModelMetrics": {"ModelQuality": {"Statistics": {
                "ContentType": "application/json",
                "S3Uri": output_of("EvaluateModel", "reportUri"),
            }}},
        },
    }

    check = {
        "Name": "CheckReleaseGate",
        "Type": "Condition",
        "Arguments": {
            "Conditions": [
                {
                    "Type": rule["comparison"],
                    "LeftValue": output_of("EvaluateModel", metric),
                    "RightValue": {"Get": f"Parameters.{parameter_name(metric)}"},
                }
                for metric, rule in gate.items()
            ],
            "IfSteps": [register],
            "ElseSteps": [{
                "Name": "RejectModel",
                "Type": "Fail",
                "Arguments": {
                    "ErrorMessage": "Release gate failed. The model was not registered. See evaluation.json.",
                },
            }],
        },
    }

    return {
        "Version": "2020-12-01",
        "Parameters": [
            {"Name": "TrainingProfile", "Type": "String", "DefaultValue": "release",
             "EnumValues": ["release", "degraded"]},
            *(
                {"Name": parameter_name(metric), "Type": "Float", "DefaultValue": rule["threshold"]}
                for metric, rule in gate.items()
            ),
        ],
        "Steps": [prepare, train, evaluate, check],
    }


def load_gate():
    return json.loads(GATE_FILE.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bucket", "dataset-key", "dataset-sha256", "step-function", "serving-image",
                 "package-group", "model-version", "git-commit"):
        parser.add_argument(f"--{name}", required=True)
    print(json.dumps(build(vars(parser.parse_args()), load_gate()), indent=2))


if __name__ == "__main__":
    main()
