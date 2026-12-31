"""Publish the SageMaker pipeline, start it, and report what the gate decided.

Run by .github/workflows/model-pipeline.yml with the build role. That role can
train and register a model but cannot approve or deploy one.

Exit codes: 0 expected outcome, 3 the gate rejected the model, 1 anything else.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

import boto3

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "pipeline"), str(ROOT / "deploy")]

from common import PROJECT, summary  # noqa: E402
from definition import METRICS, build, load_gate  # noqa: E402

DATASET = ROOT / "data" / "greenhouse_faults.csv"
FINISHED = {"Succeeded", "Failed", "Stopped"}
STEP_FUNCTION = f"{PROJECT}-steps"


def publish_steps(client, image, role):
    """Put the new image behind the step function and return the ARN of that exact version."""
    try:
        version = client.update_function_code(FunctionName=STEP_FUNCTION, ImageUri=image, Publish=True)
        print(f"Updated function {STEP_FUNCTION}")
    except client.exceptions.ResourceNotFoundException:
        version = client.create_function(
            FunctionName=STEP_FUNCTION, PackageType="Image", Code={"ImageUri": image}, Role=role,
            Description="Runs the prepare, train and evaluate steps of the model pipeline",
            Timeout=300, MemorySize=2048, Publish=True)
        print(f"Created function {STEP_FUNCTION}")
    client.get_waiter("published_version_active").wait(
        FunctionName=STEP_FUNCTION, Qualifier=version["Version"])
    return version["FunctionArn"]


def upsert(sagemaker, name, definition, role):
    body = json.dumps(definition)
    try:
        sagemaker.update_pipeline(PipelineName=name, PipelineDefinition=body, RoleArn=role)
        print(f"Updated pipeline {name}")
    except sagemaker.exceptions.ResourceNotFound:
        sagemaker.create_pipeline(
            PipelineName=name, PipelineDefinition=body, RoleArn=role,
            PipelineDescription="Prepare, train, evaluate and register the greenhouse fault classifier")
        print(f"Created pipeline {name}")


def wait(sagemaker, execution_arn, poll_seconds=5):
    """Follow the execution and print each step change once."""
    seen = {}
    while True:
        status = sagemaker.describe_pipeline_execution(PipelineExecutionArn=execution_arn)
        steps = sagemaker.list_pipeline_execution_steps(
            PipelineExecutionArn=execution_arn, SortOrder="Ascending")["PipelineExecutionSteps"]
        for step in steps:
            if seen.get(step["StepName"]) != step["StepStatus"]:
                seen[step["StepName"]] = step["StepStatus"]
                print(f"  {time.strftime('%H:%M:%S')}  {step['StepName']:<17} {step['StepStatus']}", flush=True)
        if status["PipelineExecutionStatus"] in FINISHED:
            return status, {step["StepName"]: step for step in steps}
        time.sleep(poll_seconds)


def report(s3, bucket, execution_id, gate):
    """Markdown table of the release criteria, read from the evaluation report."""
    key = f"evaluation/{execution_id}/evaluation.json"
    metrics = json.load(s3.get_object(Bucket=bucket, Key=key)["Body"])[METRICS]
    lines = ["| Release criterion | Result | Limit | |", "|---|---|---|---|"]
    for name, rule in gate.items():
        value, at_least = metrics[name]["value"], rule["comparison"].startswith("Greater")
        passed = value >= rule["threshold"] if at_least else value <= rule["threshold"]
        lines.append(f"| `{name}` | {value:.3f} | {'≥' if at_least else '≤'} {rule['threshold']:.2f} "
                     f"| {'pass' if passed else '**fail**'} |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps-image", required=True)
    parser.add_argument("--serving-image", required=True)
    parser.add_argument("--model-version", required=True)
    parser.add_argument("--git-commit", required=True)
    parser.add_argument("--profile", choices=("release", "degraded"), default="release")
    args = parser.parse_args()

    session = boto3.Session()
    sagemaker, s3 = session.client("sagemaker"), session.client("s3")
    account = session.client("sts").get_caller_identity()["Account"]
    bucket = f"{PROJECT}-{account}-{session.region_name}"
    gate = load_gate()

    digest = hashlib.sha256(DATASET.read_bytes()).hexdigest()
    dataset_key = f"raw/{digest[:16]}/{DATASET.name}"
    s3.upload_file(str(DATASET), bucket, dataset_key)

    definition = build({
        "bucket": bucket,
        "dataset_key": dataset_key,
        "dataset_sha256": digest,
        "step_function": publish_steps(
            session.client("lambda"), args.steps_image, f"arn:aws:iam::{account}:role/{PROJECT}-steps"),
        "serving_image": args.serving_image,
        "package_group": PROJECT,
        "model_version": args.model_version,
        "git_commit": args.git_commit,
    }, gate)
    s3.put_object(Bucket=bucket, Key=f"pipelines/{args.model_version}.json",
                  Body=json.dumps(definition, indent=2).encode(), ContentType="application/json")
    upsert(sagemaker, PROJECT, definition, f"arn:aws:iam::{account}:role/{PROJECT}-pipeline")

    execution = sagemaker.start_pipeline_execution(
        PipelineName=PROJECT,
        PipelineExecutionDescription=f"{args.model_version} ({args.profile})",
        PipelineParameters=[{"Name": "TrainingProfile", "Value": args.profile}],
    )["PipelineExecutionArn"]
    execution_id = execution.rsplit("/", 1)[1]
    print(f"Started execution {execution_id} for {args.model_version} ({args.profile})")

    status, steps = wait(sagemaker, execution)
    registered = steps.get("RegisterModel", {}).get("StepStatus") == "Succeeded"
    rejected = "RejectModel" in steps
    if not registered and not rejected:
        for step in steps.values():
            if step["StepStatus"] == "Failed":
                print(f"{step['StepName']} failed: {step.get('FailureReason', 'no reason given')}")
        raise SystemExit(f"Pipeline ended as {status['PipelineExecutionStatus']} before the release gate.")

    table = report(s3, bucket, execution_id, gate)
    if registered:
        arn = steps["RegisterModel"]["Metadata"]["RegisterModel"]["Arn"]
        package = sagemaker.describe_model_package(ModelPackageName=arn)
        summary(f"## Model registered\n\n{table}\n\n"
                f"Registry version **{package['ModelPackageVersion']}** · build `{args.model_version}` · "
                f"status **{package['ModelApprovalStatus']}** · execution `{execution_id}`\n\n"
                "A person has to approve it before it can be deployed.")
        if args.profile == "degraded":
            raise SystemExit("The degraded model passed the gate. The gate is too weak.")
        return
    summary(f"## Model rejected by the release gate\n\n{table}\n\n"
            f"Nothing was registered · build `{args.model_version}` · execution `{execution_id}`")
    if args.profile == "release":
        raise SystemExit(3)
    print("Expected result: the degraded model was stopped.")


if __name__ == "__main__":
    main()
