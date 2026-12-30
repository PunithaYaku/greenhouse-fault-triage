"""Serve the fault classifier over SageMaker's HTTP contract.

GET /ping, POST /invocations. The small standard-library server and its request
limits are adapted from the workshop repository (see NOTICE.md). The request
schema, model loading and response are specific to this project.
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path

import joblib

from schema import FEATURES, validate_readings

MAX_REQUEST_BYTES = 16_384


class Classifier:
    def __init__(self, model_dir):
        self.model = joblib.load(model_dir / "model.joblib")
        self.metadata = json.loads((model_dir / "metadata.json").read_text(encoding="utf-8"))
        if self.metadata["features"] != list(FEATURES):
            raise ValueError("model was trained on a different feature list")
        # Set at deployment, so a caller can see which registry version answered.
        self.package_version = os.environ.get("MODEL_PACKAGE_VERSION", "local")

    def predict(self, payload):
        values = validate_readings(payload.get("readings") if isinstance(payload, dict) else None)
        probabilities = self.model.predict_proba([values])[0]
        ranked = sorted(zip(self.model.classes_, probabilities), key=lambda item: -item[1])
        return {
            "faultType": str(ranked[0][0]),
            "confidence": round(float(ranked[0][1]), 4),
            "alternatives": [
                {"faultType": str(name), "confidence": round(float(value), 4)}
                for name, value in ranked[1:3]
            ],
            "modelVersion": self.metadata["modelVersion"],
            "modelPackageVersion": self.package_version,
        }


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, result):
        body = json.dumps(result).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/ping":
            self.respond(200, {"status": "ok"})
        else:
            self.respond(404, {"error": "unknown route"})

    def do_POST(self):
        if self.path != "/invocations":
            return self.respond(404, {"error": "unknown route"})
        if self.headers.get_content_type() != "application/json":
            return self.respond(415, {"error": "Content-Type must be application/json"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 0 < size <= MAX_REQUEST_BYTES:
            return self.respond(400, {"error": "invalid body length"})

        self.connection.settimeout(5)
        try:
            payload = json.loads(self.rfile.read(size))
        except TimeoutError:
            return self.respond(408, {"error": "request body timed out"})
        except (ValueError, RecursionError):
            return self.respond(400, {"error": "body must be valid JSON"})
        try:
            result = self.server.classifier.predict(payload)
        except ValueError as error:
            return self.respond(400, {"error": str(error)})
        self.respond(200, result)

    def log_request(self, code="-", size="-"):
        # Status only. Readings and notes never go to the endpoint log.
        print(json.dumps({"method": self.command, "status": int(code)}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["serve"])
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--model-dir", type=Path, default=Path(os.environ.get("MODEL_DIR", "/opt/ml/model")))
    args = parser.parse_args()

    # The archive comes from our own training job through the approved package.
    classifier = Classifier(args.model_dir)
    with ThreadingHTTPServer((args.bind, args.port), Handler) as server:
        server.classifier = classifier
        print(json.dumps({"serving": classifier.metadata["modelVersion"]}), flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
