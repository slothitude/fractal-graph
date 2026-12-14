"""Fleet journal tests — event kinds, replay, mutation detection (SPEC-36 M3).

M3 gate: verification passes on a recorded journal; replay reproduces the
same healed/skip/verify-failed counts the run returned; a one-byte mutation
is detected; all offline (fake organs injected through the registry, every
execution seam mocked, no network, no real kill).
"""
import os
import sys

_FLEET_DIR = os.path.dirname(os.path.abspath(__file__))
_DH_DIR = os.path.join(os.path.dirname(_FLEET_DIR), "decision-harness")
for _p in (_FLEET_DIR, _DH_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bootstrap

bootstrap.paths()

import pytest

import fleet_ledger
import fleet_registry
import watchdog
from fleet_ledger import EVENT_KINDS, FleetLedger, GATE_MODE, history_line, replay
from fleet_loop import run
from jev_abi.ledger import Ledger
from jev_abi.types import Answer, DecisionResult, SiteAnswers
from rounds import RoundLedger

SERVICES = {
    "d1": {"health_url": "http://127.0.0.1:8081/health", "port": 8081},
    "green-chicken": {"health_url": "http://127.0.0.1:8082/health", "port": 8082},
}

DOWN_ROWS = [
    {"name": "d1", "up": False, "detail": "connection refused"},
    {"name": "green-chicken", "up": True, "detail": "http 200 ok"},
    {"name": "host", "up": True, "detail": "disk free 210.0GB"}]
UP_ROWS = [
    {"name": "d1", "up": True, "detail": "http 200 ok"},
    {"name": "green-chicken", "up": True, "detail": "http 200 ok"},
    {"name": "host", "up": True, "detail": "disk free 210.0GB"}]

SUMMARY_KEYS = {"ts", "round", "proposer", "command", "command_hash",
                "risk_tier", "gate_mode", "verdicts", "decision",
                "exit_code", "output_tail", "duration_ms", "timed_out",
                "error", "record_hash"}


# ------------------------------------------------------------------- fakes --

def _result(p_yes, risk):
    answers = {}
    if p_yes is not None:
        answers["authorize"] = Answer(
            question_id="authorize", type="noul",
            probabilities={"yes": p_yes, "no": 1.0 - p_yes},
            confidence=0.9, p_yes=p_yes)
    if risk is not None:
        answers["risk"] = Answer(
            question_id="risk", type="score",
            probabilities={"1": 0.8, "2": 0.1, "3": 0.1},
            confidence=0.9, answer="safe", score=risk)
    return DecisionResult(
        decision_id="t", question_types={"authorize": "noul", "risk": "score"},
        sites={"fake": SiteAnswers(site="fake", answers=answers)}, agreement={})


class FakeDecider:
    def __init__(self, p_yes, risk):
        self.p_yes = p_yes
        self.risk = risk

    def decide(self, state, questions, timeout_s=None):
        return _result(self.p_yes, self.risk)


class FakeSensor:
    def __init__(self, rows):
        self._rows = rows

    def rows(self, services, probe=None):
        return [dict(r) for r in self._rows]


class FakeEscalation:
    def __init__(self, approved):
        self.approved = approved
        self.asks = []

    def ask(self, command, verdicts, timeout_s=600.0):
        self.asks.append({"command": command, "verdicts": dict(verdicts)})
        return self.approved


def _loop_decl(name, kind, make, host="rog", transport="local-proc",
               risk_tier="R0", **over):
    decl = {"name": name, "kind": kind, "host": host, "transport": transport,
            "health_probe": None, "risk_tier": risk_tier,
            "capacity": {"class": "test"}, "make": make}
    decl.update(over)
    return decl


@pytest.fixture
def registry():
    saved = dict(fleet_registry.ORGANS)
    fleet_registry.ORGANS.clear()
    for name, decl in saved.items():
        if decl["kind"] == "actuator":
            fleet_registry.ORGANS[name] = decl
    yield fleet_registry
    fleet_registry.ORGANS.clear()
    fleet_registry.ORGANS.update(saved)


def _register_sensor(registry, rows, name="fake-sensor"):
    sensor = FakeSensor(rows)
    registry.register(_loop_decl(name, "sensor", lambda: sensor))
    return sensor


def _register_r2_actuator(registry, name="restart_fakebox",
                          escalation_path="telegram"):
    op = {"cmd": "echo fake-restart", "verify": None}
    registry.register(_loop_decl(name, "actuator", lambda: op,
                                 risk_tier="R2", escalation_path=escalation_path,
                                 op=None))
    return op


def _mock_restart_prims(monkeypatch, calls, pid=4242):
    monkeypatch.setattr(watchdog.ops, "find_pid_by_port",
                        lambda port, output=None: pid)

    def fake_run(command, workspace, timeout_s=30, output_cap=8192):
        calls.append({"command": command, "workspace": workspace,
                      "timeout_s": timeout_s})
        return {"exit_code": 0, "output_tail": "taskkill ok", "duration_ms": 5,
                "timed_out": False}

    monkeypatch.setattr(watchdog.runner, "run_command", fake_run)
    monkeypatch.setattr(watchdog.subprocess, "Popen",
                        lambda cmd, **kwargs: None)


def _healed_run(tmp_path, monkeypatch, registry, cycles=1):
    _register_sensor(registry, DOWN_ROWS)
    _mock_restart_prims(monkeypatch, [])
    path = str(tmp_path / "healed.jsonl")
    summary = run(SERVICES, ledger=path, cycles=cycles,
                  decider=FakeDecider(0.95, 1.0), verifier=lambda url, w: True)
    return path, summary


def _summaries(records):
    return [r for r in records if not r.get("event")]


def _events(records):
    return [r for r in records if r.get("event")]


# ------------------------------------------------------- the M2 shape holds --

def test_summary_rows_keep_the_m2_shape(tmp_path, monkeypatch, registry):
    """Summary rows stay exactly the M2 record (no `event` key) and event
    rows add exactly `event` + `service` to that shape — one file, one
    chain, two row shapes, and RoundLedger.summary() still reads both."""
    path, summary = _healed_run(tmp_path, monkeypatch, registry)
    records = list(Ledger(path).iter_records())
    summaries, events = _summaries(records), _events(records)
    assert all(set(r) == SUMMARY_KEYS for r in summaries)
    assert all(set(r) == SUMMARY_KEYS | {"event", "service"} for r in events)
    assert all(r["decision"] is None for r in events)   # outcomes = summary rows
    assert all(r["gate_mode"] == GATE_MODE == "fleet" for r in records)
    # RoundLedger still reads the whole journal; event rows carry no
    # decision vocabulary, so they land under None (outcomes come from
    # replay, which pairs the events)
    counts = RoundLedger(path).summary()
    assert counts == {"rounds": len(records),
                      "by_decision": {"healed": len(summaries),
                                      None: len(events)}}


def test_event_kinds_are_the_spec_vocabulary():
    """§3.3: registry-change, probe, decision, act, verify, escalate —
    and log_event refuses anything else (deny-by-default)."""
    assert EVENT_KINDS == ("registry-change", "probe", "decision", "act",
                           "verify", "escalate")
    fl = FleetLedger(str(__file__))       # path is irrelevant: refusal first
    with pytest.raises(ValueError, match="unknown event kind"):
        fl.log_event("mutate", verdicts={})
    with pytest.raises(ValueError):
        fl.log_event("OBSERVE", verdicts={})


def test_fleet_ledger_requires_a_ledger():
    with pytest.raises(ValueError, match="requires a ledger"):
        FleetLedger(None)


def test_history_line_is_the_single_builder():
    """The loop's four history shapes come from ONE builder, so replay's
    reconstruction can never drift from what the loop appends."""
    assert history_line(2, "d1") == "cycle 2: d1 down -> no registered op"
    assert history_line(1, "d1", "restart_d1_rog", "healed") \
        == "cycle 1: d1 down -> restart_d1_rog -> healed"
    assert history_line(1, "d1", "restart_d1_rog", "verify-failed") \
        == "cycle 1: d1 down -> restart_d1_rog -> verify-failed"
    assert history_line(3, "d1", "restart_d1_rog", "SKIP_UNCERTAIN") \
        == "cycle 3: d1 down -> restart_d1_rog -> SKIP_UNCERTAIN"


# -------------------------------------------------- the chain verifies ------

def test_journal_chain_verifies_after_a_run(tmp_path, monkeypatch, registry):
    path, summary = _healed_run(tmp_path, monkeypatch, registry)
    assert Ledger(path).verify() is True
    records = list(Ledger(path).iter_records())
    # probe -> decision -> act -> verify -> summary(RECORD), file order
    assert [r.get("event") or "summary" for r in records] \
        == ["probe", "decision", "act", "verify", "summary"]
    probe, decision, act, verify, _rec = records
    assert probe["service"] is None
    assert probe["verdicts"] == {"down": ["d1"], "rows": 3}
    assert decision["service"] == "d1"
    assert decision["verdicts"]["policy"] == "EXECUTE"
    assert decision["verdicts"]["tier"] == "R1"
    assert decision["verdicts"]["approved"] is True
    assert len(act["command_hash"]) == 64        # sha256 over the command
    assert act["command_hash"] != act["command"]
    assert act["verdicts"]["approved"] is True
    assert act["exit_code"] == 0
    assert verify["verdicts"] == {"op": "restart_d1_rog", "ok": True,
                                  "within_s": 90}


def test_exactly_one_act_and_one_verify_per_action_cycle(tmp_path, monkeypatch,
                                                         registry):
    """Acceptance: with a ledger, every action cycle appends exactly one act
    event and one verify event."""
    path, _ = _healed_run(tmp_path, monkeypatch, registry)
    out = replay(path)
    assert out["events"]["act"] == 1
    assert out["events"]["verify"] == 1


# ------------------------------------------------- replay reproduces runs --

def test_replay_reproduces_healed_run(tmp_path, monkeypatch, registry):
    path, summary = _healed_run(tmp_path, monkeypatch, registry)
    out = replay(path)
    assert out["verified"] is True
    assert {k: out[k] for k in summary} == summary
    assert out == {"path": path, "verified": True, "cycles": 1, "healed": 1,
                   "skipped_uncertain": 0, "verify_failed": 0,
                   "still_down": [], "unconfirmed": [],
                   "events": {"registry-change": 0, "probe": 1, "decision": 1,
                              "act": 1, "verify": 1, "escalate": 0},
                   "history": ["cycle 1: d1 down -> restart_d1_rog -> healed"]}


def test_replay_reproduces_skip_run(tmp_path, registry):
    _register_sensor(registry, DOWN_ROWS)
    path = str(tmp_path / "skip.jsonl")
    summary = run(SERVICES, ledger=path, decider=FakeDecider(0.75, 1.0),
                  verifier=lambda url, w: True)
    assert summary["skipped_uncertain"] == 1
    out = replay(path)
    assert {k: out[k] for k in summary} == summary
    assert out["history"] == ["cycle 1: d1 down -> restart_d1_rog "
                              "-> SKIP_UNCERTAIN"]
    assert out["events"]["escalate"] == 0     # attention off: never asked


def test_replay_reproduces_verify_failed_run(tmp_path, monkeypatch, registry):
    _register_sensor(registry, DOWN_ROWS)
    _mock_restart_prims(monkeypatch, [])
    path = str(tmp_path / "vf.jsonl")
    summary = run(SERVICES, ledger=path, decider=FakeDecider(0.95, 1.0),
                  verifier=lambda url, w: False)
    assert summary["verify_failed"] == 1 and summary["still_down"] == ["d1"]
    out = replay(path)
    assert {k: out[k] for k in summary} == summary
    assert out["events"]["verify"] == 1


def test_replay_reproduces_multi_cycle_counts(tmp_path, monkeypatch, registry):
    path, summary = _healed_run(tmp_path, monkeypatch, registry, cycles=2)
    assert summary == {"cycles": 2, "healed": 2, "skipped_uncertain": 0,
                       "verify_failed": 0, "still_down": []}
    out = replay(path)
    assert out["cycles"] == 2 and out["healed"] == 2
    assert out["events"]["act"] == 2 and out["events"]["verify"] == 2
    assert out["still_down"] == []


def test_replay_reproduces_mixed_outcomes(tmp_path, monkeypatch, registry):
    """One cycle, two down services: one heals, one has no registered op —
    replay pairs the act/verify PER SERVICE and counts both outcomes."""
    _register_sensor(registry, DOWN_ROWS + [{"name": "mystery-box",
                                             "up": False,
                                             "detail": "connection refused"}])
    _mock_restart_prims(monkeypatch, [])
    path = str(tmp_path / "mixed.jsonl")
    summary = run(SERVICES, ledger=path, decider=FakeDecider(0.95, 1.0),
                  verifier=lambda url, w: True)
    assert summary == {"cycles": 1, "healed": 1, "skipped_uncertain": 1,
                       "verify_failed": 0, "still_down": ["mystery-box"]}
    out = replay(path)
    assert {k: out[k] for k in summary} == summary
    assert out["events"]["decision"] == 2      # one per down service
    assert out["history"][-1] == "cycle 1: mystery-box down -> no registered op"


FAKEBOX = {"fakebox": {"health_url": "http://127.0.0.1:9990/health",
                       "port": 9990}}
FAKEBOX_DOWN = [{"name": "fakebox", "up": False, "detail": "connection refused"},
                {"name": "host", "up": True, "detail": "disk free 210.0GB"}]


def test_replay_reproduces_r2_approved_cycle(tmp_path, monkeypatch, registry):
    """An R2 organ healed through an APPROVED escalation: the granted ask is
    its own event, the outcome heals once — never a double count."""
    _register_sensor(registry, FAKEBOX_DOWN)
    _register_r2_actuator(registry)
    organ = FakeEscalation(True)
    _mock_restart_prims(monkeypatch, [])
    path = str(tmp_path / "r2.jsonl")
    summary = run(FAKEBOX, ledger=path, decider=FakeDecider(0.95, 1.0),
                  escalation=organ, attention=True,
                  verifier=lambda url, w: True)
    assert summary["healed"] == 1
    out = replay(path)
    assert {k: out[k] for k in summary} == summary
    assert out["events"]["escalate"] == 1
    assert out["history"] == ["cycle 1: fakebox down -> restart_fakebox "
                              "-> healed"]


# --------------------------------------------------- mutation detection ----

def _mutate_byte(path, old, new):
    with open(path, "r", encoding="utf-8") as f:
        raw = f.read()
    assert raw.count(old) >= 1, old
    with open(path, "w", encoding="utf-8") as f:
        f.write(raw.replace(old, new, 1))


def test_one_byte_mutation_is_detected(tmp_path, monkeypatch, registry):
    """M3 gate: ANY one-byte mutation of any record breaks the chain —
    a summary value, an event value, or a record_hash itself."""
    path, _ = _healed_run(tmp_path, monkeypatch, registry)
    assert Ledger(path).verify() is True
    rec = list(Ledger(path).iter_records())[-1]     # the healed summary row
    with open(path, "r", encoding="utf-8") as f:
        first_hash = list(Ledger(path).iter_records())[0]["record_hash"]
    cases = [('"healed"', '"healef"'),                # summary decision byte
             ('"taskkill /F /PID 4242', '"taskkill /F /PID 4243'),
             (first_hash[:8], "00000000")]            # a record_hash byte
    for old, new in cases:
        _mutate_byte(path, old, new)
        assert Ledger(path).verify() is False, (old, new)
        with pytest.raises(ValueError, match="verification"):
            replay(path)
        _mutate_byte(path, new, old)              # undo, next mutation
    assert Ledger(path).verify() is True          # restored journal verifies


def test_replay_refuses_missing_journal(tmp_path):
    with pytest.raises(ValueError, match="no fleet journal"):
        replay(str(tmp_path / "never-written.jsonl"))


# ------------------------------------------------------- replay of a kill --

def test_replay_mid_cycle_kill_before_act(tmp_path, monkeypatch, registry):
    """Kill loop mid-cycle (between AUTHORIZE and ACT): the journal proves
    the probe and the approval but no act — replay counts nothing and the
    service stays down as unconfirmed."""
    _register_sensor(registry, DOWN_ROWS)
    _mock_restart_prims(monkeypatch, [])

    def boom(op, workspace):
        raise RuntimeError("process killed mid-cycle")

    monkeypatch.setattr(watchdog, "_execute_op", boom)
    path = str(tmp_path / "killed-act.jsonl")
    with pytest.raises(RuntimeError):
        run(SERVICES, ledger=path, decider=FakeDecider(0.95, 1.0),
            verifier=lambda url, w: True)
    out = replay(path)
    assert out["verified"] is True               # the partial chain still proves
    assert out["events"] == {"registry-change": 0, "probe": 1, "decision": 1,
                             "act": 0, "verify": 0, "escalate": 0}
    assert out["healed"] == out["skipped_uncertain"] == out["verify_failed"] == 0
    assert out["unconfirmed"] == ["d1"]
    assert out["still_down"] == ["d1"]
    assert out["history"] == ["cycle 1: d1 down -> restart_d1_rog "
                              "-> unconfirmed"]


def test_replay_mid_cycle_kill_between_act_and_verify(tmp_path, monkeypatch,
                                                      registry):
    """Kill mid-verify: the act is proven, its outcome is not — unconfirmed,
    still down, counted nowhere."""
    _register_sensor(registry, DOWN_ROWS)
    _mock_restart_prims(monkeypatch, [])

    def dead_verifier(url, within_s):
        raise RuntimeError("process killed during verify")

    path = str(tmp_path / "killed-verify.jsonl")
    with pytest.raises(RuntimeError):
        run(SERVICES, ledger=path, decider=FakeDecider(0.95, 1.0),
            verifier=dead_verifier)
    out = replay(path)
    assert out["verified"] is True
    assert out["events"]["act"] == 1 and out["events"]["verify"] == 0
    assert out["unconfirmed"] == ["d1"] and out["still_down"] == ["d1"]
    assert out["healed"] == out["skipped_uncertain"] \
        == out["verify_failed"] == 0


def test_replay_mid_cycle_kill_during_propose(tmp_path, monkeypatch, registry):
    """Kill before any decision: only the probe exists — replay still knows
    the down set, and nothing is counted."""
    _register_sensor(registry, DOWN_ROWS)
    _mock_restart_prims(monkeypatch, [])
    import fleet_loop

    def dead_propose(*args, **kwargs):
        raise RuntimeError("process killed during propose")

    monkeypatch.setattr(fleet_loop, "propose", dead_propose)
    path = str(tmp_path / "killed-propose.jsonl")
    with pytest.raises(RuntimeError):
        run(SERVICES, ledger=path, decider=FakeDecider(0.95, 1.0),
            verifier=lambda url, w: True)
    out = replay(path)
    assert out["verified"] is True
    assert out["events"]["probe"] == 1 and out["events"]["decision"] == 0
    assert out["unconfirmed"] == [] and out["still_down"] == ["d1"]
    assert out["history"] == []


# ------------------------------------------------------- journal hygiene --

def test_registry_change_events_are_census_only(tmp_path):
    """registry-change has no loop emitter today (the loop never mutates
    the registry mid-run); the kind journals cleanly and replay counts it
    in the census, never as an outcome."""
    path = str(tmp_path / "reg.jsonl")
    fl = FleetLedger(path)
    fl.log_event("registry-change", service=None, round=0, proposer="rule",
                 verdicts={"registered": "future-organ", "risk_tier": "R1"})
    out = replay(path)
    assert out["verified"] is True
    assert out["events"]["registry-change"] == 1
    assert out["healed"] == out["skipped_uncertain"] \
        == out["verify_failed"] == 0
    assert out["cycles"] == 0 and out["still_down"] == []


def test_replay_reads_only_fleet_rows(tmp_path):
    """§7: gate_mode joins the streams — watchdog rows sharing the journal
    are ignored by replay, never counted as loop outcomes."""
    path = str(tmp_path / "shared.jsonl")
    RoundLedger(path).log_round(round=1, proposer="rule", gate_mode="watchdog",
                                command="taskkill /F /PID 1", risk_tier="R1",
                                verdicts={"policy": "EXECUTE"},
                                decision="healed", exit_code=0,
                                output_tail="x", duration_ms=1, error=None)
    FleetLedger(path).log_event("act", service="d1", round=1, proposer="rule",
                                verdicts={"op": "restart_d1_rog"})
    out = replay(path)
    assert out["healed"] == 0                     # the watchdog row is not ours
    assert out["events"]["act"] == 1


def test_fleet_ledger_composes_roundledger(tmp_path, registry):
    """A caller's RoundLedger keeps working: the loop wraps it, summary rows
    land, events share the file's chain."""
    _register_sensor(registry, UP_ROWS)
    obj = RoundLedger(str(tmp_path / "obj.jsonl"))
    fl = FleetLedger(obj)
    assert fl.path == obj.path
    run(SERVICES, ledger=obj, cycles=1)           # healthy-quiet: no rows
    assert list(Ledger(obj.path).iter_records()) == []
    fl.log_event("probe", verdicts={"down": []})  # events still land
    assert Ledger(obj.path).verify() is True
