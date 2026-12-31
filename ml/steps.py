"""Run one pipeline step inside AWS Lambda.

SageMaker Pipelines decides the order, passes outputs along, applies the release
gate and registers the model. Each step is one short call of this function: the
dataset has 3,000 rows and trains in seconds, while a dedicated SageMaker
instance takes minutes to start and new AWS accounts often have none to start.

The function only moves files between S3 and the same prepare, train and
evaluate scripts that the local test runs.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

PROGRAM = Path(__file__).resolve().parent
GATE_METRICS = ("critical_recall", "macro_f1", "false_alarm_rate")


def run_script(name, *arguments, **environment):
    result = subprocess.run(
        [sys.executable, str(PROGRAM / name), *map(str, arguments)],
        env={**os.environ, **environment}, capture_output=True, text=True, check=False)
    print(result.stdout)
    if result.returncode:
        raise RuntimeError(f"{name} failed: {result.stderr.strip()[-600:]}")


def pack(model_dir, archive):
    """The layout SageMaker expects: model.tar.gz with the files at the top level."""
    with tarfile.open(archive, "w:gz") as target:
        for name in ("model.joblib", "metadata.json"):
            target.add(Path(model_dir) / name, arcname=name)


def gate_outputs(evaluation):
    """The three numbers that the pipeline's condition step compares with the limits."""
    metrics = evaluation["multiclass_classification_metrics"]
    return {name: metrics[name]["value"] for name in GATE_METRICS}


def prepare(s3, event, work):
    bucket, folder = event["bucket"], f"prepared/{event['executionId']}"
    s3.download_file(bucket, event["datasetKey"], str(work / "raw.csv"))
    run_script("prepare.py", "--input", work / "raw.csv",
               "--train", work / "train.csv", "--holdout", work / "holdout.csv")
    for name in ("train", "holdout"):
        s3.upload_file(str(work / f"{name}.csv"), bucket, f"{folder}/{name}.csv")
    return {"trainKey": f"{folder}/train.csv", "holdoutKey": f"{folder}/holdout.csv"}


def train(s3, event, work):
    bucket, key = event["bucket"], f"models/{event['executionId']}/model.tar.gz"
    s3.download_file(bucket, event["trainKey"], str(work / "train.csv"))
    run_script("train.py", TRAIN_DATA=str(work / "train.csv"), MODEL_DIR=str(work / "model"),
               MODEL_VERSION=event["modelVersion"], TRAINING_PROFILE=event["trainingProfile"])
    pack(work / "model", work / "model.tar.gz")
    s3.upload_file(str(work / "model.tar.gz"), bucket, key)
    return {"modelKey": key, "modelUri": f"s3://{bucket}/{key}"}


def evaluate(s3, event, work):
    bucket, key = event["bucket"], f"evaluation/{event['executionId']}/evaluation.json"
    s3.download_file(bucket, event["modelKey"], str(work / "model.tar.gz"))
    s3.download_file(bucket, event["holdoutKey"], str(work / "holdout.csv"))
    report = work / "evaluation.json"
    run_script("evaluate.py", "--model", work / "model.tar.gz",
               "--holdout", work / "holdout.csv", "--report", report)
    s3.upload_file(str(report), bucket, key)
    return {**gate_outputs(json.loads(report.read_text(encoding="utf-8"))),
            "reportUri": f"s3://{bucket}/{key}"}


STEPS = {"prepare": prepare, "train": train, "evaluate": evaluate}


def handler(event, context, s3=None):
    if s3 is None:
        import boto3  # only present in the image that runs in Lambda
        s3 = boto3.client("s3")
    with tempfile.TemporaryDirectory() as work:
        outputs = STEPS[event["step"]](s3, event, Path(work))
    print(json.dumps({"step": event["step"], "outputs": outputs}))
    return outputs
