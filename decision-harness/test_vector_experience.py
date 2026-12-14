"""Pure tests for the hybrid vector-decision index — no browser, no network.

Under test: the aliasing cure. The measured failure (aliasing-fix experiment,
2026-12-14): hashed TOKEN vectors cannot read numeric state — flipping one
digit inside a large shared text moves cosine by ~0.0005. The hybrid space
adds NUMERIC dims (real numeric structure the token hashing was blind to),
and confidence follows the NUMBAT spec law: SIMILARITY IS NOT CONFIDENCE.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from vector_experience import (
    ABSTAIN_THRESHOLD,
    VectorExperienceIndex,
    confidence,
    feature_vector,
)


def _cosine(a, b):
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


# ------------------------------------------------------------ feature_vector


def test_feature_vector_deterministic_unit_norm_and_dim():
    v1 = feature_vector("git push origin main", {"slack": 3, "age": 12})
    v2 = feature_vector("git push origin main", {"slack": 3, "age": 12})
    assert len(v1) == 256
    assert v1 == v2  # deterministic across calls, no model, no RNG
    norm = math.sqrt(sum(x * x for x in v1))
    assert abs(norm - 1.0) < 1e-9  # fully L2-normalized
    # lexical-only and numeric-only variants are unit vectors too
    assert abs(math.sqrt(sum(x * x for x in
                             feature_vector("git push origin main")))
               - 1.0) < 1e-9
    assert abs(math.sqrt(sum(x * x for x in
                             feature_vector("", {"slack": 3}))) - 1.0) < 1e-9
    # no content at all -> zero vector, cosine 0 with anything
    assert feature_vector("", None) == [0.0] * 256
    assert _cosine(v1, feature_vector("", None)) == 0.0


def test_aliasing_cure_digit_flip_separates_where_tokens_alias():
    """THE MEASURED FAILURE, CURED. Two states identical except one digit;
    the numeric dicts carry what token hashing was blind to."""
    text_a = ("task-7 plan-build domain=cpu slack=120 age=4 kind=build "
              "cpu_left=0.40 mem_left=0.60 prio=2 note=steady")
    text_b = text_a.replace("slack=120", "slack=121")
    num_a = {"slack": 120, "age": 4, "cpu_left": 0.40, "mem_left": 0.60}
    num_b = {"slack": 121, "age": 4, "cpu_left": 0.40, "mem_left": 0.60}
    lexical_only = _cosine(feature_vector(text_a), feature_vector(text_b))
    hybrid = _cosine(feature_vector(text_a, num_a),
                     feature_vector(text_b, num_b))
    # the aliasing regime: token hashing barely notices the flipped digit
    assert lexical_only > 0.9
    # the cure: numeric dims move the SAME pair far off the diagonal
    assert hybrid < 0.8
    assert hybrid < lexical_only - 0.15


def test_numeric_dims_separate_extreme_states():
    """slack=-3 age=12 must not sit next to slack=100 age=5."""
    early = feature_vector("", {"slack": -3, "age": 12})
    late = feature_vector("", {"slack": 100, "age": 5})
    assert _cosine(early, late) < 0.4
    # identical numeric state -> identical direction
    twin = feature_vector("", {"slack": -3, "age": 12})
    assert _cosine(early, twin) > 0.999


def test_numeric_section_not_normalized_away_for_single_key():
    """A one-dim-per-key section would L2-normalize 120 vs 121 into the SAME
    unit direction (cosine 1.0). The band encoding must keep digit flips
    visible at any magnitude."""
    a = feature_vector("", {"slack": 120})
    b = feature_vector("", {"slack": 121})
    assert _cosine(a, b) < 0.9
    assert _cosine(a, a) == 1.0


# ------------------------------------------------------------------- search


def test_search_lexical_only_query_works():
    idx = VectorExperienceIndex()
    hit = {"command": "git push origin main", "decision": "allow"}
    idx.add("git push origin main", record=hit)
    idx.add("rm -rf build cache",
            record={"command": "rm -rf build cache", "decision": "deny"})
    results = idx.search("git push", k=2)
    assert len(results) == 2
    assert results[0]["record"] is hit  # original dict, not a copy
    assert results[0]["score"] > 0.0
    assert isinstance(results[0]["score"], float)
    assert results[0]["score"] >= results[1]["score"]


def test_search_numeric_state_separates_identical_texts():
    """THE CURE IN SEARCH: same command text, different numeric state —
    the index must route by the numbers, not alias them together."""
    idx = VectorExperienceIndex()
    early = {"decision": "deny", "note": "starved"}
    late = {"decision": "allow", "note": "healthy"}
    idx.add("run worker batch", {"slack": -3, "age": 12}, record=early)
    idx.add("run worker batch", {"slack": 100, "age": 5}, record=late)
    results = idx.search("run worker batch", {"slack": -3, "age": 12}, k=2)
    assert results[0]["record"] is early
    assert results[0]["score"] > 0.99      # its own numeric state: ~identity
    assert results[1]["score"] < 0.95      # the aliased twin: clearly apart
    # and the mirror query routes the other way
    mirror = idx.search("run worker batch", {"slack": 100, "age": 5}, k=2)
    assert mirror[0]["record"] is late


def test_search_edges_and_numeric_only_query():
    idx = VectorExperienceIndex()
    assert idx.search("anything", None, k=3) == []  # empty index
    idx.add("git push origin main", {"slack": 3})
    assert idx.search("git push", None, k=0) == []
    assert len(idx.search("git push", None, k=2)) == 1  # only one doc exists
    # a purely numeric query (no text) still matches on the numeric half
    results = idx.search("", {"slack": 3}, k=1)
    assert len(results) == 1
    assert results[0]["score"] > 0.9
    # k caps the result count
    idx.add("git push origin main", {"slack": 3})
    assert len(idx.search("git push", None, k=1)) == 1


def test_search_deterministic_across_instances():
    def build():
        idx = VectorExperienceIndex()
        idx.add("deploy kubernetes cluster", {"slack": 8, "age": 2},
                record={"decision": "allow"})
        idx.add("deploy the app", {"slack": 9, "age": 3},
                record={"decision": "deny"})
        idx.add("brew coffee", {"slack": 1, "age": 9},
                record={"decision": "escalate-allowed"})
        return idx

    one = build().search("deploy", {"slack": 8, "age": 2}, k=3)
    two = build().search("deploy", {"slack": 8, "age": 2}, k=3)
    assert one == two


# --------------------------------------------------------------- confidence


def test_confidence_full_when_neighbors_agree():
    results = [{"record": {"decision": "allow"}, "score": 0.9}
               for _ in range(5)]
    conf = confidence(results, k=5)
    assert abs(conf - 0.9) < 1e-9  # sim x agree(1.0) x support(1.0)
    assert 0.0 <= conf <= 1.0


def test_confidence_drops_when_neighbors_disagree_on_outcome():
    """THE SPEC'S CORRECTION: high similarity + contradictory outcomes
    must NOT read as high confidence."""
    agree = [{"record": {"decision": "allow"}, "score": 0.9}
             for _ in range(5)]
    disagree = ([{"record": {"decision": "allow"}, "score": 0.9}
                 for _ in range(3)]
                + [{"record": {"decision": "deny"}, "score": 0.9}
                   for _ in range(2)])
    conf_agree = confidence(agree, k=5)
    conf_disagree = confidence(disagree, k=5)
    assert conf_disagree < conf_agree - 0.3   # the modal share is only 0.6
    assert conf_disagree < ABSTAIN_THRESHOLD  # 0.9 x 0.6 = 0.54
    assert conf_agree >= ABSTAIN_THRESHOLD


def test_confidence_support_factor_penalizes_thin_evidence():
    one = [{"record": {"decision": "allow"}, "score": 0.9}]
    assert abs(confidence(one, k=5) - (0.9 * 0.2)) < 1e-9  # support 1/5
    # results beyond k do not inflate support
    many = [{"record": {"decision": "allow"}, "score": 0.9}
            for _ in range(9)]
    assert abs(confidence(many, k=5) - 0.9) < 1e-9
    # no results at all -> zero confidence
    assert confidence([], k=5) == 0.0
    assert confidence([{"record": {"decision": "allow"}, "score": 0.9}],
                      k=0) == 0.0


# -------------------------------------------------------------------- decide


def _organ_with_outcomes(outcomes, numeric=None):
    idx = VectorExperienceIndex()
    for i, outcome in enumerate(outcomes):
        idx.add("git push origin main", numeric, record={"decision": outcome})
    return idx


def test_decide_agreeing_neighbors_decides():
    organ = _organ_with_outcomes(["allow"] * 5)
    result = organ.decide("git push origin main branch", {"slack": 3, "age": 2},
                          ["allow", "deny"])
    assert result is not None
    assert result["decision"] == "allow"
    assert result["confidence"] >= ABSTAIN_THRESHOLD
    assert result["n_support"] == 5
    assert abs(sum(result["probabilities"].values()) - 1.0) < 1e-9
    assert set(result["probabilities"]) == {"allow", "deny"}
    assert result["probabilities"]["allow"] > result["probabilities"]["deny"]


def test_decide_aggregates_weighted_outcome_distribution():
    organ = _organ_with_outcomes(["allow", "allow", "allow", "allow", "deny"])
    result = organ.decide("git push origin main branch", None,
                          ["allow", "deny"])
    assert result is not None  # 0.8 modal share stays above the floor
    assert result["decision"] == "allow"
    assert result["probabilities"]["allow"] > 0.7
    assert result["probabilities"]["deny"] > 0.0  # the dissent still counts


def test_decide_abstains_when_confidence_below_threshold():
    # identical states, contradictory outcomes: high similarity, NO decision
    organ = _organ_with_outcomes(["allow", "allow", "allow", "deny", "deny"])
    assert organ.decide("git push origin main branch", None,
                        ["allow", "deny"]) is None
    # an empty store cannot decide either
    assert VectorExperienceIndex().decide("git push", None,
                                          ["allow", "deny"]) is None
    # raising the floor above reachable confidence abstains a good match too
    strict = VectorExperienceIndex(abstain_threshold=0.99)
    strict.add("git push origin main", None, record={"decision": "allow"})
    assert strict.decide("git push origin main branch", None,
                         ["allow", "deny"]) is None


def test_decide_abstains_when_no_neighbor_outcome_in_options():
    organ = _organ_with_outcomes(["escalate-allowed"] * 5)
    assert organ.decide("git push origin main branch", None,
                        ["allow", "deny"]) is None


def test_decide_numeric_state_routes_identical_texts():
    """Same command text, opposite numeric regimes, opposite realized
    outcomes — the query's numbers must pick the right teacher."""
    organ = VectorExperienceIndex()
    for _ in range(3):
        organ.add("run worker batch", {"slack": -3, "age": 12},
                  record={"decision": "deny"})
        organ.add("run worker batch", {"slack": 100, "age": 5},
                  record={"decision": "allow"})
    starved = organ.decide("run worker batch", {"slack": -3, "age": 12},
                           ["allow", "deny"])
    healthy = organ.decide("run worker batch", {"slack": 100, "age": 5},
                           ["allow", "deny"])
    assert starved is not None and starved["decision"] == "deny"
    assert healthy is not None and healthy["decision"] == "allow"
    assert starved["n_support"] == 5  # k=5 of 6 docs: the 3 twins + 2 aliens
    assert (starved["probabilities"]["deny"]
            > starved["probabilities"]["allow"])


def test_rounds_style_records_integration():
    """Integration: rounds-ledger-shaped records (command / decision /
    output_tail / risk_tier + a numeric state dict) drive retrieve-and-decide
    end to end, deterministically."""
    records = []
    for i in range(6):
        records.append({
            "ts": 1760000000.0 + i,
            "round": i,
            "proposer": "vector",
            "command": "pytest tests/test_gate.py",
            "risk_tier": "R1",
            "decision": "allow",
            "exit_code": 0,
            "output_tail": "4 passed in 0.5s",
            "duration_ms": 500.0,
        })
    records.append({
        "ts": 1760000009.0,
        "round": 9,
        "proposer": "vector",
        "command": "rm -rf node_modules",
        "risk_tier": "R3",
        "decision": "deny",
        "exit_code": None,
        "output_tail": "refused: R3 destructive",
        "duration_ms": 12.0,
    })
    organ = VectorExperienceIndex()
    for rec in records:
        numeric = {"duration_ms": rec["duration_ms"],
                   "exit_code": rec["exit_code"] or 0}
        organ.add(rec["command"] + " " + rec["output_tail"], numeric,
                  record=rec)
    result = organ.decide("pytest tests/test_gate.py 4 passed",
                          {"duration_ms": 500.0, "exit_code": 0},
                          ["allow", "deny"])
    assert result is not None
    assert result["decision"] == "allow"
    assert result["confidence"] >= ABSTAIN_THRESHOLD
    results = organ.search("rm -rf", None, k=1)
    assert results[0]["record"]["decision"] == "deny"
    # and the whole pipeline is repeatable byte-for-byte
    again = organ.decide("pytest tests/test_gate.py 4 passed",
                         {"duration_ms": 500.0, "exit_code": 0},
                         ["allow", "deny"])
    assert again == result
