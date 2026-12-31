"""AWS Lambda entry point behind an IAM-authenticated API Gateway route."""

import base64
import json
import os

import boto3
from botocore.config import Config

from .service import BadRequest, TriageService
from .writer import BedrockChat

_service = None


def client(name, read_timeout, attempts=2):
    """Short timeouts and at most one retry, so a slow dependency cannot hang a ticket."""
    return boto3.client(name, config=Config(
        connect_timeout=2,
        read_timeout=read_timeout,
        retries={"total_max_attempts": attempts, "mode": "standard"},
    ))


def build_service():
    settings = {
        "endpoint_name": os.environ["ENDPOINT_NAME"],
        "model_id": os.environ["BEDROCK_MODEL_ID"],
        "guardrail_id": os.environ["GUARDRAIL_ID"],
        "guardrail_version": os.environ["GUARDRAIL_VERSION"],
        "allow_drills": os.environ.get("ALLOW_DRILLS", "false") == "true",
    }
    clients = {
        # A serverless endpoint may need a few seconds to wake up.
        "sagemaker": client("sagemaker-runtime", read_timeout=15, attempts=1),
        "guardrail": client("bedrock-runtime", read_timeout=4),
        "bedrock": BedrockChat(boto3.Session()),
    }
    if settings["allow_drills"]:
        # Real calls that cannot finish in time, so the drills raise real timeouts.
        clients["bedrock_timeout"] = BedrockChat(boto3.Session(), timeout=0.02)
        clients["guardrail_outage"] = client("bedrock-runtime", read_timeout=0.005)
    table = boto3.resource("dynamodb", config=Config(
        connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 2, "mode": "standard"},
    )).Table(os.environ["TICKETS_TABLE"])
    return TriageService(settings, clients, table)


def reply(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body),
    }


def lambda_handler(event, context):
    global _service
    if _service is None:
        _service = build_service()
    try:
        raw = event.get("body") or ""
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw)
        body = json.loads(raw)
    except ValueError:
        return reply(400, {"error": "body must be valid JSON"})
    try:
        ticket = _service.handle(body, lambda: context.get_remaining_time_in_millis() / 1000)
    except BadRequest as error:
        return reply(400, {"error": str(error)})
    return reply(200, ticket)
