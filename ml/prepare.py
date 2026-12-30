"""Pipeline step 1: check the raw dataset and split it by site.

Whole sites are held out. Windows from one greenhouse look alike, so a random
row split would leak site-specific patterns and make the model look better than
it would be at a new customer.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from sklearn.model_selection import GroupShuffleSplit

from schema import CRITICAL_LABELS, FEATURES, GROUP_COLUMN, LABEL_COLUMN, LABELS

HOLDOUT_SHARE = 0.25
SPLIT_SEED = 42
MINIMUM_HOLDOUT_PER_LABEL = 30


def read_rows(path):
    with path.open(newline="", encoding="utf-8") as source:
        return list(csv.DictReader(source))


def check_rows(rows):
    expected = {GROUP_COLUMN, LABEL_COLUMN, *FEATURES}
    if not rows:
        raise ValueError("dataset is empty")
    if set(rows[0]) != expected:
        raise ValueError(f"unexpected columns: {sorted(set(rows[0]) ^ expected)}")
    for number, row in enumerate(rows, start=2):
        if row[LABEL_COLUMN] not in LABELS:
            raise ValueError(f"line {number}: unknown label {row[LABEL_COLUMN]!r}")
        for name, (low, high) in FEATURES.items():
            if not low <= float(row[name]) <= high:
                raise ValueError(f"line {number}: {name} is outside {low} to {high}")


def split_by_site(rows):
    groups = [row[GROUP_COLUMN] for row in rows]
    splitter = GroupShuffleSplit(n_splits=1, test_size=HOLDOUT_SHARE, random_state=SPLIT_SEED)
    train_index, holdout_index = next(splitter.split(rows, groups=groups))
    train, holdout = ([rows[i] for i in index] for index in (train_index, holdout_index))
    for label in LABELS:
        count = sum(row[LABEL_COLUMN] == label for row in holdout)
        if count < MINIMUM_HOLDOUT_PER_LABEL:
            raise ValueError(f"holdout has only {count} examples of {label}")
    return train, holdout


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--holdout", type=Path, required=True)
    args = parser.parse_args()

    rows = read_rows(args.input)
    check_rows(rows)
    train, holdout = split_by_site(rows)
    write_rows(args.train, train)
    write_rows(args.holdout, holdout)

    print(json.dumps({
        "datasetSha256": hashlib.sha256(args.input.read_bytes()).hexdigest(),
        "trainRows": len(train),
        "holdoutRows": len(holdout),
        "trainSites": len({row[GROUP_COLUMN] for row in train}),
        "holdoutSites": len({row[GROUP_COLUMN] for row in holdout}),
        "holdoutCriticalRows": sum(row[LABEL_COLUMN] in CRITICAL_LABELS for row in holdout),
    }, indent=2))


if __name__ == "__main__":
    main()
