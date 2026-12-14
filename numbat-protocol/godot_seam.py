# qa/numbat-protocol/godot_seam.py
"""SPEC-38 M3: the godot seam cut-over — the dock's propose/approval flow,
proxied through the agent server (§3.7.1).

The numbat-godot dock is a dumb polling HTTP client of the SEAM contract:
POST /propose {command,tier,p,edit[,round]} arms a pending
approval_request, POST /approval {id,approved} consumes it, GET
/events?since= is the live feed, GET /chronicle + /ledger-events are
read-only ledger views. This module serves THE SAME CONTRACT on its own
loopback port, but the flow underneath is protocol traffic: the dock's
propose becomes a `task.offer` to a manifest agent covering the proposer
capability, the agent's `task.proposal` is the request's substance, and
the owner's approval becomes `task.review` + `task.outcome` — all through
AgentServer.submit (the proxy is a client, never a bypass) and all
ledgered in the agent-server ledger in the jev_abi record shape, so the
dock's read-only views render it UNCHANGED. The dock changes nothing.

The proxy mints no task content: objective = the dock's command verbatim
(capped like the protocol's objective), and every seam projection record
is server-side apparatus (like server.refusal) with a closed decision
enum — the 12-type wire vocabulary is untouched. /chronicle and
/ledger-events are served by the dock's OWN renderer, imported read-only
from numbat-godot/server.py (defaulting ?path= to the agent-server
ledger), which is the strongest form of "the dock renders it unchanged".

CUT-OVER: run `python godot_seam.py` and point the dock at this port (the
old seam keeps 8123 until the owner retires it — never bind-war it).
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import importlib.util
import json
import os
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_QA_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _QA_ROOT not in sys.path:
    sys.path.insert(0, _QA_ROOT)
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jev_abi import Ledger

from agent_server import AgentServer, SERVER_IMPL, default_ledger_path
from protocol import ENVELOPE_VERSION, make_message, sign

SEAM_IMPL = "numbat-seam-proxy"
DEFAULT_PORT = 8124                       # 8123 stays the old seam's until cut-over
SEAM_ACTOR = "numbat.seam"                # the dock's proxy identity on the wire
SEAM_NODE = "seam-proxy"
SEAM_PROPOSER_CAPABILITY = "numbat.propose"
SEAM_DECISIONS = ("proposed", "approved", "rejected")   # closed, no free prose
SEAM_EVENT_TYPES = ("approval_request", "approval")
COMMAND_MAX = 2000                        # the protocol's objective cap
TAIL_MAX = 200                            # chronicle output_tail cap
QUEUE_MAX = 200                           # seam precedent: bounded event feed
GODOT_DIR_DEFAULT = "C:/Users/aaron/qa/numbat-godot"

_projection_lock = threading.Lock()


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _sha256(text) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tail(text, cap=TAIL_MAX):
    return None if text is None else str(text)[:cap]


class SeamProxy:
    """The dock's seam contract, answered with agent-server protocol traffic.

    now is injectable (tests freeze timestamps); the ledger path defaults to
    the AgentServer's own — one ledger, one truth.
    """

    def __init__(self, server, task_key, actor_id=SEAM_ACTOR, node_id=SEAM_NODE,
                 now=None, events_max=QUEUE_MAX, ledger_path=None):
        self.server = server
        key = task_key.encode("utf-8") if isinstance(task_key, str) else task_key
        if not isinstance(key, (bytes, bytearray)) or not key:
            raise RuntimeError("SeamProxy needs the NUMBAT_TASK_KEY bytes to "
                               "seal envelopes — keys are minted by the OWNER")
        self._task_key = bytes(key)
        self.actor_id = actor_id
        self.node_id = node_id
        self.now = now or time.time
        self._ledger = Ledger(ledger_path or server.ledger.path)
        self._lock = threading.Lock()
        self._events = deque(maxlen=events_max)
        self._pending = None
        self._next_id = 1
        self._round = 0

    # --- projection records (seam apparatus; never wire vocabulary) ---------

    def _projection(self, event_type, round_, decision, command, tier, p,
                    approval_id, output_tail=None):
        assert event_type in ("seam.%s" % t for t in SEAM_EVENT_TYPES)
        assert decision in SEAM_DECISIONS
        # NOTE: no `task_id` key — the protocol task story lives in the
        # envelope intake records; a seam apparatus record carrying task_id
        # would leak into GET /v1/task history.
        return {"event_type": event_type, "round": round_, "decision": decision,
                "command": _tail(command, COMMAND_MAX), "tier": str(tier),
                "p": p, "approval_id": approval_id, "output_tail": output_tail}

    def _emit(self, ev):
        with self._lock:
            stored = dict(ev)
            stored["id"] = self._next_id
            stored["ts"] = round(self.now(), 3)
            self._next_id += 1
            self._events.append(stored)
            return stored["id"]

    # --- the dock's POST /propose -------------------------------------------

    def propose(self, command, tier="R0", p=0.0, edit=None, round=None):
        command = str(command or "").strip()
        if not command:
            return 400, {"ok": False, "error": "empty command"}
        with self._lock:
            self._round += 1
            rnd = int(round) if round is not None else self._round
        offer = make_message(
            "task.offer", self.actor_id, self.node_id, None,
            {"objective": command[:COMMAND_MAX],
             "required_capabilities": [SEAM_PROPOSER_CAPABILITY],
             "deadline": None})
        sign(offer, self._task_key)
        res = self.server.submit(dataclasses.asdict(offer))
        if res["status"] != 202:
            return res["status"], res["body"]     # fail loud on the protocol's terms
        task_id = res["body"]["task_id"]
        eid = self._emit({"type": "approval_request", "round": rnd,
                          "command": command, "tier": str(tier), "p": p,
                          "task_id": task_id})
        with self._lock:
            self._pending = {"id": eid, "round": rnd, "command": command,
                             "tier": str(tier), "p": p, "edit": edit,
                             "task_id": task_id, "offer_id": offer.message_id}
        with _projection_lock:
            self._ledger.append(self._projection(
                "seam.approval_request", rnd, "proposed", command, tier, p,
                eid))
        return 200, {"ok": True, "id": eid, "round": rnd, "pending": True,
                     "task_id": task_id}

    # --- the dock's POST /approval -------------------------------------------

    def approve(self, aid, approved):
        try:
            aid = int(aid)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "id must be an int"}
        with self._lock:
            pend = self._pending
            if pend is None or pend.get("id") != aid:
                return 409, {"ok": False, "error": "no such pending approval",
                             "id": aid}
        approved = bool(approved)
        task_id = pend["task_id"]
        digest, proposal_id = self._proposal_of(task_id)
        decision = "approved" if approved else "rejected"
        review = make_message(
            "task.review", self.actor_id, self.node_id, task_id,
            {"task_id": task_id, "reviewing_agent": self.actor_id,
             "proposal_digest": digest,
             "verdict": "pass" if approved else "fail",
             "findings": "seam approval %d: %s" % (aid, decision)},
            causation_id=proposal_id or pend["offer_id"])
        sign(review, self._task_key)
        res = self.server.submit(dataclasses.asdict(review))
        if res["status"] != 202:
            return res["status"], res["body"]     # pending stays armed: retryable
        outcome = make_message(
            "task.outcome", self.actor_id, self.node_id, task_id,
            {"task_id": task_id,
             "outcome": "success" if approved else "failure",
             "output_digest": digest,
             "notes": "seam approval %d: %s" % (aid, decision)},
            causation_id=review)
        sign(outcome, self._task_key)
        res = self.server.submit(dataclasses.asdict(outcome))
        if res["status"] != 202:
            return res["status"], res["body"]
        with self._lock:
            if self._pending is not None and self._pending.get("id") == aid:
                self._pending = None
        eid = self._emit({"type": "approval", "id": aid, "approved": approved,
                          "command": pend["command"], "round": pend["round"],
                          "task_id": task_id})
        with _projection_lock:
            self._ledger.append(self._projection(
                "seam.approval", pend["round"], decision, pend["command"],
                pend["tier"], pend["p"], aid))
        return 200, {"ok": True, "id": aid, "approved": approved,
                     "task_id": task_id}

    def _proposal_of(self, task_id):
        """The agent's task.proposal for this task, from the ledger alone:
        (output_digest, message_id). Without one, the thing under review is
        the dock's own command — digest that."""
        digest, message_id = None, None
        for rec in self._ledger.iter_records():
            if rec.get("event_type") == "task.proposal" and rec.get("task_id") == task_id:
                digest, message_id = rec.get("output_digest"), rec.get("decision_id")
        if digest:
            return digest, message_id
        with self._lock:
            pend = self._pending
            command = pend.get("command") if pend else ""
        return _sha256(_canonical({"command": command})), message_id

    # --- the dock's GET /events + /health -------------------------------------

    def events_since(self, since):
        with self._lock:
            evs = [e for e in self._events if e["id"] > since]
            last = self._next_id - 1
            pend = dict(self._pending) if self._pending else {}
            if pend:
                pend.pop("edit", None)             # the seam's contract: no edit
        return {"events": evs, "last": last, "pending": pend}

    def health(self):
        with self._lock:
            return {"ok": True, "impl": SEAM_IMPL, "server": SERVER_IMPL,
                    "events": len(self._events),
                    "pending": self._pending is not None,
                    "round": self._round}

    # --- the dock's read-only views: the DOCK's own renderer -------------------

    _dock = None
    _dock_lock = threading.Lock()

    @classmethod
    def _load_dock(cls):
        """Import numbat-godot/server.py READ-ONLY (boundary law: we never
        edit the dock) and serve /chronicle + /ledger-events with its own
        unchanged functions."""
        with cls._dock_lock:
            if cls._dock is None:
                base = Path(os.environ.get("NUMBAT_GODOT_DIR") or GODOT_DIR_DEFAULT)
                path = base / "server.py"
                spec = importlib.util.spec_from_file_location(
                    "numbat_godot_seam_dock", path)
                if spec is None or spec.loader is None:
                    raise RuntimeError("dock server.py not found at %s" % path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                cls._dock = mod
            return cls._dock

    def chronicle(self, path=None, window_s=0.0, at_t=None):
        path = Path(path) if path else Path(self._ledger.path)
        return type(self)._load_dock().chronicle_report(path, window_s, at_t)

    def ledger_tail(self, path=None, limit=20):
        path = Path(path) if path else Path(self._ledger.path)
        return type(self)._load_dock().ledger_tail(path, limit)


# --- HTTP surface: the seam contract the dock already speaks -----------------

def make_handler(proxy):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "numbat-seam-proxy/0.1"

        def log_message(self, fmt, *args):
            sys.stderr.write("[seam-proxy] %s\n" % (fmt % args))

        def _json(self, obj, code=200):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return {}

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path == "/events":
                    try:
                        since = int(q.get("since", ["0"])[0])
                    except ValueError:
                        since = 0
                    self._json(proxy.events_since(since))
                elif u.path == "/health":
                    self._json(proxy.health())
                elif u.path == "/chronicle":
                    try:
                        window_s = float(q.get("window_s", ["0"])[0])
                    except ValueError:
                        window_s = 0.0
                    at_t = None
                    if q.get("at_t"):
                        try:
                            at_t = float(q["at_t"][0])
                        except ValueError:
                            at_t = None
                    try:
                        self._json(proxy.chronicle(q.get("path", [None])[0],
                                                   window_s, at_t))
                    except Exception as e:   # the replay never 500s (seam law)
                        self._json({"events": [], "span": None,
                                    "reconstructed_at_t": None,
                                    "error": "chronicle failed: %s: %s"
                                             % (type(e).__name__, e)})
                elif u.path == "/ledger-events":
                    try:
                        limit = int(q.get("limit", ["20"])[0])
                    except ValueError:
                        limit = 20
                    try:
                        self._json(proxy.ledger_tail(q.get("path", [None])[0],
                                                     limit))
                    except Exception as e:
                        self._json({"records": [], "exists": False, "count": 0,
                                    "note": "ledger-events failed: %s: %s"
                                            % (type(e).__name__, e)})
                else:
                    self._json({"error": "not found", "path": u.path}, 404)
            except Exception as e:           # never leak a traceback
                self._json({"error": "internal", "detail":
                            "%s: %s" % (type(e).__name__, e)}, 500)

        def do_POST(self):
            u = urlparse(self.path)
            body = self._body()
            try:
                if u.path == "/propose":
                    code, out = proxy.propose(body.get("command"),
                                              body.get("tier", "R0"),
                                              body.get("p", 0.0),
                                              body.get("edit"),
                                              body.get("round"))
                    self._json(out, code)
                elif u.path == "/approval":
                    code, out = proxy.approve(body.get("id"),
                                              body.get("approved", False))
                    self._json(out, code)
                else:
                    self._json({"error": "not found", "path": u.path}, 404)
            except Exception as e:
                self._json({"error": "internal", "detail":
                            "%s: %s" % (type(e).__name__, e)}, 500)

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(prog="numbat-seam-proxy")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("NUMBAT_SEAM_PORT", DEFAULT_PORT)))
    ap.add_argument("--host", default=os.environ.get("NUMBAT_SEAM_HOST",
                                                     "127.0.0.1"))
    ap.add_argument("--ledger", default=default_ledger_path())
    ap.add_argument("--agents", default=os.environ.get("NUMBAT_AGENTS"))
    args = ap.parse_args(argv)
    task_key = os.environ.get("NUMBAT_TASK_KEY")
    authority = os.environ.get("NUMBAT_AUTHORITY_TOKEN")
    if not task_key or not authority:
        sys.stderr.write("refusing to start: NUMBAT_TASK_KEY and "
                         "NUMBAT_AUTHORITY_TOKEN are both required "
                         "(SPEC-38 3.4)\n")
        return 2
    server = AgentServer(ledger_path=args.ledger, task_key=task_key,
                         authority_token=authority, manifest_path=args.agents)
    proxy = SeamProxy(server, task_key)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(proxy))
    sys.stderr.write("[seam-proxy] %s:%d ledger=%s (dock contract; agent "
                     "server underneath)\n"
                     % (args.host, httpd.server_address[1], args.ledger))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
