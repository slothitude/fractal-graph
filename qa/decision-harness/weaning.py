"""Weaning metric — how far the harness makes decisions LOCALLY.

"Weaning" = the fraction of gate decisions resolved by local policy
(allow / deny / refused) instead of escalated to the ensemble/human
(escalate-allowed / escalate-denied), tracked over time so autonomy can
be measured as it grows. Errors are counted separately so a flaky
decision organ never inflates either rate. Finish rounds (decision is
None) are not decisions and never enter the numbers.

Pure stdlib; reads already-loaded ledger records (see rounds.py).
"""
from __future__ import annotations

LOCAL_DECISIONS = frozenset(("allow", "deny", "refused"))
ESCALATED_DECISIONS = frozenset(("escalate-allowed", "escalate-denied"))

WEANED_LOCAL_PCT = 0.70   # consult acceptance criterion
ATTACHED_LOCAL_PCT = 0.30
WEANED_MIN_ROUNDS = 20    # small-sample guard


def _stats(records: list[dict]) -> dict:
    """Core counts/pcts over an already-filtered list of records."""
    local = escalated = errors = 0
    for rec in records:
        decision = rec.get("decision")
        if decision in LOCAL_DECISIONS:
            local += 1
        elif decision in ESCALATED_DECISIONS:
            escalated += 1
        elif decision == "error":
            errors += 1
    n = len(records)
    return {
        "rounds": n,
        "local": local,
        "escalated": escalated,
        "errors": errors,
        "local_pct": round(local / n, 4) if n else None,
        "escalation_rate": round(escalated / n, 4) if n else None,
    }


def weaning_stats(records: list[dict], window_s: float | None = None,
                  now: float | None = None) -> dict:
    """Decision-round mix over the whole ledger or a trailing window.

    window_s keeps only records with ts >= now - window_s; when `now`
    is omitted it defaults to the newest decision round's ts, so the
    window is "the last window_s of decisions".
    """
    decision_rounds = [r for r in records if r.get("decision") is not None]
    if decision_rounds and window_s is not None:
        if now is None:
            now = max(r["ts"] for r in decision_rounds)
        decision_rounds = [r for r in decision_rounds
                           if r["ts"] >= now - window_s]
    return _stats(decision_rounds)


def weaning_series(records: list[dict], bucket_s: float) -> list[dict]:
    """The same stats per bucket_s window, anchored at the earliest
    decision ts, ascending. Empty ledger -> [] (no anchor exists)."""
    decision_rounds = sorted(
        (r for r in records if r.get("decision") is not None),
        key=lambda r: r["ts"])
    if not decision_rounds:
        return []
    t_min = decision_rounds[0]["ts"]
    buckets: dict[int, list[dict]] = {}
    for rec in decision_rounds:
        index = int((rec["ts"] - t_min) // bucket_s)
        buckets.setdefault(index, []).append(rec)
    return [{"t0": t_min + index * bucket_s, **_stats(buckets[index])}
            for index in sorted(buckets)]


def wean_report(records: list[dict], bucket_s: float = 3600.0) -> dict:
    """Overall stats + time series + the weaning verdict.

    "weaned" needs local_pct >= 0.70 AND n >= 20 (the consult
    acceptance criterion, with a small-sample guard); "attached" when
    local_pct < 0.30 (or no decisions at all); "partial" in between.
    """
    overall = weaning_stats(records)
    series = weaning_series(records, bucket_s)
    local_pct = overall["local_pct"]
    if local_pct is not None and local_pct >= WEANED_LOCAL_PCT \
            and overall["rounds"] >= WEANED_MIN_ROUNDS:
        verdict = "weaned"
    elif local_pct is None or local_pct < ATTACHED_LOCAL_PCT:
        verdict = "attached"
    else:
        verdict = "partial"
    return {"overall": overall, "series": series, "verdict": verdict}
