# qa/numbat-protocol/test_scheduler_recovery.py
"""SPEC-38 M2 tests: manifest registry + capability match, caps, overflow
requeue, and boot replay (scheduler + recovery).

Pure core tests use the injectable clock and the default inbox sink; the
M2 GATE drives the REAL HTTP server on an ephemeral loopback port, kills
it mid-task, restarts on the SAME ledger, and asserts — from the ledger
alone — that the task re-offers exactly once: no duplicate execution, no
stranded task. Offline per THE TESTING LAW except loopback HTTP.
"""
import dataclasses
import json
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

_QA_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (_QA_ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from agent_server import AgentServer, ManifestError, load_manifest
from jev_abi import Ledger
from protocol import (MessageEnvelope, envelope_hash, make_control,
                      make_message, sign)

TASK_KEY = "numbat-task-fleet-key"
AUTH_TOKEN = "authority-organ-token"


class _Clock:
    def __init__(self, t=1000.0):
        self.t = float(t)

    def __call__(self):
        return self.t


def _offer(clock, actor="agent.a", key=TASK_KEY, **over):
    p = {"objective": "Review proposed patch",
         "required_capabilities": ["repo.read", "repo.diff"],
         "deadline": None}
    p.update(over)
    env = make_message("task.offer", actor, "node-1", None, p)
    sign(env, key.encode("utf-8"))
    return env


def _signed(mtype, actor, task_id, payload, causation=None, node="node-2"):
    env = make_message(mtype, actor, node, task_id, payload,
                       causation_id=causation)
    sign(env, TASK_KEY.encode("utf-8"))
    return env


def _server(tmp_path, clock=None, now=None, **kw):
    return AgentServer(
        ledger_path=str(tmp_path / "agent-ledger.jsonl"),
        task_key=TASK_KEY, authority_token=AUTH_TOKEN,
        now=now or clock or _Clock(), **kw)


def _iso(clock, seconds):
    return (datetime.fromtimestamp(clock.t, tz=timezone.utc)
            + timedelta(seconds=seconds)).isoformat()


def _write_manifest(path, agents):
    """agents: [(agent_id, capabilities, max_concurrent_tasks, max_lease_s)]"""
    doc = {"agents": [{"agent_id": a, "capabilities": caps,
                       "max_concurrent_tasks": n, "max_lease_s": m}
                      for (a, caps, n, m) in agents]}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    return str(path)


def _records(srv):
    return list(srv.ledger.iter_records())


def _offers_for(records, task_id):
    return [r for r in records
            if r.get("event_type") == "task.offer" and r.get("task_id") == task_id]


# --- manifest registry + capability match (§3.6) -----------------------------

def test_manifest_capability_match_and_reload(tmp_path):
    mf = _write_manifest(tmp_path / "agents.json",
                         [("agent.a", ["repo.read"], 2, 1800.0),
                          ("agent.b", ["repo.read", "repo.diff"], 2, 1800.0)])
    clock = _Clock(1000.0)
    srv = _server(tmp_path, clock=clock, manifest_path=mf)

    # only agent.b covers repo.diff -> the offer routes to b, not a
    res = srv.submit(_offer(clock, required_capabilities=["repo.diff"]))
    assert res["status"] == 202 and res["body"]["queued"] is False
    got = srv.poll_inbox("agent.b")["events"]
    assert [e["type"] for e in got] == ["task.offer"]
    cur_b = srv.poll_inbox("agent.b")["last"]
    assert srv.poll_inbox("agent.a")["events"] == []

    # nobody covers gpu.tensor -> stays queued (queued:true), loud
    res = srv.submit(_offer(clock, required_capabilities=["gpu.tensor"]))
    assert res["status"] == 202 and res["body"]["queued"] is True
    tail = srv.poll_inbox("agent.b", since=cur_b)
    assert tail["events"] == []                        # nothing new for b
    assert srv.poll_inbox("agent.a")["events"] == []

    # manifest reload grants a gpu.tensor -> the next drain delivers there
    _write_manifest(mf, [("agent.a", ["repo.read", "gpu.tensor"], 2, 1800.0),
                         ("agent.b", ["repo.read", "repo.diff"], 2, 1800.0)])
    os.utime(mf, (time.time() + 10, time.time() + 10))   # force an mtime change
    drained = srv.poll_inbox("agent.a")["events"]
    assert [e["type"] for e in drained] == ["task.offer"]
    assert drained[0]["payload"]["required_capabilities"] == ["gpu.tensor"]
    assert drained[0]["payload"]["objective"] == "Review proposed patch"


def test_manifest_shape_fails_loud(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"agents": [{"agent_id": "a", "wat": 1}]}', encoding="utf-8")
    try:
        load_manifest(str(bad))
        raise AssertionError("expected ManifestError")
    except ManifestError as exc:
        assert "unknown keys" in str(exc)
    dup = _write_manifest(tmp_path / "dup.json",
                          [("a", [], 1, 1800.0), ("a", [], 1, 1800.0)])
    try:
        load_manifest(dup)
        raise AssertionError("expected ManifestError")
    except ManifestError as exc:
        assert "twice" in str(exc)


def test_inflight_cap_stops_new_offers(tmp_path):
    mf = _write_manifest(tmp_path / "agents.json",
                         [("agent.b", ["repo.read"], 1, 1800.0)])
    clock = _Clock(1000.0)
    srv = _server(tmp_path, clock=clock, manifest_path=mf)

    offer1 = _offer(clock, required_capabilities=["repo.read"])
    task1 = srv.submit(offer1)["body"]["task_id"]
    first = srv.poll_inbox("agent.b")
    assert [e["type"] for e in first["events"]] == ["task.offer"]
    cur = first["last"]
    acc = _signed("task.accept", "agent.b", task1,
                  {"task_id": task1, "lease_id": "l-1", "expiry": _iso(clock, 300)},
                  causation=offer1)
    assert srv.submit(acc)["status"] == 202

    # b is at its cap (1 live lease): a capped agent stops receiving new offers
    offer2 = _offer(clock, required_capabilities=["repo.read"])
    res = srv.submit(offer2)
    assert res["status"] == 202 and res["body"]["queued"] is True
    tail = srv.poll_inbox("agent.b", since=cur)
    assert tail["events"] == []

    # the outcome closes the lease -> the queued offer flows on the next drain
    out = _signed("task.outcome", "agent.b", task1,
                  {"task_id": task1, "outcome": "success",
                   "output_digest": "ab" * 32, "notes": "done"}, causation=acc)
    assert srv.submit(out)["status"] == 202
    drained = srv.poll_inbox("agent.b", since=cur)["events"]
    assert [e["type"] for e in drained] == ["task.offer"]
    assert drained[0]["message_id"] == offer2.message_id   # delivered verbatim


def test_manifest_per_agent_max_lease_s(tmp_path):
    mf = _write_manifest(tmp_path / "agents.json",
                         [("agent.b", ["repo.read"], 2, 60.0)])
    clock = _Clock(1000.0)
    srv = _server(tmp_path, clock=clock, manifest_path=mf)
    offer = _offer(clock, required_capabilities=["repo.read"])
    task_id = srv.submit(offer)["body"]["task_id"]
    assert srv.poll_inbox("agent.b")["events"] != []

    # past the AGENT's own max_lease_s (60s) -> lease-conflict, loud
    long_acc = _signed("task.accept", "agent.b", task_id,
                       {"task_id": task_id, "lease_id": "l-long",
                        "expiry": _iso(clock, 300)}, causation=offer)
    res = srv.submit(long_acc)
    assert res["status"] == 409 and res["body"]["error"] == "lease-conflict"
    assert srv.leases_view("agent.b")["leases"] == []

    # within it -> leased
    ok_acc = _signed("task.accept", "agent.b", task_id,
                     {"task_id": task_id, "lease_id": "l-ok",
                      "expiry": _iso(clock, 30)}, causation=offer)
    assert srv.submit(ok_acc)["status"] == 202
    leases = srv.leases_view("agent.b")["leases"]
    assert len(leases) == 1 and leases[0]["lease_id"] == "l-ok"


# --- overflow: never silent, oldest unacked offer returns to the pool --------

def test_overflow_requeues_oldest_unacked_and_suspends(tmp_path):
    clock = _Clock(1000.0)
    srv = _server(tmp_path, clock=clock, inbox_max=2)
    srv.poll_inbox("agent.b")                       # b registers itself first

    offer1 = _offer(clock)
    task1 = srv.submit(offer1)["body"]["task_id"]
    offer2 = _offer(clock)
    task2 = srv.submit(offer2)["body"]["task_id"]
    assert srv.task_view(task1)["state"] == "offered"
    assert srv.task_view(task2)["state"] == "offered"

    # third offer into a full inbox: loud refusal, suspension, and the
    # OLDEST UNACKED offer (task1) returns to the pool
    offer3 = _offer(clock)
    res = srv.submit(offer3)
    assert res["status"] == 202 and res["body"]["queued"] is True
    refusals = srv.refusal_records()
    assert [r["reason"] for r in refusals] == ["inbox-overflow"]
    assert refusals[0]["envelope_hash"] == envelope_hash(offer3)
    assert "returned to the pool" in refusals[0]["detail"]
    assert srv.task_view(task1)["state"] == "queued"   # evicted to the pool
    assert srv.task_view(task2)["state"] == "offered"
    inbox_b = srv.poll_inbox("agent.b")
    assert [e["message_id"] for e in inbox_b["events"]] == [offer2.message_id]
    b_cursor = inbox_b["last"]

    # task1 is re-offered with a FRESH key, same correlation — to another agent
    # (b is suspended from new offers until it drains; a registers by polling)
    ra = srv.poll_inbox("agent.a")
    drained = ra["events"]
    reoffers = [e for e in drained if e["task_id"] == task1]
    assert len(reoffers) == 1
    assert reoffers[0]["payload"]["idempotency_key"] != offer1.payload["idempotency_key"]
    assert reoffers[0]["correlation_id"] == offer1.correlation_id
    assert sorted(e["message_id"] for e in drained) == sorted(
        [reoffers[0]["message_id"], offer3.message_id])
    srv.poll_inbox("agent.a", since=ra["last"])        # a acks: nothing unacked left

    # acking (a poll with since past the inbox) drains b below the bound
    # -> suspension lifts, offers flow to b again once a is quarantined
    assert b_cursor > 0
    srv.poll_inbox("agent.b", since=b_cursor)
    block = make_control("agent.quarantine", "authority.organ", "agent.a",
                         "take a out of the pool", AUTH_TOKEN)
    assert srv.submit(block)["status"] == 202
    offer4 = _offer(clock, actor="agent.owner")     # a itself is quarantined
    res4 = srv.submit(offer4)
    assert res4["body"]["queued"] is False             # delivered to b again
    got = srv.poll_inbox("agent.b", since=b_cursor)["events"]
    assert [e["message_id"] for e in got] == [offer4.message_id]


# --- boot replay (§3.3): the ledger is the only durable state ----------------

def test_boot_replay_rebuilds_state_from_ledger_alone(tmp_path):
    clock = _Clock(1000.0)
    srv1 = _server(tmp_path, clock=clock)
    srv1.poll_inbox("agent.b")

    offer1 = _offer(clock)
    task1 = srv1.submit(offer1)["body"]["task_id"]
    acc = _signed("task.accept", "agent.b", task1,
                  {"task_id": task1, "lease_id": "l-1", "expiry": _iso(clock, 300)},
                  causation=offer1)
    assert srv1.submit(acc)["status"] == 202           # killed MID-TASK
    prog = _signed("task.progress", "agent.b", task1,
                   {"task_id": task1, "lease_id": "l-1", "progress": "working"},
                   causation=acc)
    assert srv1.submit(prog)["status"] == 202

    offer2 = _offer(clock)
    task2 = srv1.submit(offer2)["body"]["task_id"]     # a second, DONE task
    out = _signed("task.outcome", "agent.b", task2,
                  {"task_id": task2, "outcome": "success",
                   "output_digest": "cd" * 32, "notes": "done"}, causation=offer2)
    assert srv1.submit(out)["status"] == 202

    block = make_control("agent.quarantine", "authority.organ", "agent.c",
                         "suspected tampering", AUTH_TOKEN)
    assert srv1.submit(block)["status"] == 202         # a quarantined agent
    pre = {t: srv1.task_view(t)["state"] for t in (task1, task2)}
    assert pre == {task1: "leased", task2: "done"}

    # ---- KILL: no graceful flush exists; the ledger is the only state ----
    del srv1, acc, prog, out
    srv2 = _server(tmp_path, clock=clock)              # restart on the same ledger

    # dedup survives: replaying ANY pre-kill envelope is a duplicate —
    # a restart never re-executes a delivered message
    for env in (offer1, offer2):
        res = srv2.submit(dataclasses.asdict(env))
        assert res["status"] == 200 and res["body"]["duplicate"] is True
        assert res["body"]["message_id"] == env.message_id

    # the quarantine set survives: agent.c is refused loud, with a record
    cenv = _offer(clock, actor="agent.c")
    res = srv2.submit(cenv)
    assert res["status"] == 403 and res["body"]["error"] == "actor-blocked"
    assert srv2.refusal_records()[-1]["reason"] == "actor-blocked"

    # the DONE task is NOT re-offered; offers are in-memory only
    assert len(_offers_for(_records(srv2), task2)) == 1
    assert srv2.leases_view()["leases"] == []
    assert srv2.task_view(task2)["state"] == "done"

    # the mid-task task re-offers EXACTLY ONCE, at the first drain:
    # fresh idempotency_key, same correlation_id, objective verbatim
    drained = srv2.poll_inbox("agent.b")["events"]
    reoffers = [e for e in drained if e["task_id"] == task1]
    assert len(reoffers) == 1
    re = reoffers[0]
    assert re["type"] == "task.offer"
    assert re["payload"]["idempotency_key"] != offer1.payload["idempotency_key"]
    assert re["correlation_id"] == offer1.correlation_id
    assert re["payload"]["objective"] == offer1.payload["objective"]
    assert re["task_id"] == task1
    offers = _offers_for(_records(srv2), task1)
    assert len(offers) == 2                             # original + exactly one
    assert offers[1]["causation_id"] == offers[0]["decision_id"]
    assert srv2.task_view(task1)["state"] == "offered"


def test_boot_reoffer_cap_closes_task(tmp_path):
    clock = _Clock(1000.0)
    srv1 = _server(tmp_path, clock=clock)
    srv1.poll_inbox("agent.b")
    offer = _offer(clock)
    task_id = srv1.submit(offer)["body"]["task_id"]

    # three expiry -> re-offer rounds (cap 3), each accept leasing again
    cause, n = offer, 0
    for n in range(1, 4):
        acc = _signed("task.accept", "agent.b", task_id,
                      {"task_id": task_id, "lease_id": "l-%d" % n,
                       "expiry": _iso(clock, 300)}, causation=cause)
        assert srv1.submit(acc)["status"] == 202
        clock.t += 301.0                                # past expiry
        drained = srv1.poll_inbox("agent.b")["events"]  # sweep + re-offer
        fresh = [e for e in drained if e["type"] == "task.offer"]
        assert len(fresh) == 1
        cause = MessageEnvelope(**fresh[0])

    # ---- KILL before the fourth sweep ----
    del srv1, acc
    srv2 = _server(tmp_path, clock=clock)               # boot on the same ledger
    assert len(_offers_for(_records(srv2), task_id)) == 4   # 1 offer + 3 re-offers
    failed = [r for r in _records(srv2) if r.get("event_type") == "task-failed"]
    assert len(failed) == 1                             # closed AT BOOT, once
    assert failed[0]["reason"] == "reoffer-cap-exceeded"
    assert srv2.task_view(task_id)["state"] == "failed"
    # no stranded re-offer past the cap
    assert all(e["type"] != "task.offer"
               for e in srv2.poll_inbox("agent.b")["events"])


# --- M2 GATE: kill mid-task over real HTTP, restart on the same ledger -------

def _fetch(req):
    import urllib.error
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


class _Agent:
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
    from agent_server import make_handler
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(srv))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, "http://127.0.0.1:%d" % httpd.server_address[1]


def test_m2_gate_kill_mid_task_restart_reoffers_exactly_once(tmp_path):
    mf = _write_manifest(tmp_path / "agents.json",
                         [("agent.worker", ["repo.read", "repo.diff"], 2, 1800.0)])
    ledger = str(tmp_path / "agent-ledger.jsonl")

    # ---- first life ----
    srv_a = AgentServer(ledger_path=ledger, task_key=TASK_KEY,
                        authority_token=AUTH_TOKEN, now=time.time,
                        manifest_path=mf)
    httpd_a, base_a = _start_http(srv_a)
    try:
        owner, worker = _Agent(base_a, "agent.owner"), _Agent(base_a, "agent.worker")

        # a fully DONE task pre-kill (boot replay must NOT re-offer it)
        done_offer = owner.make("task.offer", None,
                                {"objective": "Trivial task",
                                 "required_capabilities": ["repo.read"],
                                 "deadline": None})
        _, done_body = owner.send(done_offer)
        done_task = done_body["task_id"]
        events = worker.poll(wait_s=2)
        assert [e["type"] for e in events] == ["task.offer"]
        done_out = worker.make("task.outcome", done_task,
                               {"task_id": done_task, "outcome": "success",
                                "output_digest": "ef" * 32, "notes": "quick"},
                               causation=done_offer)
        assert worker.send(done_out)[0] == 202

        # the task that will be KILLED MID-TASK
        offer = owner.make("task.offer", None,
                           {"objective": "Review proposed patch",
                            "required_capabilities": ["repo.read", "repo.diff"],
                            "deadline": None})
        status, body = owner.send(offer)
        assert status == 202 and body["queued"] is False
        task_id = body["task_id"]
        events = worker.poll(wait_s=2)
        assert [e["type"] for e in events] == ["task.offer"]
        assert events[0]["message_id"] == offer.message_id   # delivered verbatim

        accept = worker.make("task.accept", task_id,
                             {"task_id": task_id, "lease_id": "lease-1",
                              "expiry": (datetime.now(timezone.utc)
                                         + timedelta(seconds=300)).isoformat()},
                             causation=offer)
        assert worker.send(accept)[0] == 202            # leased...
        progress = worker.make("task.progress", task_id,
                               {"task_id": task_id, "lease_id": "lease-1",
                                "progress": "mid-flight"}, causation=accept)
        assert worker.send(progress)[0] == 202          # ...and MID-TASK
        pre_view = owner._get("/v1/task/%s" % task_id)[1]
        assert pre_view["state"] == "leased"
    finally:
        httpd_a.shutdown()                              # ---- THE KILL ----
        httpd_a.server_close()

    # ---- second life on the SAME ledger ----
    srv_b = AgentServer(ledger_path=ledger, task_key=TASK_KEY,
                        authority_token=AUTH_TOKEN, now=time.time,
                        manifest_path=mf)
    httpd_b, base_b = _start_http(srv_b)
    try:
        worker2, owner2 = _Agent(base_b, "agent.worker"), _Agent(base_b, "agent.owner")

        # NO DUPLICATE EXECUTION: replaying the pre-kill accept is a duplicate
        status, body = worker2.send(accept)
        assert status == 200 and body["duplicate"] is True
        assert body["message_id"] == accept.message_id

        # NO STRANDED TASK: the worker receives exactly ONE re-offer
        events = worker2.poll(wait_s=2)
        assert [e["type"] for e in events] == ["task.offer"]
        re = events[0]
        assert re["task_id"] == task_id
        assert re["correlation_id"] == offer.correlation_id
        assert re["payload"]["objective"] == offer.payload["objective"]  # verbatim
        assert re["payload"]["idempotency_key"] != offer.payload["idempotency_key"]
        assert re["message_id"] != offer.message_id

        # ASSERTABLE FROM THE LEDGER ALONE: exactly one NEW offer record,
        # chained by causation to the original
        records = list(Ledger(ledger).iter_records())
        offers = _offers_for(records, task_id)
        assert len(offers) == 2
        assert offers[1]["causation_id"] == offers[0]["decision_id"]
        assert [r["event_type"] for r in records if r.get("task_id") == task_id] \
            == ["task.offer", "task.accept", "task.progress", "task.offer"]

        # recovery completes: accept the re-offer, drive it to outcome
        acc2 = worker2.make("task.accept", task_id,
                            {"task_id": task_id, "lease_id": "lease-2",
                             "expiry": (datetime.now(timezone.utc)
                                        + timedelta(seconds=300)).isoformat()},
                            causation=MessageEnvelope(**re))
        assert worker2.send(acc2)[0] == 202
        outcome = worker2.make("task.outcome", task_id,
                               {"task_id": task_id, "outcome": "success",
                                "output_digest": "12" * 32, "notes": "done"},
                               causation=acc2)
        assert worker2.send(outcome)[0] == 202

        status, view = owner2._get("/v1/task/%s" % task_id)
        assert status == 200 and view["state"] == "done" and view["lease"] is None
        assert [h["type"] for h in view["history"]] == [
            "task.offer", "task.accept", "task.progress", "task.offer",
            "task.accept", "task.outcome"]

        # boot-replay EQUIVALENCE: a fresh process reading only the JSONL
        # reproduces each task's history, agreeing with the HTTP view
        fresh = AgentServer(ledger_path=ledger, task_key=TASK_KEY,
                            authority_token=AUTH_TOKEN, now=time.time,
                            manifest_path=mf)
        assert fresh.task_view(task_id) == view
        assert fresh.task_view(done_task)["state"] == "done"
        assert owner2._get("/v1/task/%s" % done_task)[1]["state"] == "done"
        # pre-kill the task was leased; after restart the lease is gone
        # (in-memory only) and the task re-offered — the spec'd difference
        assert pre_view["state"] == "leased" and view["state"] == "done"
    finally:
        httpd_b.shutdown()
        httpd_b.server_close()
