#!/usr/bin/env python3
"""Tests for the numeric-probe decision organ (probe_organ.py).

Pure and canned: synthetic snapshots go through features.domain_matrix (the
same D=16 rows the experiment trains on), so the tests pin the actual wire
format. No network, no simulator run, no randomness — every pass/fail is
deterministic.
"""
from __future__ import annotations

import pytest

import features
from probe_organ import LinearProbe, ProbeOrgan, UntrainedProbeError


# ----------------------------------------------------------------- helpers

def _view(tid: str, cpu_left: int, deadline: int, priority: float = 6.5,
          kind: str = "compile", memory: int = 2, age: int = 0, io_left: int = 1) -> dict:
    """One full simulator task view (the snapshot's own field set)."""
    return {"id": tid, "kind": kind, "release": 0, "cpu_left": cpu_left,
            "io_left": io_left, "memory": memory, "priority": priority,
            "deadline": deadline, "age": age, "state": "waiting",
            "dependencies": []}


def _snapshot(views: list[dict], view_key: str = "ready", tick: int = 40) -> dict:
    return {"tick": tick,
            "resources": {"cpu_cores": 4, "memory_capacity": 64, "memory_free": 40,
                          "disk_channels": 2, "network_channels": 1},
            "ready": views if view_key == "ready" else [],
            "runnable": views if view_key == "runnable" else [],
            "disk_wait": views if view_key == "disk_wait" else [],
            "network_wait": views if view_key == "network_wait" else [],
            "recent_history": [], "ledger_profile": {}}


def _dmatrix(views: list[dict], view_key: str = "ready", tick: int = 40) -> list[list[float]]:
    """The exact D=16 numeric rows the experiment feeds the organ."""
    return features.domain_matrix(_snapshot(views, view_key, tick), view_key, D=16)


# --------------------------------------------------- LinearProbe unit tests

def test_linear_probe_learns_separable_two_class_toy():
    probe = LinearProbe(n_features=2, classes=(0, 1))
    rows = [[1.0, 0.0], [0.9, 0.2], [0.0, 1.0], [0.2, 0.9]]
    labels = [0, 0, 1, 1]
    probe.train(rows, labels, epochs=200, lr=0.1)
    hits = sum(1 for row, label in zip(rows, labels) if probe.predict(row)[0] == label)
    assert hits == len(rows), "separable canned toy must reach 100% train accuracy"


def test_predict_probabilities_are_valid_and_sum_to_one():
    probe = LinearProbe(3, classes=(0, 1, 2))
    # Untrained: all-zero weights -> uniform distribution.
    cls, probs = probe.predict([0.5, -1.0, 2.0])
    assert cls == 0, "uniform tie must resolve to the FIRST class"
    assert len(probs) == 3
    assert abs(sum(probs) - 1.0) < 1e-9
    probe.train([[0.0, 0.0, 1.0], [1.0, 1.0, 0.0]], [2, 0], epochs=50, lr=0.05)
    for row in ([0.1, 0.1, 0.9], [0.9, 0.9, 0.1], [0.0, 0.0, 0.0]):
        _, probs = probe.predict(row)
        assert len(probs) == 3
        assert all(0.0 <= p <= 1.0 for p in probs)
        assert abs(sum(probs) - 1.0) < 1e-9


# ------------------------------------------------------ ProbeOrgan behaviour

def test_probe_organ_ranks_trained_top_first():
    organ = ProbeOrgan(n_features=16)
    # Three admit decisions; the trained top is always the tighter-slack task.
    for tick, base in ((40, 50), (42, 52), (44, 54)):
        views = [_view("A", cpu_left=2, deadline=base + 2),
                 _view("B", cpu_left=8, deadline=base + 30)]
        organ.observe(_dmatrix(views, "ready", tick), "A", ["A", "B"])
    assert organ.ready() is True
    assert organ.ready("admit", 2) is True

    query = _dmatrix([_view("X", cpu_left=3, deadline=60),
                      _view("Y", cpu_left=9, deadline=95)], "ready", tick=50)
    ranking = organ.predict_ranking(query, ["X", "Y"])
    assert sorted(ranking) == ["X", "Y"], "ranking must be a permutation of candidates"
    assert ranking[0] == "X", "the learned more-urgent candidate must rank first"

    # Row/candidate alignment: reversed input order must not change the winner.
    reversed_ranking = organ.predict_ranking(query[::-1], ["Y", "X"])
    assert reversed_ranking[0] == "X"


def test_untrained_domain_and_arity_signature_abstain():
    organ = ProbeOrgan(n_features=16)
    assert organ.ready() is False
    admit_rows = _dmatrix([_view("A", 2, 50), _view("B", 8, 70)], "ready", 40)
    with pytest.raises(UntrainedProbeError):
        organ.predict_ranking(admit_rows, ["A", "B"])

    organ.observe(admit_rows, "A", ["A", "B"])
    assert organ.ready() is True
    assert organ.ready("admit", 2) is True
    assert organ.ready("cpu", 2) is False, "other domain must stay untrained"
    assert organ.ready("admit", 3) is False, "other option-count signature must stay untrained"

    cpu_rows = _dmatrix([_view("C", 2, 50, kind="network"),
                         _view("D", 8, 70, kind="network")], "runnable", 40)
    with pytest.raises(UntrainedProbeError):
        organ.predict_ranking(cpu_rows, ["C", "D"])
    three_rows = _dmatrix([_view("A", 2, 50), _view("B", 8, 70), _view("E", 4, 60)],
                          "ready", 40)
    with pytest.raises(UntrainedProbeError):
        organ.predict_ranking(three_rows, ["A", "B", "E"])


def test_deterministic_across_two_identical_trainings():
    views1 = [_view("A", 2, 50), _view("B", 8, 70)]
    views2 = [_view("C", 4, 55), _view("D", 6, 90)]

    def build() -> ProbeOrgan:
        organ = ProbeOrgan(n_features=16)
        organ.observe(_dmatrix(views1, "ready", 40), "A", ["A", "B"])
        organ.observe(_dmatrix(views2, "ready", 42), "D", ["C", "D"])
        return organ

    a, b = build(), build()
    query = _dmatrix(views1, "ready", 40)
    assert a.predict_ranking(query, ["A", "B"]) == b.predict_ranking(query, ["A", "B"])
    probe_a, probe_b = a.probe("admit", 2), b.probe("admit", 2)
    assert probe_a is not None and probe_b is not None
    for rows in (_dmatrix(views1, "ready", 40), _dmatrix(views2, "ready", 42), query):
        for row in rows:
            assert probe_a.predict(row) == probe_b.predict(row), \
                "identical training sequences must give bit-identical probabilities"


def test_input_validation_is_strict():
    organ = ProbeOrgan(n_features=16)
    rows = _dmatrix([_view("A", 2, 50), _view("B", 8, 70)], "ready", 40)
    with pytest.raises(ValueError):
        organ.observe(rows[:1], "A", ["A", "B"])          # row/candidate count mismatch
    with pytest.raises(ValueError):
        organ.observe(rows, "Z", ["A", "B"])              # chosen top not among candidates
    with pytest.raises(ValueError):
        organ.observe([[0.0] * 15] * 2, "A", ["A", "B"])  # wrong feature width
    organ.observe(rows, "A", ["A", "B"])
    with pytest.raises(ValueError):
        organ.predict_ranking(rows[:1], ["A", "B"])
    with pytest.raises(ValueError):
        organ.predict_ranking([], [])
