"""Human review of a registered model. Run it as yourself, for example in AWS CloudShell.

    python3 scripts/review_model.py                                 list versions
    python3 scripts/review_model.py 1                               show the evidence for version 1
    python3 scripts/review_model.py 1 approve "Recall 0.93 on unseen sites"
    python3 scripts/review_model.py 1 reject  "Too many false alarms"

The GitHub roles are explicitly denied this action, so a workflow can never
approve its own model.
"""

import argparse
import json
from pathlib import Path
import sys

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))

from common import PROJECT  # noqa: E402

METRICS = "multiclass_classification_metrics"


def show_all(client):
    print(f"{'version':<9}{'status':<24}{'build':<20}reviewer's reason")
    pages = client.get_paginator("list_model_packages").paginate(ModelPackageGroupName=PROJECT)
    for page in pages:
        for item in page["ModelPackageSummaryList"]:
            package = client.describe_model_package(ModelPackageName=item["ModelPackageArn"])
            build = package.get("CustomerMetadataProperties", {}).get("ModelVersion", "?")
            print(f"{item['ModelPackageVersion']:<9}{package['ModelApprovalStatus']:<24}{build:<20}"
                  f"{package.get('ApprovalDescription', '')}")


def show_one(session, package):
    uri = package["ModelMetrics"]["ModelQuality"]["Statistics"]["S3Uri"]
    bucket, key = uri.removeprefix("s3://").split("/", 1)
    evaluation = json.load(session.client("s3").get_object(Bucket=bucket, Key=key)["Body"])
    print(f"\nVersion {package['ModelPackageVersion']}  build {evaluation['modelVersion']}  "
          f"status {package['ModelApprovalStatus']}")
    print(f"Tested on {evaluation['holdoutRows']} windows from greenhouses it never saw in training\n")
    for name, metric in evaluation[METRICS].items():
        print(f"  {name:<18}{metric['value']:.3f}")
    print("\n  recall by fault")
    for name, row in evaluation["per_label"].items():
        print(f"    {name:<22}{row['recall']:.3f}   ({row['support']:.0f} windows)")
    for name in ("GitCommit", "DatasetSha256"):
        print(f"  {name}: {package['CustomerMetadataProperties'][name][:16]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("version", nargs="?", type=int)
    parser.add_argument("decision", nargs="?", choices=("approve", "reject"))
    parser.add_argument("reason", nargs="?")
    args = parser.parse_args()

    session = boto3.Session()
    client = session.client("sagemaker")
    if args.version is None:
        return show_all(client)
    account = session.client("sts").get_caller_identity()["Account"]
    arn = f"arn:aws:sagemaker:{session.region_name}:{account}:model-package/{PROJECT}/{args.version}"
    show_one(session, client.describe_model_package(ModelPackageName=arn))
    if args.decision:
        if not args.reason:
            parser.error("give a reason, it is stored with the decision")
        status = {"approve": "Approved", "reject": "Rejected"}[args.decision]
        client.update_model_package(
            ModelPackageArn=arn, ModelApprovalStatus=status, ApprovalDescription=args.reason)
        print(f"\nVersion {args.version} is now {status}: {args.reason}")


if __name__ == "__main__":
    main()
