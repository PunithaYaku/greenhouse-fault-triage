"""The serving container's HTTP contract, against a real local server."""

from http.server import ThreadingHTTPServer
import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from run_local import run
from serve import Classifier, Handler

from conftest import load_event


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    folder = tmp_path_factory.mktemp("model")
    run("release", folder, "test-serving")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.classifier = Classifier(folder / "model")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def post(url, body, content_type="application/json"):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    try:
        with urlopen(Request(f"{url}/invocations", data, {"Content-Type": content_type}), timeout=10) as reply:
            return reply.status, json.load(reply)
    except HTTPError as error:
        return error.code, json.load(error)


def test_ping(url):
    with urlopen(f"{url}/ping", timeout=5) as reply:
        assert reply.status == 200


@pytest.mark.parametrize("event, fault", [
    ("pump-failure", "pump_failure"),
    ("irrigation-blockage", "irrigation_blockage"),
    ("normal", "normal"),
])
def test_sample_events(url, event, fault):
    status, result = post(url, {"readings": load_event(event)["readings"]})
    assert status == 200 and result["faultType"] == fault
    assert 0 <= result["confidence"] <= 1
    assert result["modelVersion"] == "test-serving" and result["modelPackageVersion"] == "local"


@pytest.mark.parametrize("body, status", [
    (b"not json", 400), ({}, 400), ({"readings": {"air_temp_c": 20}}, 400), ([], 400),
    ({"readings": {**load_event("normal")["readings"], "air_temp_c": "hot"}}, 400),
    ({"readings": {**load_event("normal")["readings"], "air_temp_c": 900}}, 400),
    ({"readings": {**load_event("normal")["readings"], "extra": 1}}, 400),
])
def test_bad_input_is_refused(url, body, status):
    code, result = post(url, body)
    assert code == status and result["error"]


def test_wrong_content_type(url):
    assert post(url, b"{}", "text/plain")[0] == 415
