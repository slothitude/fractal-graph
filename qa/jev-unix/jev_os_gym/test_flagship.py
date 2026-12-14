"""Pure tests for the flagship v0.1 policy comparison — no network, no files.

Covers the three contract tests:
  1. the embeddings prediction function predicts a trained mapping from a
     canned train set,
  2. the abstention arm skips low-similarity queries,
  3. the P1 (traditional) ranking derivation matches (-priority, release, id)
     on a known input,
plus the d1-ranking re-derivation the P4 reference depends on.
"""
from __future__ import annotations

from flagship_v01 import (
    EmbeddingRanker,
    d1_ranking,
    kendall_tau,
    traditional_ranking,
)


def record(state_text: str, domain: str, probabilities: dict[str, float],
           candidates: list[str], asked: list[str] | None = None) -> dict:
    asked = list(asked) if asked is not None else list(candidates)
    present = sorted((c for c in asked if c in probabilities),
                     key=lambda c: (-probabilities[c], c))
    missing = sorted(c for c in asked if c not in probabilities)
    asked_set = set(asked)
    tail = [c for c in candidates if c not in asked_set]
    return {
        "seed": 1, "tick": 0, "fallback": False,
        "state_text": state_text,
        "domain_ranks": {domain: {
            "candidates": list(candidates),
            "asked": asked,
            "probabilities": dict(probabilities),
            "top": (present + missing + tail)[0],
            "fallback": False,
            "views": [{"id": c, "kind": "compile", "priority": 5.0, "release": 0,
                       "cpu_left": 3, "deadline": 80, "age": 1} for c in candidates],
        }},
    }


# ---- contract test 3: P1 derivation ----------------------------------------

def test_traditional_ranking_matches_priority_release_id() -> None:
    views = [
        {"id": "a", "kind": "compile", "priority": 5.0, "release": 0},
        {"id": "b", "kind": "compile", "priority": 10.0, "release": 5},
        {"id": "c", "kind": "compile", "priority": 10.0, "release": 0},
        {"id": "d", "kind": "compile", "priority": 5.0, "release": 0},
    ]
    assert traditional_ranking(views) == ["c", "b", "a", "d"]


# ---- contract test 1: embeddings predicts the trained mapping --------------

def test_embeddings_predicts_trained_mapping() -> None:
    train = [
        record("alpha task queue state", "cpu", {"T1": 0.9, "T2": 0.1}, ["T1", "T2"]),
        record("beta batch crunch state", "cpu", {"T2": 0.9, "T1": 0.1}, ["T1", "T2"]),
    ]
    ranker = EmbeddingRanker()
    ranker.train(train)

    seen_alpha = ranker.predict("alpha task queue state", "cpu", ["T1", "T2"])
    assert seen_alpha["ranking"] == ["T1", "T2"]
    # the exact memory is a perfect neighbour; the mean still mixes in the
    # one dissimilar pool entry, so it cannot reach 1.0
    assert seen_alpha["sim_mean"] > 0.5

    seen_beta = ranker.predict("beta batch crunch state", "cpu", ["T1", "T2"])
    assert seen_beta["ranking"] == ["T2", "T1"]

    # an unseen state between the two memories follows the nearer neighbour
    leaning = ranker.predict("alpha task queue backlog", "cpu", ["T1", "T2"])
    assert leaning["ranking"] == ["T1", "T2"]

    # a candidate never seen in training sorts last, deterministically
    widened = ranker.predict("alpha task queue state", "cpu", ["T1", "T2", "T9"])
    assert widened["ranking"][-1] == "T9"


# ---- contract test 2: the abstention arm skips low similarity --------------

def test_abstention_arm_skips_low_similarity() -> None:
    train = [record("alpha task queue state", "cpu", {"T1": 0.9, "T2": 0.1},
                    ["T1", "T2"])]
    ranker = EmbeddingRanker()
    ranker.train(train)

    far = ranker.predict("unrelated gibberish query about weather xyzzy",
                         "cpu", ["T1", "T2"])
    assert far["sim_mean"] < 0.35

    answered = ranker.decide("alpha task queue state", "cpu", ["T1", "T2"],
                             sim_floor=0.35)
    assert answered["abstained"] is False and answered["ranking"] == ["T1", "T2"]

    abstained = ranker.decide("unrelated gibberish query about weather xyzzy",
                              "cpu", ["T1", "T2"], sim_floor=0.35)
    assert abstained["abstained"] is True and abstained["ranking"] is None

    # neighbour disagreement on the top pick also triggers abstention
    disagree_train = [
        record("alpha task queue state", "cpu", {"T1": 0.9, "T2": 0.1}, ["T1", "T2"]),
        record("alpha task queue state", "cpu", {"T2": 0.9, "T1": 0.1}, ["T1", "T2"]),
    ]
    ranker2 = EmbeddingRanker()
    ranker2.train(disagree_train)
    contested = ranker2.decide("alpha task queue state", "cpu", ["T1", "T2"],
                               sim_floor=0.35)
    assert contested["abstained"] is True


# ---- P4 integrity: the d1 ranking re-derivation ----------------------------

def test_d1_ranking_rederivation_mirrors_controller_order() -> None:
    rec = record("state", "cpu", {"C_2": 0.5, "C_0": 0.4},
                 ["C_0", "C_1", "C_2", "C_3", "C_4"], asked=["C_0", "C_1", "C_2"])
    # scored subset by (-p, id); unscored asked ids sorted; never-asked tail
    # in candidate order — exactly jev_typed._ranking_from_probs.
    assert d1_ranking(rec, "cpu") == ["C_2", "C_0", "C_1", "C_3", "C_4"]

    # a fallback domain has no d1 answer to compare against
    rec["domain_ranks"]["cpu"]["fallback"] = True
    assert d1_ranking(rec, "cpu") is None

    assert d1_ranking({}, "cpu") is None
    assert d1_ranking(rec, "network") is None


def test_kendall_tau_bounds() -> None:
    assert kendall_tau(["a", "b", "c"], ["a", "b", "c"]) == 1.0
    assert kendall_tau(["c", "b", "a"], ["a", "b", "c"]) == -1.0
    assert kendall_tau(["a", "c", "b"], ["a", "b", "c"]) == 1.0 - 2 * 1 / 3
    assert kendall_tau(["a", "b"], ["a", "b"]) == 1.0
