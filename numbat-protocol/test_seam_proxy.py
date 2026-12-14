# qa/numbat-protocol/test_seam_proxy.py
"""SPEC-38 M3 gate tests: the godot seam cut-over.

The gate: the dock's OWN /chronicle + /ledger-events renderers (imported
read-only from numbat-godot/server.py — we never edit the dock) render the
AGENT-SERVER ledger unchanged, and the dock's /propose -> /approval flow
runs underneath as protocol traffic (task.offer -> task.proposal ->
task.review -> task.outcome). Two full propose->approval cycles per run
(approve + reject); the file is also run twice headless for the gate's
"2x green". Offline except loopback HTTP (THE TESTING LAW).
"""
import dataclasses
import hashlib
import json
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

_QA_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (_QA_ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from agent_server import AgentServer, make_handler as make_agent_handler
from godot_seam import (SEAM_PROPOSER_CAPABILITY, SeamProxy, make_handler
                        as make_seam_handler)
from protocol import (TASK_TYPES, CONTROL_TYPES, MessageEnvelope,
                      make_message, sign)

TASK_KEY = "numbat-task-fleet-key"
AUTH_TOKEN = "authority-organ-token"
PROTOCOL_TYPES = set(TASK_TYPES) | set(CONTROL_TYPES)


def _write_manifest(path, agents):
    doc = {"agents": [{"agent_id": a, "capabilities": caps,
                       "max_concurrent_tasks": n, "max_lease_s": m}
                      for (a, caps, n, m) in agents]}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    return str(path)


def _fetch(req):
    import urllib.error
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


class _Agent:
    """A fake protocol agent: builds + posts its own envelopes, polls its
    inbox. Holds nothing but its name and the base URL."""

    def __init__(self, base, name):
        self.base = base.rstrip("/")
        self.name = name
        self.cursor = 0

    def _post(self, path, obj):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(obj).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        return _fetch(req)

    def poll(self, wait_s=0):
        _, body = self._get("/v1/inbox?agent=%s&since=%d&wait_s=%s"
                            % (self.name, self.cursor, wait_s))
        self.cursor = body["last"]
        return body["events"]

    def _get(self, path):
        return _fetch(urllib.request.Request(self.base + path))

    def send(self, env):
        return self._post("/v1/messages", dataclasses.asdict(env))

    def make(self, mtype, task_id, payload, causation=None):
        env = make_message(mtype, self.name, "node-x", task_id, payload,
                           causation_id=causation)
        sign(env, TASK_KEY.encode("utf-8"))
        return env


def _post_json(base, path, obj):
    req = urllib.request.Request(base.rstrip("/") + path,
                                 data=json.dumps(obj).encode("utf-8"),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    return _fetch(req)


def _get_json(base, path):
    return _fetch(urllib.request.Request(base.rstrip("/") + path))


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")
                          ).hexdigest()


def _start(httpd):
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % httpd.server_address[1]


# --- M3 GATE: dock flow proxied through the agent server ----------------------

def test_m3_gate_dock_views_render_agent_server_ledger(tmp_path):
    ledger = str(tmp_path / "agent-ledger.jsonl")
    mf = _write_manifest(tmp_path / "agents.json",
                         [("agent.proposer", [SEAM_PROPOSER_CAPABILITY], 2, 1800.0)])
    srv = AgentServer(ledger_path=ledger, task_key=TASK_KEY,
                      authority_token=AUTH_TOKEN, now=time.time,
                      manifest_path=mf)
    proxy = SeamProxy(srv, TASK_KEY)
    agent_httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_agent_handler(srv))
    seam_httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_seam_handler(proxy))
    agent_base, seam_base = _start(agent_httpd), _start(seam_httpd)
    try:
        proposer = _Agent(agent_base, "agent.proposer")
        assert proposer.poll() == []

        # ---- cycle 1: APPROVED ----
        command1 = "git status --short"
        status, body = _post_json(seam_base, "/propose",
                                  {"command": command1, "tier": "R1", "p": 0.93})
        assert status == 200 and body["ok"] is True and body["pending"] is True
        task1 = body["task_id"]
        events = proposer.poll(wait_s=2)
        assert [e["type"] for e in events] == ["task.offer"]
        assert events[0]["payload"]["objective"] == command1      # verbatim
        offer1 = events[0]
        acc = proposer.make("task.accept", task1,
                            {"task_id": task1, "lease_id": "lease-a",
                             "expiry": (datetime.now(timezone.utc)
                                        + timedelta(seconds=300)).isoformat()},
                            causation=MessageEnvelope(**offer1))
        assert proposer.send(acc)[0] == 202
        proposal_payload = {"command": command1, "tier": "R1", "p": 0.93}
        prop = proposer.make("task.proposal", task1,
                             {"task_id": task1, "lease_id": "lease-a",
                              "proposal": proposal_payload,
                              "output_digest": _digest(proposal_payload)},
                             causation=acc)
        assert proposer.send(prop)[0] == 202

        # the dock's live feed sees the armed approval_request (no edit key)
        _, feed = _get_json(seam_base, "/events?since=0")
        assert feed["pending"]["id"] == body["id"]
        assert "edit" not in feed["pending"]
        assert [e["type"] for e in feed["events"]] == ["approval_request"]
        assert feed["events"][0]["task_id"] == task1

        # the dock's OWN read-only renderers, over the AGENT-SERVER ledger
        status, chron = _get_json(seam_base, "/chronicle?path=%s" % ledger)
        assert status == 200
        assert chron["span"]["count"] >= 1
        seam_rows = [e for e in chron["events"] if e["decision"]]
        assert [e["decision"] for e in seam_rows] == ["proposed"]
        assert seam_rows[-1]["command"] == command1
        assert chron["reconstructed_at_t"]["counts"] == {"proposed": 1}
        _, tail = _get_json(seam_base, "/ledger-events?path=%s&limit=50" % ledger)
        assert tail["exists"] is True
        row = [r for r in tail["records"] if r["decision"] == "proposed"][-1]
        assert row["command"] == command1 and len(row["hash"]) == 12

        # the owner approves -> task.review + task.outcome through the server
        status, body = _post_json(seam_base, "/approval",
                                  {"id": feed["pending"]["id"], "approved": True})
        assert status == 200 and body["approved"] is True
        assert body["task_id"] == task1

        _, view = _get_json(agent_base, "/v1/task/%s" % task1)
        assert view["state"] == "done" and view["lease"] is None
        assert [h["type"] for h in view["history"]] == [
            "task.offer", "task.accept", "task.proposal", "task.review",
            "task.outcome"]
        _, feed = _get_json(seam_base, "/events?since=0")
        assert [e["type"] for e in feed["events"]] == ["approval_request",
                                                       "approval"]
        assert feed["pending"] == {}
        # the dock's reconstruction excludes records at/after the chosen
        # instant (its documented v1 semantics) — pin at_t past the flow
        _, chron = _get_json(seam_base, "/chronicle?path=%s&at_t=%f"
                             % (ledger, time.time() + 5))
        assert chron["reconstructed_at_t"]["counts"] == {"proposed": 1,
                                                         "approved": 1}

        # ---- cycle 2: REJECTED (the gate runs twice through the flow) ----
        command2 = "rm -rf /tmp/scratch"
        status, body = _post_json(seam_base, "/propose",
                                  {"command": command2, "tier": "R0", "p": 0.41})
        assert status == 200
        task2 = body["task_id"]
        events = proposer.poll(wait_s=2)
        assert [e["type"] for e in events] == ["task.offer"]
        offer2 = events[0]
        acc2 = proposer.make("task.accept", task2,
                             {"task_id": task2, "lease_id": "lease-b",
                              "expiry": (datetime.now(timezone.utc)
                                         + timedelta(seconds=300)).isoformat()},
                             causation=MessageEnvelope(**offer2))
        assert proposer.send(acc2)[0] == 202
        pp2 = {"command": command2, "tier": "R0", "p": 0.41}
        prop2 = proposer.make("task.proposal", task2,
                              {"task_id": task2, "lease_id": "lease-b",
                               "proposal": pp2, "output_digest": _digest(pp2)},
                              causation=acc2)
        assert proposer.send(prop2)[0] == 202
        _, feed = _get_json(seam_base, "/events?since=0")
        status, body = _post_json(seam_base, "/approval",
                                  {"id": feed["pending"]["id"], "approved": False})
        assert status == 200 and body["approved"] is False
        _, view = _get_json(agent_base, "/v1/task/%s" % task2)
        assert view["state"] == "failed"
        _, chron = _get_json(seam_base, "/chronicle?path=%s&at_t=%f"
                             % (ledger, time.time() + 5))
        assert chron["reconstructed_at_t"]["counts"] == {"proposed": 2,
                                                         "approved": 1,
                                                         "rejected": 1}

        # THE GATE, strongest form: the proxy's views are byte-equal to the
        # dock's own functions running over the same ledger — the dock code
        # is UNCHANGED and renders the agent-server ledger
        dock = SeamProxy._load_dock()
        assert proxy.chronicle(ledger) == dock.chronicle_report(Path(ledger))
        assert proxy.ledger_tail(ledger, 50) == dock.ledger_tail(Path(ledger), 50)

        # ledger purity: the wire carried ONLY the 12 protocol types
        wire_types = {r["event_type"] for r in srv.ledger.iter_records()
                      if r.get("event_type") in PROTOCOL_TYPES}
        assert wire_types == {"task.offer", "task.accept", "task.proposal",
                              "task.review", "task.outcome"}
    finally:
        agent_httpd.shutdown()
        agent_httpd.server_close()
        seam_httpd.shutdown()
        seam_httpd.server_close()


# --- seam contract shapes (the dock's exact error/feeding contract) -----------

def test_seam_proxy_contract_shapes(tmp_path):
    ledger = str(tmp_path / "agent-ledger.jsonl")
    # a manifest whose only agent CANNOT propose: the offer stays queued,
    # the pending still arms (the dock sees approval_request immediately)
    mf = _write_manifest(tmp_path / "agents.json",
                         [("agent.other", ["repo.read"], 2, 1800.0)])
    srv = AgentServer(ledger_path=ledger, task_key=TASK_KEY,
                      authority_token=AUTH_TOKEN, now=time.time,
                      manifest_path=mf)
    proxy = SeamProxy(srv, TASK_KEY)
    seam_httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_seam_handler(proxy))
    seam_base = _start(seam_httpd)
    try:
        status, body = _post_json(seam_base, "/propose", {"command": "  "})
        assert status == 400 and body == {"ok": False, "error": "empty command"}

        status, body = _post_json(seam_base, "/propose",
                                  {"command": "ls -la", "edit": {"x": 1}})
        assert status == 200 and body["pending"] is True
        aid = body["id"]

        _, feed = _get_json(seam_base, "/events?since=0")
        assert "edit" not in feed["pending"]          # the seam pops it
        assert feed["pending"]["id"] == aid

        status, body = _post_json(seam_base, "/approval", {"id": "nope"})
        assert status == 400 and body["error"] == "id must be an int"
        status, body = _post_json(seam_base, "/approval", {"id": 999})
        assert status == 409 and body["error"] == "no such pending approval"

        status, body = _get_json(seam_base, "/nope")
        assert status == 404 and body["error"] == "not found"
        _, health = _get_json(seam_base, "/health")
        assert health["ok"] is True and health["pending"] is True

        # no proposer yet: the offer is queued (nobody covers the capability),
        # the approval still closes the task through review + outcome
        offers = [r for r in srv.ledger.iter_records()
                  if r.get("event_type") == "task.offer"]
        assert len(offers) == 1
        status, body = _post_json(seam_base, "/approval", {"id": aid,
                                                           "approved": True})
        assert status == 200 and body["approved"] is True
        view = srv.task_view(body["task_id"])
        assert view["state"] == "done"
        assert [h["type"] for h in view["history"]] == [
            "task.offer", "task.review", "task.outcome"]

        # ledger purity: only the 12 protocol types + the closed apparatus set
        allowed = PROTOCOL_TYPES | {"seam.approval_request", "seam.approval",
                                    "server.refusal"}
        bad = sorted({r["event_type"] for r in srv.ledger.iter_records()
                      if r.get("event_type") not in allowed})
        assert bad == []
    finally:
        seam_httpd.shutdown()
        seam_httpd.server_close()
