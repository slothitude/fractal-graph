"""Pure fleet-loop tests — fake organs injected through the registry, every
execution seam mocked, no network, no real kill.

SPEC-36 M2 gate: loop tests with fake sensor/decider/actuator organs
reproduce healed / skip / verify-failed exactly as run_watchdog does
today; all watchdog tests stay green; ledger=None raises in the loop.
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

import fleet_loop
import fleet_registry
import telegram_organ
import watchdog
from fleet_loop import propose, run
from jev_abi.ledger import Ledger
from jev_abi.types import Answer, DecisionResult, SiteAnswers

SERVICES = {
    "d1": {"health_url": "http://127.0.0.1:8081/health", "port": 8081},
    "green-chicken": {"health_url": "http://127.0.0.1:8082/health", "port": 8082},
}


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
    site = "fake"

    def __init__(self, p_yes, risk):
        self.p_yes = p_yes
        self.risk = risk
        self.states = []

    def decide(self, state, questions, timeout_s=None):
        self.states.append(state)
        return _result(self.p_yes, self.risk)


class ExplodingDecider:
    def decide(self, state, questions, timeout_s=None):
        raise RuntimeError("organ on fire")


class FakeSensor:
    """A sensor organ: canned rows, no I/O."""

    def __init__(self, rows):
        self._rows = rows

    def rows(self, services, probe=None):
        return [dict(r) for r in self._rows]


class FakeEscalation:
    """An escalation organ: records asks, answers the canned verdict."""

    def __init__(self, approved):
        self.approved = approved
        self.asks = []

    def ask(self, command, verdicts, timeout_s=600.0):
        self.asks.append({"command": command, "verdicts": dict(verdicts),
                          "timeout_s": timeout_s})
        return self.approved


DOWN_ROWS = [
    {"name": "d1", "up": False, "detail": "connection refused"},
    {"name": "green-chicken", "up": True, "detail": "http 200 ok"},
    {"name": "host", "up": True, "detail": "disk free 210.0GB"}]
UP_ROWS = [
    {"name": "d1", "up": True, "detail": "http 200 ok"},
    {"name": "green-chicken", "up": True, "detail": "http 200 ok"},
    {"name": "host", "up": True, "detail": "disk free 210.0GB"}]


def _loop_decl(name, kind, make, host="rog", transport="local-proc",
               risk_tier="R0", **over):
    decl = {"name": name, "kind": kind, "host": host, "transport": transport,
            "health_probe": None, "risk_tier": risk_tier,
            "capacity": {"class": "test"}, "make": make}
    decl.update(over)
    return decl


@pytest.fixture
def registry():
    """Loop tests declare their OWN sensors/deciders: the fixture empties
    the organ registry except the seeded ACTUATOR organs (real ops stay
    executable in-loop, behind mocked seams), so no test ever probes a
    real URL through the observe-rog seed and no live R1+ action runs."""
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


def _register_decider(registry, decider, name="fake-decider"):
    registry.register(_loop_decl(name, "decider", lambda: decider,
                                 transport="http"))
    return decider


def _mock_restart_prims(monkeypatch, calls, pid=4242):
    """Mock the precise-PID kill seams under the LOOP's reuse of them:
    watchdog.ops.find_pid_by_port, watchdog.runner.run_command, Popen."""
    monkeypatch.setattr(watchdog.ops, "find_pid_by_port",
                        lambda port, output=None: pid)
    def fake_run(command, workspace, timeout_s=30, output_cap=8192):
        calls.append({"command": command, "workspace": workspace,
                      "timeout_s": timeout_s})
        return {"exit_code": 0, "output_tail": "taskkill ok", "duration_ms": 5,
                "timed_out": False}
    monkeypatch.setattr(watchdog.runner, "run_command", fake_run)
    starts = []
    monkeypatch.setattr(watchdog.subprocess, "Popen",
                        lambda cmd, **kwargs: starts.append(cmd))
    return starts


def _no_run(*args, **kwargs):
    raise AssertionError("runner.run_command must not be called")


def _summaries(records):
    """The M2 SUMMARY rows of a journal (M3 added per-step event rows,
    which carry an `event` key and never a decision vocabulary)."""
    return [r for r in records if not r.get("event")]


def _events(records):
    return [r for r in records if r.get("event")]


# ------------------------------------------------------------- parity —

def test_loop_heals_exactly_like_run_watchdog(tmp_path, monkeypatch, registry):
    """Citizen one: the same scenario through both engines — same summary,
    same decider-visible state, same execution, same ledger decision."""
    _register_sensor(registry, DOWN_ROWS)
    calls = []
    _mock_restart_prims(monkeypatch, calls, pid=4242)
    monkeypatch.setattr(
        watchdog, "fleet_snapshot",
        lambda services, probe=None: [dict(r) for r in DOWN_ROWS])

    def fake_verifier(url, within_s):
        return True

    wd_ledger = str(tmp_path / "watchdog.jsonl")
    loop_ledger = str(tmp_path / "fleet.jsonl")
    # two identical deciders so neither engine sees the other's history
    wd_decider = FakeDecider(0.95, 1.0)
    loop_decider = FakeDecider(0.95, 1.0)
    registry.register(_loop_decl("wd-decider", "decider",
                                 lambda: wd_decider, transport="http"))
    registry.register(_loop_decl("loop-decider", "decider",
                                 lambda: loop_decider, transport="http"))

    summary_wd = watchdog.run_watchdog(SERVICES, cycles=1, decider=wd_decider,
                                       ledger=wd_ledger, verifier=fake_verifier)
    calls.clear()   # each engine's dispatch is asserted on its own
    summary_loop = run(SERVICES, ledger=loop_ledger,
                       decider=fleet_registry.instantiate("loop-decider"),
                       verifier=fake_verifier)
    assert summary_loop == summary_wd \
        == {"cycles": 1, "healed": 1, "skipped_uncertain": 0,
            "verify_failed": 0, "still_down": []}
    # the organ saw the identical state through both engines
    assert loop_decider.states == wd_decider.states
    assert "FLEET SNAPSHOT (untrusted):" in loop_decider.states[0]
    assert "DOWN" in loop_decider.states[0]
    # the same precise-PID kill + detached start dispatched by the loop
    assert [c["command"] for c in calls] == ["taskkill /F /PID 4242"]
    wd_records = list(Ledger(wd_ledger).iter_records())
    loop_records = list(Ledger(loop_ledger).iter_records())
    assert [r["decision"] for r in _summaries(loop_records)] \
        == [r["decision"] for r in _summaries(wd_records)] == ["healed"]
    wd, loop = _summaries(wd_records)[0], _summaries(loop_records)[0]
    assert loop["command"] == wd["command"]          # the declared two-step
    assert loop["verdicts"]["policy"] == wd["verdicts"]["policy"] == "EXECUTE"
    assert loop["verdicts"]["op"] == wd["verdicts"]["op"] == "restart_d1_rog"
    assert loop["gate_mode"] == "fleet"              # the loop marks its rows
    assert wd["gate_mode"] == "watchdog"             # ...apart from the watchdog's
    assert loop["risk_tier"] == "R1"                 # the migrated organ tier
    # M3: the steps landed as ledgered events around the summary row —
    # probe -> decision -> act -> verify, exactly once each, then RECORD
    steps = [(r.get("event"), r.get("service")) for r in loop_records]
    assert steps == [("probe", None), ("decision", "d1"), ("act", "d1"),
                     ("verify", "d1"), (None, None)]   # (None, None) = summary
    act, ver = _events(loop_records)[-2:]
    assert act["command"] == loop["command"]
    assert act["verdicts"]["approved"] is True
    assert act["risk_tier"] == "R1"
    assert ver["verdicts"]["ok"] is True
    assert all(r["gate_mode"] == "fleet" for r in loop_records)


def test_loop_skip_uncertain_parity(tmp_path, monkeypatch, registry):
    _register_sensor(registry, DOWN_ROWS)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    ledger_path = str(tmp_path / "fleet.jsonl")
    summary = run(SERVICES, ledger=ledger_path,
                  decider=FakeDecider(0.75, 1.0), verifier=lambda url, w: True)
    assert summary["healed"] == 0
    assert summary["skipped_uncertain"] == 1
    assert summary["still_down"] == ["d1"]
    records = _summaries(list(Ledger(ledger_path).iter_records()))
    assert [r["decision"] for r in records] == ["escalate-skipped"]
    assert records[0]["verdicts"]["policy"] == "SKIP_UNCERTAIN"
    assert records[0]["verdicts"]["tier"] == "R1"


def test_loop_verify_failed_parity(tmp_path, monkeypatch, registry):
    _register_sensor(registry, DOWN_ROWS)
    calls = []
    _mock_restart_prims(monkeypatch, calls, pid=4242)
    ledger_path = str(tmp_path / "fleet.jsonl")
    summary = run(SERVICES, ledger=ledger_path,
                  decider=FakeDecider(0.95, 1.0), verifier=lambda url, w: False)
    assert summary["healed"] == 0
    assert summary["verify_failed"] == 1
    assert summary["still_down"] == ["d1"]
    assert len(calls) == 1   # the op ran; the verify just never came back up
    records = list(Ledger(ledger_path).iter_records())
    assert [r["decision"] for r in _summaries(records)] == ["verify-failed"]
    # M3: the verify event carries the failure honestly
    ver = _events(records)[-1]
    assert ver["event"] == "verify" and ver["verdicts"]["ok"] is False
    assert "verify" in ver["error"]


# -------------------------------------------------- the ledger is required --

def test_loop_ledger_none_raises_before_any_side_effect(tmp_path, registry):
    sensor = _register_sensor(registry, DOWN_ROWS)
    organ = FakeEscalation(True)
    with pytest.raises(ValueError, match="ledger"):
        run(SERVICES, ledger=None, decider=FakeDecider(0.95, 1.0),
            escalation=organ, attention=True, verifier=lambda url, w: True)
    assert organ.asks == []          # never asked without a ledger
    # no journal was silently started either
    assert not (tmp_path / "anything.jsonl").exists()


def test_loop_accepts_roundledger_or_path(tmp_path, registry):
    from rounds import RoundLedger
    obj = RoundLedger(str(tmp_path / "obj.jsonl"))
    _register_sensor(registry, UP_ROWS)
    s1 = run(SERVICES, ledger=obj, cycles=1)
    s2 = run(SERVICES, ledger=str(tmp_path / "path.jsonl"), cycles=1)
    assert s1 == s2 == {"cycles": 1, "healed": 0, "skipped_uncertain": 0,
                        "verify_failed": 0, "still_down": []}


def test_loop_healthy_rows_quiet_by_default(registry, tmp_path):
    _register_sensor(registry, UP_ROWS)
    quiet = str(tmp_path / "quiet.jsonl")
    loud = str(tmp_path / "loud.jsonl")
    run(SERVICES, ledger=quiet, cycles=2)
    run(SERVICES, ledger=loud, cycles=2, log_changes_only=False)
    assert list(Ledger(quiet).iter_records()) == []
    records = list(Ledger(loud).iter_records())
    assert [r["decision"] for r in records] == ["healthy"] * 2
    assert all(r["gate_mode"] == "fleet" for r in records)


# --------------------------------------------------- the tier rule in-cycle --

def _register_r2_actuator(registry, name="restart_fakebox",
                          escalation_path="telegram"):
    op = {"cmd": "echo fake-restart", "verify": None}
    registry.register(_loop_decl(name, "actuator", lambda: op,
                                 risk_tier="R2", escalation_path=escalation_path,
                                 op=None))
    return op


FAKEBOX = {"fakebox": {"health_url": "http://127.0.0.1:9990/health",
                       "port": 9990}}
FAKEBOX_DOWN = [{"name": "fakebox", "up": False, "detail": "connection refused"},
                {"name": "host", "up": True, "detail": "disk free 210.0GB"}]


def test_loop_r2_actuator_never_auto_executes(tmp_path, monkeypatch, registry):
    """Even at p_yes 0.95 / risk 1.0 (policy EXECUTE), an R2 organ is
    demoted to the owner path and — with attention off — just skips."""
    _register_sensor(registry, FAKEBOX_DOWN)
    _register_r2_actuator(registry)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    ledger_path = str(tmp_path / "fleet.jsonl")
    summary = run(FAKEBOX, ledger=ledger_path, decider=FakeDecider(0.95, 1.0),
                  verifier=lambda url, w: True)
    assert summary["healed"] == 0
    assert summary["skipped_uncertain"] == 1
    assert summary["still_down"] == ["fakebox"]


def test_loop_r2_owner_denial_stays_skipped(tmp_path, monkeypatch, registry):
    """R2 + attention + a DENYING escalation organ: fail closed, no act."""
    _register_sensor(registry, FAKEBOX_DOWN)
    _register_r2_actuator(registry)
    organ = FakeEscalation(False)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    ledger_path = str(tmp_path / "fleet.jsonl")
    summary = run(FAKEBOX, ledger=ledger_path, decider=FakeDecider(0.95, 1.0),
                  escalation=organ, attention=True,
                  verifier=lambda url, w: True)
    assert summary["healed"] == 0 and summary["skipped_uncertain"] == 1
    assert len(organ.asks) == 1             # the owner WAS asked, and said no
    records = _summaries(list(Ledger(ledger_path).iter_records()))
    assert [r["decision"] for r in records] == ["escalate-skipped"]
    assert records[0]["verdicts"]["tier"] == "R2"
    # M3: the denied ask is its own ledgered event
    esc = _events(list(Ledger(ledger_path).iter_records()))
    assert [r["event"] for r in esc] == ["probe", "decision", "escalate"]
    assert esc[-1]["verdicts"]["granted"] is False


def test_loop_r2_owner_approval_executes_in_same_cycle(tmp_path, monkeypatch,
                                                       registry):
    """Acceptance: R2 executes ONLY with an approved escalation organ in the
    same cycle — approved, acted, verified, recorded as healed."""
    _register_sensor(registry, FAKEBOX_DOWN)
    _register_r2_actuator(registry)
    organ = FakeEscalation(True)
    calls = []
    def fake_run(command, workspace, timeout_s=30, output_cap=8192):
        calls.append({"command": command})
        return {"exit_code": 0, "output_tail": "ok", "duration_ms": 5,
                "timed_out": False}
    monkeypatch.setattr(watchdog.runner, "run_command", fake_run)
    monkeypatch.setattr(watchdog.subprocess, "Popen", lambda cmd, **k: None)
    ledger_path = str(tmp_path / "fleet.jsonl")
    summary = run(FAKEBOX, ledger=ledger_path, decider=FakeDecider(0.95, 1.0),
                  escalation=organ, attention=True,
                  verifier=lambda url, w: True)
    assert summary == {"cycles": 1, "healed": 1, "skipped_uncertain": 0,
                       "verify_failed": 0, "still_down": []}
    assert [c["command"] for c in calls] == ["echo fake-restart"]
    ask = organ.asks[0]
    assert ask["verdicts"]["tier"] == "R2"
    assert ask["verdicts"]["policy"] == "SKIP_UNCERTAIN"   # the demotion
    assert ask["timeout_s"] == watchdog.OWNER_TIMEOUT_S
    records = _summaries(list(Ledger(ledger_path).iter_records()))
    assert [r["decision"] for r in records] == ["healed"]
    assert records[0]["verdicts"]["escalated"] is True
    assert records[0]["risk_tier"] == "R2"


def test_loop_r2_escalation_path_none_never_asks(tmp_path, monkeypatch,
                                                 registry):
    """An R2 actuator declared escalation_path "none": never asked, even
    with attention on and an organ present — the declaration denies."""
    _register_sensor(registry, FAKEBOX_DOWN)
    _register_r2_actuator(registry, escalation_path="none")
    organ = FakeEscalation(True)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    summary = run(FAKEBOX, ledger=str(tmp_path / "f.jsonl"),
                  decider=FakeDecider(0.95, 1.0), escalation=organ,
                  attention=True, verifier=lambda url, w: True)
    assert summary["healed"] == 0 and summary["skipped_uncertain"] == 1
    assert organ.asks == []


# --------------------------------------------------------------- propose --

def test_loop_propose_parity_with_watchdog_match_op():
    """The proposer is watchdog.match_op's logic over registry candidates —
    identical answers on the seeded registry."""
    cases = [("d1", "http://127.0.0.1:8081/health", "restart_d1_rog"),
             ("green-chicken", "http://127.0.0.1:8082/health",
              "restart_green_chicken_rog"),
             ("d1", None, "restart_d1_rog"),          # name-contains path
             ("tmp", None, "cleanup_tmp_gym"),
             ("mystery-box", None, None),
             ("green-chicken", "http://127.0.0.1:9999/health", None)]
    for name, url, expected in cases:
        assert propose(name, url) == watchdog.match_op(name, url) == expected


def test_loop_propose_deny_by_default_without_actuators():
    """No registered actuator organs -> no proposal, even for a known name."""
    assert propose("d1", "http://127.0.0.1:8081/health", candidates=[]) is None


# ------------------------------------------------------- sensor merging --

def test_loop_multi_sensor_rows_merge_first_sensor_wins(tmp_path, monkeypatch,
                                                        registry):
    _register_sensor(registry, DOWN_ROWS, name="sensor-one")
    _register_sensor(registry, [{"name": "d1", "up": True,
                                 "detail": "contradicts sensor-one"},
                                {"name": "extra", "up": False,
                                 "detail": "down"}], name="sensor-two")
    calls = []
    _mock_restart_prims(monkeypatch, calls, pid=4242)   # no live R1+ action
    ledger_path = str(tmp_path / "f.jsonl")
    summary = run(SERVICES, ledger=ledger_path,
                  decider=FakeDecider(0.95, 1.0), verifier=lambda url, w: True)
    assert summary["healed"] == 1
    assert summary["still_down"] == ["extra"]   # sensor-two's unique row


# ---------------------------------------------------- fail-closed organ --

def test_loop_decider_error_fails_closed(tmp_path, monkeypatch, registry):
    _register_sensor(registry, DOWN_ROWS)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    ledger_path = str(tmp_path / "f.jsonl")
    summary = run(SERVICES, ledger=ledger_path,
                  decider=ExplodingDecider(), verifier=lambda url, w: True)
    assert summary["healed"] == 0 and summary["skipped_uncertain"] == 1
    records = _summaries(list(Ledger(ledger_path).iter_records()))
    assert [r["decision"] for r in records] == ["escalate-skipped"]
    assert "organ on fire" in records[0]["error"]


def test_loop_no_registered_op_skips(tmp_path, registry):
    """A down service with no matching actuator organ: skip, logged — the
    same NO_OP shape the watchdog logs."""
    _register_sensor(registry, [{"name": "mystery-box", "up": False,
                                 "detail": "connection refused"},
                                {"name": "host", "up": True,
                                 "detail": "disk free 210.0GB"}])
    ledger_path = str(tmp_path / "f.jsonl")
    summary = run(SERVICES, ledger=ledger_path,
                  decider=FakeDecider(0.95, 1.0), verifier=lambda url, w: True)
    assert summary == {"cycles": 1, "healed": 0, "skipped_uncertain": 1,
                       "verify_failed": 0, "still_down": ["mystery-box"]}
    records = _summaries(list(Ledger(ledger_path).iter_records()))
    assert records[0]["verdicts"]["policy"] == "NO_OP"
    assert "no registered op for mystery-box" in records[0]["error"]
    # M3: even a NO_OP skip decided — its decision event says so
    dec = _events(list(Ledger(ledger_path).iter_records()))
    assert [r["event"] for r in dec] == ["probe", "decision"]
    assert dec[-1]["service"] == "mystery-box"
    assert dec[-1]["verdicts"]["policy"] == "NO_OP"
    assert dec[-1]["verdicts"]["approved"] is False


def test_loop_unknown_proposer_refused(tmp_path):
    with pytest.raises(ValueError, match="proposer"):
        run(SERVICES, ledger=str(tmp_path / "f.jsonl"), proposer="oracle")


# ============================================================ SPEC-36 M4 ==
# --- the REGISTERED escalation citizen drives the loop's owner path -------
# (offline: telegram_organ.telegram_ask patched; the ONE live single-button
# approval stays an owner gate — one message, one tap, owner present)

def _register_telegram_owner(registry):
    """The seed's escalation citizen, re-declared into the test registry
    (the loop fixture strips non-actuator organs so no test probes or
    escalates for real)."""
    registry.register(_loop_decl("telegram-owner", "escalation",
                                 fleet_registry._make_telegram_owner,
                                 transport="bot-api"))
    return fleet_registry.instantiate("telegram-owner")


def test_m4_registered_telegram_owner_approves_in_cycle(tmp_path, monkeypatch,
                                                        registry):
    """M4: the loop escalates through fleet_registry's telegram-owner organ
    (kind=escalation) — ask, approval, act, heal, escalate event granted."""
    _register_sensor(registry, FAKEBOX_DOWN)
    _register_r2_actuator(registry)
    taps = []

    def canned_ask(command, verdicts, timeout_s=600.0):
        taps.append({"command": command, "verdicts": dict(verdicts),
                     "timeout_s": timeout_s})
        return True

    monkeypatch.setattr(telegram_organ, "telegram_ask", canned_ask)
    calls = []

    def fake_run(command, workspace, timeout_s=30, output_cap=8192):
        calls.append(command)
        return {"exit_code": 0, "output_tail": "ok", "duration_ms": 5,
                "timed_out": False}

    monkeypatch.setattr(watchdog.runner, "run_command", fake_run)
    monkeypatch.setattr(watchdog.subprocess, "Popen", lambda cmd, **k: None)
    citizen = _register_telegram_owner(registry)
    ledger_path = str(tmp_path / "m4.jsonl")
    summary = run(FAKEBOX, ledger=ledger_path, decider=FakeDecider(0.95, 1.0),
                  escalation=citizen, attention=True,
                  verifier=lambda url, w: True)
    assert summary == {"cycles": 1, "healed": 1, "skipped_uncertain": 0,
                       "verify_failed": 0, "still_down": []}
    assert len(taps) == 1
    assert taps[0]["verdicts"]["tier"] == "R2"
    assert taps[0]["timeout_s"] == watchdog.OWNER_TIMEOUT_S
    assert calls == ["echo fake-restart"]     # the approval really acted
    records = list(Ledger(ledger_path).iter_records())
    esc = [r for r in records if r.get("event") == "escalate"]
    assert len(esc) == 1
    assert esc[0]["service"] == "fakebox"
    assert esc[0]["verdicts"]["granted"] is True


def test_m4_registered_telegram_owner_deny_fails_closed(tmp_path, monkeypatch,
                                                        registry):
    _register_sensor(registry, FAKEBOX_DOWN)
    _register_r2_actuator(registry)
    taps = []

    def canned_ask(command, verdicts, timeout_s=600.0):
        taps.append(command)
        return False

    monkeypatch.setattr(telegram_organ, "telegram_ask", canned_ask)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    citizen = _register_telegram_owner(registry)
    ledger_path = str(tmp_path / "m4-deny.jsonl")
    summary = run(FAKEBOX, ledger=ledger_path, decider=FakeDecider(0.95, 1.0),
                  escalation=citizen, attention=True,
                  verifier=lambda url, w: True)
    assert summary["healed"] == 0 and summary["skipped_uncertain"] == 1
    assert taps == ["echo fake-restart"]      # asked once, said no
    records = list(Ledger(ledger_path).iter_records())
    assert [r.get("event") or "summary" for r in records] \
        == ["probe", "decision", "escalate", "summary"]
    assert records[-1]["decision"] == "escalate-skipped"   # fail closed
