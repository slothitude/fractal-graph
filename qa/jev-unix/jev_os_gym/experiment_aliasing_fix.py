#!/usr/bin/env python3
"""Aliasing-fix experiment — does decision-relevant state decomposition cure
the embeddings organ's measured failure?

Flagship v0.1 post-mortem: the flat compact state_text ALIASES scheduler
states — cosine sim_mean >= 0.7 on every held-out decision, and only 18.4%
top-1 agreement (P2, no abstention) / 7.5% (P3 over all units) between the
hashed-embedding organ and d1-2B. This experiment re-collects the same two
live episodes (TRAIN seed 4500, TEST seed 4501) with ``--use-features``, so
every domain POST carries ``features.state_digest(snapshot, view)``: a
slack-first, decision-relevant per-domain state string. It then trains the
decision-harness ``EmbeddingOrgan`` (organ_embedding.py, READ-ONLY reuse) on
the TRAIN records and scores it against d1 on the TEST records:

  TRAIN:  organ.remember({goal: state_text, command: domain, decision: label})
          -> embed text is exactly "state_text + ' ' + domain"
  TEST:   organ.decide(state_text + ' ' + domain, options=candidates)
          -> predicted top vs d1's actual top

LABEL LAW (documented deviation from the task phrasing "label = the ranking
signature"): EmbeddingOrgan.decide() votes over neighbour ``outcome`` values,
and only votes landing in ``options`` (the candidate ids) can produce a
decision — a full ranking signature as label would make every query abstain
with "no neighbor outcome among options". The stored label is therefore the
ranking signature's HEAD: d1's top pick (deterministic argmax (-p, id), the
same tie-break as flagship_v01's EmbeddingRanker). Full ranking signatures
are still compared, via Kendall tau over the organ's vote probabilities.

Pure evaluation (no I/O) lives in ``evaluate`` so the canned-record tests can
exercise the agreement/abstention/similarity math directly. The same function
re-evaluates the flagship's FLAT records (no per-domain ``state_text`` key ->
falls back to the flat top-level string), giving a flat-vs-feature comparison
computed by identical code.

Usage:
  python experiment_aliasing_fix.py                    # default collected files
  python experiment_aliasing_fix.py --train X --test Y --out Z
"""
from __future__ import annotations

import argparse
import itertools
import json
import random
import statistics
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Iterator

# decision-harness embeddings organ (READ-ONLY reuse, per the experiment spec).
_HARNESS_DIR = "C:/Users/aaron/qa/decision-harness"
if _HARNESS_DIR not in sys.path:
    sys.path.insert(0, _HARNESS_DIR)
from organ_embedding import (ABSTAIN_SIM_MEAN, SIM_FLOOR, TOP_K,
                             EmbeddingOrgan, HashedVectorState)

# Reuse the flagship's data loading / reference-ranking / tau so the flat and
# feature numbers share one set of semantics.
from flagship_v01 import COLLECT_DIR, d1_ranking, kendall_tau, load_records

TRAIN_SEED = 4500
TEST_SEED = 4501
TEMP_DIR = Path(tempfile.gettempdir())
COLLECT_FEAT_DIR = TEMP_DIR / "gym_feat"
REPORT_PATH = TEMP_DIR / "experiment_aliasing_fix_report.json"

# The flagship's measured flat-text failure (flagship_v01_report.json) — the
# numbers this experiment is trying to move.
FLAT_FLAGSHIP_REFERENCE = {
    "P2_top1_agreement_d1": 0.1842,
    "P3_top1_agreement_d1": 0.0746,
    "P3_abstention_rate": 0.6886,
    "sim_mean_claim": ">= 0.70 on EVERY held-out decision",
}


# ------------------------------------------------------------- data extraction

def d1_top(probs: dict[str, float]) -> str | None:
    """d1's top pick: highest probability, ties by candidate id (flagship law)."""
    if not probs:
        return None
    return sorted(probs, key=lambda c: (-float(probs[c]), c))[0]


def organ_text(state_text: str, domain: str) -> str:
    """The organ's query/memory text: state_text + ' ' + domain (embed law:
    organ_embedding remember() embeds goal + ' ' + command)."""
    return f"{state_text} {domain}"


def domain_decisions(records: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """One entry per (record, domain) decision d1 actually answered.

    Skips fallback domains (d1 did not answer), empty probabilities and
    < 2-candidate decisions. State source: the per-domain ``state_text`` the
    feature-mode controller logged; flat records fall back to the top-level
    flat compact string (the flagship's aliased text)."""
    for rec in records:
        for domain, dr in (rec.get("domain_ranks") or {}).items():
            if not isinstance(dr, dict) or dr.get("fallback"):
                continue
            probs = {c: float(p) for c, p in (dr.get("probabilities") or {}).items()}
            if not probs:
                continue
            candidates = list(dr.get("candidates") or [])
            if len(candidates) < 2:
                continue
            rank = d1_ranking(rec, domain)
            if rank is None:
                continue
            state_text = dr.get("state_text")
            if not isinstance(state_text, str) or not state_text:
                state_text = str(rec.get("state_text", ""))
            yield {"state_text": state_text, "domain": domain,
                   "candidates": candidates, "probs": probs, "rank": rank,
                   "top": d1_top(probs)}


def skipped_units(records: list[dict[str, Any]]) -> int:
    """Test units with >= 2 candidates that had no usable d1 reference
    (fallback / no probabilities) — flagship's skip accounting."""
    skipped = 0
    for rec in records:
        for domain, dr in (rec.get("domain_ranks") or {}).items():
            if not isinstance(dr, dict):
                continue
            if len(list(dr.get("candidates") or [])) < 2:
                continue
            probs = dr.get("probabilities") or {}
            if dr.get("fallback") or not probs or d1_ranking(rec, domain) is None:
                skipped += 1
    return skipped


# -------------------------------------------------------------- organ plumbing

def build_organ(train_decisions: list[dict[str, Any]]) -> EmbeddingOrgan:
    """One exemplar per answered TRAIN decision; label = d1's top pick."""
    organ = EmbeddingOrgan()                       # D=256, k=TOP_K=5
    for decision in train_decisions:
        organ.remember({"goal": decision["state_text"],
                        "command": decision["domain"],
                        "decision": decision["top"]})
    return organ


def neighbour_sim_mean(embedder: HashedVectorState, organ: EmbeddingOrgan,
                       query_text: str, k: int = TOP_K,
                       floor: float = SIM_FLOOR) -> float:
    """decide()'s own similarity number, computed WITHOUT the abstain path's
    zeroing: mean cosine over the top-k admissible exemplars (0.0 when no
    exemplar clears the floor)."""
    query = embedder.embed(query_text)
    sims = sorted((embedder.cosine(query, exemplar.embedding)
                   for exemplar in organ.exemplars if exemplar.outcome is not None),
                  reverse=True)
    sims = [s for s in sims if s > floor][:k]
    return sum(sims) / len(sims) if sims else 0.0


def organ_ranking(result: dict[str, Any], candidates: list[str]) -> list[str]:
    """Full ranking from the organ's vote probabilities: (-p, candidate order)."""
    probs = result["probabilities"]
    return sorted(candidates, key=lambda c: (-float(probs.get(c, 0.0)),
                                             candidates.index(c)))


def train_same_top_gap(train_decisions: list[dict[str, Any]], embedder: HashedVectorState,
                       sample_per_domain: int = 40) -> dict[str, Any]:
    """Aliasing diagnostic over the TRAIN store: mean cosine of same-domain
    pairs whose d1 top pick AGREES vs DISAGREES. The gap is the decision
    signal actually present in the embedding space; the absolute level is the
    aliasing (how much shared vocabulary drowns it)."""
    by_domain: dict[str, list[dict[str, Any]]] = {}
    for decision in train_decisions:
        by_domain.setdefault(decision["domain"], []).append(decision)
    rng = random.Random(0)
    same: list[float] = []
    diff: list[float] = []
    for items in by_domain.values():
        if len(items) > sample_per_domain:
            items = rng.sample(items, sample_per_domain)
        vectors = [(embedder.embed(organ_text(d["state_text"], d["domain"])), d["top"])
                   for d in items]
        for (vec_a, top_a), (vec_b, top_b) in itertools.combinations(vectors, 2):
            (same if top_a == top_b else diff).append(embedder.cosine(vec_a, vec_b))
    return {"same_top_cos_mean": round(statistics.mean(same), 4) if same else None,
            "diff_top_cos_mean": round(statistics.mean(diff), 4) if diff else None,
            "gap": round(statistics.mean(same) - statistics.mean(diff), 4)
            if same and diff else None,
            "same_top_pairs": len(same), "diff_top_pairs": len(diff)}


# ------------------------------------------------------------------- metrics

def sim_distribution(sims: list[float]) -> dict[str, Any]:
    if not sims:
        return {"n": 0, "mean": None, "max": None, "min": None,
                "frac_ge_0.70": None, "frac_below_abstain_floor": None}
    n = len(sims)
    return {"n": n,
            "mean": round(sum(sims) / n, 4),
            "max": round(max(sims), 4),
            "min": round(min(sims), 4),
            "frac_ge_0.70": round(sum(1 for s in sims if s >= 0.70) / n, 4),
            "frac_below_abstain_floor": round(
                sum(1 for s in sims if s < ABSTAIN_SIM_MEAN) / n, 4)}


def evaluate(train_records: list[dict[str, Any]],
             test_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Train the organ on TRAIN decisions, score it on TEST decisions.

    Two organ policies, mirroring the flagship's P2/P3 block shape:
      organ_no_abstention    always answers the argmax of the vote shares
      organ_numbat_abstention answers only what the organ itself answers;
                             decision None = abstention (similarity or
                             confidence floor, or no neighbour outcome among
                             the options)"""
    train_decisions = list(domain_decisions(train_records))
    organ = build_organ(train_decisions)
    embedder = HashedVectorState()
    units = list(domain_decisions(test_records))

    stats = {"organ_no_abstention": Counter(),
             "organ_numbat_abstention": Counter()}
    abstain_reasons: Counter[str] = Counter()
    sims: list[float] = []
    confs: list[float] = []
    p2_by_domain: dict[str, list[int]] = {}
    for unit in units:
        text = organ_text(unit["state_text"], unit["domain"])
        result = organ.decide(text, options=unit["candidates"])
        sims.append(neighbour_sim_mean(embedder, organ, text))
        confs.append(result["confidence"])
        d1_head = unit["rank"][0]

        # P2-shaped: never abstain — argmax of the organ's vote shares.
        ranking = organ_ranking(result, unit["candidates"])
        hit = int(ranking[0] == d1_head)
        stats["organ_no_abstention"]["answered"] += 1
        stats["organ_no_abstention"]["top_hits"] += hit
        stats["organ_no_abstention"]["tau_sum"] += kendall_tau(ranking, unit["rank"])
        domain_tally = p2_by_domain.setdefault(unit["domain"], [0, 0, 0.0])
        domain_tally[0] += hit
        domain_tally[1] += 1
        domain_tally[2] += 1.0 / len(unit["candidates"])

        # P3-shaped: the organ's own abstention law (decision None).
        stats["organ_numbat_abstention"]["answered"] += 1
        if result["decision"] is None:
            stats["organ_numbat_abstention"]["abstained"] += 1
            abstain_reasons[result["reason"]] += 1
        else:
            stats["organ_numbat_abstention"]["top_hits"] += int(
                result["decision"] == d1_head)
            stats["organ_numbat_abstention"]["tau_sum"] += kendall_tau(
                organ_ranking(result, unit["candidates"]), unit["rank"])

    def block(name: str, abstention: bool = False) -> dict[str, Any]:
        s = stats[name]
        answered = s["answered"]
        out: dict[str, Any] = {"answered": answered}
        if answered:
            out["top1_agreement_d1"] = round(s["top_hits"] / answered, 4)
            out["mean_kendall_tau"] = round(s["tau_sum"] / answered, 4)
        else:
            out["top1_agreement_d1"] = None
            out["mean_kendall_tau"] = None
        if abstention:
            out["abstained"] = s["abstained"]
            out["abstention_rate"] = round(s["abstained"] / answered, 4) if answered else None
            out["answered_non_abstained"] = answered - s["abstained"]
            # Agreement among ANSWERED (the headline comparison's second half).
            out["top1_agreement_among_answered"] = (
                round(s["top_hits"] / (answered - s["abstained"]), 4)
                if answered - s["abstained"] else None)
            out["abstain_reasons"] = dict(abstain_reasons)
        return out

    return {
        "train_decisions_remembered": len(organ.exemplars),
        "test_domain_units": len(units),
        "test_units_skipped_d1_fallback": skipped_units(test_records),
        "policies": {
            "P2_embeddings_no_abstention": block("organ_no_abstention"),
            "P3_numbat_abstention": block("organ_numbat_abstention", abstention=True),
            "P4_d1_reference": {"answered": len(units), "top1_agreement_d1": 1.0,
                                "mean_kendall_tau": 1.0, "by_construction": True},
        },
        "sim_mean_distribution": sim_distribution(sims),
        "diagnostics": {
            # Decision signal present in the embedding vs the aliasing level.
            "train_same_top_gap": train_same_top_gap(train_decisions, embedder),
            "test_confidence": {
                "n": len(confs),
                "mean": round(statistics.mean(confs), 4) if confs else None,
                "max": round(max(confs), 4) if confs else None,
                "would_answer_at_0.55": sum(c >= 0.55 for c in confs),
                "would_answer_at_0.30": sum(c >= 0.30 for c in confs),
            },
            "p2_top1_by_domain": {
                domain: {"top1_agreement": round(hits / total, 4), "units": total,
                         "mean_chance": round(chance / total, 4)}
                for domain, (hits, total, chance) in sorted(p2_by_domain.items())
                if total
            },
        },
    }


# ---------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(
        description="Aliasing fix: feature-rich (state_digest) states vs the flat flagship")
    ap.add_argument("--train",
                    default=str(COLLECT_FEAT_DIR / f"full_decisions_seed{TRAIN_SEED}.jsonl"))
    ap.add_argument("--test",
                    default=str(COLLECT_FEAT_DIR / f"full_decisions_seed{TEST_SEED}.jsonl"))
    ap.add_argument("--flat-train",
                    default=str(COLLECT_DIR / f"full_decisions_seed{TRAIN_SEED}.jsonl"))
    ap.add_argument("--flat-test",
                    default=str(COLLECT_DIR / f"full_decisions_seed{TEST_SEED}.jsonl"))
    ap.add_argument("--out", default=str(REPORT_PATH))
    args = ap.parse_args()

    train = load_records(args.train)
    test = load_records(args.test)
    feature = evaluate(train, test)
    report: dict[str, Any] = {
        "experiment": "aliasing-fix: feature-rich (state_digest) states vs the flat flagship",
        "train_seed": TRAIN_SEED, "test_seed": TEST_SEED,
        "train_records": len(train), "test_records": len(test),
        "embedding_entries": feature["train_decisions_remembered"],
        "test_domain_units": feature["test_domain_units"],
        "test_units_skipped_d1_fallback": feature["test_units_skipped_d1_fallback"],
        "policies": feature["policies"],
        "sim_mean_distribution": feature["sim_mean_distribution"],
        "diagnostics": feature["diagnostics"],
        "state_mode": "features.state_digest (slack-first, decision-relevant, per-domain)",
        "train_file": args.train, "test_file": args.test,
    }

    flat = None
    flat_train_path, flat_test_path = Path(args.flat_train), Path(args.flat_test)
    if flat_train_path.exists() and flat_test_path.exists():
        flat = evaluate(load_records(args.flat_train), load_records(args.flat_test))
        report["flat_baseline"] = {
            "source": "flagship_v01 collected flat records, evaluated by THIS script's code",
            "train_file": args.flat_train, "test_file": args.flat_test,
            "train_decisions_remembered": flat["train_decisions_remembered"],
            "test_domain_units": flat["test_domain_units"],
            "policies": flat["policies"],
            "sim_mean_distribution": flat["sim_mean_distribution"],
            "diagnostics": flat["diagnostics"],
            "flagship_v01_report_reference": FLAT_FLAGSHIP_REFERENCE,
        }

    # ---- THE HEADLINE COMPARISON ----
    feat_p2 = feature["policies"]["P2_embeddings_no_abstention"]
    feat_p3 = feature["policies"]["P3_numbat_abstention"]
    feat_sim = feature["sim_mean_distribution"]
    feat_gap = feature["diagnostics"]["train_same_top_gap"]["gap"]
    headline: dict[str, Any] = {
        "flat_flagship_reference": FLAT_FLAGSHIP_REFERENCE,
        "feature_rich": {"sim_mean_min": feat_sim["min"], "sim_mean_mean": feat_sim["mean"],
                         "top1_agreement_no_abstention": feat_p2["top1_agreement_d1"],
                         "top1_agreement_among_answered": feat_p3["top1_agreement_among_answered"],
                         "abstention_rate": feat_p3["abstention_rate"],
                         "same_top_gap": feat_gap},
    }
    if flat:
        flat_p2 = flat["policies"]["P2_embeddings_no_abstention"]
        flat_p3 = flat["policies"]["P3_numbat_abstention"]
        flat_sim = flat["sim_mean_distribution"]
        flat_gap = flat["diagnostics"]["train_same_top_gap"]["gap"]
        feat_mean = feat_sim["mean"] if feat_sim["mean"] is not None else 0.0
        flat_mean = flat_sim["mean"] if flat_sim["mean"] is not None else 0.0
        headline["flat_recomputed"] = {
            "sim_mean_min": flat_sim["min"], "sim_mean_mean": flat_sim["mean"],
            "top1_agreement_no_abstention": flat_p2["top1_agreement_d1"],
            "top1_agreement_among_answered": flat_p3["top1_agreement_among_answered"],
            "abstention_rate": flat_p3["abstention_rate"],
            "same_top_gap": flat_gap}
        # Decision-signal gap (same-top vs diff-top neighbour cosine) widened?
        headline["decision_signal_gap_widened"] = bool(
            (feat_gap or 0) > (flat_gap or 0))
        # Did the ABSOLUTE aliasing level drop below the flat regime?
        headline["sim_mean_lower"] = bool(feat_mean < flat_mean)
        headline["agreement_improved"] = bool(
            (feat_p2["top1_agreement_d1"] or 0) > (flat_p2["top1_agreement_d1"] or 0)
            or (feat_p3["top1_agreement_among_answered"] or 0)
            > (flat_p3["top1_agreement_among_answered"] or 0))
    report["headline_comparison"] = headline
    report["notes"] = (
        "LIMITS: (1) same one-workload-family, off-policy imitation limits as "
        "flagship_v01 (TRAIN probabilities are d1's own on-policy picks; no "
        "realised-outcome labels; one episode per role — agreement deltas of a "
        "couple of points are inside episode noise). (2) feature mode POSTs "
        "one digest per non-empty domain (per-domain states cannot share a "
        "combined call), so d1 saw a different — decision-relevant — state "
        "than the flagship's flat run; the digest is fitted to the live "
        "server's 512-token physical batch (jev_typed.FEATURE_STATE_MAX_CHARS, "
        "whole least-urgent lines dropped) and d1 answered EVERY question (0 "
        "fallbacks both episodes). The flat baseline is recomputed from the "
        "flagship's records with the SAME evaluate() code, plus the flagship "
        "report's own numbers as external reference. (3) LABEL LAW: the organ "
        "stores d1's top pick (the ranking signature's head) because "
        "EmbeddingOrgan.decide votes over option outcomes; a full-signature "
        "label can never land in options. Full-signature quality is measured "
        "as Kendall tau over the organ's vote-share ranking. (4) organ "
        "probabilities are sim-weighted vote shares over <= TOP_K neighbours, "
        "not d1's calibrated probabilities. (5) exemplars are never pruned "
        "here (no prune() call): the store is one episode's decisions. "
        "(6) MEASURED MECHANISM: the hashed bag-of-tokens substrate is "
        "near-blind to the decision variable — mutating ONE slack digit in a "
        "digest moves cosine by < 0.001 — because every digest shares ~100 "
        "function tokens (keys, kinds, ids, digits) that dominate the "
        "normalized vector; the feature digest widens the same-top vs "
        "diff-top neighbour-similarity gap (see diagnostics) but cannot push "
        "absolute similarity below the aliasing regime, so top-1 stays near "
        "chance and the organ's confidence law abstains on nearly everything.")

    print(f"train: {args.train} ({len(train)} records, "
          f"{feature['train_decisions_remembered']} decisions remembered)")
    print(f"test:  {args.test} ({len(test)} records, {feature['test_domain_units']} units"
          f", skipped d1-fallback: {feature['test_units_skipped_d1_fallback']})\n")

    def table(block: dict[str, Any], title: str) -> None:
        print(f"--- {title} ---")
        header = f"{'policy':28s} {'answered':>8s} {'top1-agree':>10s} {'agree-ans':>9s} {'mean-tau':>9s} {'abstain':>8s}"
        print(header)
        print("-" * len(header))
        for name, label in (("P2_embeddings_no_abstention", "P2 organ (no abstain)"),
                            ("P3_numbat_abstention", "P3 organ (abstains)"),
                            ("P4_d1_reference", "P4 d1-2B (reference)")):
            b = block["policies"][name]
            top1 = "-" if b["top1_agreement_d1"] is None else f"{b['top1_agreement_d1']*100:5.1f}%"
            ans = b.get("top1_agreement_among_answered")
            ans_s = "-" if ans is None else f"{ans*100:5.1f}%"
            tau = "-" if b["mean_kendall_tau"] is None else f"{b['mean_kendall_tau']:+.3f}"
            ab = "-" if "abstention_rate" not in b or b["abstention_rate"] is None \
                else f"{b['abstention_rate']*100:5.1f}%"
            print(f"{label:28s} {b['answered']:>8d} {top1:>10s} {ans_s:>9s} {tau:>9s} {ab:>8s}")
        sim = block["sim_mean_distribution"]
        print(f"sim_mean(top-{TOP_K} neighbour cosine): mean {sim['mean']} | max {sim['max']}"
              f" | min {sim['min']} | >=0.70: {sim['frac_ge_0.70']}"
              f" | <{ABSTAIN_SIM_MEAN}: {sim['frac_below_abstain_floor']}")
        diag = block["diagnostics"]
        gap = diag["train_same_top_gap"]
        conf = diag["test_confidence"]
        print(f"decision-signal gap (same-top vs diff-top neighbour cos): "
              f"{gap['same_top_cos_mean']} vs {gap['diff_top_cos_mean']} = {gap['gap']:+.4f}"
              f" | test confidence mean {conf['mean']} max {conf['max']}"
              f" | would-answer@0.30: {conf['would_answer_at_0.30']}/{conf['n']}")
        for domain, d in diag["p2_top1_by_domain"].items():
            print(f"  P2 {domain:8s} top1 {d['top1_agreement']*100:5.1f}% over {d['units']:3d}"
                  f" (chance ~{d['mean_chance']*100:4.1f}%)")
        print()

    table(feature, "FEATURE-RICH (state_digest) — this experiment")
    if flat:
        table(flat, "FLAT baseline (flagship records, same code)")
        print("HEADLINE:", json.dumps(headline, sort_keys=True, default=str)[:600], "\n")
    else:
        print(f"(flat baseline skipped: {args.flat_train} / {args.flat_test} missing)\n")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
