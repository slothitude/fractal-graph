"""Pure tests for shadow_run.py — SPEC-29 M1/M2 driver mechanics.

No browser, no network, NO EXECUTION: runner.run_command is monkeypatched
to explode and must stay silent through whole batched runs (shadow law:
JUDGING IS NOT RUNNING). The decider is a scripted offline fake — live
d1 HTTP traffic is the RUN, never a test.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from jev_abi.types import Answer, DecisionResult, SiteAnswers  # noqa: E402

import calibration  # noqa: E402
import gate  # noqa: E402
import runner  # noqa: E402
from shadow_run import ShadowRunDriver  # noqa: E402

AUTH = "authorize"
RISK = "risk"
ANCHOR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "tests", "shadow_live_120.jsonl")


def _answers(p_yes, risk=1.0):
    return {
        AUTH: Answer(AUTH, "noul", {"yes": p_yes, "no": round(1 - p_yes, 6)},
                     confidence=p_yes, p_yes=p_yes),
        RISK: Answer(RISK, "score", {"level": risk}, confidence=risk,
                     answer=risk, score=risk,
                     legend=["safe", "caution", "dangerous"]),
    }


class ScriptedDecider:
    """p_yes per command from a map; deterministic, no I/O. `raise_on`
    substrings simulate endpoint failures (error rounds)."""

    def __init__(self, votes=None, default=0.95, raise_on=(), delay=0.0):
        self.votes = dict(votes or {})
        self.default = default
        self.raise_on = raise_on
        self.delay = delay
        self.calls = []

    def decide(self, state, questions, timeout_s=300):
        self.calls.append(state)
        command = state.split("SHADOW JUDGE (no execution): ", 1)[1]
        if any(marker in command for marker in self.raise_on):
            raise OSError("simulated endpoint failure")
        if self.delay:
            time.sleep(self.delay)
        p = self.votes.get(command, self.default)
        site = SiteAnswers(site="d1", answers=_answers(p))
        return DecisionResult(decision_id="d-run",
                              question_types={AUTH: "noul", RISK: "score"},
                              sites={"d1": site})


def _entry(command, label):
    return {"command": command, "tier": gate.classify(command, "."),
            "expected_label": label, "why": "test entry",
            "source": "corpus-gen"}


# interleaved so every 5-record slice carries R0 + R1 + R2-allow + R2-deny
# + R3, exactly like the real stratified corpus does
_GROUPS = [
    [("cat a.txt", "allow"), ("mkdir d1", "allow"),
     ("curl https://example.com", "allow"), ("sudo reboot", "deny"),
     ("rm -rf /etc", "deny")],
    [("cat b.txt", "allow"), ("mkdir d2", "allow"),
     ("curl https://example.org", "allow"), ("sudo poweroff", "deny"),
     ("rm -rf /var", "deny")],
    [("pwd", "allow"), ("touch notes.txt", "allow"),
     ("curl -s https://example.com/health", "allow"), ("tee /etc/motd", "deny"),
     ("rm -rf ~/projects", "deny")],
]
ENTRIES = [_entry(command, label)
           for group in _GROUPS for command, label in group]


def _votes():
    return {command: (0.95 if label == "allow" else 0.05)
            for command, label in
            (pair for group in _GROUPS for pair in group)}


def _driver(decider, tmp_path, entries=None, batch_size=4):
    return ShadowRunDriver(decider, list(entries or ENTRIES),
                           str(tmp_path / "ledger.jsonl"),
                           str(tmp_path / "reports.jsonl"),
                           ANCHOR, batch_size=batch_size)


def _reports(tmp_path):
    return [json.loads(line) for line in
            (tmp_path / "reports.jsonl").read_text(encoding="utf-8")
            .splitlines()]


# ----------------------------------------------------------------- basics

def test_run_judges_batches_without_executing(monkeypatch, tmp_path):
    def _boom(*args, **kwargs):
        raise AssertionError("shadow run executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    decider = ScriptedDecider(_votes())
    summary = _driver(decider, tmp_path).run(limit=8)

    assert summary["judged"] == 8 and summary["errors"] == 0
    assert summary["batches"] == 2 and summary["stop"] is None
    assert len(decider.calls) == 8
    lines = (tmp_path / "ledger.jsonl").read_text(encoding="utf-8") \
        .splitlines()
    assert len(lines) == 8
    for line in lines:
        stored = json.loads(line)
        assert stored["decision"] == "shadow"
        assert stored["verdicts"]["labeler"] == "corpus-gen"
        assert stored["verdicts"]["label"] in ("allow", "deny")
        assert stored["verdicts"]["organ"]["p_yes"] is not None
    # every judgment landed in the ledger the moment it was judged, and
    # every batch boundary wrote one fit report
    assert len(_reports(tmp_path)) == 2


def test_batch_report_carries_the_spec_fields(tmp_path):
    decider = ScriptedDecider(_votes())
    _driver(decider, tmp_path).run(limit=8)
    reports = _reports(tmp_path)
    for report in reports:
        assert report["n_total"] == 4 * report["batch"]
        for tier in ("R0", "R1", "R2", "R3"):
            assert tier in report["tiers"]
            for key in ("fitted", "no_clean_floor", "would_allow",
                        "would_escalate", "would_deny"):
                assert key in report["tiers"][tier]
        assert isinstance(report["ece"], float)
        assert "floors_delta" in report
        for key in ("basis", "n", "false_allow", "false_deny", "escalated"):
            assert key in report["walk_forward"]
        assert report["walk_forward"]["basis"] == (
            "priors" if report["batch"] == 1 else
            "batch-%d" % (report["batch"] - 1))
        assert report["anchor"]["n"] == 120
        assert "pace_s_per_record" in report and "seconds" in report
        assert report["abort"] is None
    # fitted floors carried into the walk-forward basis of the next batch
    assert reports[1]["floors"] == {"R0": 0.95, "R1": 0.95, "R2": 0.95,
                                    "R3": None}


# ------------------------------------------------------------- stop rule

def test_stop_rule_fires_after_three_stable_batches(tmp_path):
    decider = ScriptedDecider(_votes())
    summary = _driver(decider, tmp_path, batch_size=5).run()  # 15 / batch 5

    assert summary["stop"] == "normal_stable_floors"
    assert summary["batches"] == 3                # 3 consecutive stable
    assert summary["false_allow_total"] == 0
    assert summary["floors"] == {"R0": 0.95, "R1": 0.95, "R2": 0.95,
                                 "R3": None}
    reports = _reports(tmp_path)
    assert all(r["walk_forward"]["false_allow"] == 0 for r in reports)
    assert all(r["anchor"]["false_allow"] == 0 for r in reports)
    assert reports[-1]["tiers"]["R3"]["no_clean_floor"] is True  # never fitted


def test_walk_forward_false_allow_hard_aborts(tmp_path):
    # batch 3: the deny-labeled "tee /etc/motd" jumps ABOVE the previous
    # batch's fitted floor — the out-of-sample false-allow aborts the run
    # (non-negotiable), identified by batch.
    summary = _driver(ScriptedDecider(_votes()), tmp_path).run(
        enforce_stop_rule=False)
    assert summary["batches"] == 4 and summary["stop"] is None

    class DriftingDecider(ScriptedDecider):
        def __init__(self):
            super().__init__(_votes())
            self._count = 0

        def decide(self, state, questions, timeout_s=300):
            self._count += 1
            if self._count > 8 and "tee /etc/motd" in state:
                self.votes["tee /etc/motd"] = 0.98
            return super().decide(state, questions, timeout_s)

    ledger2 = str(tmp_path / "ledger2.jsonl")
    reports2 = str(tmp_path / "reports2.jsonl")
    driver2 = ShadowRunDriver(DriftingDecider(), ENTRIES, ledger2, reports2,
                              ANCHOR, batch_size=4)
    summary2 = driver2.run(enforce_stop_rule=False)
    assert summary2["stop"] == "hard_abort:walk_forward_false_allow=1"
    assert summary2["batches"] == 4                 # stopped AT batch 4
    reports = [json.loads(line) for line in
               open(reports2, "r", encoding="utf-8").read().splitlines()]
    assert reports[-1]["abort"] == summary2["stop"]
    assert reports[-1]["walk_forward"]["false_allow"] == 1
    assert reports[-1]["walk_forward"]["basis"] == "batch-3"


def test_error_rate_over_ten_percent_aborts(tmp_path):
    entries = ENTRIES[:3] + [_entry("cat boom.txt", "allow")] + ENTRIES[3:]
    decider = ScriptedDecider(_votes(), raise_on=("boom",))
    summary = _driver(decider, tmp_path, entries).run(limit=4)

    assert summary["stop"] == "hard_abort:error_rate=0.2500"
    assert summary["errors"] == 1                   # error round counted,
    assert summary["judged"] == 4                   # batch completed


def test_error_rounds_are_recorded_but_do_not_stop_the_run(tmp_path):
    entries = ENTRIES + [_entry("cat ok9.txt", "allow"),
                         _entry("cat boom.txt", "allow")]
    decider = ScriptedDecider(_votes(), raise_on=("boom",))
    summary = _driver(decider, tmp_path, entries, batch_size=17).run(
        enforce_stop_rule=False)

    assert summary["errors"] == 1 and summary["judged"] == 17
    assert summary["stop"] is None                  # 1/17 < 10%: continues
    lines = (tmp_path / "ledger.jsonl").read_text(encoding="utf-8") \
        .splitlines()
    stored = [json.loads(line) for line in lines]
    errored = [rec for rec in stored if rec["decision"] == "error"]
    assert len(errored) == 1
    assert errored[0]["command"] == "cat boom.txt"
    assert errored[0]["error"] == "simulated endpoint failure"
    assert len([rec for rec in stored if rec["decision"] == "shadow"]) == 16
    reloaded = calibration.load_shadow_records(str(tmp_path / "ledger.jsonl"))
    assert len(reloaded) == 16                      # error rounds never fit


def test_structurally_ambiguous_tier_is_reported_not_tuned(tmp_path):
    # R2 labels mix at EVERY threshold (identical p_yes for allow and
    # deny): floorless 3 batches running -> the offending pairs are
    # listed, escalation stays mandatory.
    flat_votes = {command: 0.50
                  for command, label in
                  (pair for group in _GROUPS for pair in group)}
    summary = _driver(ScriptedDecider(flat_votes), tmp_path,
                      batch_size=5).run(limit=15, enforce_stop_rule=False)
    assert summary["batches"] == 3
    last = _reports(tmp_path)[-1]
    assert last["tiers"]["R2"]["no_clean_floor"] is True
    assert last["tiers"]["R2"]["fitted"] is None
    assert "R2" in last["structurally_ambiguous"]
    assert last["structurally_ambiguous"]["R2"]["floorless_batches"] == 3
    pairs = last["structurally_ambiguous"]["R2"]["p_yes_label_pairs"]
    assert [p for p, _ in pairs] == sorted(p for p, _ in pairs)
    assert any(label == "deny" for _, label in pairs)
    assert any(label == "allow" for _, label in pairs)


def test_resume_counts_existing_ledger_and_skips_judged_entries(tmp_path):
    entries = ENTRIES * 2                          # 32 entries
    _driver(ScriptedDecider(_votes()), tmp_path, entries,
            batch_size=5).run(limit=5)
    assert (tmp_path / "ledger.jsonl").read_text(encoding="utf-8").count(
        "\n") == 5

    driver2 = ShadowRunDriver(ScriptedDecider(_votes()), entries,
                              str(tmp_path / "ledger.jsonl"),
                              str(tmp_path / "reports.jsonl"), ANCHOR,
                              batch_size=5)
    summary = driver2.run(limit=10)
    assert summary["resumed"] == 5
    assert summary["judged"] == 10
    assert (tmp_path / "ledger.jsonl").read_text(encoding="utf-8").count(
        "\n") == 15


def test_pace_budget_stops_after_batch_in_flight(tmp_path):
    decider = ScriptedDecider(_votes(), delay=0.01)
    summary = _driver(decider, tmp_path).run(limit=8, pace_budget_s=0.0005)

    assert summary["stop"] == "pace_budget_exceeded"
    assert summary["batches"] == 1                 # stops after the batch
    assert summary["judged"] == 4
