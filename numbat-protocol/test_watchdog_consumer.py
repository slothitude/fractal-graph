# qa/numbat-protocol/test_watchdog_consumer.py
"""SPEC-38 M4 gate tests: the fleet watchdog as a protocol citizen (§3.7.2).

The gate: a scripted dead-organ probe produces a `task.offer`, a healing
agent's outcome lands on the watchdog inbox, and the watchdog's ledger
vocabulary is unchanged — its DECISIONS stay in ITS OWN ledger (asserted
read-only against qa/fleet/watchdog.py), the agent-server ledger carries
only protocol traffic, and a watchdog-side ledger file is byte-unchanged
by the whole flow. Pure core + default inbox sink, offline per THE
TESTING LAW: fake clocks, temp ledgers, no network.
"""
import ast
import dataclasses
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

_QA_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (_QA_ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest

from agent_server import AgentServer
from protocol import make_message, sign
from watchdog_consumer import (FLEET_HEAL_CAPABILITY, WATCHDOG_ACTOR,
                               WatchdogProtocolClient, probe_objective)

TASK_KEY = "numbat-task-fleet-key"
AUTH_TOKEN = "authority-organ-token"

WATCHDOG_VOCAB = ("healed", "escalate-skipped", "verify-failed", "healthy")
APPARATUS_TYPES = ("lease.expired", "task-failed", "server.refusal")


class _Clock:
    def __init__(self, t=1000.0):
        self.t = float(t)

    def __call__(self):
        return self.t


def _manifest(path, agents):
    doc = {"agents": [{"agent_id": a, "capabilities": caps,
                       "max_concurrent_tasks": n, "max_lease_s": m}
                      for (a, caps, n, m) in agents]}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    return str(path)


def _rig(tmp_path, clock=None, authority_token=None):
    """Server + watchdog client over one temp ledger, a healing agent in the
    manifest covering fleet.heal."""
    clock = clock or _Clock()
    mf = _manifest(tmp_path / "agents.json",
                   [("agent.heal", [FLEET_HEAL_CAPABILITY], 2, 1800.0)])
    srv = AgentServer(ledger_path=str(tmp_path / "agent-ledger.jsonl"),
                      task_key=TASK_KEY, authority_token=AUTH_TOKEN,
                      now=clock, manifest_path=mf)
    client = WatchdogProtocolClient(srv, TASK_KEY, authority_token=authority_token,
                                    now=clock)
    return srv, client, clock


def _signed(mtype, actor, task_id, payload, causation_id=None):
    env = make_message(mtype, actor, "heal-node", task_id, payload,
                       causation_id=causation_id)
    sign(env, TASK_KEY.encode("utf-8"))
    return env


def _iso(clock, seconds):
    return (datetime.fromtimestamp(clock.t, tz=timezone.utc)
            + timedelta(seconds=seconds)).isoformat()


def _types(srv):
    return [r["event_type"] for r in srv.ledger.iter_records()]


def _heal(srv, offer, clock, outcome="success"):
    """A healing agent does its whole round from ITS inbox alone — accept,
    progress, outcome — and holds nothing but the task key."""
    events = srv.poll_inbox("agent.heal")["events"]
    got = [e for e in events if e["type"] == "task.offer"
           and e["message_id"] == offer.message_id]
    assert len(got) == 1
    task_id = got[0]["message_id"]   # an offer owns its task: its message_id
    acc = _signed("task.accept", "agent.heal", task_id,
                  {"task_id": task_id, "lease_id": "lease-h1",
                   "expiry": _iso(clock, 300)}, causation_id=offer.message_id)
    assert srv.submit(acc)["status"] == 202
    prog = _signed("task.progress", "agent.heal", task_id,
                   {"task_id": task_id, "lease_id": "lease-h1",
                    "progress": "probing the organ"}, causation_id=acc)
    assert srv.submit(prog)["status"] == 202
    out = _signed("task.outcome", "agent.heal", task_id,
                  {"task_id": task_id, "outcome": outcome,
                   "output_digest": "ab" * 32,
                   "notes": "organ restarted, health green"},
                  causation_id=prog)
    assert srv.submit(out)["status"] == 202
    return task_id, out


def _watchdog_decisions_from_source():
    """Read-only: the DECISIONS vocabulary straight out of qa/fleet/watchdog.py
    (we never edit the watchdog; we assert its vocabulary is unchanged)."""
    path = os.path.join(_QA_ROOT, "fleet", "watchdog.py")
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    m = re.search(r"^DECISIONS = (\([^)]*\))", src, re.M)
    assert m, "DECISIONS tuple not found in fleet/watchdog.py"
    return ast.literal_eval(m.group(1))


# --- the M4 gate: dead probe -> task.offer; outcome -> watchdog inbox --------

def test_gate_dead_probe_offers_and_outcome_lands_on_watchdog_inbox(tmp_path):
    # a watchdog-side ledger (its own vocabulary, its own file) exists BEFORE
    # the flow — the flow must leave it byte-unchanged
    watchdog_ledger = tmp_path / "watchdog-rounds.jsonl"
    watchdog_ledger.write_text(
        json.dumps({"round": 1, "decision": "healed", "gate_mode": "watchdog"})
        + "\n", encoding="utf-8")
    before = watchdog_ledger.read_bytes()

    srv, client, clock = _rig(tmp_path, authority_token=AUTH_TOKEN)

    # a HEALTHY probe escalates nothing: no offer, no traffic, no records
    assert client.escalate({"name": "d1", "up": True,
                            "detail": "health ok"}) is None
    assert _types(srv) == []

    # THE SCRIPTED DEAD-ORGAN PROBE -> a task.offer to a healing agent
    row = {"name": "d1-organ", "up": False,
           "detail": "health: connection refused"}
    out = client.escalate(row)
    task_id, offer = out["task_id"], out["offer"]
    assert out["task_id"] == offer.message_id          # an offer owns its task
    assert offer.actor_id == WATCHDOG_ACTOR
    assert offer.payload["objective"] == probe_objective(row)
    assert offer.payload["required_capabilities"] == [FLEET_HEAL_CAPABILITY]
    res = srv.submit(dataclasses.asdict(offer))
    assert res["status"] == 200 and res["body"]["duplicate"] is True  # already in
    assert srv.task_view(task_id)["state"] == "offered"

    # the healing agent's round lands its outcome ON THE WATCHDOG INBOX
    tid, outcome = _heal(srv, offer, clock)
    assert tid == task_id
    frame = client.outcomes()
    kinds = [e["type"] for e in frame["events"]]
    assert kinds == ["task.accept", "task.progress", "task.outcome"]
    landed = frame["events"][-1]
    assert landed["task_id"] == task_id
    assert landed["actor_id"] == "agent.heal"
    assert landed["payload"]["outcome"] == "success"
    assert landed["message_id"] == outcome.message_id
    assert srv.task_view(task_id)["state"] == "done"
    assert srv.leases_view("agent.heal")["leases"] == []

    # cursor discipline: no replay of what the watchdog already read
    again = client.outcomes(since=frame["last"])
    assert again["events"] == []

    # THE VOCABULARY LAW: the agent-server ledger carries ONLY protocol
    # traffic — never a watchdog decision word — and the watchdog's own
    # ledger file is byte-unchanged
    assert _watchdog_decisions_from_source() == WATCHDOG_VOCAB
    assert not (set(_types(srv)) & set(WATCHDOG_VOCAB))
    assert watchdog_ledger.read_bytes() == before


# --- escalation hygiene -------------------------------------------------------

def test_escalation_rows_fail_loud_and_the_objective_is_the_probe(tmp_path):
    srv, client, _ = _rig(tmp_path)
    # malformed rows raise before anything is built or ledgered
    for bad in ({"up": False},                        # no name
                {"name": "", "up": False},            # empty name
                {"name": "d1", "up": "no"},           # up not a bool
                {"name": "d1", "up": False, "extra": 1},   # unknown key
                {"name": "d1", "up": False, "detail": 7},  # detail not a str
                "d1 down", "发现异常", None):
        with pytest.raises(RuntimeError):
            client.escalate(bad)
    assert _types(srv) == []

    # the objective IS the probe state, verbatim and capped
    long_row = {"name": "d1", "up": False, "detail": "x" * 5000}
    obj = probe_objective(long_row)
    assert obj == ("heal d1: down (%s)" % ("x" * 5000))[:2000]
    assert len(obj) <= 2000
    out = client.escalate(long_row)
    assert out["offer"].payload["objective"] == obj
    assert srv.submit(out["offer"])["status"] == 200   # replay -> duplicate


def test_each_escalation_cycle_is_a_new_task(tmp_path):
    srv, client, _ = _rig(tmp_path)
    row = {"name": "d1", "up": False, "detail": "health: timeout"}
    first = client.escalate(row)
    second = client.escalate(row)
    assert first["task_id"] != second["task_id"]
    assert (first["offer"].payload["idempotency_key"]
            != second["offer"].payload["idempotency_key"])
    # both routed to the healing agent (under cap), both traceable as offers
    assert srv.intake_records_of("task.offer") is not None
    offers = [r for r in srv.intake_records_of("task.offer")]
    assert len(offers) == 2
    assert srv.task_view(first["task_id"])["state"] == "offered"
    assert srv.task_view(second["task_id"])["state"] == "offered"


# --- the authority verbs (§3.7.2: quarantine/cancel when it holds the token) --

def test_authority_verbs_need_the_token_and_then_apply(tmp_path):
    # token-less watchdog: quarantine/cancel fail loud, nothing ledgered
    srv, client, clock = _rig(tmp_path)
    with pytest.raises(RuntimeError):
        client.quarantine("agent.heal", "no token")
    with pytest.raises(RuntimeError):
        client.cancel("some-task", "no token")
    assert _types(srv) == []

    # holding the token: a quarantine BLOCKS the target at intake
    client2 = WatchdogProtocolClient(srv, TASK_KEY, authority_token=AUTH_TOKEN,
                                     now=clock)
    env = client2.quarantine("agent.heal", "organ misbehaving")
    assert env.type == "agent.quarantine" and env.node_id == "authority"
    assert _types(srv)[-1] == "agent.quarantine"
    row = {"name": "d2", "up": False, "detail": "down"}
    esc = client2.escalate(row)              # the watchdog itself is not blocked
    assert esc is not None
    blocked = _signed("task.offer", "agent.heal", None,
                      {"objective": "anything",
                       "required_capabilities": [], "deadline": None})
    res = srv.submit(blocked)
    assert res["status"] == 403 and res["body"]["error"] == "actor-blocked"
    refusals = [r for r in srv.refusal_records() if r["reason"] == "actor-blocked"]
    assert len(refusals) == 1 and refusals[0]["actor_id"] == "agent.heal"

    # task.cancel closes one of the watchdog's own tasks
    env = client2.cancel(esc["task_id"], "superseded by a manual restart")
    assert env.type == "task.cancel" and env.task_id == esc["task_id"]
    assert srv.task_view(esc["task_id"])["state"] == "cancelled"
    # the cancel is copied to the target's inbox (the task's originator = us)
    frame = client2.outcomes()
    assert frame["events"][-1]["type"] == "task.cancel"
