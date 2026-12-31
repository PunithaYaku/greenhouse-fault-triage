"""Run the whole model pipeline on a laptop, with no cloud account.

    python pipeline/run_local.py --profile release     # passes the gate
    python pipeline/run_local.py --profile degraded    # is rejected

Uses the same prepare, train and evaluate scripts and the same gate definition
as the SageMaker pipeline. Exit code 0 means registered, 3 means rejected.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "pipeline"), str(ROOT / "ml")]

from definition import build, load_gate  # noqa: E402
from local_gate import decide  # noqa: E402
from steps import gate_outputs, pack  # noqa: E402

LOCAL_CONFIG = {
    "bucket": "local-bucket",
    "dataset_key": "raw/greenhouse_faults.csv",
    "dataset_sha256": "local",
    "step_function": "arn:aws:lambda:local:000000000000:function:local:1",
    "serving_image": "local/serving@sha256:0",
    "package_group": "local",
    "git_commit": "local",
}


def step(name, *command, **environment):
    print(f"\n== {name}", flush=True)
    subprocess.run(
        [sys.executable, *map(str, command)], check=True, cwd=ROOT,
        env={**os.environ, **environment}, stdout=subprocess.DEVNULL,
    )


def run(profile, workdir, version):
    workdir.mkdir(parents=True, exist_ok=True)
    train, holdout = workdir / "train.csv", workdir / "holdout.csv"
    model_dir, archive = workdir / "model", workdir / "model.tar.gz"
    report = workdir / "evaluation.json"

    step("PrepareData", "ml/prepare.py", "--input", "data/greenhouse_faults.csv",
         "--train", train, "--holdout", holdout)
    step("TrainModel", "ml/train.py", TRAIN_DATA=str(train), MODEL_DIR=str(model_dir),
         MODEL_VERSION=version, TRAINING_PROFILE=profile)
    pack(model_dir, archive)
    step("EvaluateModel", "ml/evaluate.py", "--model", archive, "--holdout", holdout, "--report", report)

    definition = build({**LOCAL_CONFIG, "model_version": version}, load_gate())
    return decide(definition, gate_outputs(json.loads(report.read_text(encoding="utf-8"))))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--profile", choices=("release", "degraded"), default="release")
    parser.add_argument("--workdir", type=Path, default=ROOT / "local-run")
    args = parser.parse_args()

    outcome, checks = run(args.profile, args.workdir / args.profile, f"local-{args.profile}")
    print("\n== CheckReleaseGate")
    for check in checks:
        sign = ">=" if check["comparison"].startswith("Greater") else "<="
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"  {mark}  {check['metric']:<17} {check['actual']:.3f}  (needs {sign} {check['limit']:.2f})")
    print(f"\nNext step: {outcome}")
    if outcome != "RegisterModel":
        print("The model was NOT registered.")
        raise SystemExit(3)
    print("The model would be registered as PendingManualApproval.")


if __name__ == "__main__":
    main()
