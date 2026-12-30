import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
for folder in ("ml", "app", "pipeline", "deploy", "data"):
    sys.path.insert(0, str(ROOT / folder))


def load_event(name):
    return json.loads((ROOT / "events" / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def pump_event():
    return load_event("pump-failure")


@pytest.fixture
def unsafe_event():
    return load_event("unsafe-note")
