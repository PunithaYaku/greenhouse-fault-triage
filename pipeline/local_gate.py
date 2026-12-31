"""Evaluate the pipeline's own condition step on a laptop.

Reads the generated pipeline definition instead of repeating the thresholds, so
a passing local test says something about the gate that runs in SageMaker.
"""

import re

COMPARISONS = {
    "GreaterThanOrEqualTo": lambda left, right: left >= right,
    "LessThanOrEqualTo": lambda left, right: left <= right,
}


def find_step(steps, name):
    return next(step for step in steps if step["Name"] == name)


def decide(definition, outputs, overrides=None):
    """Return (next step name, list of checks) for the outputs of EvaluateModel."""
    parameters = {item["Name"]: item["DefaultValue"] for item in definition["Parameters"]}
    parameters.update(overrides or {})
    gate = find_step(definition["Steps"], "CheckReleaseGate")["Arguments"]

    checks = []
    for condition in gate["Conditions"]:
        metric = re.fullmatch(
            r"Steps\.EvaluateModel\.OutputParameters\['(\w+)'\]", condition["LeftValue"]["Get"])[1]
        limit = parameters[condition["RightValue"]["Get"].removeprefix("Parameters.")]
        checks.append({
            "metric": metric,
            "actual": outputs[metric],
            "comparison": condition["Type"],
            "limit": limit,
            "passed": COMPARISONS[condition["Type"]](outputs[metric], limit),
        })
    branch = gate["IfSteps"] if all(check["passed"] for check in checks) else gate["ElseSteps"]
    return branch[0]["Name"], checks
