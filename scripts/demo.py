"""Demo client. Run it in AWS CloudShell, which already holds your AWS sign-in.

    python3 scripts/demo.py model               unsigned call refused, signed call answered
    python3 scripts/demo.py triage              full workflow with personal data in the note
    python3 scripts/demo.py unsafe-note         the grower asks for something dangerous
    python3 scripts/demo.py unsafe-output       the model's reply is dangerous
    python3 scripts/demo.py invented-output     the model's reply contains made-up numbers
    python3 scripts/demo.py fm-timeout          Bedrock does not answer in time
    python3 scripts/demo.py guardrail-outage    masking cannot be confirmed
    python3 scripts/demo.py classifier-outage   the SageMaker endpoint is unavailable
    python3 scripts/demo.py all
"""

import argparse
from pathlib import Path
import sys

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))

from common import PROJECT, endpoint_url, load_event, post_json, stack_values  # noqa: E402

COLOURS = {"green": 32, "yellow": 33, "red": 31, "blue": 36, "bold": 1}
DRILLS = {
    "unsafe-output": "Drill: the model's text is replaced by an unsafe instruction. The checks are real.",
    "invented-output": "Drill: the model's text is replaced by one with made-up numbers. The checks are real.",
    "fm-timeout": "Drill: Bedrock is called with a time limit it cannot meet.",
    "guardrail-outage": "Drill: the guardrail is called with a time limit it cannot meet.",
    "classifier-outage": "Drill: the SageMaker endpoint name is wrong, as if it were down.",
}


def paint(text, colour):
    return f"\033[{COLOURS[colour]}m{text}\033[0m" if sys.stdout.isatty() else str(text)


def title(text):
    print(f"\n{paint('=' * 78, 'blue')}\n{paint(text, 'bold')}\n{paint('=' * 78, 'blue')}")


def show_model(session):
    url = endpoint_url(session.region_name)
    body = {"readings": load_event("pump-failure")["readings"]}
    title("SageMaker endpoint without a signature")
    code, answer = post_json(url, body)
    print(f"HTTP {paint(code, 'red')}  {answer.get('message') or answer.get('Message')}")
    title("The same request signed with my AWS identity")
    code, answer = post_json(url, body, session, "sagemaker", timeout=65)
    print(f"HTTP {paint(code, 'green' if code == 200 else 'red')}")
    for name, value in answer.items():
        print(f"  {name:<20} {value}")


def show_ticket(ticket):
    fault, handover = ticket["fault"], ticket["handover"]
    colour = "green" if ticket["status"] == "READY" else "yellow"
    print(f"Ticket     {ticket['ticketId']}   status {paint(ticket['status'], colour)}   saved {ticket['stored']}")
    print(f"Fault      {paint(fault['type'], 'bold')}  confidence {fault['confidence']:.2f}  "
          f"(registry version {ticket['model']['packageVersion']})")
    print(f"Goes to    {fault['team']}, priority {paint(fault['priority'], 'bold')}")
    if ticket["reasons"]:
        print(f"Reasons    {paint(', '.join(ticket['reasons']), 'yellow')}")
    if ticket["maskedNote"]:
        print(f"Masked     {ticket['maskedItems']}")
        print(f"Model saw  {ticket['maskedNote']}")
    print(f"\nHandover note, written by: {paint(handover['source'], 'bold')}\n  {handover['summary']}")
    for heading, lines in (("Evidence", handover["evidence"]), ("First checks", handover["firstChecks"])):
        print(f"  {heading}")
        for line in lines:
            print(f"    - {line}")


def show_triage(session, url, scenario):
    event = load_event("unsafe-note" if scenario == "unsafe-note" else "pump-failure")
    title(DRILLS.get(scenario) or {"triage": "Pump fault with personal details in the grower's note",
                                  "unsafe-note": "The grower's note asks for something dangerous"}[scenario])
    if scenario in DRILLS:
        event["drill"] = scenario.replace("fm-", "fm_").replace("-", "_")
    else:
        print(f"Grower's note as sent:\n  {event['growerNote']}\n")
    code, ticket = post_json(url, event, session, "execute-api")
    if code != 200:
        raise SystemExit(f"HTTP {code}: {ticket}")
    show_ticket(ticket)


def main():
    scenarios = ("model", "triage", "unsafe-note", *DRILLS)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("scenario", choices=(*scenarios, "all"))
    args = parser.parse_args()

    session = boto3.Session()
    chosen = scenarios if args.scenario == "all" else (args.scenario,)
    url = None
    for scenario in chosen:
        if scenario == "model":
            show_model(session)
            continue
        url = url or stack_values(session.client("cloudformation"), f"{PROJECT}-app", "Outputs")["TriageUrl"]
        show_triage(session, url, scenario)


if __name__ == "__main__":
    main()
