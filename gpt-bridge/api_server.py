"""api_server — HTTP surface for the gpt-bridge systemOne deciders.

Mirrors the d1 `/v1/systemone` contract (see the Lappy d1-2B endpoint) so the
web deciders are drop-in comparable:

  POST /v1/systemone
    {"model": "gpt"|"claude"|"deepseek"|"all",   (a "web-" prefix is accepted)
     "state": str,
     "questions": {id: {instructions, type: noul|choice|score, criteria}},
     "timeout_s": 300}
    -> single site: {"model": "web-gpt", "site": "gpt", "answers": {...}}
    -> "all":       {"model": "web-all", "sites": {...}, "agreement": {...}}
  GET /health -> {"ok": true, "impl": "gpt-bridge-systemone"}

Zero extra deps (stdlib http.server, thread-per-request). Decisions run in
plain threads — no asyncio loop, so system_one is called directly; per-site
locks still serialize same-site asks. "all" fans the three sites out in
parallel via system_one.decide_all.

Run:  qa\\gpt-bridge\\.venv\\Scripts\\python.exe api_server.py [--port 8127] [--host 0.0.0.0]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_one
from gpt_bridge import BridgeError

DEFAULT_PORT = 8127
MODELS = ("gpt", "claude", "deepseek", "all")
WEB_NAME = {"gpt": "web-gpt", "claude": "web-claude",
            "deepseek": "web-deepseek", "all": "web-all"}


def _decide(model, state, questions, timeout_s):
    """model already normalized to gpt|claude|deepseek|all."""
    if model == "all":
        out = system_one.decide_all(state, questions, timeout_s)
        out["model"] = WEB_NAME["all"]
        return out
    out = system_one.decide(model, state, questions, timeout_s)
    return {"model": WEB_NAME[model], "site": model,
            "answers": out["answers"]}


def make_handler(decide_fn):
    """decide_fn is injectable so tests can fake the browser path."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # one compact line per request
            sys.stderr.write("[api] %s\n" % (fmt % args))

        def _json(self, code, obj):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self._json(200, {"ok": True, "impl": "gpt-bridge-systemone",
                                 "sites": list(system_one.ALL_SITES)})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/v1/systemone":
                self._json(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                req = json.loads(
                    self.rfile.read(length).decode("utf-8", "replace"))
            except ValueError:
                self._json(400, {"error": "body is not valid JSON"})
                return
            model = str(req.get("model") or "gpt").lower()
            if model.startswith("web-"):
                model = model[len("web-"):]
            if model not in MODELS:
                self._json(400, {"error": "model must be one of %s"
                                          % (", ".join(MODELS))})
                return
            state, questions = req.get("state"), req.get("questions")
            if not isinstance(state, str) or not isinstance(questions, dict):
                self._json(400, {"error": "state (string) and questions "
                                          "(object) are required"})
                return
            try:
                timeout_s = int(req.get("timeout_s") or 300)
            except (TypeError, ValueError):
                timeout_s = 300
            try:
                self._json(200, decide_fn(model, state, questions, timeout_s))
            except BridgeError as e:
                self._json(502, {"error": str(e)})
            except Exception as e:  # never leak a traceback as text/html
                self._json(500, {"error": "%s: %s" % (type(e).__name__, e)})

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(prog="gpt-bridge-api")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("GPT_BRIDGE_API_PORT",
                                               DEFAULT_PORT)))
    ap.add_argument("--host", default=os.environ.get("GPT_BRIDGE_API_HOST",
                                                     "0.0.0.0"))
    args = ap.parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port),
                                 make_handler(_decide))
    print("gpt-bridge systemOne API on http://%s:%d — POST /v1/systemone, "
          "GET /health" % (args.host, args.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
