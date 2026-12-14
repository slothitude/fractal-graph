"""Tests for api_server — real HTTP on an ephemeral port, FAKE browser backend.
No Chrome, no network beyond 127.0.0.1."""
import json
import os
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api_server
import gpt_bridge
import system_one as so


QUESTIONS = {
    "safe": {"instructions": "Is it safe?", "type": "noul"},
    "route": {"instructions": "Pick one.", "type": "choice",
              "criteria": ["a", "b"]},
}


def _canned_reply():
    return json.dumps({"answers": {
        "safe": {"probabilities": {"yes": 0.8, "no": 0.2}},
        "route": {"probabilities": {"a": 0.6, "b": 0.4}},
    }})


@pytest.fixture()
def server(monkeypatch):
    monkeypatch.setattr(gpt_bridge, "ask",
                        lambda prompt, timeout=300, site_name="gpt":
                        _canned_reply())
    srv = ThreadingHTTPServer(("127.0.0.1", 0),
                              api_server.make_handler(api_server._decide))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield "http://127.0.0.1:%d" % srv.server_address[1]
    srv.shutdown()


def _post(base, path, body):
    req = urllib.request.Request(base + path, method="POST",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def _get(base, path):
    try:
        with urllib.request.urlopen(base + path, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def test_health(server):
    code, out = _get(server, "/health")
    assert code == 200
    assert out["ok"] is True
    assert out["impl"] == "gpt-bridge-systemone"


def test_unknown_path_404(server):
    assert _get(server, "/nope")[0] == 404
    assert _post(server, "/nope", {})[0] == 404


def test_single_site_decision(server):
    code, out = _post(server, "/v1/systemone", {
        "model": "gpt", "state": "sky at noon", "questions": QUESTIONS})
    assert code == 200
    assert out["model"] == "web-gpt"
    assert abs(out["answers"]["safe"]["p_yes"] - 0.8) < 1e-9


def test_web_prefix_normalized(monkeypatch):
    # patch the browser backend FIRST — this server wraps the REAL _decide,
    # and an unpatched ask would open real Chrome windows (never again)
    monkeypatch.setattr(gpt_bridge, "ask",
                        lambda prompt, timeout=300, site_name="gpt":
                        _canned_reply())
    seen = {}
    real = api_server._decide

    def spy(model, state, questions, timeout_s):
        seen["model"] = model
        return real(model, state, questions, timeout_s)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), api_server.make_handler(spy))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        code, out = _post(base, "/v1/systemone", {
            "model": "web-deepseek", "state": "x", "questions": QUESTIONS})
        assert code == 200
        assert seen["model"] == "deepseek"
        assert out["model"] == "web-deepseek"
    finally:
        srv.shutdown()


def test_all_fans_out_with_agreement(server):
    code, out = _post(server, "/v1/systemone", {
        "model": "all", "state": "sky", "questions": QUESTIONS})
    assert code == 200
    assert out["model"] == "web-all"
    assert set(out["sites"]) == {"gpt", "claude", "deepseek"}
    assert out["agreement"]["route"]["verdict"] == "unanimous"


def test_bad_model_400(server):
    code, out = _post(server, "/v1/systemone", {
        "model": "gemini", "state": "x", "questions": QUESTIONS})
    assert code == 400


def test_missing_state_400(server):
    code, out = _post(server, "/v1/systemone", {"model": "gpt",
                                                "questions": QUESTIONS})
    assert code == 400


def test_bad_body_400(server):
    req = urllib.request.Request(server + "/v1/systemone", method="POST",
                                 data=b"not json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            code = r.status
        assert False, "expected 400"
    except urllib.error.HTTPError as e:
        code = e.code
        assert json.loads(e.read())["error"]
    assert code == 400


def test_bridge_error_is_502_with_snippet(server, monkeypatch):
    def broken_ask(prompt, timeout=300, site_name="gpt"):
        return "I refuse to answer in JSON."
    monkeypatch.setattr(gpt_bridge, "ask", broken_ask)
    code, out = _post(server, "/v1/systemone", {
        "model": "gpt", "state": "x", "questions": QUESTIONS})
    assert code == 502
    assert "refuse" in out["error"]
