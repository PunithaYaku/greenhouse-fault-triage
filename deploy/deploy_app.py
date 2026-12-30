"""Package and deploy the triage API, then check it from outside.

Run by .github/workflows/deploy-app.yml with the release role.
"""

import argparse
import hashlib
import io
import os
import subprocess
import zipfile

import boto3

from common import PROJECT, ROOT, load_event, post_json, stack_values, summary

STACK = f"{PROJECT}-app"


def build_package():
    """Zip the function with fixed timestamps, so the same code gives the same file."""
    files = sorted((ROOT / "app" / "triage").glob("*.py")) + [ROOT / "app" / "triage" / "prompt.txt"]
    members = [(f"triage/{path.name}", path) for path in files]
    members.append(("schema.py", ROOT / "ml" / "schema.py"))  # same contract as the model container
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, path in members:
            entry = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            entry.external_attr = 0o644 << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, path.read_bytes())
    return buffer.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-drills", choices=("true", "false"), default="false")
    parser.add_argument("--model-id", default=os.environ.get("BEDROCK_MODEL_ID") or "us.amazon.nova-2-lite-v1:0")
    parser.add_argument("--guardrail-revision", default="1")
    args = parser.parse_args()

    session = boto3.Session()
    account = session.client("sts").get_caller_identity()["Account"]
    bucket = f"{PROJECT}-{account}-{session.region_name}"
    package = build_package()
    key = f"app/{hashlib.sha256(package).hexdigest()[:20]}.zip"
    session.client("s3").put_object(Bucket=bucket, Key=key, Body=package)

    subprocess.run([
        "aws", "cloudformation", "deploy", "--stack-name", STACK,
        "--template-file", str(ROOT / "infra" / "triage-app.yaml"),
        "--role-arn", f"arn:aws:iam::{account}:role/{PROJECT}-cloudformation",
        "--no-fail-on-empty-changeset", "--parameter-overrides",
        f"Project={PROJECT}", f"CodeBucket={bucket}", f"CodeKey={key}", f"BedrockModelId={args.model_id}",
        f"AllowDrills={args.allow_drills}", f"GuardrailRevision={args.guardrail_revision}",
    ], check=True)

    outputs = stack_values(session.client("cloudformation"), STACK, "Outputs")
    url, event = outputs["TriageUrl"], load_event("pump-failure")
    anonymous, _ = post_json(url, event)
    if anonymous != 403:
        raise SystemExit(f"An unsigned request returned {anonymous} instead of 403.")
    for _ in range(3):
        code, ticket = post_json(url, event, session, "execute-api")
        if code == 200 and ticket["fault"]["type"] != "unclassified":
            break
    if code != 200:
        raise SystemExit(f"A signed request returned {code}: {ticket}")
    summary(
        f"## Triage API deployed\n\n| Check | Result |\n|---|---|\n"
        f"| Unsigned request | 403, refused |\n"
        f"| Signed request | 200, status {ticket['status']} |\n"
        f"| Fault and priority | {ticket['fault']['type']}, {ticket['fault']['priority']} |\n"
        f"| Handover note from | {ticket['handover']['source']} |\n"
        f"| Personal items masked | {sum(ticket['maskedItems'].values())} |\n"
        f"| Reason codes | {', '.join(ticket['reasons']) or 'none'} |\n"
        f"| Failure drills | {'enabled' if args.allow_drills == 'true' else 'off'} |")


if __name__ == "__main__":
    main()
