"""Call the deployed SageMaker model and check what comes back."""

import json

from botocore.exceptions import BotoCoreError, ClientError

from schema import LABELS


class ClassifierUnavailable(Exception):
    """The endpoint failed, timed out or returned something unusable."""


def classify(client, endpoint_name, readings):
    # boto3 signs this request with the Lambda role (SigV4). Unsigned calls get 403.
    try:
        response = client.invoke_endpoint(
            EndpointName=endpoint_name,
            ContentType="application/json",
            Accept="application/json",
            Body=json.dumps({"readings": readings}),
        )
        result = json.loads(response["Body"].read())
        valid = (
            result["faultType"] in LABELS
            and 0 <= result["confidence"] <= 1
            and bool(result["modelVersion"])
        )
    except (BotoCoreError, ClientError, ValueError, KeyError, TypeError) as error:
        raise ClassifierUnavailable(type(error).__name__) from error
    if not valid:
        raise ClassifierUnavailable("InvalidPrediction")
    return result
