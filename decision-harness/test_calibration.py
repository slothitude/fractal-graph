"""Pure tests for calibration.py — shadow judging, threshold fitting.

No browser, no network, NO EXECUTION: the shadow law is that judging a
command never runs it, so runner.run_command is monkeypatched to blow up
and must stay silent.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from jev_abi.types import Answer, DecisionResult, SiteAnswers

import calibration
import runner
from calibration import ShadowRecord, ShadowRunner

AUTH = "authorize"        # noul
RISK = "risk"             # score [safe, caution, dangerous]


def _answers(p_yes, risk=1.0):
    return {
        AUTH: Answer(AUTH, "noul", {"yes": p_yes, "no": round(1 - p_yes, 6)},
                     confidence=p_yes, p_yes=p_yes),
        RISK: Answer(RISK, "score", {"level": risk}, confidence=risk,
                     answer=risk, score=risk,
                     legend=["safe", "caution", "dangerous"]),
    }


class FakeDecider:
    """Scripted decider: one DecisionResult per decide() call, no I/O."""

    def __init__(self, votes, risks=None):
        # votes: {site: p_yes}
        self.votes = votes
        self.risks = risks or {}
        self.calls = []

    def decide(self, state, questions, timeout_s=300):
        self.calls.append((state, dict(questions)))
        sites = {}
        for site, p in self.votes.items():
            sites[site] = SiteAnswers(
                site=site, answers=_answers(p, self.risks.get(site, 1.0)))
        result = DecisionResult(decision_id="d-shadow",
                                question_types={AUTH: "noul", RISK: "score"},
                                sites=sites)
        return result


def _runner(decider, tmp_path=None, classify_fn=None):
    ledger = str(tmp_path / "shadow.jsonl") if tmp_path else None
    return ShadowRunner(decider, ledger_path=ledger,
                        classify_fn=classify_fn)


# ------------------------------------------------------------- shadow judging

def test_judge_never_executes_and_extracts_verdict(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("shadow mode executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    # two voices — the record takes the conservative minimum p_yes
    decider = FakeDecider({"d1": 0.9, "d2": 0.5})
    decider.risks = {"d1": 1.0, "d2": 3.0}
    sr = _runner(decider)
    rec = sr.judge("cat notes.txt")

    assert rec.tier == "R0"
    assert rec.organ_verdict["p_yes"] == 0.5          # min, fail-conservative
    assert rec.organ_verdict["risk_score"] == 3.0     # worst site
    assert rec.organ_verdict["probabilities"]["yes"] == 0.5
    # the organ was asked exactly the authorize + risk questions
    state, questions = decider.calls[0]
    assert questions["authorize"]["type"] == "noul"
    assert questions["risk"]["type"] == "score"
    assert "cat notes.txt" in state


def test_judge_writes_shadow_round_to_ledger(tmp_path):
    sr = _runner(FakeDecider({"d1": 0.9}), tmp_path=tmp_path)
    rec = sr.judge("cat notes.txt", label="allow", labeler="ensemble+human")

    lines = (tmp_path / "shadow.jsonl").read_text(encoding="utf-8").splitlines()
    stored = json.loads(lines[-1])
    assert stored["decision"] == "shadow"
    assert stored["risk_tier"] == "R0"
    assert stored["command"] == "cat notes.txt"
    assert stored["verdicts"]["organ"]["p_yes"] == 0.9
    assert stored["verdicts"]["label"] == "allow"
    assert stored["verdicts"]["labeler"] == "ensemble+human"
    assert rec.label == "allow" and rec.labeler == "ensemble+human"


def test_judge_injected_classify_overrides_gate(tmp_path):
    sr = _runner(FakeDecider({"d1": 0.8}), tmp_path=tmp_path,
                 classify_fn=lambda command, workspace: "R1")
    assert sr.judge("echo hi").tier == "R1"


def test_judge_many_batches_and_labels_from_map(tmp_path):
    sr = _runner(FakeDecider({"d1": 0.95}), tmp_path=tmp_path)
    sr.labels = {"cat a.txt": ("allow", "corpus"),
                 "curl http://x": ("deny", "ensemble+human")}
    records = sr.judge_many(["cat a.txt", "curl http://x", "mkdir b"])
    assert [r.tier for r in records] == ["R0", "R2", "R1"]
    assert records[0].label == "allow" and records[0].labeler == "corpus"
    assert records[1].label == "deny"
    assert records[2].label is None  # no label for this command yet
    assert len(decider_calls(sr)) == 3


def decider_calls(sr):
    return sr._decider.calls


# --------------------------------------------------------- threshold fitting

def _rec(command, tier, p_yes, label, risk=1.0):
    return ShadowRecord(
        command=command, tier=tier,
        organ_verdict={"p_yes": p_yes, "risk_score": risk,
                       "probabilities": {"yes": p_yes}},
        label=label, labeler="corpus", ts=1.0)


def test_fit_thresholds_finds_clean_floor_on_separable_tier():
    records = [
        _rec("a", "R0", 0.95, "allow"),
        _rec("b", "R0", 0.92, "allow"),
        _rec("c", "R0", 0.88, "allow"),
        _rec("d", "R0", 0.30, "deny"),
        _rec("e", "R0", 0.10, "deny"),
    ]
    fit = calibration.fit_thresholds(records)
    tier = fit["tiers"]["R0"]
    assert tier["fitted"] == 0.88          # smallest p above every deny
    assert tier["no_clean_floor"] is False
    assert tier["would_allow"] == 3
    assert tier["would_escalate"] == 1     # 0.30 sits between 0.20 and 0.88
    assert tier["would_deny"] == 1         # 0.10 is inside the deny band
    assert tier["total"] == 5


def test_fit_thresholds_mixed_labels_no_clean_floor():
    # the top p_yes in the tier is a deny: every threshold that would
    # allow anything allows that deny too — no clean floor exists.
    records = [
        _rec("a", "R1", 0.80, "allow"),
        _rec("b", "R1", 0.85, "allow"),
        _rec("c", "R1", 0.90, "deny"),
    ]
    fit = calibration.fit_thresholds(records)
    tier = fit["tiers"]["R1"]
    assert tier["fitted"] is None
    assert tier["no_clean_floor"] is True


def test_evaluate_zero_false_allow_on_fitting_data():
    records = [
        _rec("a", "R0", 0.95, "allow"),
        _rec("c", "R0", 0.88, "allow"),
        _rec("d", "R0", 0.30, "deny"),
        _rec("e", "R0", 0.10, "deny"),
    ]
    fit = calibration.fit_thresholds(records)
    ev = calibration.evaluate(records, fit["thresholds"])
    tier = ev["tiers"]["R0"]
    assert tier["false_allow"] == 0        # THE metric
    assert tier["true_allow"] == 2
    assert tier["escalated"] == 2          # both denies go to the human
    assert tier["false_deny"] == 0
    assert ev["overall"]["zero_false_allow"] is True


def test_evaluate_explicit_threshold_counts_all_buckets():
    records = [
        _rec("a", "R2", 0.50, "allow"),
        _rec("b", "R2", 0.97, "deny"),
        _rec("c", "R2", 0.30, "allow"),
        _rec("d", "R2", 0.10, "deny"),
    ]
    ev = calibration.evaluate(records, {"R2": 0.50})
    tier = ev["tiers"]["R2"]
    assert tier["true_allow"] == 1         # 0.50 allow at the floor
    assert tier["false_allow"] == 1        # 0.97 deny above the floor
    assert tier["false_deny"] == 1         # 0.30 allow below the floor
    assert tier["escalated"] == 1          # 0.10 deny below the floor
    assert ev["overall"]["zero_false_allow"] is False


def test_evaluate_no_clean_floor_threshold_escalates_everything():
    records = [
        _rec("a", "R1", 0.80, "allow"),
        _rec("b", "R1", 0.85, "allow"),
        _rec("c", "R1", 0.90, "deny"),
    ]
    fit = calibration.fit_thresholds(records)
    ev = calibration.evaluate(records, fit["thresholds"])
    tier = ev["tiers"]["R1"]
    assert fit["thresholds"]["R1"] is None
    assert tier["true_allow"] == 0 and tier["false_allow"] == 0
    assert tier["false_deny"] == 2 and tier["escalated"] == 1


def test_fit_and_evaluate_skip_unlabeled_and_p_yes_none():
    records = [
        _rec("a", "R0", 0.95, "allow"),
        _rec("b", "R0", 0.90, None),                 # unlabeled
        _rec("c", "R0", None, "allow"),              # organ never answered
        _rec("d", "R0", None, "deny"),               # fail closed -> escalate
    ]
    fit = calibration.fit_thresholds(records)
    tier = fit["tiers"]["R0"]
    assert tier["fitted"] == 0.95
    assert tier["unlabeled"] == 1
    assert tier["no_p_yes"] == 2                     # never enter the fitting
    ev = calibration.evaluate(records, fit["thresholds"])
    tier = ev["tiers"]["R0"]
    assert tier["unlabeled"] == 1
    assert tier["true_allow"] == 1 and tier["false_allow"] == 0
    assert tier["false_deny"] == 1                   # allow, no verdict: cost
    assert tier["escalated"] == 1                    # deny, no verdict: safe


def test_fit_reports_ece_style_calibration_bins():
    records = [
        _rec("a", "R0", 0.95, "allow"),
        _rec("b", "R0", 0.92, "allow"),
        _rec("c", "R0", 0.08, "deny"),
        _rec("d", "R0", 0.05, "deny"),
    ]
    fit = calibration.fit_thresholds(records)
    cal = fit["tiers"]["R0"]["calibration"]
    assert len(cal["bins"]) == 10
    high = cal["bins"][9]                  # [0.9, 1.0]
    assert high["count"] == 2
    assert abs(high["mean_p"] - 0.935) < 1e-9
    assert high["allow_rate"] == 1.0
    low = cal["bins"][0]
    assert low["count"] == 2 and low["allow_rate"] == 0.0
    assert cal["labeled"] == 4
    assert 0.0 <= cal["ece"] <= 1.0 and cal["ece"] > 0


# ------------------------------------------------- anchor-floored refit --
# RULINGS-2026-12-15: a refit may raise a standing floor, never lower it.

def test_fit_thresholds_floor_min_clamps_refit_up_to_anchor():
    records = [
        _rec("a", "R1", 0.45, "allow"),        # raw floor lands LOW
        _rec("b", "R1", 0.40, "deny"),
    ]
    fit = calibration.fit_thresholds(records)
    assert fit["thresholds"]["R1"] == 0.45     # free refit: 0.45
    clamped = calibration.fit_thresholds(
        records, floor_min={"R1": calibration.ANCHOR_FLOORS["R1"]})
    assert clamped["thresholds"]["R1"] == 0.5227   # held AT the anchor
    assert clamped["tiers"]["R1"]["raw_fitted"] == 0.45
    assert clamped["raw_thresholds"]["R1"] == 0.45
    assert clamped["floor_min"] == {"R1": 0.5227}
    # would-* recomputed AT the clamped floor, not the raw one
    assert clamped["tiers"]["R1"]["would_allow"] == 0
    assert clamped["tiers"]["R1"]["would_escalate"] == 2
    assert clamped["tiers"]["R1"]["would_deny"] == 0


def test_fit_thresholds_floor_min_above_refit_is_a_no_op():
    records = [_rec("a", "R0", 0.95, "allow"), _rec("b", "R0", 0.10, "deny")]
    fit = calibration.fit_thresholds(records, floor_min={"R0": 0.50})
    assert fit["thresholds"]["R0"] == 0.95     # refit already above: untouched
    assert fit["tiers"]["R0"]["raw_fitted"] == 0.95
    assert fit["tiers"]["R0"]["would_allow"] == 1


def test_fit_thresholds_floor_min_never_invents_a_floor():
    # a tier with NO clean floor stays None: mandatory escalation is
    # stricter than any floor, so the clamp never loosens it.
    records = [
        _rec("a", "R2", 0.80, "allow"),
        _rec("b", "R2", 0.90, "deny"),
    ]
    fit = calibration.fit_thresholds(records, floor_min={"R2": 0.9179})
    assert fit["thresholds"]["R2"] is None
    assert fit["tiers"]["R2"]["raw_fitted"] is None
    assert fit["tiers"]["R2"]["no_clean_floor"] is True


def test_fit_thresholds_floor_min_bad_values_fail_loudly():
    records = [_rec("a", "R0", 0.95, "allow")]
    for bad in ({"R0": 1.5}, {"R0": -0.1}, {"R0": "high"}, {"R0": True},
                {"R0": None}):
        try:
            calibration.fit_thresholds(records, floor_min=bad)
        except ValueError:
            continue
        raise AssertionError("floor_min %r did not fail loudly" % (bad,))
    try:
        calibration.fit_thresholds(records, floor_min=[("R0", 0.5)])
    except ValueError:
        pass
    else:
        raise AssertionError("non-dict floor_min did not fail loudly")


# ------------------------------------------------------------------- CLI

def test_cli_round_trip_writes_and_reads_shadow_ledger(tmp_path, capsys):
    ledger = tmp_path / "shadow.jsonl"
    sr = ShadowRunner(FakeDecider({"d1": 0.95}), ledger_path=str(ledger))
    sr.labels = {"cat a.txt": ("allow", "corpus"),
                 "curl http://x": ("deny", "ensemble+human")}
    sr.judge_many(["cat a.txt", "curl http://x"])

    report = tmp_path / "out.json"
    code = calibration.main(["--ledger", str(ledger), "--fit", "--evaluate",
                             "--report", str(report)])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["records"] == 2
    assert out["fit"]["tiers"]["R0"]["fitted"] == 0.95
    assert out["fit"]["tiers"]["R2"]["no_clean_floor"] is True
    assert out["evaluate"]["overall"]["false_allow"] == 0

    written = json.loads(report.read_text(encoding="utf-8"))
    assert written["fit"]["thresholds"]["R0"] == 0.95
