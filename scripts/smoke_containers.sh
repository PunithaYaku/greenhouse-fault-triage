#!/usr/bin/env bash
# Run the pipeline steps and the model server inside the real images, without a cloud
# account. Adapted from the workshop repository.
set -euo pipefail
cd "$(dirname "$0")/.."

work=$(mktemp -d)
container=""
cleanup() {
  [[ -z "$container" ]] || docker stop "$container" >/dev/null 2>&1 || true
  rm -rf -- "$work" 2>/dev/null || sudo rm -rf -- "$work"
}
trap cleanup EXIT

# Public image registries sometimes answer 429, so a build gets a few attempts.
retry() {
  local pause
  for pause in 10 30 60; do
    "$@" && return 0
    echo "Failed, trying again in $pause seconds" >&2
    sleep "$pause"
  done
  "$@"
}

# SKIP_BUILD=1 reuses images that are already tagged greenhouse:steps and greenhouse:serving.
if [[ "${SKIP_BUILD:-0}" != 1 ]]; then
  for target in steps serving; do
    retry docker build --platform linux/amd64 --provenance=false --target "$target" -t "greenhouse:$target" ml
  done
fi

run_step() {
  docker run --rm --network none --entrypoint python -v "$PWD/data:/data:ro" -v "$work:/work" "$@"
}

echo "== the Lambda entry point can be imported"
run_step greenhouse:steps -c "import awslambdaric, boto3, steps; print('ready:', sorted(steps.STEPS))"

echo "== prepare, train, evaluate"
run_step greenhouse:steps prepare.py --input /data/greenhouse_faults.csv \
  --train /work/train.csv --holdout /work/holdout.csv
run_step -e TRAIN_DATA=/work/train.csv -e MODEL_DIR=/work/model -e MODEL_VERSION=smoke \
  greenhouse:steps train.py
tar -czf "$work/model.tar.gz" -C "$work/model" model.joblib metadata.json
run_step greenhouse:steps evaluate.py --model /work/model.tar.gz \
  --holdout /work/holdout.csv --report /work/evaluation.json > /dev/null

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
report = json.loads((work / "evaluation.json").read_text())
assert report["modelVersion"] == "smoke"
print("Containers passed:", json.dumps(answer))
PY
