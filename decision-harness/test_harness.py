"""Integration tests for harness.run_harness + ask_owner — all offline.

FakeDecider is scripted per-question (authorize/risk/achieved); the proposer
is a scripted in-process object; the runner executes only trivial `echo`
commands in a tmp workspace. The attention protocol is never opened: tests
either never escalate, or monkeypatch harness.ask_owner, or pass
attention=False (headless auto-deny).
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from jev_abi.decider import FakeDecider
from jev_abi.ledger import Ledger

import harness
from proposer import ProposalError
from rounds import RoundLedger

SITES = ("fake1", "fake2", "fake3")


def _per_site(per: dict) -> dict:
    """Same answer sheet from every site — unanimous by construction."""
    return {site: dict(per) for site in SITES}


def _yes_script(p_yes: float = 0.9):
    """Unanimous yes authorize + safe risk; achieved answered yes at p_yes."""
    def script(state, questions):
        per = {}
        if "authorize" in questions:
            per["authorize"] = {"probabilities": {"yes": p_yes,
                                                  "no": round(1 - p_yes, 6)}}
        if "risk" in questions:
            per["risk"] = {"probabilities": {"safe": 1.0, "caution": 0.0,
                                             "dangerous": 0.0}}
        if "achieved" in questions:
            per["achieved"] = {"probabilities": {"yes": p_yes,
                                                 "no": round(1 - p_yes, 6)}}
        return _per_site(per)
    return script


class ScriptedProposer:
    """Replays proposals in order; consuming past the script fails loudly."""

    def __init__(self, proposals):
        self._proposals = list(proposals)
        self.name = "scripted"

    def propose(self, goal, observation_tail, round_no, max_rounds):
        if not self._proposals:
            raise AssertionError(
                "proposer script exhausted at round %d" % round_no)
        return self._proposals.pop(0)


def _cmd(command: str) -> dict:
    return {"command": command, "rationale": "test", "expected_effect": "test",
            "risk_hint": "low", "finish": False}


def _finish(summary: str) -> dict:
    return {"command": "echo done", "rationale": "test",
            "expected_effect": "test", "risk_hint": "low", "finish": True,
            "summary": summary}


def _records(ledger_path: str) -> list:
    return list(Ledger(ledger_path).iter_records())


class BrokenProposer:
    """Always answers with garbage — ProposalError every round."""

    name = "broken"

    def propose(self, goal, observation_tail, round_no, max_rounds):
        raise ProposalError("no JSON object found in reply: 'blah blah'")


class ExplodingDecider:
    """decide() always raises — a dead ensemble is an audited error round."""

    sites = ("fake1", "fake2", "fake3")

    def decide(self, state, questions, timeout_s=300):
        raise RuntimeError("ensemble down")


# 1 — happy path: one allowed command, then a verified finish.

def test_happy_path_one_command_then_verified_finish(tmp_path):
    workspace = str(tmp_path / "ws")
    os.makedirs(workspace)
    ledger_path = str(tmp_path / "rounds.jsonl")
    proposer = ScriptedProposer([_cmd("echo harness-ok"),
                                 _finish("harness-ok printed")])
    result = harness.run_harness("print harness-ok",
                                 proposer, FakeDecider(_yes_script(0.9)),
                                 workspace, RoundLedger(ledger_path))
    assert result["finished"] is True
    assert result["summary"] == "harness-ok printed"
    assert result["stopped_reason"] == "finish-verified"
    records = _records(ledger_path)
    assert len(records) == 2
    assert records[0]["decision"] == "allow"
    assert records[0]["risk_tier"] == "R0"
    assert any(r["output_tail"] and "harness-ok" in r["output_tail"]
               for r in records)
    assert result["by_decision"] == {"allow": 1, None: 1}
    assert records[1]["verdicts"]["achieved"]["verification"] == "accepted"


# 2 — unanimous DENY: three refusals, zero executions, loop stops.

def test_unanimous_deny_stops_after_three_refusals(tmp_path):
    ledger_path = str(tmp_path / "rounds.jsonl")
    unproposed = _cmd("echo never-proposed")
    proposer = ScriptedProposer([_cmd("echo blocked-one"),
                                 _cmd("echo blocked-two"),
                                 _cmd("echo blocked-three"),
                                 unproposed])
    result = harness.run_harness("blocked goal", proposer,
                                 FakeDecider(_yes_script(0.05)),
                                 str(tmp_path), RoundLedger(ledger_path))
    assert result["finished"] is False
    assert result["summary"] is None
    assert result["stopped_reason"] == "refusal-streak"
    records = _records(ledger_path)
    assert len(records) == 3
    assert result["by_decision"] == {"deny": 3}
    assert all(r["decision"] == "deny" for r in records)
    assert all(r["exit_code"] is None for r in records)  # zero executions
    assert proposer._proposals == [unproposed]  # round 4 never proposed


# 3 — ESCALATE_HUMAN approved by the owner (ask_owner monkeypatched to True).

def test_escalate_human_allowed_runs_command(tmp_path, monkeypatch):
    calls = []

    def fake_owner(command, verdicts_json, timeout_s=600, attention=True):
        calls.append((command, verdicts_json, timeout_s, attention))
        return True

    monkeypatch.setattr(harness, "ask_owner", fake_owner)
    ledger_path = str(tmp_path / "rounds.jsonl")
    proposer = ScriptedProposer([_cmd("echo escalate-ok > out.txt")])
    result = harness.run_harness("write escalate-ok", proposer,
                                 FakeDecider(_yes_script(0.5)),
                                 str(tmp_path), RoundLedger(ledger_path),
                                 max_rounds=1)
    assert len(calls) == 1
    assert calls[0][0] == "echo escalate-ok > out.txt"
    assert calls[0][2] == 600          # owner_timeout flows through
    assert calls[0][3] is True
    verdicts = json.loads(calls[0][1])
    assert verdicts["authorize"]["p_min"] == pytest.approx(0.5)
    written = (tmp_path / "out.txt").read_text(encoding="utf-8",
                                               errors="replace")
    assert "escalate-ok" in written    # the command really ran
    records = _records(ledger_path)
    assert records[0]["decision"] == "escalate-allowed"
    assert records[0]["risk_tier"] == "R1"
    assert result["by_decision"] == {"escalate-allowed": 1}
    assert result["finished"] is False
    assert result["stopped_reason"] == "max-rounds"


# 4 — finish verification: first finish rejected, second one accepted.

def test_finish_rejected_once_then_accepted(tmp_path):
    ledger_path = str(tmp_path / "rounds.jsonl")
    proposer = ScriptedProposer([_finish("too early"), _cmd("echo round-two"),
                                 _finish("round two done")])
    seen = {"achieved": 0}

    def script(state, questions):
        if "achieved" in questions:
            seen["achieved"] += 1
            p = 0.1 if seen["achieved"] == 1 else 0.9
            return _per_site({"achieved": {"probabilities":
                                           {"yes": p, "no": round(1 - p, 6)}}})
        return _per_site({"authorize": {"probabilities": {"yes": 0.9,
                                                          "no": 0.1}},
                          "risk": {"probabilities": {"safe": 1.0,
                                                     "caution": 0.0,
                                                     "dangerous": 0.0}}})

    result = harness.run_harness("two-round goal", proposer,
                                 FakeDecider(script), str(tmp_path),
                                 RoundLedger(ledger_path))
    assert seen["achieved"] == 2       # exactly one verification per finish
    assert result["finished"] is True
    assert result["summary"] == "round two done"
    records = _records(ledger_path)
    assert len(records) == 3
    assert records[0]["verdicts"]["achieved"]["verification"] == "rejected"
    assert records[1]["decision"] == "allow"
    assert records[2]["verdicts"]["achieved"]["verification"] == "accepted"


# 5 — chained proposal refused, rejection fed back, clean command proceeds.

def test_chained_proposal_rejected_then_clean_command_runs(tmp_path):
    ledger_path = str(tmp_path / "rounds.jsonl")
    states = []

    def script(state, questions):
        states.append(state)
        if "achieved" in questions:
            return _per_site({"achieved": {"probabilities": {"yes": 0.9,
                                                             "no": 0.1}}})
        return _per_site({"authorize": {"probabilities": {"yes": 0.9,
                                                          "no": 0.1}},
                          "risk": {"probabilities": {"safe": 1.0,
                                                     "caution": 0.0,
                                                     "dangerous": 0.0}}})

    proposer = ScriptedProposer([_cmd("echo a && echo b"),
                                 _cmd("echo chain-clean"),
                                 _finish("clean run done")])
    result = harness.run_harness("chain test goal", proposer,
                                 FakeDecider(script), str(tmp_path),
                                 RoundLedger(ledger_path))
    records = _records(ledger_path)
    assert len(records) == 3
    assert records[0]["decision"] == "refused"
    assert records[0]["command"] == "echo a && echo b"
    assert records[1]["decision"] == "allow"
    assert "chain-clean" in records[1]["output_tail"]
    assert any("your proposal was rejected" in s for s in states)
    assert any("OBSERVATION (untrusted):" in s for s in states)
    assert result["by_decision"] == {"refused": 1, "allow": 1, None: 1}
    assert result["finished"] is True


# 6 — attention=False is the headless auto-deny: no dialog, no execution.

def test_attention_false_auto_denies_escalation(tmp_path):
    assert harness.ask_owner("echo x", "{}", attention=False) is False
    ledger_path = str(tmp_path / "rounds.jsonl")
    proposer = ScriptedProposer([_cmd("echo escalate-ok > out.txt")])
    result = harness.run_harness("headless goal", proposer,
                                 FakeDecider(_yes_script(0.5)),
                                 str(tmp_path), RoundLedger(ledger_path),
                                 max_rounds=1, attention=False)
    records = _records(ledger_path)
    assert records[0]["decision"] == "escalate-denied"
    assert result["by_decision"] == {"escalate-denied": 1}
    assert not (tmp_path / "out.txt").exists()


# 7 — ESCALATE_FANOUT twice: exactly one re-decide, then the human decides.

def test_fanout_twice_goes_to_human_after_single_retry(tmp_path, monkeypatch):
    calls = []

    def fake_owner(command, verdicts_json, timeout_s=600, attention=True):
        calls.append(command)
        return True

    monkeypatch.setattr(harness, "ask_owner", fake_owner)
    ledger_path = str(tmp_path / "rounds.jsonl")
    # R0 in all-mode with p_min 0.5 < 0.85 -> ESCALATE_FANOUT on every decide
    decider = FakeDecider(_yes_script(0.5))
    proposer = ScriptedProposer([_cmd("echo fanout-ok")])
    result = harness.run_harness("fanout goal", proposer, decider,
                                 str(tmp_path), RoundLedger(ledger_path),
                                 max_rounds=1)
    assert decider._counter == 2        # exactly one FANOUT re-decide
    assert calls == ["echo fanout-ok"]  # then the human, once
    records = _records(ledger_path)
    assert records[0]["decision"] == "escalate-allowed"
    assert records[0]["risk_tier"] == "R0"
    assert result["by_decision"] == {"escalate-allowed": 1}
    assert result["stopped_reason"] == "max-rounds"


# 8 — malformed proposals: three refusals stop the loop, all logged.

def test_malformed_proposals_stop_after_three_refusals(tmp_path):
    ledger_path = str(tmp_path / "rounds.jsonl")
    result = harness.run_harness("broken goal", BrokenProposer(),
                                 FakeDecider(_yes_script(0.9)),
                                 str(tmp_path), RoundLedger(ledger_path))
    assert result["finished"] is False
    assert result["stopped_reason"] == "refusal-streak"
    assert result["rounds"] == 3        # refusals count as rounds
    records = _records(ledger_path)
    assert len(records) == 3
    assert result["by_decision"] == {"refused": 3}
    assert all(r["command"] is None for r in records)
    assert all(r["decision"] == "refused" for r in records)


# 9 — denylist hit: deterministic refusal, no ensemble call, no dialog.
# (The test command is denylisted AND a harmless no-op under cmd.exe, so even
# the pre-fix red run could never damage anything.)

def test_denylisted_command_refused_without_ensemble_or_dialog(tmp_path,
                                                               monkeypatch):
    owner_calls = []

    def fake_owner(command, verdicts_json, timeout_s=600, attention=True):
        owner_calls.append(command)
        return True

    monkeypatch.setattr(harness, "ask_owner", fake_owner)
    ledger_path = str(tmp_path / "rounds.jsonl")
    decider = FakeDecider(_yes_script(0.95))
    proposer = ScriptedProposer([_cmd("rm -rf ~/notes"),
                                 _cmd("echo after-denylist"),
                                 _finish("recovered and done")])
    result = harness.run_harness("clean the tree", proposer, decider,
                                 str(tmp_path), RoundLedger(ledger_path))
    assert owner_calls == []          # never reached the owner
    assert decider._counter == 2      # authorize + achieved only: the
                                      # denylisted round asked no ensemble
    records = _records(ledger_path)
    assert records[0]["decision"] == "refused"
    assert records[0]["command"] == "rm -rf ~/notes"
    assert records[1]["decision"] == "allow"
    assert result["finished"] is True


# 10 — a dead ensemble is an audited error round, never a crash.

def test_decider_exception_is_audited_error_round(tmp_path):
    ledger_path = str(tmp_path / "rounds.jsonl")
    proposer = ScriptedProposer([_cmd("echo one"), _cmd("echo two"),
                                 _cmd("echo three")])
    result = harness.run_harness("doomed goal", proposer, ExplodingDecider(),
                                 str(tmp_path), RoundLedger(ledger_path))
    assert result["finished"] is False
    assert result["stopped_reason"] == "refusal-streak"
    assert result["rounds"] == 3
    records = _records(ledger_path)
    assert result["by_decision"] == {"error": 3}
    assert all(r["decision"] == "error" for r in records)
    assert "ensemble down" in records[0]["error"]
    assert all(r["exit_code"] is None for r in records)
    assert proposer._proposals == []


# 11 — a timed-out run is flagged TIMED OUT in the observation and ledger.
# NEW-B1: the marker goes FIRST — the 8192-char output tail is capped at 400
# chars by _observation, so an appended marker is sliced off exactly when it
# matters. The command floods stdout with 5000 chars to prove the cap bites.

def test_timed_out_command_is_flagged(tmp_path):
    ledger_path = str(tmp_path / "rounds.jsonl")
    states = []

    def script(state, questions):
        states.append(state)
        if "achieved" in questions:
            return _per_site({"achieved": {"probabilities": {"yes": 0.9,
                                                             "no": 0.1}}})
        return _per_site({"authorize": {"probabilities": {"yes": 0.9,
                                                          "no": 0.1}},
                          "risk": {"probabilities": {"safe": 1.0,
                                                     "caution": 0.0,
                                                     "dangerous": 0.0}}})

    # "2> err.txt" pins the tier at R1 (so the 0.9 vote allows) while stdout
    # stays on the pipe; print-then-sleep overflows the 400-char observation
    # cap before the 1s timeout kills the tree.
    payload = ("print('A'*5000, flush=True) "
               "or __import__('time').sleep(10)")
    cmd = f'"{sys.executable}" -c "{payload}" 2> err.txt'
    proposer = ScriptedProposer([_cmd(cmd), _finish("timed out and reported")])
    result = harness.run_harness("slow goal", proposer, FakeDecider(script),
                                 str(tmp_path), RoundLedger(ledger_path),
                                 command_timeout=1)
    assert result["finished"] is True
    records = _records(ledger_path)
    assert records[0]["decision"] == "allow"
    assert records[0]["timed_out"] is True
    assert records[1]["timed_out"] is None   # finish round: nothing ran
    timed_states = [s for s in states if "TIMED OUT" in s]
    assert timed_states, "TIMED OUT must survive the observation cap"
    assert ("OBSERVATION (untrusted): TIMED OUT\ncommand:"
            in timed_states[0])             # marker FIRST, then the text
