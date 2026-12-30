"""Build the SageMaker Pipelines definition for one model version.

    PrepareData -> TrainModel -> EvaluateModel -> CheckReleaseGate
                                                    |-- pass: RegisterModel (PendingManualApproval)
                                                    `-- fail: RejectModel   (execution fails, nothing registered)

Plain JSON instead of the SageMaker SDK keeps the file reviewable and lets the
local test read the exact gate that runs in the cloud. Emitting the native JSON
from Python is adapted from the workshop repository. The data step, the
three-part gate, the training profile and the lineage metadata are new here.
"""

import argparse
import json
from pathlib import Path

GATE_FILE = Path(__file__).resolve().parents[1] / "ml" / "release_gate.json"
METRICS = "multiclass_classification_metrics"
MAX_RUNTIME_SECONDS = 900


def parameter_name(metric):
    return "Gate" + "".join(part.capitalize() for part in metric.split("_"))


def execution_uri(bucket, prefix, *suffix):
    """s3://bucket/prefix/<execution id>/suffix, resolved when the pipeline runs."""
    values = [f"s3://{bucket}/{prefix}", {"Get": "Execution.PipelineExecutionId"}, *suffix]
    return {"Std:Join": {"On": "/", "Values": values}}


def processing_input(name, uri):
    return {
        "InputName": name,
        "S3Input": {
            "S3Uri": uri,
            "LocalPath": f"/opt/ml/processing/{name}",
            "S3DataType": "S3Prefix",
            "S3InputMode": "File",
            "S3DataDistributionType": "FullyReplicated",
        },
    }


def processing_output(name, uri):
    return {
        "OutputName": name,
        "S3Output": {
            "S3Uri": uri,
            "LocalPath": f"/opt/ml/processing/{name}",
            "S3UploadMode": "EndOfJob",
        },
    }


def processing_step(name, config, script, arguments, inputs, outputs, property_files=None):
    step = {
        "Name": name,
        "Type": "Processing",
        "Arguments": {
            "RoleArn": config["job_role"],
            "AppSpecification": {
                "ImageUri": config["training_image"],
                "ContainerEntrypoint": ["python", f"/opt/program/{script}"],
                "ContainerArguments": arguments,
            },
            "ProcessingInputs": inputs,
            "ProcessingOutputConfig": {"Outputs": outputs},
            "ProcessingResources": {
                "ClusterConfig": {
                    "InstanceCount": 1,
                    "InstanceType": config["processing_instance"],
                    "VolumeSizeInGB": 10,
                }
            },
            "NetworkConfig": {"EnableNetworkIsolation": True},
            "StoppingCondition": {"MaxRuntimeInSeconds": MAX_RUNTIME_SECONDS},
        },
    }
    if property_files:
        step["PropertyFiles"] = property_files
    return step


def output_of(step, name):
    return {"Get": f"Steps.{step}.ProcessingOutputConfig.Outputs['{name}'].S3Output.S3Uri"}


def build(config, gate):
    bucket = config["bucket"]
    model_uri = {"Get": "Steps.TrainModel.ModelArtifacts.S3ModelArtifacts"}

    prepare = processing_step(
        "PrepareData", config, "prepare.py",
        [
            "--input", "/opt/ml/processing/raw/greenhouse_faults.csv",
            "--train", "/opt/ml/processing/train/train.csv",
            "--holdout", "/opt/ml/processing/holdout/holdout.csv",
        ],
        [processing_input("raw", config["dataset_uri"])],
        [
            processing_output("train", execution_uri(bucket, "prepared", "train")),
            processing_output("holdout", execution_uri(bucket, "prepared", "holdout")),
        ],
    )

    train = {
        "Name": "TrainModel",
        "Type": "Training",
        "Arguments": {
            "RoleArn": config["job_role"],
            "AlgorithmSpecification": {
                "TrainingImage": config["training_image"],
                "TrainingInputMode": "File",
            },
            "InputDataConfig": [{
                "ChannelName": "train",
                "DataSource": {"S3DataSource": {
                    "S3DataType": "S3Prefix",
                    "S3Uri": output_of("PrepareData", "train"),
                    "S3DataDistributionType": "FullyReplicated",
                }},
            }],
            "OutputDataConfig": {"S3OutputPath": f"s3://{bucket}/models"},
            "ResourceConfig": {
                "InstanceCount": 1,
                "InstanceType": config["training_instance"],
                "VolumeSizeInGB": 10,
            },
            "StoppingCondition": {"MaxRuntimeInSeconds": MAX_RUNTIME_SECONDS},
            "Environment": {
                "MODEL_VERSION": config["model_version"],
                "TRAINING_PROFILE": {"Get": "Parameters.TrainingProfile"},
            },
            "EnableNetworkIsolation": True,
        },
    }

    evaluate = processing_step(
        "EvaluateModel", config, "evaluate.py",
        [
            "--model", "/opt/ml/processing/model/model.tar.gz",
            "--holdout", "/opt/ml/processing/holdout/holdout.csv",
            "--report", "/opt/ml/processing/evaluation/evaluation.json",
        ],
        [
            processing_input("model", model_uri),
            processing_input("holdout", output_of("PrepareData", "holdout")),
        ],
        [processing_output("evaluation", execution_uri(bucket, "evaluation"))],
        [{
            "PropertyFileName": "EvaluationReport",
            "OutputName": "evaluation",
            "FilePath": "evaluation.json",
        }],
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
                "Containers": [{"Image": config["serving_image"], "ModelDataUrl": model_uri}],
                "SupportedContentTypes": ["application/json"],
                "SupportedResponseMIMETypes": ["application/json"],
                "SupportedRealtimeInferenceInstanceTypes": ["ml.t2.medium", "ml.m5.large"],
            },
            "ModelMetrics": {"ModelQuality": {"Statistics": {
                "ContentType": "application/json",
                "S3Uri": execution_uri(bucket, "evaluation", "evaluation.json"),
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
                    "LeftValue": {"Std:JsonGet": {
                        "PropertyFile": {"Get": "Steps.EvaluateModel.PropertyFiles.EvaluationReport"},
                        "Path": f"{METRICS}.{metric}.value",
                    }},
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
    for name in (
        "bucket", "dataset-uri", "dataset-sha256", "training-image", "serving-image", "job-role",
        "package-group", "model-version", "git-commit", "training-instance", "processing-instance",
    ):
        parser.add_argument(f"--{name}", required=True)
    config = vars(parser.parse_args())
    print(json.dumps(build(config, load_gate()), indent=2))


if __name__ == "__main__":
    main()
