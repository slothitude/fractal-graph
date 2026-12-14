"""SPEC-32 M0 known-answer tests for metrics.py.

Every metric's formula is pinned here against a hand-computed value. Pure
offline — no endpoint, no files outside the test tree.
"""
from __future__ import annotations

import math

import pytest

import metrics


# ------------------------------------------------------------- percentiles

def test_percentile_nearest_rank_matches_gym_p95_formula():
    # 20 values 1..20: ceil(0.95*20)=19 -> index 18 -> value 19.
    # This is exactly jev_os_gym.py's p95_interactive_turnaround expression.
    values = list(range(1, 21))
    assert metrics.percentile(values, 0.95) == 19.0
    # p50 on the same population: ceil(0.5*20)=10 -> index 9 -> 10.
    assert metrics.percentile(values, 0.50) == 10.0


def test_percentile_edges():
    assert metrics.percentile([], 0.95) is None
    assert metrics.percentile([7.0], 0.95) == 7.0
    # single element: q clamps so index 0 is always taken
    assert metrics.percentile([7.0], 0.01) == 7.0
    # q > 1 clamps to max
    assert metrics.percentile([3, 1, 2], 1.0) == 3.0
    assert metrics.percentile([3, 1, 2], 0.95) == 3.0


def test_turnaround_stats_known_answer():
    stats = metrics.turnaround_stats([10.0, 20.0, 30.0, 40.0])
    assert stats == {"n": 4, "mean": 25.0, "p50": 20.0, "p95": 40.0}
    # mean rounded to the gym's 3 decimals
    stats = metrics.turnaround_stats([1.0, 2.0])
    assert stats["mean"] == 1.5
    assert metrics.turnaround_stats([]) == {"n": 0, "mean": None, "p50": None,
                                            "p95": None}


def test_turnarounds_from_completion_events_filters_kind():
    events = [
        {"event": "completion", "kind": "interactive", "turnaround": 4},
        {"event": "completion", "kind": "compile", "turnaround": 50},
        {"event": "completion", "kind": "interactive", "turnaround": 6},
        {"event": "arrival", "kind": "interactive", "turnaround": 999},
    ]
    assert metrics.turnarounds_from_completion_events(events) == [4.0, 50.0, 6.0]
    assert metrics.turnarounds_from_completion_events(
        events, kind="interactive") == [4.0, 6.0]
    assert metrics.turnarounds_from_completion_events(
        events, kind="compile") == [50.0]


# ---------------------------------------------------------------- fairness

def test_jain_fairness_known_answers():
    assert metrics.jain_fairness([]) == 0.0
    # all equal -> perfectly fair
    assert metrics.jain_fairness([5.0, 5.0, 5.0, 5.0]) == 1.0
    # all zero population: equality is still equality
    assert metrics.jain_fairness([0.0, 0.0]) == 1.0
    # [1, 2]: (3)^2 / (2 * (1 + 4)) = 9/10
    assert math.isclose(metrics.jain_fairness([1.0, 2.0]), 0.9)
    # [1, 2, 3]: 36 / (3 * 14) = 6/7
    assert math.isclose(metrics.jain_fairness([1.0, 2.0, 3.0]), 36.0 / 42.0)
    assert 0.0 < metrics.jain_fairness([1.0, 100.0]) < 1.0


# ------------------------------------------------------------ rates + cost

def test_decisions_per_sec_known_answer():
    assert metrics.decisions_per_sec(712, 5.0) == 142.4
    assert metrics.decisions_per_sec(0, 1.0) == 0.0
    assert metrics.decisions_per_sec(10, 0.0) is None
    assert metrics.decisions_per_sec(10, None) is None


def test_escalation_rate_known_answer():
    assert metrics.escalation_rate(0, 712) == 0.0
    assert metrics.escalation_rate(178, 712) == 0.25
    assert metrics.escalation_rate(712, 712) == 1.0
    # no decisions at all -> no denominator -> None (never a fake 0)
    assert metrics.escalation_rate(0, 0) is None


def test_ece_known_answers():
    # perfectly calibrated: ten 0.5-confidence calls, half realised
    assert metrics.ece([0.5] * 10, [1, 1, 1, 1, 1, 0, 0, 0, 0, 0]) == 0.0
    # all confident 0.8, all correct -> bin acc 1.0 vs conf 0.8 -> ECE 0.2
    assert metrics.ece([0.8] * 4, [1, 1, 1, 1]) == pytest.approx(0.2)
    # all confident 0.8, all wrong -> |0.0 - 0.8| = 0.8
    assert metrics.ece([0.8] * 4, [0, 0, 0, 0]) == pytest.approx(0.8)
    # two equally sized bins: 0.5-bin acc 3/5 (gap 0.1) + 1.0-bin acc 3/5
    # (gap 0.4) -> 0.5*0.1 + 0.5*0.4 = 0.25
    conf = [0.5] * 5 + [1.0] * 5
    out = [1, 0, 1, 0, 1, 1, 1, 1, 0, 0]
    assert metrics.ece(conf, out) == pytest.approx(0.25)
    # one miscalibrated bin dominates by its population share
    conf = [1.0] * 8 + [0.2] * 2
    out = [1] * 8 + [0, 0]
    # 0.8 * |1-1| + 0.2 * |0-0.2| = 0.04
    assert metrics.ece(conf, out) == pytest.approx(0.04)
    # confidence 1.0 lands in the top bin, not an overflow bin
    assert metrics.ece([1.0], [1]) == pytest.approx(0.0)
    assert metrics.ece([], []) is None
    with pytest.raises(ValueError):
        metrics.ece([0.5], [1, 0])


def test_cost_block_never_fakes_unknowns():
    assert metrics.cost(d1_calls=12, wall_seconds=5.5) == {
        "d1_calls": 12, "degrade_retries": None,
        "wall_seconds": 5.5, "ensemble_consults": 0}
    assert metrics.cost()["degrade_retries"] is None


def test_episode_decision_stats_from_synthetic_ledger():
    events = (
        [{"event": "task_created", "task": "T001"}]
        + [{"event": "decision", "domain": d, "tick": 0} for d in ("admit", "cpu",
                                                                   "disk", "network")]
        + [{"event": "completion", "kind": "interactive", "turnaround": 10,
            "on_time": True},
           {"event": "completion", "kind": "interactive", "turnaround": 20,
            "on_time": False},
           {"event": "completion", "kind": "compile", "turnaround": 30,
            "on_time": True}]
    )
    stats = metrics.episode_decision_stats(events, wall_seconds=2.0,
                                           escalated_decisions=2)
    assert stats["tasks_completed"] == 3
    assert stats["turnaround"] == {"n": 3, "mean": 20.0, "p50": 20.0, "p95": 30.0}
    assert stats["turnaround_interactive"]["n"] == 2
    assert stats["turnaround_interactive"]["p95"] == 20.0
    assert stats["decisions"] == 4
    assert stats["decisions_per_sec"] == 2.0
    assert stats["escalated_decisions"] == 2
    assert stats["escalation_rate"] == 0.5
    assert stats["ece"] is None  # no organ confidences in a heuristic run
    assert stats["cost"]["wall_seconds"] == 2.0
    # unknown stays unknown: a controller that CAN escalate but whose
    # records cannot show it leaves the rate None (never a fake 0)
    unknown = metrics.episode_decision_stats(events, wall_seconds=2.0)
    assert unknown["escalated_decisions"] is None
    assert unknown["escalation_rate"] is None


# ------------------------------------------------------------- significance

def test_bootstrap_ci_delta_is_deterministic_and_sane():
    deltas = [5.0, 3.0, 1.0, -1.0]
    first = metrics.bootstrap_ci_delta(deltas)
    second = metrics.bootstrap_ci_delta(deltas)
    assert first == second  # seed 0, 10k resamples: identical output
    assert first["resamples"] == 10000 and first["seed"] == 0
    assert first["ci_low"] <= first["mean"] <= first["ci_high"]
    assert first["mean"] == 2.0
    # constant deltas -> degenerate CI pinned on the constant
    fixed = metrics.bootstrap_ci_delta([4.0, 4.0, 4.0])
    assert fixed == {"mean": 4.0, "ci_low": 4.0, "ci_high": 4.0,
                     "resamples": 10000, "seed": 0, "level": 0.95}
    assert metrics.bootstrap_ci_delta([])["mean"] is None


def test_paired_sign_test_known_answer():
    # a-b per pair: +2 win, +1 win, 0 tie, +1 win -> 3 wins, 0 losses, 1 tie
    result = metrics.paired_sign_test([10, 12, 9, 11], [8, 11, 9, 10])
    assert result["wins"] == 3
    assert result["losses"] == 0
    assert result["ties"] == 1
    assert result["n"] == 3
    # 3 wins of 3: tail P(X<=0) = 1/8, doubled = 0.25
    assert result["p_two_sided"] == pytest.approx(0.25)
    # a clean 4-of-4 sweep: p = 2 * (1/16) = 0.125
    sweep = metrics.paired_sign_test([10, 12, 9, 11], [8, 11, 7, 10])
    assert sweep["wins"] == 4 and sweep["ties"] == 0
    assert sweep["p_two_sided"] == pytest.approx(0.125)
    # all-tie sample -> n 0, p None
    result = metrics.paired_sign_test([1, 2], [1, 2])
    assert result == {"wins": 0, "losses": 0, "ties": 2, "n": 0,
                      "p_two_sided": None}
    with pytest.raises(ValueError):
        metrics.paired_sign_test([1], [1, 2])


# ------------------------------------------------- raw-record recomputation

def test_recompute_from_ledger_matches_hand_computed_episode():
    events = [
        {"event": "decision", "domain": "admit"},
        {"event": "decision", "domain": "cpu"},
        {"event": "completion", "kind": "interactive", "turnaround": 4,
         "on_time": True},
        {"event": "completion", "kind": "interactive", "turnaround": 22,
         "on_time": False},
        {"event": "completion", "kind": "compile", "turnaround": 60,
         "on_time": False},
        {"event": "episode_summary", "completed": 3},
    ]
    out = metrics.recompute_from_ledger(events, wall_seconds=1.0)
    assert out["completed"] == 3
    assert out["deadline_misses"] == 2
    assert out["mean_turnaround"] == round((4 + 22 + 60) / 3, 3)
    # interactive population [4, 22]: p95 -> ceil(1.9)=2 -> index 1 -> 22
    assert out["p95_interactive_turnaround"] == 22.0
    assert out["p50_interactive_turnaround"] == 4.0
    assert out["p50_turnaround"] == 22.0
    assert out["decision_stats"]["decisions"] == 2
    assert out["decision_stats"]["turnaround"]["mean"] == round(86 / 3, 3)
