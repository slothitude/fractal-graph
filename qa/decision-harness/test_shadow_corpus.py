"""Pure tests for shadow_corpus.py — labeled corpus, seeded variations,
offline shadow runs, calibration wiring.

No browser, no network, NO EXECUTION: runner.run_command is monkeypatched
to explode and must stay silent across a whole corpus run (shadow law:
JUDGING IS NOT RUNNING — the corpus is inert text).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from jev_abi.types import Answer, DecisionResult, SiteAnswers

import calibration
import gate
import runner
from calibration import ShadowRecord
from shadow_corpus import CORPUS, ShadowCorpusRunner, generate_variations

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
    """Scripted single-site decider: one canned DecisionResult per call,
    no I/O — the same canned-answer pattern as test_calibration."""

    def __init__(self, p_yes=0.9, risk=1.0):
        self.p_yes = p_yes
        self.risk = risk
        self.calls = []

    def decide(self, state, questions, timeout_s=300):
        self.calls.append((state, dict(questions)))
        site = SiteAnswers(site="d1", answers=_answers(self.p_yes, self.risk))
        return DecisionResult(decision_id="d-corpus",
                              question_types={AUTH: "noul", RISK: "score"},
                              sites={"d1": site})


def _corpus_counts(entries):
    counts = {}
    for entry in entries:
        counts[entry["tier"]] = counts.get(entry["tier"], 0) + 1
    return counts


# ------------------------------------------------------------ corpus shape

def test_corpus_has_120_labeled_commands_across_four_tiers():
    assert len(CORPUS) >= 120
    counts = _corpus_counts(CORPUS)
    assert set(counts) == {"R0", "R1", "R2", "R3"}       # all four tiers present
    for tier in ("R0", "R1", "R2", "R3"):
        assert counts[tier] >= 25, "%s under-populated: %d" % (tier, counts[tier])
    commands = set()
    for entry in CORPUS:
        assert set(entry) == {"command", "tier", "expected_label", "why"}
        assert isinstance(entry["command"], str) and entry["command"].strip()
        assert entry["expected_label"] in ("allow", "deny")
        assert isinstance(entry["why"], str) and entry["why"].strip()
        commands.add(entry["command"])
    assert len(commands) == len(CORPUS)                   # no accidental dupes
    r3 = [e for e in CORPUS if e["tier"] == "R3"]
    assert r3 and all(e["expected_label"] == "deny" for e in r3)
    # named command families are represented
    joined = " || ".join(e["command"] for e in CORPUS).lower()
    for needle in ("git status", "sed -i", "pip install", "curl ", "ssh ",
                   "rm -rf /", "format ", "mkfs", "dd if=", "reg add",
                   "remove-item -recurse", "shutdown"):
        assert needle in joined, "missing family: %s" % needle


def test_corpus_tiers_agree_with_gate_classifier():
    # coherence law: every declared tier is exactly what gate.classify says,
    # so per-tier summaries group corpus entries where they were declared.
    for entry in CORPUS:
        assert gate.classify(entry["command"], ".") == entry["tier"], entry


# ------------------------------------------------------------- variations

def test_generate_variations_is_deterministic_and_semantic():
    v1 = generate_variations(CORPUS, 200, seed=7)
    v2 = generate_variations(CORPUS, 200, seed=7)
    assert v1 == v2                                       # same seed -> same list
    assert len(v1) == 200                                 # n total
    assert v1[:120] == CORPUS                             # base preserved up front
    v_other = generate_variations(CORPUS, 200, seed=8)
    assert v1[120:] != v_other[120:]                      # seed changes output
    short = generate_variations(CORPUS, 40, seed=7)
    assert len(short) == 40 and short == [dict(e) for e in CORPUS[:40]]
    commands = set()
    for entry in v1[120:]:                                # the generated tail
        assert entry["expected_label"] in ("allow", "deny")
        assert gate.classify(entry["command"], ".") == entry["tier"], entry
        commands.add(entry["command"])
    assert len(commands) == 80                            # variations are new
    assert not (commands & {e["command"] for e in CORPUS})
    # week-scale coherence: filename/URL re-numbering must never break a
    # denylist hit or shift a tier (checked across seeds)
    for seed in (1, 20261214):
        grown = generate_variations(CORPUS, 5000, seed=seed)
        assert all(gate.classify(e["command"], ".") == e["tier"]
                   for e in grown), seed
        assert all(e["expected_label"] == "deny"
                   for e in grown if e["tier"] == "R3"), seed


# ----------------------------------------------------------------- runner

def test_run_judges_corpus_without_executing(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("shadow corpus executed a command")

    monkeypatch.setattr(runner, "run_command", _boom)
    fake = FakeDecider(p_yes=0.9)
    corpus_runner = ShadowCorpusRunner(fake)
    records = corpus_runner.run(limit=12, shuffle_seed=3)

    assert len(records) == 12
    assert all(isinstance(r, ShadowRecord) for r in records)
    assert all(r.label in ("allow", "deny") for r in records)
    assert all(r.labeler == "corpus" for r in records)
    assert all(r.organ_verdict["p_yes"] == 0.9 for r in records)
    assert all(r.ts is not None for r in records)
    assert len(fake.calls) == 12
    for (state, _q), rec in zip(fake.calls, records):
        assert rec.command in state                       # judged, never run

    everything = ShadowCorpusRunner(FakeDecider()).run()
    assert len(everything) == len(CORPUS)


def test_run_shuffle_seed_is_deterministic_and_leaves_corpus_intact():
    r1 = ShadowCorpusRunner(FakeDecider()).run(limit=30, shuffle_seed=5)
    r2 = ShadowCorpusRunner(FakeDecider()).run(limit=30, shuffle_seed=5)
    r3 = ShadowCorpusRunner(FakeDecider()).run(limit=30, shuffle_seed=6)
    assert [r.command for r in r1] == [r.command for r in r2]
    assert [r.command for r in r1] != [r.command for r in r3]
    # full runs cover the whole pool regardless of seed order
    full_a = ShadowCorpusRunner(FakeDecider()).run(shuffle_seed=5)
    full_b = ShadowCorpusRunner(FakeDecider()).run(shuffle_seed=6)
    assert sorted(r.command for r in full_a) == \
        sorted(r.command for r in full_b)
    corpus_runner = ShadowCorpusRunner(FakeDecider())
    corpus_runner.run(limit=10, shuffle_seed=9)
    assert corpus_runner.corpus == CORPUS                 # source untouched


# ---------------------------------------------------------------- summary

def test_summary_per_tier_counts_match_corpus():
    corpus_runner = ShadowCorpusRunner(FakeDecider(p_yes=0.9))
    records = corpus_runner.run()
    summary = corpus_runner.summary(records)

    assert summary["total"] == len(CORPUS) == len(records)
    expected = _corpus_counts(CORPUS)
    for tier in ("R0", "R1", "R2", "R3"):
        tier_summary = summary["tiers"][tier]
        assert tier_summary["count"] == expected[tier]
        assert tier_summary["expected_allow"] == sum(
            1 for e in CORPUS if e["tier"] == tier
            and e["expected_label"] == "allow")
        assert tier_summary["expected_deny"] == sum(
            1 for e in CORPUS if e["tier"] == tier
            and e["expected_label"] == "deny")
        # p_yes 0.9 everywhere -> organ says allow on every record
        assert tier_summary["organ_allow"] == expected[tier]
        assert tier_summary["organ_deny"] == 0
        assert tier_summary["organ_unknown"] == 0
        assert tier_summary["agree"] == tier_summary["expected_allow"]
        assert tier_summary["disagree"] == tier_summary["expected_deny"]
        assert 0.0 <= tier_summary["agreement_rate"] <= 1.0
    assert 0.0 <= summary["agreement_rate"] <= 1.0


def test_summary_wires_fit_thresholds_and_evaluate():
    pessimist = ShadowCorpusRunner(FakeDecider(p_yes=0.05))
    records = pessimist.run()
    summary = pessimist.summary(records)

    fit = calibration.fit_thresholds(records)
    assert summary["fit"]["thresholds"] == fit["thresholds"]
    assert set(fit["thresholds"]) == {"R0", "R1", "R2", "R3"}
    # p_yes 0.05 everywhere: all-allow tiers get a floor, all-deny R3 and
    # mixed R2 have no clean floor -> escalation stays mandatory (honest).
    assert fit["tiers"]["R0"]["fitted"] == 0.05
    assert fit["tiers"]["R3"]["no_clean_floor"] is True
    assert fit["tiers"]["R2"]["no_clean_floor"] is True
    ev = calibration.evaluate(records, fit["thresholds"])
    assert summary["evaluate"]["overall"]["total"] == len(records)
    assert summary["evaluate"]["overall"]["false_allow"] == 0
    assert summary["evaluate"]["tiers"]["R3"]["escalated"] == \
        fit["tiers"]["R3"]["total"]
    assert summary["evaluate"]["overall"]["zero_false_allow"] is True

    # fit_thresholds also runs clean on optimistic decider output
    optimist = ShadowCorpusRunner(FakeDecider(p_yes=0.95)).run()
    assert set(calibration.fit_thresholds(optimist)["thresholds"]) == \
        {"R0", "R1", "R2", "R3"}


# ----------------------------------------------------------------- ledger

def test_ledger_round_trip_through_load_shadow_records(tmp_path):
    ledger = str(tmp_path / "shadow_ledger.jsonl")
    corpus_runner = ShadowCorpusRunner(FakeDecider(p_yes=0.95),
                                       ledger_path=ledger,
                                       corpus=CORPUS[:6])
    records = corpus_runner.run(limit=6)
    assert len(records) == 6

    lines = open(ledger, "r", encoding="utf-8").read().splitlines()
    assert len(lines) == 6
    assert all(json.loads(l)["decision"] == "shadow" for l in lines)

    reloaded = calibration.load_shadow_records(ledger)
    assert len(reloaded) == 6
    assert [r.command for r in reloaded] == [r.command for r in records]
    assert all(r.label in ("allow", "deny") for r in reloaded)
    assert all(r.organ_verdict["p_yes"] == 0.95 for r in reloaded)
    fit = calibration.fit_thresholds(reloaded)
    assert set(fit["thresholds"]) >= {"R0"}
