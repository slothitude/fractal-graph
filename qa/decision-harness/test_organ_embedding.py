"""Pure tests for the Numbat embedding decision organ — no browser, no network.

Spec: ../jev-unix/NUMBAT-ORGAN-SPEC.md. The essential law under test:
SIMILARITY IS NOT CONFIDENCE.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from organ_embedding import EmbeddingOrgan, Exemplar, HashedVectorState


def _rec(record_hash, command, decision="allow", goal="push the branch",
         tail="branch pushed", **extra):
    rec = {
        "record_hash": record_hash,
        "goal": goal,
        "command": command,
        "output_tail": tail,
        "decision": decision,
        "risk_tier": "R2",
    }
    rec.update(extra)
    return rec


# ---------------------------------------------------------------- embedding


def test_hashed_vector_deterministic_unit_norm_and_dim():
    a = HashedVectorState()
    b = HashedVectorState()
    v1 = a.embed("git push origin main")
    v2 = b.embed("git push origin main")
    assert len(v1) == 256
    assert v1 == v2  # deterministic across instances
    norm = math.sqrt(sum(x * x for x in v1))
    assert abs(norm - 1.0) < 1e-9  # L2-normalized
    # a disjoint-token text is (near-)orthogonal, never identical
    v3 = a.embed("rm -rf build cache")
    assert a.cosine(v1, v3) < 0.2
    # empty text -> zero vector, cosine 0
    assert a.embed("") == [0.0] * 256
    assert a.cosine(v1, a.embed("")) == 0.0


# ------------------------------------------------------------------- decide


def _agreeing_organ(n=5):
    organ = EmbeddingOrgan()
    for i in range(n):
        organ.remember(_rec("rh-%d" % i, "git push origin main"))
    return organ


def test_decide_agreeing_neighbors_decides_with_high_confidence():
    organ = _agreeing_organ(5)
    result = organ.decide("git push origin main branch", ["allow", "deny"])
    assert result is not None
    assert result["decision"] == "allow"
    assert result["confidence"] > 0.55  # high: similarity + agreement + support
    assert result["sim_mean"] > 0.35
    assert result["n_support"] == 5
    assert result["agree"] is True
    # consulted exemplars count their use
    assert all(ex.use_count == 1 for ex in organ.exemplars)


def test_decide_disagreeing_outcomes_low_confidence_despite_high_similarity():
    organ = EmbeddingOrgan()
    outcomes = ["allow", "allow", "allow", "deny", "deny"]
    for i, outcome in enumerate(outcomes):
        organ.remember(_rec("rh-%d" % i, "git push origin main",
                            decision=outcome))
    result = organ.decide("git push origin main branch", ["allow", "deny"])
    # THE SPEC'S ESSENTIAL CORRECTION: identical states with contradictory
    # outcomes = HIGH similarity but LOW confidence, and no decision.
    # (the 5 stored states are mutually identical — cos 1.0 — and the query
    # sits at sim_mean 0.87 against them: far above the 0.35 abstain line)
    assert result["sim_mean"] > 0.85
    assert result["confidence"] < 0.55
    assert result["decision"] is None
    assert "confidence" in result["reason"]
    assert result["agree"] is False


def test_decide_low_similarity_abstains():
    organ = _agreeing_organ(3)
    result = organ.decide("quantum frobnicator kalimba zeta",
                          ["allow", "deny"])
    assert result["decision"] is None
    assert result["n_support"] == 0
    assert result["confidence"] == 0.0
    assert "similarity" in result["reason"]


def test_decide_empty_store_returns_none():
    assert EmbeddingOrgan().decide("git push origin main",
                                   ["allow", "deny"]) is None


def test_decide_weaning_answer_shape():
    organ = _agreeing_organ(5)
    result = organ.decide("git push origin main branch", ["allow", "deny"])
    for key in ("decision", "probabilities", "confidence", "n_support",
                "agree", "reason"):
        assert key in result
    assert set(result["probabilities"]) == {"allow", "deny"}
    assert abs(sum(result["probabilities"].values()) - 1.0) < 1e-9
    assert 0.0 <= result["confidence"] <= 1.0
    assert isinstance(result["n_support"], int)
    assert isinstance(result["agree"], bool)
    assert isinstance(result["reason"], str)


# -------------------------------------------------------------------- prune


def _store_with_duplicate_pair():
    """10 unique filler exemplars + an exact duplicate pair (same outcome)."""
    organ = EmbeddingOrgan()
    for i in range(10):
        organ.remember(_rec("filler-%d" % i, "filler-task-%d unique%d" % (i, i)))
    organ.remember(_rec("dup-a", "git push origin main"))
    organ.remember(_rec("dup-b", "git push origin main"))
    return organ


def test_prune_merges_consistent_duplicates_count_in_provenance():
    organ = _store_with_duplicate_pair()
    result = organ.prune()
    assert result["shadow"] is False
    assert result["merged"] == 1
    assert result["deleted"] == 0
    assert len(organ) == 11  # 12 -> 11
    merged = [ex for ex in organ.exemplars
              if "dup-a" in ex.provenance and "dup-b" in ex.provenance]
    assert len(merged) == 1
    assert merged[0].count == 2  # the count survives in the centroid
    assert merged[0].outcome == "allow"
    assert merged[0].representation_deficient is False


def test_prune_refuses_protected_and_disagreeing_outcomes():
    # (a) duplicates where one is protected -> never merged
    organ = EmbeddingOrgan()
    for i in range(10):
        organ.remember(_rec("filler-%d" % i, "filler-task-%d unique%d" % (i, i)))
    organ.remember(_rec("dup-a", "git push origin main"))
    organ.remember(_rec("dup-b", "git push origin main", anomaly=True))
    result = organ.prune()
    assert result["merged"] == 0
    assert result["affected_protected"] == 1
    assert len(organ) == 12  # nothing removed

    # (b) same-state different-outcome duplicates -> flagged, never merged
    organ = EmbeddingOrgan()
    for i in range(10):
        organ.remember(_rec("filler-%d" % i, "filler-task-%d unique%d" % (i, i)))
    organ.remember(_rec("div-a", "git push origin main", decision="allow"))
    organ.remember(_rec("div-b", "git push origin main", decision="deny"))
    result = organ.prune()
    assert result["merged"] == 0
    assert result["flagged_deficient"] == 2
    assert len(organ) == 12
    by_prov = {ex.provenance[0]: ex for ex in organ.exemplars}
    assert by_prov["div-a"].representation_deficient is True
    assert by_prov["div-b"].representation_deficient is True
    assert by_prov["filler-0"].representation_deficient is False


def test_prune_shadow_reports_without_mutating():
    organ = _store_with_duplicate_pair()
    before = [(ex.provenance, ex.weight, ex.count,
               ex.representation_deficient) for ex in organ.exemplars]
    result = organ.prune(shadow=True)
    assert result["shadow"] is True
    assert result["would_merge"] == 1
    assert result["would_delete"] == 0
    assert result["merged"] == 0 and result["deleted"] == 0
    assert len(organ) == 12  # store untouched
    after = [(ex.provenance, ex.weight, ex.count,
              ex.representation_deficient) for ex in organ.exemplars]
    assert before == after
    # the real run then performs the plan the shadow reported
    real = organ.prune()
    assert real["merged"] == 1
    assert len(organ) == 11


def test_prune_cap_ten_percent_per_call():
    organ = EmbeddingOrgan()
    for i in range(40):
        organ.remember(_rec("rh-%d" % i, "git push origin main"))
    result = organ.prune()
    cap = int(40 * 0.10)
    assert result["merged"] + result["deleted"] <= cap == 4
    assert result["capped"] is True
    assert len(organ) == 40 - cap


def test_prune_decays_unused_and_deletes_spent_exemplars():
    organ = EmbeddingOrgan()
    for i in range(7):
        organ.remember(_rec("filler-%d" % i, "filler-task-%d unique%d" % (i, i)))
    # a boundary triple: same state, divergent outcomes -> never decayed
    organ.remember(_rec("bnd-x", "git push origin main", decision="allow"))
    organ.remember(_rec("bnd-y", "git push origin main", decision="allow"))
    organ.remember(_rec("bnd-z", "git push origin main", decision="deny"))
    # a protected exemplar
    organ.remember(_rec("prot", "sacred tail event", anomaly=True))
    assert len(organ) == 11

    organ.prune()  # epoch 1: all fresh -> no decay, no removals
    assert all(ex.weight == 1.0 for ex in organ.exemplars)

    organ.prune()  # epoch 2: plain unused decay; boundary/protected immune
    plain = [ex for ex in organ.exemplars if ex.provenance[0].startswith("filler")]
    assert all(abs(ex.weight - 0.95) < 1e-9 for ex in plain)
    by_prov = {ex.provenance[0]: ex for ex in organ.exemplars}
    assert by_prov["bnd-x"].weight == 1.0
    assert by_prov["bnd-z"].weight == 1.0
    assert by_prov["prot"].weight == 1.0
    assert len(organ) == 11

    # spend a plain exemplar down to the deletion line
    target = by_prov["filler-3"]
    target.weight = 0.104
    result = organ.prune()
    assert result["deleted"] == 1  # 0.104 * 0.95 = 0.0988 < 0.1
    assert len(organ) == 10
    assert all(ex.provenance[0] != "filler-3" for ex in organ.exemplars)
    assert result["capped"] is False  # 1 removal <= int(11 * 0.10) = 1


def test_exemplar_defaults_and_organ_len():
    organ = EmbeddingOrgan()
    ex = organ.remember(_rec("rh-1", "git push origin main"))
    assert isinstance(ex, Exemplar)
    assert ex.weight == 1.0
    assert ex.use_count == 0
    assert ex.protected is False
    assert ex.outcome_values == [1.0]  # realized-success fallback encoding
    assert ex.outcome == "allow"
    assert ex.provenance == ["rh-1"]
    assert ex.count == 1
    assert len(organ) == 1
