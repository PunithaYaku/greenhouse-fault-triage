"""Evaluate the pipeline's own condition step on a laptop.

Reads the generated pipeline definition instead of repeating the thresholds, so
a passing local test says something about the gate that runs in SageMaker.
"""

COMPARISONS = {
    "GreaterThanOrEqualTo": lambda left, right: left >= right,
    "LessThanOrEqualTo": lambda left, right: left <= right,
}


def find_step(steps, name):
    return next(step for step in steps if step["Name"] == name)


def lookup(document, path):
    for key in path.split("."):
        document = document[key]
    return document


def decide(definition, evaluation, overrides=None):
    """Return (next step name, list of checks) for an evaluation report."""
    parameters = {item["Name"]: item["DefaultValue"] for item in definition["Parameters"]}
    parameters.update(overrides or {})
    gate = find_step(definition["Steps"], "CheckReleaseGate")["Arguments"]

    checks = []
    for condition in gate["Conditions"]:
        path = condition["LeftValue"]["Std:JsonGet"]["Path"]
        actual = lookup(evaluation, path)
        limit = parameters[condition["RightValue"]["Get"].removeprefix("Parameters.")]
        checks.append({
            "metric": path.split(".")[1],
            "actual": actual,
            "comparison": condition["Type"],
            "limit": limit,
            "passed": COMPARISONS[condition["Type"]](actual, limit),
        })
    branch = gate["IfSteps"] if all(check["passed"] for check in checks) else gate["ElseSteps"]
    return branch[0]["Name"], checks
