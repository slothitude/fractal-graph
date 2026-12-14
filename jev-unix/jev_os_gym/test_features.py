"""Pure tests for features.py — the #0 state-decomposition feature layer.

No network, no simulator: hand-built task views and snapshots with known
numbers so every feature value is checkable by arithmetic.
"""
from __future__ import annotations

import math
from typing import Any

import pytest

import features


def view(tid: str = "T000", **over: Any) -> dict[str, Any]:
    """One task view mirroring Simulator._view (jev_os_gym.py)."""
    v = {"id": tid, "kind": "interactive", "release": 0, "cpu_left": 2, "io_left": 1,
         "memory": 2, "priority": 10.0, "deadline": 20, "age": 5, "state": "runnable",
         "dependencies": []}
    v.update(over)
    return v


RESOURCES = {"cpu_cores": 4, "memory_capacity": 64, "memory_free": 30,
             "disk_channels": 2, "network_channels": 1}


def snapshot(ready=(), runnable=(), disk=(), net=(), tick: int = 5,
             resources: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"tick": tick,
            "resources": dict(resources or RESOURCES),
            "ready": list(ready), "runnable": list(runnable),
            "disk_wait": list(disk), "network_wait": list(net),
            "recent_history": [], "ledger_profile": {}}


# ----------------------------------------------------------- 1. slack math
def test_slack_math_known_numbers() -> None:
    # tick 5, deadline 20, work = max(1, cpu_left 2 + io_left 1) = 3
    # slack = 20 - 5 - 3 = 12; slack_ratio = 12 / max(1, 20 - 0) = 0.6
    f = features.task_features(view(), tick=5, resources=RESOURCES, priority_norm=1.0)
    assert f["slack"] == pytest.approx(12.0)
    assert f["slack_ratio"] == pytest.approx(0.6)
    assert f["age"] == pytest.approx(5.0)
    assert f["mem_frac"] == pytest.approx(2.0 / 64.0)
    # max(1, ...) floor: zero cpu_left AND zero io_left still reserves one tick
    f0 = features.task_features(view(cpu_left=0, io_left=0, deadline=20),
                                tick=5, resources=RESOURCES)
    assert f0["slack"] == pytest.approx(20.0 - 5.0 - 1.0)


# ------------------------------------------------------- 2. wait_ratio bounds
def test_wait_ratio_bounds_zero_to_one() -> None:
    for age in (0, 1, 7, 100):
        for cpu_left, io_left in ((0, 0), (1, 0), (0, 5), (3, 4), (50, 50)):
            f = features.task_features(
                view(release=0, age=age, cpu_left=cpu_left, io_left=io_left),
                tick=age, resources=RESOURCES)
            assert 0.0 <= f["wait_ratio"] <= 1.0, (age, cpu_left, io_left, f["wait_ratio"])
    # fully-waited tiny job saturates at 1.0 only when work is zero (denominator
    # floor 1 keeps age/1 <= 1); a balanced job sits strictly inside.
    assert features.task_features(view(release=0, cpu_left=0, io_left=0), tick=9,
                                  resources=RESOURCES)["wait_ratio"] == pytest.approx(1.0)


# --------------------------------------------- 3. domain_matrix shape + pad
def test_domain_matrix_shape_and_zero_pad() -> None:
    snap = snapshot(ready=[view("T001"), view("T002", kind="backup")])
    m = features.domain_matrix(snap, "ready")
    assert len(m) == 2
    assert all(len(row) == 16 for row in m)  # default D=16
    # Rows follow the snapshot's list order: row 0 is T001, row 1 is T002.
    # The only per-row difference between the two views here is the kind
    # one-hot (T001 interactive vs T002 backup → all-zero), in dims 6..9.
    assert m[0][6] == 1.0 and m[1][6] == 0.0
    # Requesting more dims than the 18 natural features zero-pads the tail.
    m32 = features.domain_matrix(snap, "ready", D=32)
    assert all(len(row) == 32 for row in m32)
    assert all(v == 0.0 for row in m32 for v in row[18:])
    # Fewer dims truncates, never overflows.
    assert all(len(row) == 8 for row in features.domain_matrix(snap, "ready", D=8))
    # Empty domain -> no rows.
    assert features.domain_matrix(snapshot(), "network_wait") == []


# --------------------------------------- 4. digest leads with lowest slack
def test_digest_leads_with_lowest_slack_task() -> None:
    late = view("T100", deadline=8, cpu_left=2, io_left=1)      # tick 5: slack -1
    comfy = view("T200", deadline=200, cpu_left=2, io_left=1)   # tick 5: slack 191
    digest = features.state_digest(snapshot(ready=[comfy, late]), "ready")
    lines = digest.splitlines()
    assert lines[0].startswith("domain=ready") and "tick=5" in lines[0] \
        and "mem_free=30" in lines[0]
    assert lines[1].startswith("T100")       # lowest slack first
    assert lines[2].startswith("T200")
    # Equal slack -> higher priority wins the earlier line.
    a = view("T300", deadline=20, priority=3.0)
    b = view("T400", deadline=20, priority=9.0)
    digest2 = features.state_digest(snapshot(ready=[a, b]), "ready").splitlines()
    assert digest2[1].startswith("T400") and digest2[2].startswith("T300")


# ------------------------------------------- 5. digest budget on 20 tasks
def test_digest_within_1200_chars_on_20_task_snapshot() -> None:
    tasks = [view(f"T{i:03d}", deadline=20 + i, priority=float(i % 12))
             for i in range(20)]
    digest = features.state_digest(snapshot(ready=tasks), "ready")
    assert len(digest) <= 1200
    assert len(digest.splitlines()) >= 2          # header + at least one task
    assert "T000" in digest                        # most urgent line survived


# ------------------------------- 6. classify-friendly slack=-2 vs slack=100
def test_classify_friendly_negative_slack_separates() -> None:
    overdue = view("T007", kind="interactive", release=0, deadline=5,
                   cpu_left=2, io_left=1)          # tick 5: slack = 5-5-3 = -3
    relaxed = view("T008", kind="backup", release=0, deadline=105,
                   cpu_left=2, io_left=1)          # tick 5: slack = 95
    f_over = features.task_features(overdue, tick=5, resources=RESOURCES)
    f_relax = features.task_features(relaxed, tick=5, resources=RESOURCES)
    assert f_over["slack"] < 0.0 <= f_relax["slack"]
    # The slack dimension alone separates the pair by > 90 units: trivially
    # linearly separable for a probe (this is the aliasing fix, numerically).
    assert f_relax["slack"] - f_over["slack"] > 90.0
    rows = features.domain_matrix(snapshot(ready=[overdue, relaxed]), "ready", D=16)
    assert rows[0][0] < 0.0 <= rows[1][0]           # dim 0 IS slack


# ------------------------------------------------------- 7. kind one-hot
def test_kind_one_hot_known_and_other() -> None:
    keys = ("is_interactive", "is_network", "is_compile", "is_maintenance")
    for kind, hot in (("interactive", 0), ("network", 1), ("compile", 2),
                      ("maintenance", 3)):
        f = features.task_features(view(kind=kind), tick=5, resources=RESOURCES)
        got = tuple(f[k] for k in keys)
        assert got == tuple(1.0 if i == hot else 0.0 for i in range(4)), kind
    # Unknown kinds (link/tests/index/backup) clip to the implicit "other"
    # bucket: all four flags zero.
    f_other = features.task_features(view(kind="backup"), tick=5, resources=RESOURCES)
    assert all(f_other[k] == 0.0 for k in keys)


# ------------------------------------ 8. no NaN/inf on pathological input
def test_no_nan_or_inf_on_pathological_snapshot() -> None:
    # zero cpu_left, zero io_left, deadline == release == tick (slack_ratio's
    # denominator floor and wait_ratio's zero numerator both fire here).
    nasty = [view("T900", kind="tests", release=5, deadline=5, cpu_left=0,
                  io_left=0, memory=0, priority=0.0, state="disk_wait"),
             view("T901", kind="maintenance", release=5, deadline=5, cpu_left=0,
                  io_left=0, memory=0, priority=0.0, state="network_wait")]
    snap = snapshot(ready=nasty, disk=[nasty[0]], net=[nasty[1]],
                    resources={"cpu_cores": 4, "memory_capacity": 1,
                               "memory_free": 0, "disk_channels": 2,
                               "network_channels": 1})
    for domain in ("ready", "runnable", "disk_wait", "network_wait"):
        for row in features.domain_matrix(snap, domain):
            assert all(math.isfinite(v) for v in row), (domain, row)
        f = features.task_features(nasty[0], tick=5, resources=snap["resources"])
        assert all(math.isfinite(v) for v in f.values())
        assert f["blocked"] == 1.0               # state ends in "_wait"
    d = features.state_digest(snap, "ready")
    assert d == d and len(d) > 0                 # digest itself stays sane
