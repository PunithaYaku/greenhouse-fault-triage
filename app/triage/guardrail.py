"""Screen text with the Bedrock guardrail, separately from the model call.

Calling ApplyGuardrail ourselves, before Converse, matters for two reasons:
- The model and any invocation log only ever receive the masked text. Bedrock
  logs keep the original prompt when a guardrail masks it during Converse.
- The final note is screened with the same policy, wherever it came from.

Raw assessments contain the matched personal data, so they are never logged or
returned. Only policy names and counts leave this module.
"""

from collections import Counter
from dataclasses import dataclass, field

from botocore.exceptions import BotoCoreError, ClientError

# Assessment section -> (list inside it, field that names the rule)
SECTIONS = {
    "topicPolicy": (("topics", "name"),),
    "contentPolicy": (("filters", "type"),),
    "wordPolicy": (("customWords", None), ("managedWordLists", None)),
    "sensitiveInformationPolicy": (("piiEntities", "type"), ("regexes", "name")),
}


class GuardrailUnavailable(Exception):
    """The guardrail could not be reached, so the text cannot be trusted."""


@dataclass
class Screening:
    text: str
    blocked_by: list = field(default_factory=list)
    masked: Counter = field(default_factory=Counter)


def screen(client, guardrail_id, guardrail_version, source, text):
    """source is INPUT for the grower's note and OUTPUT for the finished note."""
    try:
        response = client.apply_guardrail(
            guardrailIdentifier=guardrail_id,
            guardrailVersion=guardrail_version,
            source=source,
            content=[{"text": {"text": text}}],
        )
        action = response["action"]
    except (BotoCoreError, ClientError, KeyError) as error:
        raise GuardrailUnavailable(type(error).__name__) from error

    if action == "NONE":
        return Screening(text)

    blocked, masked = [], Counter()
    for assessment in response.get("assessments", []):
        for section, lists in SECTIONS.items():
            for list_name, name_field in lists:
                for item in assessment.get(section, {}).get(list_name, []):
                    rule = item.get(name_field, "") if name_field else list_name
                    if item.get("action") == "BLOCKED":
                        blocked.append(f"{section}:{rule}")
                    elif item.get("action") == "ANONYMIZED":
                        masked[rule] += 1

    outputs = response.get("outputs") or []
    if blocked or not masked or not outputs:
        # An intervention we cannot explain counts as a block.
        return Screening("", blocked or ["unexplained"], masked)
    return Screening(outputs[0]["text"], [], masked)
