"""Pure tests — no browser, no network, no time.time()."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from weaning import wean_report, weaning_series, weaning_stats


def _rec(ts, decision):
    return {"ts": ts, "decision": decision}


ZEROS = {
    "rounds": 0,
    "local": 0,
    "escalated": 0,
    "errors": 0,
    "local_pct": None,
    "escalation_rate": None,
}


def test_weaning_stats_counts_decisions_only():
    records = [
        _rec(1000.0, "allow"),
        _rec(1001.0, "deny"),
        _rec(1002.0, "refused"),
        _rec(1003.0, "escalate-allowed"),
        _rec(1004.0, "escalate-denied"),
        _rec(1005.0, "error"),
        {"ts": 1006.0, "decision": None, "verdicts": {"achieved": True}},
        _rec(1007.0, "allow"),
        _rec(1008.0, "escalate-allowed"),
        {"ts": 1009.0, "decision": None, "verdicts": {"achieved": False}},
    ]
    assert weaning_stats(records) == {
        "rounds": 8,          # finish rounds (decision None) excluded
        "local": 4,           # allow + deny + refused + allow
        "escalated": 3,       # escalate-allowed x2 + escalate-denied
        "errors": 1,
        "local_pct": 0.5,
        "escalation_rate": 0.375,
    }


def test_local_pct_math_rounds_to_4():
    records = [
        _rec(2000.0, "allow"),
        _rec(2001.0, "allow"),
        _rec(2002.0, "escalate-denied"),
    ]
    stats = weaning_stats(records)
    assert stats["local_pct"] == 0.6667      # round(2/3, 4)
    assert stats["escalation_rate"] == 0.3333


def test_window_filter_excludes_old_records():
    records = [
        _rec(1000.0, "allow"),           # older than the window -> dropped
        _rec(1005.0, "deny"),
        _rec(1010.0, "escalate-allowed"),
    ]
    stats = weaning_stats(records, window_s=5.0, now=1010.0)
    assert stats == {
        "rounds": 2,
        "local": 1,
        "escalated": 1,
        "errors": 0,
        "local_pct": 0.5,
        "escalation_rate": 0.5,
    }


def test_window_defaults_now_to_max_decision_ts():
    records = [
        _rec(1000.0, "allow"),
        _rec(1005.0, "deny"),
        _rec(1010.0, "escalate-allowed"),
        # a finish round AFTER the last decision must not move the anchor
        {"ts": 2000.0, "decision": None, "verdicts": {"achieved": True}},
    ]
    stats = weaning_stats(records, window_s=5.0)
    assert stats["rounds"] == 2
    assert stats["local"] == 1
    assert stats["escalated"] == 1


def test_series_bucketing_anchored_at_min_ts():
    records = [
        _rec(1000.0, "allow"),
        _rec(999.5, "deny"),              # min ts anchors bucket 0
        _rec(1009.0, "escalate-allowed"),  # 9.5 < 10 -> still bucket 0
        _rec(1009.5, "error"),            # exactly one bucket -> bucket 1
        _rec(1020.0, "allow"),            # 20.5 -> bucket 2
        {"ts": 1004.0, "decision": None},  # finish round: never bucketed
    ]
    series = weaning_series(records, 10.0)
    assert [b["t0"] for b in series] == [999.5, 1009.5, 1019.5]  # ascending
    assert series[0] == {
        "t0": 999.5,
        "rounds": 3,
        "local": 2,
        "escalated": 1,
        "errors": 0,
        "local_pct": 0.6667,
        "escalation_rate": 0.3333,
    }
    assert series[1]["rounds"] == 1 and series[1]["errors"] == 1
    assert series[1]["local_pct"] == 0.0
    assert series[2] == {
        "t0": 1019.5,
        "rounds": 1,
        "local": 1,
        "escalated": 0,
        "errors": 0,
        "local_pct": 1.0,
        "escalation_rate": 0.0,
    }


def test_verdict_thresholds():
    def _burst(n, n_local, start):
        recs = [_rec(start + float(i), "allow") for i in range(n_local)]
        recs += [_rec(start + 1000.0 + float(i), "escalate-allowed")
                 for i in range(n - n_local)]
        return recs

    # 14/20 local = 0.70 exactly, n=20 exactly -> weaned (both bounds open)
    assert wean_report(_burst(20, 14, 3000.0))["verdict"] == "weaned"
    # 1.0 local but only 19 rounds -> small-sample guard keeps it partial
    assert wean_report(_burst(19, 19, 4000.0))["verdict"] == "partial"
    # 5/10 local = 0.50 -> mid band
    assert wean_report(_burst(10, 5, 5000.0))["verdict"] == "partial"
    # 2/10 local = 0.20 < 0.30 -> attached
    assert wean_report(_burst(10, 2, 6000.0))["verdict"] == "attached"


def test_empty_records_zeros_none_pcts_attached():
    assert weaning_stats([]) == ZEROS
    # a window over nothing must not crash on max()
    assert weaning_stats([], window_s=60.0) == ZEROS
    report = wean_report([])
    assert report["overall"] == ZEROS
    assert report["series"] == []
    assert report["verdict"] == "attached"
