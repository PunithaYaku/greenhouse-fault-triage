"""Pipeline step 2: train the fault classifier.

SageMaker calls this inside the training image. Settings come from environment
variables so the same script runs on a laptop, in CI and in the cloud.

TRAINING_PROFILE=release      normal training data
TRAINING_PROFILE=degraded     simulates a telemetry export that lost the
                              irrigation channels. Used to prove the gate works.
"""

import csv
import json
import os
from pathlib import Path

import joblib
from sklearn.ensemble import RandomForestClassifier

from schema import FEATURES, LABEL_COLUMN

LOST_CHANNELS = (
    "flow_pct_of_expected",
    "line_pressure_bar",
    "pump_current_pct_of_rated",
    "moisture_change_pct",
)


def load(path):
    with path.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    features = [[float(row[name]) for name in FEATURES] for row in rows]
    return features, [row[LABEL_COLUMN] for row in rows]


def drop_irrigation_channels(features):
    names = list(FEATURES)
    lost = [names.index(name) for name in LOST_CHANNELS]
    for row in features:
        for index in lost:
            row[index] = 0.0
    return features


def main():
    data = Path(os.environ.get("TRAIN_DATA", "/opt/ml/input/data/train/train.csv"))
    model_dir = Path(os.environ.get("MODEL_DIR", "/opt/ml/model"))
    version = os.environ["MODEL_VERSION"]
    profile = os.environ.get("TRAINING_PROFILE", "release")
    if profile not in {"release", "degraded"}:
        raise SystemExit(f"unknown TRAINING_PROFILE {profile!r}")

    features, labels = load(data)
    if profile == "degraded":
        features = drop_irrigation_channels(features)

    model = RandomForestClassifier(
        n_estimators=300,
        min_samples_leaf=2,
        class_weight="balanced_subsample",
        random_state=42,
        n_jobs=1,
    )
    model.fit(features, labels)

    model_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, model_dir / "model.joblib", compress=3)
    metadata = {
        "modelVersion": version,
        "trainingProfile": profile,
        "trainRows": len(labels),
        "features": list(FEATURES),
        "labels": list(model.classes_),
    }
    (model_dir / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    main()
