"""Compare foundation models on the real prompt and the real reply checks.

    python3 scripts/compare_models.py                       a default shortlist
    python3 scripts/compare_models.py google.gemma-3-12b-it any other Bedrock model ID

Sends 20 synthetic faults, four of each type, to each model. A reply counts only
if it passes app/triage/validation.py at the first attempt. Costs a few cents.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from pathlib import Path
import statistics
import sys
import time

import boto3

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "ml")]

from schema import FEATURES, LABELS  # noqa: E402
from triage import validation, writer  # noqa: E402

SHORTLIST = (
    "google.gemma-3-12b-it",
    "google.gemma-3-27b-it",
    "mistral.ministral-3-8b-instruct",
    "mistral.ministral-3-14b-instruct",
    "mistral.mistral-large-3-675b-instruct",
    "qwen.qwen3-32b",
)
CASES_PER_FAULT = 4


def cases():
    with (ROOT / "data" / "greenhouse_faults.csv").open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    for label in LABELS:
        if label != "normal":
            for row in [row for row in rows if row["fault_type"] == label][:CASES_PER_FAULT]:
                yield label, {name: float(row[name]) for name in FEATURES}


def attempt(client, model, fault, readings):
    started = time.monotonic()
    try:
        reply = writer.write_note(client, model, writer.build_message(fault, readings, ""), lambda: 99)
        validation.validate(reply, fault, readings)
        result = "passed"
    except validation.NoteRejected as error:
        result = error.code
    except writer.WriterUnavailable as error:
        result = str(error)
    return result, time.monotonic() - started


def main():
    client = writer.BedrockChat(boto3.Session(), timeout=20, attempts=1)
    selected = list(cases())
    print(f"{'model':<40}{'passed':<10}{'median s':<10}{'slowest s':<11}problems")
    for model in sys.argv[1:] or SHORTLIST:
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda case: attempt(client, model, *case), selected))
        codes = Counter(code for code, _ in results if code != "passed")
        times = [seconds for _, seconds in results]
        print(f"{model:<40}{sum(code == 'passed' for code, _ in results)}/{len(results):<7}"
              f"{statistics.median(times):<10.1f}{max(times):<11.1f}{dict(codes) or 'none'}", flush=True)


if __name__ == "__main__":
    main()
