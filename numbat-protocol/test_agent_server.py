# qa/numbat-protocol/test_agent_server.py
"""SPEC-38 §3.8 minimal interoperability test set + M1 HTTP gate.

The 4 interop tests are pure and offline per THE TESTING LAW: an
AgentServer core with an injectable clock and an injected dispatch sink —
no network. The M1 gate test drives two fake agents through the REAL HTTP
server on an ephemeral loopback port (127.0.0.1:0) and shuts it down
cleanly afterwards.
"""
import dataclasses
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_server import AgentServer
from protocol import (MessageEnvelope, envelope_hash, lease_valid,
                      make_control, make_message, sign, verify)

TASK_KEY = "numbat-task-fleet-key"
AUTH_TOKEN = "authority-organ-token"


class _Clock:
    """Injectable clock: the server's `now` reads t; tests move it by hand."""

    def __init__(self, t=1000.0):
        self.t = float(t)

    def __call__(self):
        return self.t


def _offer_payload(**over):
    p = {"objective": "Review proposed patch",
         "required_capabilities": ["repo.read", "repo.diff"],
         "deadline": None}
    p.update(over)
    return p


def _offer(clock, actor="agent.a", key=TASK_KEY, **over):
    env = make_message("task.offer", actor, "node-1", None, _offer_payload(**over))
    sign(env, key.encode("utf-8"))
    return env


def _server(tmp_path, clock=None, now=None, **kw):
    srv = AgentServer(ledger_path=str(tmp_path / "agent-ledger.jsonl"),
                      task_key=TASK_KEY, authority_token=AUTH_TOKEN,
                      now=now or clock or _Clock(), **kw)
    return srv


def _iso(clock, seconds):
    return (datetime.fromtimestamp(clock.t, tz=timezone.utc)
            + timedelta(seconds=seconds)).isoformat()


def _records(srv):
    return list(srv.ledger.iter_records())


# --- §3.8 test 1: envelope round-trip ----------------------------------------

def test_interop_round_trip_survives_the_wire(tmp_path):
    env = _offer(_Clock())
    body = envelope_hash(env)
    # make_message -> asdict -> JSON bytes -> json.loads -> reconstruct
    wire = json.dumps(dataclasses.asdict(env)).encode("utf-8")
    back = MessageEnvelope(**json.loads(wire.decode("utf-8")))
    assert envelope_hash(back) == body
    assert verify(back, TASK_KEY.encode("utf-8")) is True

    # the server accepts exactly what the client hashed — submit the
    # JSON-tripped dict, not the original object
    srv = _server(tmp_path)
    res = srv.submit(json.loads(wire.decode("utf-8")))
    assert res["status"] == 202
    assert res["body"]["ok"] is True and res["body"]["duplicate"] is False
    assert res["body"]["envelope_hash"] == body
    assert res["body"]["task_id"] == env.message_id   # offer takes its message_id
    rec = srv.intake_records_of("task.offer")[0]
    assert rec["envelope_hash"] == body


# --- §3.8 test 2: signature reject -------------------------------------------

def test_interop_signature_reject_fails_loud(tmp_path):
    dispatched = []
    srv = _server(tmp_path, dispatch=lambda a, e: dispatched.append((a, e)))

    # task envelope under the WRONG key
    env = make_message("task.offer", "agent.a", "node-1", None, _offer_payload())
    sign(env, b"not-the-fleet-key")
    res = srv.submit(env)
    assert res["status"] == 401 and res["body"]["error"] == "bad-signature"

    # unsigned task envelope
    res = srv.submit(make_message("task.offer", "agent.a", "node-1", None,
                                  _offer_payload()))
    assert res["status"] == 401 and res["body"]["error"] == "bad-signature"

    # control signed with a NON-authority token -> control-no-authority
    forged = make_control("agent.quarantine", "agent.x", "agent.b",
                          "forged quarantine", "some-other-token")
    res = srv.submit(forged)
    assert res["status"] == 401
    assert res["body"]["error"] == "control-no-authority"

    # unsigned control -> same refusal, never dispatched
    unsigned = make_control("agent.pause", "agent.x", "agent.b",
                            "unsigned pause", AUTH_TOKEN)
    unsigned.signature = None
    res = srv.submit(unsigned)
    assert res["status"] == 401
    assert res["body"]["error"] == "control-no-authority"

    # refused traffic is visible forever + nothing was ever dispatched
    refusals = srv.refusal_records()
    assert [r["reason"] for r in refusals] == [
        "bad-signature", "bad-signature", "control-no-authority",
        "control-no-authority"]
    assert all(r["envelope_hash"] for r in refusals)
    assert dispatched == []
    assert srv.intake_records_of("task.offer") == []
    assert srv.health()["tasks_in_flight"] == 0


# --- §3.8 test 3: idempotent replay ------------------------------------------

def test_interop_idempotent_replay_dispatches_once(tmp_path):
    dispatched = []
    srv = _server(tmp_path, dispatch=lambda a, e: dispatched.append((a, e)))

    srv.poll_inbox("agent.b")                     # registers the agent
    offer = _offer(_Clock(), actor="agent.a")
    res = srv.submit(offer)
    assert res["status"] == 202 and res["body"]["queued"] is False
    task_id = res["body"]["task_id"]

    acc = make_message("task.accept", "agent.b", "node-2", task_id,
                       {"task_id": task_id, "lease_id": "l-1",
                        "expiry": _iso(_Clock(), 300)},
                       causation_id=offer)
    sign(acc, TASK_KEY.encode("utf-8"))
    first = srv.submit(acc)
    assert first["status"] == 202 and first["body"]["duplicate"] is False
    replay = srv.submit(dataclasses.asdict(acc))  # same bytes again
    assert replay["status"] == 200
    assert replay["body"] == {"ok": True, "duplicate": True,
                              "message_id": acc.message_id}

    # dispatch counted exactly once for the accept; exactly one intake record
    accepts = [e for _, e in dispatched if e.type == "task.accept"]
    assert len(accepts) == 1 and accepts[0].message_id == acc.message_id
    intake = srv.intake_records_of("task.accept")
    assert len(intake) == 1 and intake[0]["decision_id"] == acc.message_id
    # nothing re-executed: the lease exists once, no duplicate offer either
    assert len(srv.leases_view("agent.b")["leases"]) == 1
    assert srv.task_view(task_id)["state"] == "leased"


# --- §3.8 test 4: lease expiry ------------------------------------------------

def test_interop_lease_expiry_never_revives(tmp_path):
    clock = _Clock(1000.0)
    srv = _server(tmp_path, clock=clock)
    srv.poll_inbox("agent.b")

    offer = _offer(clock)
    res = srv.submit(offer)
    task_id = res["body"]["task_id"]
    offer_correlation = offer.correlation_id
    offer_key = offer.payload["idempotency_key"]

    acc = make_message("task.accept", "agent.b", "node-2", task_id,
                       {"task_id": task_id, "lease_id": "l-1",
                        "expiry": _iso(clock, 300)}, causation_id=offer)
    sign(acc, TASK_KEY.encode("utf-8"))
    assert srv.submit(acc)["status"] == 202
    assert srv.task_view(task_id)["state"] == "leased"
    leases = srv.leases_view("agent.b")["leases"]
    assert len(leases) == 1 and leases[0]["valid"] is True

    # clock past expiry: lease_valid false, lease gone, task back in the pool
    clock.t += 301.0
    expired = srv.leases_view("agent.b")["leases"]
    assert expired == []
    view = srv.task_view(task_id)
    assert view["state"] in ("queued", "offered")   # back in the pool / re-offered

    # the drain re-offers: NEW idempotency_key, SAME correlation_id. The v0.1
    # router (no manifest yet) delivers to the first known eligible agent —
    # both agents are known here, so look across both inboxes.
    events = (srv.poll_inbox("agent.b")["events"]
              + srv.poll_inbox("agent.a")["events"])
    reoffers = [e for e in events if e["type"] == "task.offer"
                and e["message_id"] != offer.message_id]
    assert len(reoffers) == 1
    re_env = reoffers[0]
    assert re_env["payload"]["idempotency_key"] != offer_key
    assert re_env["correlation_id"] == offer_correlation
    assert re_env["task_id"] == task_id
    assert re_env["payload"]["objective"] == offer.payload["objective"]  # verbatim

    # the expired lease can never re-validate: same lease_id again -> refused
    acc2 = make_message("task.accept", "agent.b", "node-2", task_id,
                        {"task_id": task_id, "lease_id": "l-1",
                         "expiry": _iso(clock, 300)})
    sign(acc2, TASK_KEY.encode("utf-8"))
    res = srv.submit(acc2)
    assert res["status"] == 409 and res["body"]["error"] == "lease-conflict"
    assert srv.leases_view("agent.b")["leases"] == []
    assert lease_valid(__import__("protocol").Lease(
        lease_id="l-1", task_id=task_id, agent_id="agent.b",
        expires=clock.t - 1.0), clock.t) is False
    # the expiry is ledgered
    assert any(r["event_type"] == "lease.expired" and r["lease_id"] == "l-1"
               for r in _records(srv))


# --- M1 gate: two fake agents over the real HTTP server -----------------------

def _fetch(req):
    """(status, body) for any response — error bodies are protocol frames too."""
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


class _Agent:
    """A fake agent that holds NOTHING but its name and the base URL — all
    state lives server-side; it only builds and posts its own envelopes."""

    def __init__(self, base, name):
        self.base = base.rstrip("/")
        self.name = name
        self.cursor = 0

    def _post(self, path, obj):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(obj).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        return _fetch(req)

    def _get(self, path):
        return _fetch(urllib.request.Request(self.base + path))

    def poll(self, wait_s=0):
        _, body = self._get("/v1/inbox?agent=%s&since=%d&wait_s=%s"
                            % (self.name, self.cursor, wait_s))
        self.cursor = body["last"]
        return body["events"]

    def send(self, env):
        return self._post("/v1/messages", dataclasses.asdict(env))

    def make(self, mtype, task_id, payload, causation=None):
        env = make_message(mtype, self.name, "node-" + self.name[-1], task_id,
                           payload, causation_id=causation)
        sign(env, TASK_KEY.encode("utf-8"))
        return env


def _start_http(srv):
    from agent_server import make_handler   # the M1 HTTP surface
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(srv))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, "http://127.0.0.1:%d" % httpd.server_address[1]


def test_http_two_agents_full_task_flow(tmp_path):
    srv = _server(tmp_path, now=time.time)
    httpd, base = _start_http(srv)
    try:
        owner, worker = _Agent(base, "agent.owner"), _Agent(base, "agent.worker")

        status, health = owner._get("/health")
        assert status == 200
        assert health["impl"] == "numbat-agent-server" and health["version"] == 1
        assert health["agents"] == 0

        # worker registers itself by polling (the owner is not known yet)
        assert worker.poll() == []
        assert owner._get("/health")[1]["agents"] == 1

        # 1. OFFER: originator offers the objective
        offer = owner.make("task.offer", None, _offer_payload())
        status, body = owner.send(offer)
        assert status == 202 and body["queued"] is False
        task_id = body["task_id"]
        assert task_id == offer.message_id

        # 2. ACCEPT: the worker learns of the task only via its inbox
        events = worker.poll(wait_s=2)
        assert [e["type"] for e in events] == ["task.offer"]
        offered = events[0]
        assert offered["message_id"] == offer.message_id
        assert offered["payload"]["objective"] == offer.payload["objective"]
        accept = worker.make("task.accept", task_id,
                             {"task_id": task_id, "lease_id": "lease-7",
                              "expiry": (datetime.now(timezone.utc)
                                         + timedelta(seconds=300)).isoformat()},
                             causation=offer)
        status, body = worker.send(accept)
        assert status == 202
        _, view = owner._get("/v1/task/%s" % task_id)
        assert view["state"] == "leased"
        assert view["lease"]["lease_id"] == "lease-7"
        assert view["lease"]["agent_id"] == "agent.worker"
        assert view["lease"]["valid"] is True

        # 3. PROGRESS: renews the live lease
        expires_before = owner._get("/v1/leases?agent=agent.worker")[1]["leases"][0]["expires"]
        progress = worker.make("task.progress", task_id,
                               {"task_id": task_id, "lease_id": "lease-7",
                                "progress": "shaping the proposal"},
                               causation=accept)
        assert worker.send(progress)[0] == 202
        expires_after = owner._get("/v1/leases?agent=agent.worker")[1]["leases"][0]["expires"]
        assert expires_after > expires_before

        # 4. PROPOSAL: digest over the proposal the worker proposes
        proposal_payload = {"patch": "+1 line"}
        digest_before = None
        proposal = worker.make(
            "task.proposal", task_id,
            {"task_id": task_id, "lease_id": "lease-7",
             "proposal": proposal_payload,
             "output_digest": __import__("hashlib").sha256(
                 json.dumps(proposal_payload, sort_keys=True,
                            separators=(",", ":")).encode("utf-8")).hexdigest()},
            causation=progress)
        assert worker.send(proposal)[0] == 202

        # 5. REVIEW: the owner learns everything from its own inbox alone
        events = owner.poll(wait_s=2)
        assert [e["type"] for e in events] == ["task.accept", "task.progress",
                                               "task.proposal"]
        got = events[-1]
        digest_after = __import__("hashlib").sha256(
            json.dumps(got["payload"]["proposal"], sort_keys=True,
                       separators=(",", ":")).encode("utf-8")).hexdigest()
        assert digest_after == got["payload"]["output_digest"]  # zero shared state
        review = owner.make("task.review", task_id,
                            {"task_id": task_id, "reviewing_agent": owner.name,
                             "proposal_digest": digest_after, "verdict": "pass",
                             "findings": "digest matches the proposal"},
                            causation=MessageEnvelope(**got))
        assert owner.send(review)[0] == 202

        # 6. OUTCOME: the worker closes the task
        outcome = worker.make("task.outcome", task_id,
                              {"task_id": task_id, "outcome": "success",
                               "output_digest": digest_after, "notes": "shipped"},
                              causation=proposal)
        assert worker.send(outcome)[0] == 202

        # the task is done, the lease closed, history from the ledger alone
        status, view = owner._get("/v1/task/%s" % task_id)
        assert status == 200
        assert view["state"] == "done" and view["lease"] is None
        assert [h["type"] for h in view["history"]] == [
            "task.offer", "task.accept", "task.progress", "task.proposal",
            "task.review", "task.outcome"]
        assert owner._get("/v1/leases")[1]["leases"] == []
        assert owner._get("/health")[1]["tasks_in_flight"] == 0

        # replay over the wire: same actor/type/key -> the original message_id
        status, body = worker.send(outcome)
        assert status == 200 and body["duplicate"] is True
        assert body["message_id"] == outcome.message_id
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_http_replay_and_auth_over_wire(tmp_path):
    srv = _server(tmp_path, now=time.time)
    httpd, base = _start_http(srv)
    try:
        agent = _Agent(base, "agent.w")
        assert agent.poll() == []

        # unsigned control over the wire: 401, never dispatched, refusal record
        control = make_control("agent.pause", "authority.organ", "agent.w",
                               "suspected tampering", AUTH_TOKEN)
        control.signature = None
        status, body = agent.send(control)
        assert status == 401 and body["error"] == "control-no-authority"
        assert len(srv.refusal_records()) == 1
        assert srv.refusal_records()[0]["reason"] == "control-no-authority"

        # malformed body + unknown path + unknown task, all loud
        req = urllib.request.Request(base + "/v1/messages", data=b"{not json",
                                     method="POST")
        try:
            urllib.request.urlopen(req, timeout=10)
            raise AssertionError("expected HTTPError")
        except urllib.error.HTTPError as e:
            assert e.code == 400 and json.loads(e.read())["error"] == "bad-json"
        status, body = agent._get("/v1/nosuch")
        assert status == 404 and body["error"] == "unknown-path"
        status, body = agent._get("/v1/task/does-not-exist")
        assert status == 404 and body["error"] == "unknown-task"

        # a good offer then an immediate duplicate replay
        offer = agent.make("task.offer", None, _offer_payload())
        status, first = agent.send(offer)
        assert status == 202 and first["duplicate"] is False
        status, again = agent.send(offer)
        assert status == 200 and again["duplicate"] is True
        assert again["message_id"] == first["message_id"]
        assert len(srv.intake_records_of("task.offer")) == 1
    finally:
        httpd.shutdown()
        httpd.server_close()
