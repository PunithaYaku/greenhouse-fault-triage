"""Helpers shared by the deployment and demo scripts."""

import json
import os
from pathlib import Path
import subprocess
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

ROOT = Path(__file__).resolve().parents[1]
PROJECT = os.environ.get("PROJECT", "greenhouse-triage")


def load_event(name):
    return json.loads((ROOT / "events" / f"{name}.json").read_text(encoding="utf-8"))


def stack_values(cloudformation, name, kind):
    """Outputs or Parameters of a stack as a dict, or {} if the stack does not exist."""
    try:
        stack = cloudformation.describe_stacks(StackName=name)["Stacks"][0]
    except cloudformation.exceptions.ClientError as error:
        if "does not exist" in str(error):
            return {}
        raise
    key = kind.removesuffix("s")
    return {item[f"{key}Key"]: item.get(f"{key}Value", "") for item in stack.get(kind, [])}


def deploy_stack(session, stack, template, parameters):
    """Create or update a stack through the CloudFormation role, and explain a failure."""
    account = session.client("sts").get_caller_identity()["Account"]
    result = subprocess.run([
        "aws", "cloudformation", "deploy", "--stack-name", stack,
        "--template-file", str(ROOT / "infra" / template),
        "--role-arn", f"arn:aws:iam::{account}:role/{PROJECT}-cloudformation",
        "--no-fail-on-empty-changeset",
        "--parameter-overrides", f"Project={PROJECT}", *(f"{key}={value}" for key, value in parameters.items()),
    ], check=False)
    if result.returncode:
        events = session.client("cloudformation").describe_stack_events(StackName=stack)["StackEvents"]
        for event in events[:60]:
            reason = event.get("ResourceStatusReason", "")
            if event["ResourceStatus"].endswith("FAILED") and "cancelled" not in reason:
                print(f"{event['LogicalResourceId']}: {reason}")
        raise SystemExit(f"Stack {stack} could not be deployed.")


def post_json(url, body, session=None, service=None, timeout=35):
    """POST JSON. With a session the request is signed (SigV4), without one it is anonymous."""
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if session:
        request = AWSRequest("POST", url, data=data, headers=headers)
        credentials = session.get_credentials().get_frozen_credentials()
        SigV4Auth(credentials, service, session.region_name).add_auth(request)
        headers = dict(request.headers)
    try:
        with urlopen(Request(url, data, headers), timeout=timeout) as reply:
            return reply.status, json.load(reply)
    except HTTPError as error:
        text = error.read().decode(errors="replace")
        try:
            return error.code, json.loads(text)
        except ValueError:
            return error.code, {"message": text[:200]}


def endpoint_url(region, project=PROJECT):
    return f"https://runtime.sagemaker.{region}.amazonaws.com/endpoints/{project}/invocations"


def summary(markdown):
    """Print, and add to the GitHub Actions run page when there is one."""
    print(markdown)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as target:
            target.write(markdown + "\n")
