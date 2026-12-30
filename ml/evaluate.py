"""Pipeline step 3: score the packaged model on greenhouses it has never seen.

Writes evaluation.json. The pipeline's condition step reads the three release
metrics from that file, so this script reports numbers and does not decide the
outcome. SageMaker Studio also shows the multiclass_classification_metrics block
on the registered model version.

The idea of evaluating the packaged archive (not the in-memory model) comes from
the workshop repository. The metrics and holdout are specific to this project.
"""

import argparse
import json
from pathlib import Path
import tarfile

import joblib
from sklearn.metrics import classification_report, confusion_matrix

from schema import CRITICAL_LABELS, LABELS
from train import load


def read_member(archive, name):
    for member in archive.getmembers():
        if member.isfile() and member.name.removeprefix("./") == name:
            return archive.extractfile(member)
    raise ValueError(f"{name} is missing from the model archive")


def score(model, features, labels):
    predictions = list(model.predict(features))
    report = classification_report(labels, predictions, output_dict=True, zero_division=0)
    return {
        "multiclass_classification_metrics": {
            "critical_recall": {"value": min(report[name]["recall"] for name in CRITICAL_LABELS)},
            "macro_f1": {"value": report["macro avg"]["f1-score"]},
            "false_alarm_rate": {"value": 1 - report["normal"]["recall"]},
            "accuracy": {"value": report["accuracy"]},
        },
        "per_label": {
            name: {key: report[name][key] for key in ("precision", "recall", "f1-score", "support")}
            for name in LABELS
        },
        "confusion_matrix": {
            "labels": list(LABELS),
            "rows_are_actual": confusion_matrix(labels, predictions, labels=list(LABELS)).tolist(),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="model.tar.gz from training")
    parser.add_argument("--holdout", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    with tarfile.open(args.model, "r:gz") as archive:
        with read_member(archive, "model.joblib") as source:
            model = joblib.load(source)
        metadata = json.load(read_member(archive, "metadata.json"))

    features, labels = load(args.holdout)
    result = {
        "modelVersion": metadata["modelVersion"],
        "trainingProfile": metadata["trainingProfile"],
        "holdoutRows": len(labels),
        **score(model, features, labels),
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
