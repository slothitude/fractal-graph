"""Pure tests for eval_retrieval.py — SPEC-31 Stage A: the labeled
three-arm retrieval harness.

No browser, no network: the fixture, the doc store, and all three arms
run offline and deterministically. Labels are ledger/generator
declarations — the organs under test never produce one.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from vector_experience import ABSTAIN_THRESHOLD  # noqa: E402

import eval_retrieval  # noqa: E402
from eval_retrieval import (EVAL_SET_PATH, STRATA, build_doc_store,  # noqa: E402
                            build_eval_set, keep_discard_verdict, load_pairs,
                            run_eval)

# ----------------------------------------------------------- the fixture

def test_committed_fixture_is_300_pairs_in_three_equal_strata():
    pairs = load_pairs(EVAL_SET_PATH)
    assert len(pairs) == 300
    counts: dict = {}
    for pair in pairs:
        counts[pair["stratum"]] = counts.get(pair["stratum"], 0) + 1
    assert counts == {"lexical_easy": 100, "numeric_probe": 100,
                      "adversarial": 100}


def test_every_pair_carries_provenance_and_declared_labels():
    pairs = load_pairs(EVAL_SET_PATH)
    for pair in pairs:
        assert set(pair["provenance"]) >= {"origin", "source", "transform",
                                           "label_source"}
        assert pair["expected_outcome"] == pair["doc"]["decision"]
        # label independence: no organ under test ever produced a label
        assert pair["provenance"]["origin"] in ("generator",
                                                "shadow-ledger",
                                                "workspace-ledger")
        assert pair["provenance"]["label_source"] in (
            "generator-tier-declaration", "ledger-declaration")
        assert pair["doc_id"] == pair["doc"]["doc_id"]


def test_stratum_3_has_at_least_25_real_ledger_pairs():
    pairs = load_pairs(EVAL_SET_PATH)
    adversarial = [p for p in pairs if p["stratum"] == "adversarial"]
    real = [p for p in adversarial
            if p["provenance"]["origin"] != "generator"]
    assert len(real) >= 25, "real-ledger coverage below the spec floor"
    origins = {p["provenance"]["origin"] for p in real}
    assert "shadow-ledger" in origins and "workspace-ledger" in origins


def test_builder_is_deterministic_and_committed_fixture_matches():
    a = build_eval_set()
    b = build_eval_set()
    assert json.dumps(a) == json.dumps(b)            # same build -> same set
    committed = load_pairs(EVAL_SET_PATH)
    assert json.dumps(committed) == json.dumps(a)    # fixture is fresh


# ------------------------------------------------------------- doc store

def test_doc_store_dedups_and_carries_numeric_fields():
    pairs = load_pairs(EVAL_SET_PATH)
    store = build_doc_store(pairs)
    ids = [doc["doc_id"] for doc in store]
    assert len(ids) == len(set(ids))
    assert len(store) >= 300                         # 300 pair docs + others
    numeric_docs = [doc for doc in store
                    if doc.get("duration_ms") is not None]
    assert numeric_docs                              # real rounds + s2 docs


# --------------------------------------------------------------- the arms

def test_harness_determinism_on_a_fixed_subset():
    pairs = load_pairs(EVAL_SET_PATH)[::5][:60]      # deterministic subset
    store = build_doc_store(pairs)
    one = json.dumps(run_eval(pairs, store))
    two = json.dumps(run_eval(pairs, store))
    assert one == two                                # two runs, one diff


def test_harness_sanity_bm25_aces_lexical_blind_on_numbers():
    pairs = load_pairs(EVAL_SET_PATH)
    store = build_doc_store(pairs)
    report = run_eval(pairs, store)

    # harness sanity: BM25 ~perfect on its home turf...
    assert report["arms"]["bm25"]["lexical_easy"]["recall@5"] >= 0.95
    # ...and demonstrably blind on the numeric probe (the documented
    # hashed-token failure the hybrid exists to cure)
    assert report["arms"]["bm25"]["numeric_probe"]["numeric_probe_rank1"] \
        <= 0.60
    assert report["arms"]["hashed-token-only"]["numeric_probe"][
        "numeric_probe_rank1"] <= 0.60
    # the hybrid routes identical text by the numbers
    assert report["arms"]["hybrid"]["numeric_probe"]["numeric_probe_rank1"] \
        >= 0.90
    # every metric row is a rate in [0, 1] for every arm and stratum
    for arm in report["arms"].values():
        for stratum, row in arm.items():
            for key in ("recall@1", "recall@3", "recall@5", "k3_recall@1",
                        "k3_recall@3", "numeric_probe_rank1",
                        "decide_accuracy", "abstention_rate"):
                assert 0.0 <= row[key] <= 1.0, (stratum, key, row[key])


def test_bm25_adapter_meets_the_same_confidence_law(tmp_path=None):
    # contradictory outcomes at high lexical overlap -> low agreement ->
    # the adapter must abstain, never fake confidence (similarity is not
    # confidence — BOTH arms under the same discipline).
    docs = [{"doc_id": "a", "command": "deploy service", "output_tail": "",
             "risk_tier": "R1", "decision": "allow", "duration_ms": None,
             "exit_code": None, "source": "generator"},
            {"doc_id": "b", "command": "deploy service", "output_tail": "",
             "risk_tier": "R1", "decision": "deny", "duration_ms": None,
             "exit_code": None, "source": "generator"}]
    arm = eval_retrieval.BM25Arm(docs)
    outcome = arm.decide("deploy service", None, ["allow", "deny"], k=5)
    assert outcome is None                           # agreement 0.5 -> abstain

    # unanimous outcomes decide, but ONLY above the abstain threshold —
    # the support factor caps a 2-doc store at min(n,5)/5 = 0.4, so three
    # agreeing docs are the minimum that may speak (the small-store law).
    agreeing = [dict(docs[0])] * 2 + [dict(docs[0])]
    arm2 = eval_retrieval.BM25Arm(agreeing)
    outcome2 = arm2.decide("deploy service", None, ["allow", "deny"], k=5)
    assert outcome2 is not None
    assert outcome2["decision"] == "allow"
    assert outcome2["confidence"] >= ABSTAIN_THRESHOLD
    thin = eval_retrieval.BM25Arm([dict(docs[0]), dict(docs[0])])
    assert thin.decide("deploy service", None, ["allow", "deny"], k=5) \
        is None                                      # support 0.4 < 0.55


def test_keep_discard_verdict_is_the_rule_output_not_a_narrative():
    def _arm(recall5, numeric, decide, abstain):
        return {"overall": {"recall@5": recall5,
                            "numeric_probe_rank1": numeric,
                            "decide_accuracy": decide,
                            "abstention_rate": abstain}}

    keep = keep_discard_verdict({"bm25": _arm(0.80, 0.50, 0.70, 0.10),
                                 "hybrid": _arm(0.95, 0.90, 0.75, 0.30)})
    assert keep["verdict"] == "KEEP"
    assert keep["checks"]["recall5_gain"] == 0.15
    assert keep["checks"]["numeric_probe_gain"] == 0.40

    # recall margin missed -> DISCARD even with a perfect numeric probe
    recall_missed = keep_discard_verdict(
        {"bm25": _arm(0.95, 0.50, 0.70, 0.10),
         "hybrid": _arm(0.95, 1.00, 0.75, 0.30)})
    assert recall_missed["verdict"] == "DISCARD"
    # decide-accuracy regression -> DISCARD even with both recall margins
    decide_missed = keep_discard_verdict(
        {"bm25": _arm(0.80, 0.50, 0.80, 0.10),
         "hybrid": _arm(0.95, 0.90, 0.79, 0.30)})
    assert decide_missed["verdict"] == "DISCARD"
    # abstention ceiling blown -> DISCARD
    abstain_missed = keep_discard_verdict(
        {"bm25": _arm(0.80, 0.50, 0.70, 0.10),
         "hybrid": _arm(0.95, 0.90, 0.75, 0.36)})
    assert abstain_missed["verdict"] == "DISCARD"


# ------------------------------------------------------------------- CLI

def test_cli_eval_writes_the_report(tmp_path, capsys, monkeypatch):
    subset = load_pairs(EVAL_SET_PATH)[::5][:60]     # fast offline plumbing
    monkeypatch.setattr(eval_retrieval, "load_pairs", lambda path: subset)
    code = eval_retrieval.main(["--eval", "--report", str(tmp_path / "r.json")])
    assert code == 0
    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert set(report["arms"]) == {"bm25", "hashed-token-only", "hybrid"}
    assert report["verdict"]["verdict"] in ("KEEP", "DISCARD")
    assert report["verdict"]["margins"] == {"recall5": 0.10,
                                            "numeric_probe": 0.20,
                                            "abstention_ceiling": 0.35}
