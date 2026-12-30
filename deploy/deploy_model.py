"""Deploy one approved model version, prove it is live, and undo it if it is not.

    python deploy/deploy_model.py latest      newest approved version
    python deploy/deploy_model.py 3           a specific approved version
    python deploy/deploy_model.py previous    roll back to the approved version before the live one

Run by .github/workflows/deploy-model.yml with the release role. That role can
deploy approved versions but cannot train or approve one. The approval check and
the version check against a live response follow the workshop repository.
"""

import argparse
import subprocess
import sys

import boto3

from common import PROJECT, ROOT, endpoint_url, load_event, post_json, stack_values, summary

STACK = f"{PROJECT}-endpoint"


class Blocked(Exception):
    """The requested version must not be deployed."""


class VerificationFailed(Exception):
    """The endpoint does not serve what we just deployed."""


def approved_versions(sagemaker):
    pages = sagemaker.get_paginator("list_model_packages").paginate(
        ModelPackageGroupName=PROJECT, ModelApprovalStatus="Approved")
    return sorted((item["ModelPackageVersion"] for page in pages
                   for item in page["ModelPackageSummaryList"]), reverse=True)


def choose(wanted, live, approved):
    """Turn latest, previous or a number into a version number."""
    if wanted == "latest":
        candidates = approved
    elif wanted == "previous":
        if live is None:
            raise Blocked("nothing is deployed yet, so there is nothing to roll back")
        candidates = [version for version in approved if version < live]
    elif wanted.isdigit() and int(wanted) > 0:
        return int(wanted)
    else:
        raise Blocked(f"{wanted!r} is not a version number, latest or previous")
    if not candidates:
        raise Blocked(f"there is no approved version to use for {wanted!r}")
    return candidates[0]


def check_package(package, account, region):
    """Only an approved, complete package built by our own pipeline may go live."""
    approval, status = package["ModelApprovalStatus"], package["ModelPackageStatus"]
    if approval != "Approved" or status != "Completed":
        raise Blocked(f"version {package['ModelPackageVersion']} is {approval} / {status}, not Approved / Completed")
    container = package["InferenceSpecification"]["Containers"][0]
    if not container["Image"].startswith(f"{account}.dkr.ecr.{region}.amazonaws.com/{PROJECT}@sha256:"):
        raise Blocked("the serving image is not a pinned image from this project")
    if not container["ModelDataUrl"].startswith(f"s3://{PROJECT}-{account}-{region}/models/"):
        raise Blocked("the model archive is not from this project's bucket")
    return {
        "ModelPackageVersion": str(package["ModelPackageVersion"]),
        "ModelVersion": package["CustomerMetadataProperties"]["ModelVersion"],
        "ImageUri": container["Image"],
        "ModelDataUrl": container["ModelDataUrl"],
    }


def deploy(parameters, account):
    print(f"Deploying registry version {parameters['ModelPackageVersion']} ({parameters['ModelVersion']})", flush=True)
    subprocess.run([
        "aws", "cloudformation", "deploy", "--stack-name", STACK,
        "--template-file", str(ROOT / "infra" / "endpoint.yaml"),
        "--role-arn", f"arn:aws:iam::{account}:role/{PROJECT}-cloudformation",
        "--no-fail-on-empty-changeset",
        "--parameter-overrides", f"Project={PROJECT}", *(f"{key}={value}" for key, value in parameters.items()),
    ], check=True)


def verify(session, parameters):
    """Ask the live endpoint which version it is, and confirm anonymous calls fail."""
    status = session.client("sagemaker").describe_endpoint(EndpointName=PROJECT)["EndpointStatus"]
    if status != "InService":
        raise VerificationFailed(f"endpoint status is {status}")
    url, body = endpoint_url(session.region_name), {"readings": load_event("pump-failure")["readings"]}

    code, _ = post_json(url, body)
    if code != 403:
        raise VerificationFailed(f"an unsigned request returned {code} instead of 403")
    for _ in range(3):  # the first call may time out while a serverless container starts
        code, answer = post_json(url, body, session, "sagemaker", timeout=65)
        if code == 200:
            break
    if code != 200:
        raise VerificationFailed(f"a signed request returned {code}: {answer}")
    live = (answer["modelPackageVersion"], answer["modelVersion"])
    expected = (parameters["ModelPackageVersion"], parameters["ModelVersion"])
    if live != expected:
        raise VerificationFailed(f"endpoint answered as {live}, expected {expected}")
    if answer["faultType"] != "pump_failure":
        raise VerificationFailed(f"the pump failure sample was classified as {answer['faultType']}")
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("version", help="a version number, latest or previous")
    args = parser.parse_args()

    session = boto3.Session()
    sagemaker, region = session.client("sagemaker"), session.region_name
    account = session.client("sts").get_caller_identity()["Account"]
    before = stack_values(session.client("cloudformation"), STACK, "Parameters")
    live = int(before["ModelPackageVersion"]) if before else None

    try:
        version = choose(args.version, live, approved_versions(sagemaker))
        arn = f"arn:aws:sagemaker:{region}:{account}:model-package/{PROJECT}/{version}"
        parameters = check_package(sagemaker.describe_model_package(ModelPackageName=arn), account, region)
    except Blocked as reason:
        summary(f"## Deployment blocked\n\n{reason}\n\nThe live endpoint was not touched.")
        raise SystemExit(3)

    deploy(parameters, account)
    try:
        answer = verify(session, parameters)
    except VerificationFailed as reason:
        summary(f"## Verification failed\n\n{reason}")
        if before and before["ModelPackageVersion"] != parameters["ModelPackageVersion"]:
            names = ("ModelPackageVersion", "ModelVersion", "ImageUri", "ModelDataUrl")
            restored = {name: before[name] for name in names}
            deploy(restored, account)
            verify(session, restored)
            summary(f"Restored registry version **{restored['ModelPackageVersion']}** and checked that it answers.")
        raise SystemExit(1)

    summary(
        f"## Registry version {version} is live\n\n"
        f"| Check | Result |\n|---|---|\n"
        f"| Registry status | Approved |\n"
        f"| Replaced version | {live or 'none'} |\n"
        f"| Endpoint status | InService |\n"
        f"| Unsigned request | 403, refused |\n"
        f"| Signed request | 200, `{answer['faultType']}` at {answer['confidence']:.2f} |\n"
        f"| Version in the live response | {answer['modelPackageVersion']} · `{answer['modelVersion']}` |")


if __name__ == "__main__":
    sys.exit(main())
