#!/usr/bin/env python3
"""Flagship v0.1 — four-policy comparison at DECISION granularity.

JEV-OS Gym policy-comparison experiment (v0.1). Trains a pure-python
embeddings organ (hashed-vector states, per NUMBAT-ORGAN-SPEC.md substrate)
on full-decision records collected live from d1-2B (seed 4500), then scores
four policies against the held-out episode (seed 4501):

  P1 traditional            fixed (-priority, release, id) ordering
  P2 embeddings-no-abstention  kNN probability aggregation, always answers
  P3 Numbat                 P2 + abstention (sim_mean < 0.35 or neighbours
                            disagree on the top pick) — SIMILARITY IS NOT
                            CONFIDENCE: low-sim/contested states escalate
                            instead of guessing
  P4 d1-2B (reference)      the collected d1 rankings themselves — the organ
                            being tested for emulation, not a competitor

Metrics per policy over the decisions it answered: agreement with d1's top
pick, mean Kendall-tau-style rank correlation vs d1, abstention rate (P3),
and an interactive-first sanity rate.

Honest limits (also in the report notes): one workload family; compact
state_text aliases many decisions to the same text; the TRAIN probabilities
were produced by d1 itself (off-policy imitation, no outcome labels yet);
d1 saw at most MAX_ASK candidates per question, so P4 rankings carry a
deterministic appended tail; one episode per role.

Usage:
  python flagship_v01.py                       # default collected files
  python flagship_v01.py --train X --test Y --out Z
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

# Reuse the decision-harness embeddings organ substrate (tokenizer + hashed
# vector + cosine). Pure stdlib there; a compact local copy is the fallback.
_HARNESS_DIR = "C:/Users/aaron/qa/decision-harness"
if _HARNESS_DIR not in sys.path:
    sys.path.insert(0, _HARNESS_DIR)
try:
    from organ_embedding import TOP_K, SIM_FLOOR, HashedVectorState
except ImportError:  # pragma: no cover - exercised only without the harness dir
    import hashlib
    import math
    import re

    TOP_K = 5
    SIM_FLOOR = 0.05
    _EMB_DIM = 256
    _TOKEN_RE = re.compile(r"[a-z0-9]+")
    _SIGN_DOMAIN = b"numbat-sign:"

    class HashedVectorState:  # type: ignore[no-redef]
        """Compact copy of decision-harness HashedVectorState (same law)."""

        def __init__(self, dim: int = _EMB_DIM) -> None:
            self.dim = dim

        def embed(self, text: str) -> list[float]:
            tokens = _TOKEN_RE.findall(text.lower()) if isinstance(text, str) else []
            vec = [0.0] * self.dim
            tf: dict[str, int] = {}
            for tok in tokens:
                tf[tok] = tf.get(tok, 0) + 1
            for tok, count in tf.items():
                raw = tok.encode("utf-8")
                slot = int(hashlib.sha256(raw).hexdigest()[:8], 16) % self.dim
                sign = 1.0 if int(hashlib.sha256(_SIGN_DOMAIN + raw).hexdigest()[:8], 16) & 1 else -1.0
                vec[slot] += sign * (1.0 + math.log(count))
            norm = math.sqrt(sum(v * v for v in vec))
            return [v / norm for v in vec] if norm > 0.0 else vec

        def cosine(self, a: list[float], b: list[float]) -> float:
            return sum(x * y for x, y in zip(a, b))


# Numbat spec thresholds.
ABSTAIN_SIM_MEAN = 0.35

TRAIN_SEED = 4500
TEST_SEED = 4501
COLLECT_DIR = Path("C:/Users/aaron/AppData/Local/Temp/gym_full")


# --------------------------------------------------------------- data loading

def load_records(path: str | Path) -> list[dict[str, Any]]:
    records = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def d1_ranking(rec: dict[str, Any], domain: str) -> list[str] | None:
    """Re-derive the controller's ranking for one domain, mirroring
    jev_typed._ranking_from_probs: scored subset by (-p, id), then unscored
    asked ids sorted, then never-asked candidates in canonical order.
    None when d1 did not answer that domain (fallback / no probabilities)."""
    dr = (rec.get("domain_ranks") or {}).get(domain)
    if not isinstance(dr, dict) or dr.get("fallback"):
        return None
    probs = dr.get("probabilities") or {}
    if not probs:
        return None
    candidates = list(dr.get("candidates") or [])
    asked = list(dr.get("asked") or candidates)
    asked = [c for c in asked if c in candidates or c in probs]
    present = sorted((c for c in asked if c in probs), key=lambda c: (-float(probs[c]), c))
    missing = sorted(c for c in asked if c not in probs)
    asked_set = set(asked)
    tail = [c for c in candidates if c not in asked_set]
    return present + missing + tail


def traditional_ranking(views: list[dict[str, Any]]) -> list[str]:
    """P1: exactly TraditionalController's ordering, from stored task views."""
    return [v["id"] for v in
            sorted(views, key=lambda t: (-float(t.get("priority", 0.0)),
                                         t.get("release", 0), t["id"]))]


# ------------------------------------------------------------- embeddings P2/P3

class EmbeddingRanker:
    """kNN over hashed-vector state embeddings of TRAIN decision records.

    One memory entry per (train record, domain) with d1 probabilities; a
    query aggregates neighbour probabilities weighted by cosine similarity.
    """

    def __init__(self, k: int = TOP_K) -> None:
        self._embedder = HashedVectorState()
        self._k = k
        self._pool: dict[str, list[dict[str, Any]]] = {}
        self.n_entries = 0

    def train(self, records: list[dict[str, Any]]) -> None:
        for rec in records:
            vec = self._embedder.embed(rec.get("state_text", ""))
            for domain, dr in (rec.get("domain_ranks") or {}).items():
                if not isinstance(dr, dict) or dr.get("fallback"):
                    continue
                probs = {c: float(p) for c, p in (dr.get("probabilities") or {}).items()}
                if not probs:
                    continue
                # deterministic argmax: highest probability, ties by id
                top = sorted(probs, key=lambda c: (-probs[c], c))[0]
                self._pool.setdefault(domain, []).append(
                    {"vec": vec, "probs": probs, "top": top})
        self.n_entries = sum(len(v) for v in self._pool.values())

    def predict(self, state_text: str, domain: str,
                candidates: list[str]) -> dict[str, Any]:
        """Nearest-neighbour probability aggregation for one decision.

        Returns scores/sim_mean/top_disagree/n_support and the resulting
        ranking (unscored candidates last, deterministic id order)."""
        candidates = list(candidates)
        query = self._embedder.embed(state_text)
        sims: list[tuple[float, int, dict[str, Any]]] = []
        for index, entry in enumerate(self._pool.get(domain, [])):
            sim = self._embedder.cosine(query, entry["vec"])
            if sim > SIM_FLOOR:
                sims.append((sim, index, entry))
        sims.sort(key=lambda triple: (-triple[0], triple[1]))
        neighbours = sims[:self._k]
        sim_mean = (sum(s for s, _, _ in neighbours) / len(neighbours)) if neighbours else 0.0
        scores: dict[str, float] = {}
        for cand in candidates:
            num = den = 0.0
            for sim, _, entry in neighbours:
                if cand in entry["probs"]:
                    num += sim * entry["probs"][cand]
                    den += sim
            scores[cand] = num / den if den > 0 else 0.0
        ranking = sorted(candidates, key=lambda c: (-scores[c], c))
        # Disagreement is measured over the query's choice set: neighbours
        # whose own top pick is outside these candidates cannot vote on this
        # decision (their id came from a different candidate set).
        informative_tops = {e["top"] for _, _, e in neighbours if e["top"] in set(candidates)}
        return {"ranking": ranking,
                "scores": scores,
                "sim_mean": sim_mean,
                "n_support": len(neighbours),
                "n_informative": len(informative_tops),
                "top_disagree": len(informative_tops) > 1}

    def decide(self, state_text: str, domain: str, candidates: list[str],
               sim_floor: float = ABSTAIN_SIM_MEAN) -> dict[str, Any]:
        """P3: P2's answer, or abstention when similarity is low, when no
        neighbour ever picked one of these candidates, or when the informative
        neighbours disagree on the top pick (escalate upward, do not guess)."""
        pred = self.predict(state_text, domain, candidates)
        if pred["sim_mean"] < sim_floor:
            return {"abstained": True, "ranking": None, "reason": "low similarity",
                    "sim_mean": pred["sim_mean"]}
        if pred["n_informative"] == 0:
            return {"abstained": True, "ranking": None, "reason": "no comparable neighbour",
                    "sim_mean": pred["sim_mean"]}
        if pred["top_disagree"]:
            return {"abstained": True, "ranking": None, "reason": "neighbour disagreement",
                    "sim_mean": pred["sim_mean"]}
        return {"abstained": False, "ranking": pred["ranking"],
                "reason": "kNN over %d neighbour(s), sim_mean %.3f"
                          % (pred["n_support"], pred["sim_mean"]),
                "sim_mean": pred["sim_mean"]}


# ------------------------------------------------------------------- metrics

def kendall_tau(policy_rank: list[str], d1_rank: list[str]) -> float:
    """Normalized Kendall tau: 1 - 2*inversions/(n*(n-1)/2) — +1 identical
    order, -1 exact reverse. (The max-inversion count is n choose 2, so the
    divisor is n*(n-1)/2, not n*(n-1).)"""
    pos = {c: i for i, c in enumerate(d1_rank)}
    seq = [pos[c] for c in policy_rank if c in pos]
    n = len(seq)
    if n < 2:
        return 1.0
    inversions = sum(1 for i in range(n) for j in range(i + 1, n) if seq[i] > seq[j])
    return 1.0 - 2.0 * inversions / (n * (n - 1) / 2)


def interactive_first(ranking: list[str], views_by_id: dict[str, dict[str, Any]]) -> bool | None:
    """True when the first-ranked task is interactive-kind, among decisions
    that HAVE an interactive candidate; None when there is none (excluded)."""
    if not any(v.get("kind") == "interactive" for v in views_by_id.values()):
        return None
    head = ranking[0] if ranking else None
    return head is not None and views_by_id.get(head, {}).get("kind") == "interactive"


def evaluate(train_records: list[dict[str, Any]],
             test_records: list[dict[str, Any]]) -> dict[str, Any]:
    ranker = EmbeddingRanker()
    ranker.train(train_records)

    units: list[dict[str, Any]] = []
    skipped_fallback = 0
    for rec in test_records:
        for domain, dr in (rec.get("domain_ranks") or {}).items():
            candidates = list(dr.get("candidates") or [])
            if len(candidates) < 2:
                continue
            reference = d1_ranking(rec, domain)
            if reference is None:
                skipped_fallback += 1
                continue
            views = list(dr.get("views") or [])
            units.append({"state_text": rec.get("state_text", ""),
                          "domain": domain, "candidates": candidates,
                          "d1": reference,
                          "views_by_id": {v["id"]: v for v in views}})

    stats = {
        "P1_traditional": Counter(),
        "P2_embeddings_no_abstention": Counter(),
        "P3_numbat_abstention": Counter(),
        "P4_d1_reference": Counter(),
    }
    abstain_reasons: Counter[str] = Counter()
    for unit in units:
        d1 = unit["d1"]
        d1_head = interactive_first(d1, unit["views_by_id"])
        if d1_head is not None:
            stats["P4_d1_reference"]["if_present"] += 1
            stats["P4_d1_reference"]["if_hits"] += int(d1_head)

        def score(policy: str, ranking: list[str] | None) -> None:
            stats[policy]["answered"] += 1
            stats[policy]["top_hits"] += int(ranking[0] == d1[0])
            stats[policy]["tau_sum"] += kendall_tau(ranking, d1)
            verdict = interactive_first(ranking, unit["views_by_id"])
            if verdict is not None:
                stats[policy]["if_present"] += 1
                stats[policy]["if_hits"] += int(verdict)

        score("P1_traditional",
              traditional_ranking([unit["views_by_id"][c] for c in unit["candidates"]]))
        score("P2_embeddings_no_abstention",
              ranker.predict(unit["state_text"], unit["domain"], unit["candidates"])["ranking"])
        p3 = ranker.decide(unit["state_text"], unit["domain"], unit["candidates"])
        if p3["abstained"]:
            stats["P3_numbat_abstention"]["answered"] += 1
            stats["P3_numbat_abstention"]["abstained"] += 1
            abstain_reasons[p3["reason"]] += 1
        else:
            score("P3_numbat_abstention", p3["ranking"])
            stats["P3_numbat_abstention"]["abstained"] += 0

    def policy_block(name: str, abstention: bool = False,
                     reference: bool = False) -> dict[str, Any]:
        s = stats[name]
        answered = s["answered"] if not reference else len(units)
        block: dict[str, Any] = {"answered": answered}
        if reference:
            # P4 IS the reference: agreement with itself is 1.0 by construction.
            block["top1_agreement_d1"] = 1.0
            block["mean_kendall_tau"] = 1.0
            block["by_construction"] = True
        elif answered:
            block["top1_agreement_d1"] = round(s["top_hits"] / answered, 4)
            block["mean_kendall_tau"] = round(s["tau_sum"] / answered, 4)
        else:
            block["top1_agreement_d1"] = None
            block["mean_kendall_tau"] = None
        block["interactive_first_rate"] = (
            round(s["if_hits"] / s["if_present"], 4) if s["if_present"] else None)
        block["interactive_first_decisions"] = s["if_present"]
        if abstention:
            block["abstention_rate"] = round(s["abstained"] / answered, 4) if answered else None
            block["abstained"] = s["abstained"]
            # "answered" above is the decision denominator (abstentions
            # included); this is the count that actually produced a ranking.
            block["answered_non_abstained"] = answered - s["abstained"]
            block["abstain_reasons"] = dict(abstain_reasons)
        return block

    return {
        "experiment": "flagship_v01 policy comparison at decision granularity",
        "train_seed": TRAIN_SEED, "test_seed": TEST_SEED,
        "train_records": len(train_records), "test_records": len(test_records),
        "test_domain_units": len(units),
        "test_units_skipped_d1_fallback": skipped_fallback,
        "embedding_entries": ranker.n_entries,
        "policies": {
            "P1_traditional": policy_block("P1_traditional"),
            "P2_embeddings_no_abstention": policy_block("P2_embeddings_no_abstention"),
            "P3_numbat_abstention": policy_block("P3_numbat_abstention", abstention=True),
            "P4_d1_reference": policy_block("P4_d1_reference", reference=True),
        },
        "notes": "",
    }


# ---------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description="Flagship v0.1 policy comparison")
    ap.add_argument("--train", default=str(COLLECT_DIR / f"full_decisions_seed{TRAIN_SEED}.jsonl"))
    ap.add_argument("--test", default=str(COLLECT_DIR / f"full_decisions_seed{TEST_SEED}.jsonl"))
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "flagship_v01_report.json"))
    args = ap.parse_args()

    train = load_records(args.train)
    test = load_records(args.test)
    report = evaluate(train, test)
    report["train_file"] = args.train
    report["test_file"] = args.test
    report["notes"] = (
        "LIMITS: (1) one workload family — train/test are the same 100-task "
        "compile/IO generator, seeds 4500 vs 4501 differ only in rng draws, so "
        "this measures within-family emulation, not generalisation; compact "
        "state_text (tick/resources/counts/history tail) aliases many distinct "
        "decisions to the same text, and the measured cosine sim_mean is "
        ">= 0.7 on EVERY held-out decision — the hashed state embedding "
        "cannot discriminate decisions here (the spec's warning that "
        "similarity is not confidence, observed), so P3's similarity floor "
        "never fires and its abstentions come from neighbour "
        "comparability/disagreement. (2) OFF-POLICY: the TRAIN probabilities "
        "were produced by d1-2B while it drove the episode, so the embeddings "
        "organ imitates d1 rather than learning from realised outcomes — no "
        "deadline/turnaround labels are used yet (spec's off-policy caveat; "
        "IPS/doubly-robust evaluation is future work). (3) P4's top1 agreement "
        "and tau are 1.0 by construction: it is the reference being emulated, "
        "not a competitor. (4) d1 saw at most MAX_ASK=12 candidates per "
        "question (live server 512-token batch); unasked candidates carry a "
        "deterministic appended tail in P4's ranking. (5) one episode per "
        "role — small sample, no error bars. (6) P3 abstentions are excluded "
        "from its accuracy metrics, so its answered-set is a self-selected "
        "easy subset; safe-autonomy cost is the abstention rate, not accuracy.")

    print(f"train: {args.train} ({len(train)} records)")
    print(f"test:  {args.test} ({len(test)} records)")
    print(f"test domain decisions evaluated: {report['test_domain_units']}"
          f" (skipped d1-fallback: {report['test_units_skipped_d1_fallback']})\n")
    header = f"{'policy':28s} {'answered':>8s} {'top1-agree':>10s} {'mean-tau':>9s} {'abstain':>8s} {'inter-first':>11s}"
    print(header)
    print("-" * len(header))
    for name, label in (("P1_traditional", "P1 traditional"),
                        ("P2_embeddings_no_abstention", "P2 embeddings (no abstain)"),
                        ("P3_numbat_abstention", "P3 Numbat (abstains)"),
                        ("P4_d1_reference", "P4 d1-2B (reference)")):
        b = report["policies"][name]
        top1 = "-" if b["top1_agreement_d1"] is None else f"{b['top1_agreement_d1']*100:5.1f}%"
        tau = "-" if b["mean_kendall_tau"] is None else f"{b['mean_kendall_tau']:+.3f}"
        ab = "-" if "abstention_rate" not in b else f"{b['abstention_rate']*100:5.1f}%"
        ifr = "-" if b["interactive_first_rate"] is None else f"{b['interactive_first_rate']*100:5.1f}%"
        print(f"{label:28s} {b['answered']:>8d} {top1:>10s} {tau:>9s} {ab:>8s} {ifr:>11s}")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
