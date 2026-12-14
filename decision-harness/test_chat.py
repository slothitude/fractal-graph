"""Pure tests for chat.py — no browser, no network, no live organ.

The TESTING LAW: every external effect is injected. run_harness is
monkeypatched (capture-what-was-passed), proposers/deciders are fakes, and
ledger fixtures are written through rounds.RoundLedger into tmp_path. The
suite can never open a browser or run a shell command.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

import chat  # noqa: E402
import harness  # noqa: E402
from chat import ChatSession, EscalateAllDecider, repl  # noqa: E402
from gate import apply_policy  # noqa: E402
from proposer import HumanProposer  # noqa: E402
from rounds import RoundLedger  # noqa: E402


# ------------------------------------------------------------- fixtures ---

SUMMARY = {"rounds": 3, "finished": True, "summary": "ALL DONE",
           "by_decision": {"allow": 3}, "stopped_reason": "finish-verified"}


def _session(tmp_path, **kw):
    return ChatSession(
        workspace=str(tmp_path / "ws"),
        ledger_path=str(tmp_path / "ws" / "rounds.jsonl"), **kw)


def _capture_run_harness(monkeypatch, captured, summary=None, ledger_log=None):
    """Replace harness.run_harness; record what chat passed in."""

    def fake_run_harness(goal, proposer, decider, workspace, ledger, **kwargs):
        captured["goal"] = goal
        captured["proposer"] = proposer
        captured["decider"] = decider
        captured["workspace"] = workspace
        captured["ledger"] = ledger
        captured["attention"] = kwargs.get("attention")
        if ledger_log is not None:
            for decision in ledger_log:
                ledger.log_round(round=len(ledger_log), decision=decision,
                                 command="echo round")
        return dict(summary or SUMMARY)

    monkeypatch.setattr(harness, "run_harness", fake_run_harness)


def _seed(ledger_path, decisions):
    rl = RoundLedger(ledger_path)
    for i, decision in enumerate(decisions, start=1):
        rl.log_round(round=i, proposer="scripted", command="echo %d" % i,
                     decision=decision, gate_mode="all",
                     verdicts={"authorize": {"verdict": "unanimous"}})


# ---------------------------------------------------------- objectives ---

def test_objective_routes_to_run_harness(tmp_path, monkeypatch):
    captured = {}
    fake_decider = object()
    _capture_run_harness(monkeypatch, captured)
    session = _session(tmp_path, decider=fake_decider)

    reply = session.send("water the plants")

    assert captured["goal"] == "water the plants"
    assert isinstance(captured["proposer"], HumanProposer)
    assert captured["decider"] is fake_decider
    assert captured["workspace"] == str(tmp_path / "ws")
    assert captured["ledger"] is session.ledger
    # the reply carries the run's facts back to the user
    assert "ALL DONE" in reply
    assert "rounds: 3" in reply
    assert "water the plants" in reply


def test_objective_counts_decisions_from_ledger_for_this_goal(
        tmp_path, monkeypatch):
    captured = {}
    # summary carries NOTHING usable — the counts must come from the ledger
    empty_summary = {"rounds": 2, "finished": False, "summary": None,
                     "by_decision": {}, "stopped_reason": "max-rounds"}
    _capture_run_harness(monkeypatch, captured, summary=empty_summary,
                         ledger_log=["allow", "deny"])
    session = _session(tmp_path)
    _seed(session.ledger_path, ["allow"])  # one OLD goal's round, pre-session

    reply = session.send("new objective")

    assert "decisions this goal: allow=1, deny=1" in reply
    assert "allow=2" not in reply  # the pre-existing record is not this goal
    assert "finished: no" in reply and "max-rounds" in reply


def test_escalation_only_mode_when_no_decider_loads(tmp_path, monkeypatch):
    captured = {}

    def _no_organ():
        raise ImportError("gpt-bridge not available")

    monkeypatch.setattr(chat, "_load_web_decider", _no_organ)
    _capture_run_harness(monkeypatch, captured)
    session = _session(tmp_path)  # decider=None -> lazy web import -> fallback

    reply = session.send("do a thing")

    assert isinstance(captured["decider"], chat.EscalateAllDecider)
    assert "escalation-only" in reply


def test_injected_decider_never_triggers_web_import(tmp_path, monkeypatch):
    captured = {}

    def _must_not_load():
        raise AssertionError("WebEnsembleDecider must not be imported")

    monkeypatch.setattr(chat, "_load_web_decider", _must_not_load)
    _capture_run_harness(monkeypatch, captured)
    session = _session(tmp_path, decider=object())

    session.send("do a thing")
    assert "decider" in captured


# --------------------------------------------------------- slash commands ---

def test_status_reads_ledger(tmp_path):
    session = _session(tmp_path)
    _seed(session.ledger_path, ["allow", "allow", "allow", "escalate-allowed"])

    reply = session.send("/status")

    assert "rounds: 4" in reply
    assert '"allow": 3' in reply
    assert "escalate-allowed" in reply
    assert "verdict=partial" in reply          # 0.75 local, n=4 < 20 guard
    assert "local_pct=0.75" in reply
    assert "escalation_rate=0.25" in reply


def test_history_renders_last_n_one_line_each(tmp_path):
    session = _session(tmp_path)
    _seed(session.ledger_path, ["allow", "deny", "refused"])

    full = session.send("/history")
    assert full.count("round=") == 3
    assert "echo 1" in full and "echo 3" in full
    assert "\n" in full  # one line per record

    last_one = session.send("/history 1")
    assert "echo 3" in last_one and "echo 2" not in last_one

    bad = session.send("/history lots")
    assert "usage" in bad.lower()


def test_why_returns_full_ledger_record(tmp_path):
    session = _session(tmp_path)
    _seed(session.ledger_path, ["allow", "deny"])

    reply = session.send("/why 2")
    assert '"round": 2' in reply
    assert '"command": "echo 2"' in reply
    assert '"decision": "deny"' in reply
    assert '"record_hash"' in reply            # the raw evidence, whole dict

    missing = session.send("/why 99")
    assert "no ledger record" in missing


def test_help_lists_commands(tmp_path):
    session = _session(tmp_path)
    reply = session.send("/help")
    for cmd in ("/status", "/history", "/why", "/help", "/quit"):
        assert cmd in reply


def test_quit_ends_session_with_final_summary(tmp_path):
    session = _session(tmp_path)
    _seed(session.ledger_path, ["allow", "deny"])

    reply = session.send("/quit")
    assert session.done
    assert "session closed" in reply.lower()
    assert "rounds: 2" in reply

    after = session.send("hello again")
    assert "closed" in after  # a finished session takes no new work


def test_unknown_slash_command_is_error(tmp_path):
    session = _session(tmp_path)
    reply = session.send("/frobnicate 1")
    assert "unknown command" in reply.lower()
    assert "/frobnicate" in reply


def test_empty_line_gets_a_hint(tmp_path):
    session = _session(tmp_path)
    assert "objective" in session.send("   ").lower()


# ----------------------------------------------------------------- repl ---

def test_repl_drives_objective_status_quit(tmp_path, monkeypatch):
    captured = {}
    _capture_run_harness(monkeypatch, captured)
    session = _session(tmp_path, decider=object())
    lines = iter(["water the plants", "/status", "/quit"])
    out = []

    final = repl(session, input_fn=lambda: next(lines), print_fn=out.append)

    assert len(out) == 3
    assert "water the plants" in out[0]        # objective reply echoed
    assert "rounds: 0" in out[1]               # /status over an empty ledger
    assert "session closed" in out[2].lower()  # /quit final summary
    assert final is out[2]
    assert session.done
    assert captured["goal"] == "water the plants"


def test_repl_ends_cleanly_on_eof(tmp_path):
    session = _session(tmp_path, decider=object())
    out = []
    final = repl(session, input_fn=iter([]).__next__, print_fn=out.append)
    assert out == []          # EOF: nothing more printed, no crash
    assert not session.done   # EOF is not a /quit


# ------------------------------------------------- escalation-only decider ---

_QUESTIONS = {"authorize": {"instructions": "run it?", "type": "noul"},
              "risk": {"instructions": "how bad?", "type": "score",
                       "criteria": ["safe", "caution", "dangerous"]}}


def test_escalate_all_decider_never_allows_any_tier():
    decider = chat.EscalateAllDecider()
    result = decider.decide("state", _QUESTIONS)
    for tier in ("R0", "R1", "R2"):
        outcome = apply_policy(tier, result, "all")
        assert outcome["decision"] in ("ESCALATE_HUMAN", "ESCALATE_FANOUT"), (
            tier, outcome)


def test_escalate_all_decider_never_denies_by_voice():
    # p_yes 0.5 is not a no-vote: the DENY verdict stays in human hands.
    decider = chat.EscalateAllDecider()
    result = decider.decide("state", _QUESTIONS)
    assert apply_policy("R1", result, "all")["decision"] == "ESCALATE_HUMAN"
    p_yeses = [site.answers["authorize"].p_yes
               for site in result.sites.values()]
    assert p_yeses and all(p > 0.20 for p in p_yeses)
