#!/usr/bin/env bash
# Run the training, evaluation and serving images the way SageMaker does, using the
# same folder layout. Adapted from the workshop repository.
set -euo pipefail
cd "$(dirname "$0")/.."

work=$(mktemp -d)
container=""
cleanup() {
  [[ -z "$container" ]] || docker stop "$container" >/dev/null 2>&1 || true
  rm -rf -- "$work" 2>/dev/null || sudo rm -rf -- "$work"
}
trap cleanup EXIT
mkdir -p "$work"/{train,holdout,model,archive,evaluation}

# SKIP_BUILD=1 reuses images that are already tagged greenhouse:training and greenhouse:serving.
if [[ "${SKIP_BUILD:-0}" != 1 ]]; then
  for target in training serving; do
    docker build --platform linux/amd64 --provenance=false --target "$target" -t "greenhouse:$target" ml
  done
fi

echo "== prepare"
docker run --rm --network none --entrypoint python \
  -v "$PWD/data:/opt/ml/processing/raw:ro" \
  -v "$work/train:/opt/ml/processing/train" -v "$work/holdout:/opt/ml/processing/holdout" \
  greenhouse:training /opt/program/prepare.py \
  --input /opt/ml/processing/raw/greenhouse_faults.csv \
  --train /opt/ml/processing/train/train.csv --holdout /opt/ml/processing/holdout/holdout.csv

echo "== train"
docker run --rm --network none -e MODEL_VERSION=smoke \
  -v "$work/train:/opt/ml/input/data/train:ro" -v "$work/model:/opt/ml/model" \
  greenhouse:training train
tar -czf "$work/archive/model.tar.gz" -C "$work/model" model.joblib metadata.json

echo "== evaluate"
docker run --rm --network none --entrypoint python \
  -v "$work/archive:/opt/ml/processing/model:ro" -v "$work/holdout:/opt/ml/processing/holdout:ro" \
  -v "$work/evaluation:/opt/ml/processing/evaluation" \
  greenhouse:training /opt/program/evaluate.py \
  --model /opt/ml/processing/model/model.tar.gz \
  --holdout /opt/ml/processing/holdout/holdout.csv \
  --report /opt/ml/processing/evaluation/evaluation.json > /dev/null

echo "== serve"
container=$(docker run --rm -d -p 127.0.0.1::8080 -e MODEL_PACKAGE_VERSION=7 \
  -v "$work/model:/opt/ml/model:ro" greenhouse:serving serve)
url="http://$(docker port "$container" 8080/tcp | head -1)"
for _ in $(seq 30); do curl -fsS --max-time 2 "$url/ping" >/dev/null 2>&1 && break; sleep 1; done

python3 - "$url" "$work" <<'PY'
import json, sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

url, work = sys.argv[1], Path(sys.argv[2])
readings = json.loads(Path("events/pump-failure.json").read_text())["readings"]

def post(body):
    request = Request(f"{url}/invocations", json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=10) as reply:
            return reply.status, json.load(reply)
    except HTTPError as error:
        return error.code, json.load(error)

status, answer = post({"readings": readings})
assert status == 200 and answer["faultType"] == "pump_failure", answer
assert (answer["modelVersion"], answer["modelPackageVersion"]) == ("smoke", "7"), answer
assert post({"readings": {}})[0] == 400
report = json.loads((work / "evaluation" / "evaluation.json").read_text())
assert report["modelVersion"] == "smoke"
print("Containers passed:", json.dumps(answer))
PY
