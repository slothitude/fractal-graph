#!/usr/bin/env python3
"""SPEC-32 M0 metric set: pure functions over episode records.

Every number in the flagship comparison table comes from this module; each
function's formula is pinned by a known-answer test in test_metrics.py.

Metric set (SPEC-32 §3, the authoritative measurement list):
  p50/p95 turnaround       all tasks AND interactive-only
  mean turnaround          (the gym's existing headline)
  jain_fairness            over per-task turnaround
  decisions_per_sec        domain decisions / wall seconds
  escalation_rate          abstentions + fallbacks / total domain decisions
  ece                      10-bin expected calibration error
  cost                     d1 calls, degrade-retries, wall seconds, consults
  bootstrap_ci_delta       per-seed deltas, 10k resamples, seed 0
  paired_sign_test         on p95 per-seed deltas

Percentile convention: nearest-rank, ``sorted(values)[ceil(q*n)-1]`` — the
EXACT formula already used by the gym for p95 interactive turnaround
(jev_os_gym.py run()); p50 uses the same family for consistency, so the table
regenerates the existing evidence numbers to the decimal.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence


# ------------------------------------------------------------- percentiles

def percentile(values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile: sorted(values)[max(0, ceil(q*n)-1)].

    Byte-compatible with the gym's p95_interactive_turnaround formula.
    None for an empty sequence. q is clamped to (0, 1].
    """
    if not values:
        return None
    q = min(1.0, max(q, 1.0 / len(values)))
    ordered = sorted(values)
    index = max(0, math.ceil(q * len(ordered)) - 1)
    return float(ordered[index])


def turnaround_stats(turnarounds: Sequence[float]) -> dict[str, Any]:
    """n / mean / p50 / p95 over one turnaround population."""
    if not turnarounds:
        return {"n": 0, "mean": None, "p50": None, "p95": None}
    return {
        "n": len(turnarounds),
        "mean": round(sum(turnarounds) / len(turnarounds), 3),
        "p50": percentile(turnarounds, 0.5),
        "p95": percentile(turnarounds, 0.95),
    }


def turnarounds_from_completion_events(events: Iterable[dict[str, Any]],
                                       kind: str | None = None) -> list[float]:
    """Per-task turnaround values from ledger 'completion' events.

    kind=None takes every completion; kind='interactive' restricts to that
    kind (the gym's p95_interactive_turnaround population)."""
    return [float(e["turnaround"]) for e in events
            if e.get("event") == "completion"
            and (kind is None or e.get("kind") == kind)]


# ---------------------------------------------------------------- fairness

def jain_fairness(values: Sequence[float]) -> float:
    """Jain index (sum x)^2 / (n * sum x^2) over per-task turnaround.

    1.0 = perfectly fair (all equal). Conventions: empty -> 0.0; all-zero
    population -> 1.0 (all equal is still equal)."""
    n = len(values)
    if n == 0:
        return 0.0
    total = sum(values)
    sum_squares = sum(v * v for v in values)
    if sum_squares == 0:
        return 1.0
    return (total * total) / (n * sum_squares)


# ------------------------------------------------------------ rates + cost

def decisions_per_sec(decision_count: int, wall_seconds: float) -> float | None:
    """Domain decisions per wall second. None when wall time is unusable."""
    if wall_seconds is None or wall_seconds <= 0:
        return None
    return round(decision_count / wall_seconds, 4)


def escalation_rate(escalated_decisions: int, total_decisions: int) -> float | None:
    """(abstentions + fallbacks) / total domain decisions.

    None when the episode made no decisions (no denominator). An episode that
    decided but never escalated is 0.0, not None."""
    if total_decisions <= 0:
        return None
    return round(escalated_decisions / total_decisions, 4)


def ece(confidences: Sequence[float], outcomes: Sequence[int],
        bins: int = 10) -> float | None:
    """Expected calibration error: sum_b (n_b/N) * |acc_b - mean_conf_b|.

    Equal-width bins over [0, 1] (bin index min(int(c*bins), bins-1)).
    None when there are no confidence-labelled decisions."""
    if len(confidences) != len(outcomes):
        raise ValueError("confidence/outcome length mismatch")
    n = len(confidences)
    if n == 0:
        return None
    bucket: dict[int, list[tuple[float, int]]] = {}
    for c, o in zip(confidences, outcomes):
        bucket.setdefault(min(int(c * bins), bins - 1), []).append((float(c), int(o)))
    total = 0.0
    for members in bucket.values():
        acc = sum(o for _, o in members) / len(members)
        conf = sum(c for c, _ in members) / len(members)
        total += (len(members) / n) * abs(acc - conf)
    return round(total, 6)


def cost(d1_calls: int | None = 0, degrade_retries: int | None = None,
         wall_seconds: float | None = None,
         ensemble_consults: int | None = 0) -> dict[str, Any]:
    """Cost block (SPEC-32 §3). Fields the run cannot observe stay None so
    the table never presents an unknown as a zero."""
    return {
        "d1_calls": d1_calls,
        "degrade_retries": degrade_retries,
        "wall_seconds": round(wall_seconds, 4) if wall_seconds is not None else None,
        "ensemble_consults": ensemble_consults,
    }


def episode_decision_stats(events: Iterable[dict[str, Any]],
                           wall_seconds: float | None,
                           escalated_decisions: int | None = None,
                           d1_calls: int | None = 0,
                           degrade_retries: int | None = None,
                           ensemble_consults: int | None = 0) -> dict[str, Any]:
    """The per-episode decision_stats block (SPEC-32 §3 data shapes) from raw
    ledger events + the run's cost counters.

    Escalations are passed in by the caller (organ abstentions + d1 fallback
    domains) because the plain gym ledger does not flag them. Pass 0 only
    when the controller has NO escalation path (heuristic/traditional);
    pass None when the run could have escalated but the records cannot show
    it (e.g. a d1 episode's plain ledger) — unknown stays unknown. ECE stays
    None until an organ run supplies (confidence, agreement) pairs."""
    events = list(events)
    all_t = turnarounds_from_completion_events(events)
    inter_t = turnarounds_from_completion_events(events, kind="interactive")
    decision_count = sum(1 for e in events if e.get("event") == "decision")
    return {
        "tasks_completed": len(all_t),
        "turnaround": turnaround_stats(all_t),
        "turnaround_interactive": turnaround_stats(inter_t),
        "jain_fairness": round(jain_fairness(all_t), 4),
        "decisions": decision_count,
        "decisions_per_sec": decisions_per_sec(decision_count, wall_seconds),
        "escalated_decisions": escalated_decisions,
        "escalation_rate": (escalation_rate(escalated_decisions, decision_count)
                            if escalated_decisions is not None else None),
        "ece": None,
        "cost": cost(d1_calls=d1_calls, degrade_retries=degrade_retries,
                     wall_seconds=wall_seconds,
                     ensemble_consults=ensemble_consults),
    }


# ------------------------------------------------------------- significance

def bootstrap_ci_delta(deltas: Sequence[float], resamples: int = 10000,
                       seed: int = 0, level: float = 0.95) -> dict[str, Any]:
    """Percentile bootstrap CI for the mean of per-seed deltas.

    SPEC-32 §3.1: 10k resamples, seed 0. Deterministic given (deltas,
    resamples, seed)."""
    n = len(deltas)
    if n == 0:
        return {"mean": None, "ci_low": None, "ci_high": None,
                "resamples": resamples, "seed": seed, "level": level}
    rng = __import__("random").Random(seed)
    means: list[float] = []
    for _ in range(resamples):
        sample = [deltas[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    alpha = (1.0 - level) / 2.0
    lo_index = max(0, math.ceil(alpha * resamples) - 1)
    hi_index = min(resamples - 1, math.ceil((1.0 - alpha) * resamples) - 1)
    mean = sum(deltas) / n
    return {"mean": round(mean, 4), "ci_low": round(means[lo_index], 4),
            "ci_high": round(means[hi_index], 4),
            "resamples": resamples, "seed": seed, "level": level}


def paired_sign_test(a: Sequence[float], b: Sequence[float]) -> dict[str, Any]:
    """Two-sided exact binomial sign test on paired samples (a - b).

    Ties drop out of n. Returns wins/losses/ties and the two-sided p-value."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    wins = sum(1 for x, y in zip(a, b) if x > y)
    losses = sum(1 for x, y in zip(a, b) if x < y)
    ties = len(a) - wins - losses
    n = wins + losses
    p = _binomial_two_sided(wins, n)
    return {"wins": wins, "losses": losses, "ties": ties, "n": n, "p_two_sided": p}


def _binomial_two_sided(k: int, n: int) -> float | None:
    """P(X <= min(k, n-k)) * 2 under Bin(n, 0.5); None when n == 0."""
    if n == 0:
        return None
    from math import comb

    tail = sum(comb(n, i) for i in range(0, min(k, n - k) + 1))
    return min(1.0, 2.0 * tail / (2 ** n))


# ------------------------------------------------- raw-record recomputation

def recompute_from_ledger(events: Iterable[dict[str, Any]],
                          wall_seconds: float) -> dict[str, Any]:
    """Recompute an episode's stored summary fields from raw ledger records.

    Returns the recomputed completed / deadline_misses / mean / p95 fields so
    the table generator can prove stored evidence numbers against the raw
    records (SPEC-32 M0 gate)."""
    events = list(events)
    completions = [e for e in events if e.get("event") == "completion"]
    all_t = turnarounds_from_completion_events(completions)
    inter_t = [float(e["turnaround"]) for e in completions
               if e.get("kind") == "interactive"]
    summary = {
        "completed": len(completions),
        "deadline_misses": sum(1 for e in completions if not e.get("on_time", True)),
        "mean_turnaround": round(sum(all_t) / len(all_t), 3) if all_t else None,
        "p95_interactive_turnaround": percentile(inter_t, 0.95),
        "p50_interactive_turnaround": percentile(inter_t, 0.50),
        "p50_turnaround": percentile(all_t, 0.50),
    }
    summary["decision_stats"] = episode_decision_stats(events, wall_seconds)
    return summary
