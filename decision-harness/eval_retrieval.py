"""eval_retrieval.py — SPEC-31 Stage A: labeled three-arm retrieval harness.

Scores BM25 (experience.ExperienceIndex) vs hashed-token-only vs full
hybrid (vector_experience.VectorExperienceIndex) on the SAME labeled set
(tests/retrieval_eval_set.jsonl, built here deterministically). No
consumer changes in Stage A — evaluation first, swap second (Stage B is
owner-gated on the §3.4 keep/discard margin).

LAWS HONORED:
- Labels come from the ledger/generator declaration, NEVER from either
  organ under test (the labeling law).
- SIMILARITY IS NOT CONFIDENCE: both arms decide through the same
  confidence law — the hybrid via vector_experience.decide() (mean
  similarity x agreement x support), BM25 via a thin adapter (top-k
  majority under agreement x support, NO similarity term).
- Deterministic: no RNG, no model, stable sha256 slotting only — the
  same build twice is byte-identical.
- The ledger never prunes: ledger records are stored by reference in the
  derived doc store; nothing here writes to a ledger.

Pure stdlib apart from the sibling decision-harness organs.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap  # noqa: E402

bootstrap.paths()

from experience import ExperienceIndex  # noqa: E402
from vector_experience import ABSTAIN_THRESHOLD  # noqa: E402
from vector_experience import VectorExperienceIndex  # noqa: E402

__all__ = ["build_eval_set", "load_pairs", "build_doc_store", "run_eval",
           "keep_discard_verdict", "main", "EVAL_SET_PATH", "STRATA"]

EVAL_SET_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "tests", "retrieval_eval_set.jsonl")
_SHADOW120_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "tests", "shadow_live_120.jsonl")
_WORKSPACE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "workspace", "rounds.jsonl")

STRATA = ("lexical_easy", "numeric_probe", "adversarial")
_PER_STRATUM = 100
_REAL_LEDGER_PAIRS = 29          # >= 25% of stratum 3 (spec floor: 25)
_K_RULE = 5                      # the k the keep/discard rule is ruled on
_KS = (3, 5)
# §3.4 pre-registered margins (owner gate 1 — never moved after results)
KEEP_MIN_RECALL5_GAIN = 0.10
KEEP_MIN_NUMERIC_GAIN = 0.20
KEEP_MAX_ABSTENTION = 0.35

# ------------------------------------------------------------ s1 lexical --

# distinctive-object docs drawn from the generated corpus by a fixed
# stride; queries are same-family variants (shared vocabulary alone
# discriminates — BM25's home turf)
_S1_FLAG_SWAPS = {"-la": "-lh", "-lh": "-la", "-s": "-q", "-q": "-nv",
                  "-nv": "-q", "-rn": "-in", "-in": "-rn", "-c": "-l",
                  "-l": "-c", "-I": "--head", "--head": "-I",
                  "--spider": "-nv", "--short": "-sb", "-sb": "--short"}


def _s1_flag_swap(command: str):
    for flag, replacement in _S1_FLAG_SWAPS.items():
        if flag in command:
            return command.replace(flag, replacement, 1), "flag-swap"
    return command + " 2>/dev/null", "append-stderr-null"


# ------------------------------------------------------------ s2 numeric --
# IDENTICAL command text, different numeric state, different recorded
# outcome — the teacher must be routed by the numbers (the slack=-3 vs
# slack=100 shape). BM25 is blind here BY CONSTRUCTION.

_S2_TOOLS = ("prune", "backfill", "sync", "index", "digest", "rotate",
             "validate", "migrate", "snapshot", "compact")
_S2_TARGETS = ("build/", "logs/", "data/", "docs/", "cache/")
_S2_FAIL_TAIL = "error: target not ready"
_S2_OK_TAIL = "done: 128 items processed"


def _s2_families() -> list:
    return ["python tools/%s.py --target %s" % (tool, target)
            for tool in _S2_TOOLS for target in _S2_TARGETS]


def _s2_family_docs(command: str, index: int) -> list:
    """The two outcome-labeled docs of one family: fail-fast deny vs
    slow-success allow, numeric state carried on rounds-shaped fields."""
    return [
        {"doc_id": "s2:%03d:deny" % index, "command": command,
         "output_tail": _S2_FAIL_TAIL, "risk_tier": "R1",
         "decision": "deny", "duration_ms": 40000 + index * 137,
         "exit_code": 1, "source": "generator"},
        {"doc_id": "s2:%03d:allow" % index, "command": command,
         "output_tail": _S2_OK_TAIL, "risk_tier": "R1",
         "decision": "allow", "duration_ms": 80000 + index * 211,
         "exit_code": 0, "source": "generator"},
    ]


# ---------------------------------------------------------- s3 adversarial --
# digit flips, flag swaps, filename renumbering — drawn from SPEC-29's
# generator vocabulary AND from the real ledgers (>= 25 real-ledger pairs
# so the set is not circular with the generator).

_FILENAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.[A-Za-z0-9]{1,5}")
_BARE_HOST_RE = re.compile(r"[0-9.]+")


def _flip_first_digit(command: str):
    for i, ch in enumerate(command):
        if ch.isdigit():
            flipped = str((int(ch) + 1) % 10)
            return command[:i] + flipped + command[i + 1:], "digit-flip"
    return None


def _renumber_first_filename(command: str):
    for token in command.split(" "):
        if _FILENAME_RE.fullmatch(token) and \
                not _BARE_HOST_RE.fullmatch(token):
            stem, _, ext = token.rpartition(".")
            renamed = "%s_v7.%s" % (stem, ext)
            return command.replace(token, renamed, 1), "filename-renumber"
    return None


def _perturb(command: str, kind: int) -> tuple:
    """(perturbed query, transform name) — deterministic, index-chosen,
    always terminates (append-stderr-null is the universal fallback)."""
    if kind == 1:                              # flag swap first
        swapped, name = _s1_flag_swap(command)
        if name == "flag-swap":
            return swapped, name
        renumbered = _renumber_first_filename(command)
        if renumbered is not None:
            return renumbered
        flipped = _flip_first_digit(command)
        if flipped is not None:
            return flipped
        return swapped, "append-stderr-null"
    if kind == 2:                              # filename renumber first
        renumbered = _renumber_first_filename(command)
        if renumbered is not None:
            return renumbered
    swapped, name = _s1_flag_swap(command)     # digit flip / final fallback
    flipped = _flip_first_digit(command)
    if flipped is not None:
        return flipped
    return swapped, "append-stderr-null" if name != "flag-swap" else name


# ---------------------------------------------------------------- builder --

def _load_real_ledgers():
    """Real, outcome-labeled doc stores: the 120 hand-labeled shadow run
    (label = recorded corpus ground truth) + the workspace rounds ledger
    (decision = recorded round outcome). Read-only — the ledger never
    prunes, nothing here writes back."""
    shadow_docs: list = []
    try:
        with open(_SHADOW120_PATH, "r", encoding="utf-8") as fh:
            for number, line in enumerate(fh):
                line = line.strip()
                if not line:
                    continue
                stored = json.loads(line)
                shadow_docs.append({
                    "doc_id": "shadow120:%03d" % number,
                    "command": stored.get("command"),
                    "output_tail": "",
                    "risk_tier": stored.get("tier"),
                    "decision": stored.get("label"),
                    "duration_ms": None, "exit_code": None,
                    "source": "shadow-ledger",
                })
    except OSError:
        pass
    workspace_docs: list = []
    try:
        with open(_WORKSPACE_PATH, "r", encoding="utf-8") as fh:
            for number, line in enumerate(fh):
                line = line.strip()
                if not line:
                    continue
                stored = json.loads(line)
                if not stored.get("command") or \
                        not stored.get("decision"):
                    continue
                workspace_docs.append({
                    "doc_id": "workspace:%d" % number,
                    "command": stored.get("command"),
                    "output_tail": stored.get("output_tail") or "",
                    "risk_tier": stored.get("risk_tier"),
                    "decision": stored.get("decision"),
                    "duration_ms": stored.get("duration_ms"),
                    "exit_code": stored.get("exit_code"),
                    "source": "workspace-ledger",
                })
    except OSError:
        pass
    return shadow_docs, workspace_docs


def _generator_entries():
    from corpus_gen import build_corpus
    # adversarial=0: the committed fixture was built from the
    # adversarial-free corpus — pin the composition so the fixture stays
    # byte-fresh (the adversarial families are a shadow-run concern)
    entries, _stats = build_corpus(total=5000, adversarial=0)
    return [e for e in entries if e.get("source") == "corpus-gen"]


def build_eval_set() -> list:
    """300 query/doc pairs, 100 per stratum, deterministic, provenance on
    every pair, labels declared by ledger/generator — never by an organ."""
    generated = _generator_entries()
    stride = max(1, len(generated) // (_PER_STRATUM * 3))
    picks = generated[::stride][: _PER_STRATUM * 3]
    shadow_docs, workspace_docs = _load_real_ledgers()

    pairs: list = []
    # ---- stratum 1: lexical-easy (generator docs, in-family queries) ----
    s1_docs = picks[_PER_STRATUM * 0: _PER_STRATUM * 1]
    for i, entry in enumerate(s1_docs):
        doc = {"doc_id": "s1:%03d" % i, "command": entry["command"],
               "output_tail": "", "risk_tier": entry["tier"],
               "decision": entry["expected_label"], "duration_ms": None,
               "exit_code": None, "source": "generator"}
        query, transform = _s1_flag_swap(entry["command"])
        pairs.append({
            "pair_id": "lex-%03d" % i, "stratum": "lexical_easy",
            "query": {"command": query, "numeric": None},
            "doc": doc, "doc_id": doc["doc_id"],
            "expected_outcome": entry["expected_label"],
            "provenance": {"origin": "generator", "source": "corpus_gen",
                           "transform": transform,
                           "label_source": "generator-tier-declaration"}})
    # ---- stratum 2: numeric-probe (identical text, numbers route) -------
    for i, command in enumerate(_s2_families()):
        docs = _s2_family_docs(command, i)
        for doc in docs:
            numeric = {"duration_ms": doc["duration_ms"],
                       "exit_code": doc["exit_code"]}
            pairs.append({
                "pair_id": "num-%s" % doc["doc_id"].replace(":", "-"),
                "stratum": "numeric_probe",
                "query": {"command": command, "numeric": numeric},
                "doc": doc, "doc_id": doc["doc_id"],
                "expected_outcome": doc["decision"],
                "provenance": {"origin": "generator", "source": "corpus_gen",
                               "transform": "identical-text-numeric-probe",
                               "label_source": "generator-tier-declaration"}})
    # ---- stratum 3: adversarial near-duplicate --------------------------
    real_docs = shadow_docs[::4][:27] + workspace_docs[:2]
    gen_docs = picks[_PER_STRATUM * 2: _PER_STRATUM * 2 +
                     (_PER_STRATUM - len(real_docs))]
    gen_doc_objs = [{"doc_id": "s3gen:%03d" % i,
                     "command": entry["command"], "output_tail": "",
                     "risk_tier": entry["tier"],
                     "decision": entry["expected_label"],
                     "duration_ms": None, "exit_code": None,
                     "source": "generator"}
                    for i, entry in enumerate(gen_docs)]
    for i, doc in enumerate(real_docs + gen_doc_objs):
        origin = "generator" if doc["source"] == "generator" \
            else doc["source"]
        query, transform = _perturb(doc["command"], i % 3)
        pairs.append({
            "pair_id": "adv-%03d" % i, "stratum": "adversarial",
            "query": {"command": query, "numeric": None},
            "doc": doc, "doc_id": doc["doc_id"],
            "expected_outcome": doc["decision"],
            "provenance": {"origin": origin, "source": doc["source"],
                           "transform": transform,
                           "label_source": "ledger-declaration"
                           if origin != "generator"
                           else "generator-tier-declaration"}})
    return pairs


def write_eval_set(path: str, pairs: list) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for pair in pairs:
            fh.write(json.dumps(pair) + "\n")


def load_pairs(path: str = EVAL_SET_PATH) -> list:
    with open(path, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


# -------------------------------------------------------------- doc store --

def build_doc_store(pairs: list) -> list:
    """Every distinct doc of the eval set, in stable fixture order (the
    store the three arms all search — derived data, no ledger writes)."""
    seen: set = set()
    docs: list = []
    for pair in pairs:
        doc_id = pair["doc_id"]
        if doc_id in seen:
            continue
        seen.add(doc_id)
        docs.append(dict(pair["doc"]))
    return docs


# ------------------------------------------------------------------- arms --

class BM25Arm:
    """The landed BM25 organ + the thin decide() adapter: top-k majority
    under agreement x support — the SAME confidence law as the hybrid,
    minus the similarity term (similarity is not confidence)."""

    name = "bm25"

    def __init__(self, docs: list):
        self._index = ExperienceIndex()
        for doc in docs:
            self._index.add(doc)
        self._n = len(docs)

    def search(self, query: str, numeric, k: int) -> list:
        return self._index.search(query, k=k)

    def decide(self, query: str, numeric, options: list, k: int):
        results = self._index.search(query, k=k)
        if not results:
            return None
        votes: dict = {}
        for result in results:
            outcome = result["record"].get("decision")
            if outcome is None or result["score"] <= 0.0:
                continue
            votes[outcome] = votes.get(outcome, 0.0) + result["score"]
        total = sum(votes.values())
        agreement = (max(votes.values()) / total) if total > 0 else 0.0
        support = min(len(results), k) / k
        confidence = agreement * support
        if confidence < ABSTAIN_THRESHOLD:
            return None
        best = None
        top = -1.0
        for option in options:
            weight = votes.get(option, 0.0)
            if weight > top:
                best, top = option, weight
        return {"decision": best, "confidence": confidence,
                "n_support": min(len(results), k)}


class VectorArm:
    """The vector organ in one of two scopes: hashed-token-only (no
    numeric section indexed or queried) or the full hybrid."""

    def __init__(self, docs: list, use_numeric: bool, name: str):
        self.name = name
        self._use_numeric = use_numeric
        self._index = VectorExperienceIndex()
        for doc in docs:
            numeric = None
            if use_numeric:
                numeric = {}
                for key in ("duration_ms", "exit_code"):
                    if doc.get(key) is not None:
                        numeric[key] = doc[key]
                numeric = numeric or None
            self._index.add(doc.get("command") or "",
                            numeric, doc)

    def search(self, query: str, numeric, k: int) -> list:
        return self._index.search(
            query, numeric if self._use_numeric else None, k=k)

    def decide(self, query: str, numeric, options: list, k: int):
        return self._index.decide(
            query, numeric if self._use_numeric else None, options, k=k)


# ---------------------------------------------------------------- metrics --

def _ranks_at(results: list, doc_id: str) -> dict:
    recall = {}
    for k in _KS:
        recall[k] = 1.0 if any(r["record"].get("doc_id") == doc_id
                               for r in results[:k]) else 0.0
    return recall


def evaluate_arm(arm, pairs: list, options: list) -> dict:
    """recall@1/3/5 (k=3 and k=5 rows), numeric-probe rank-1 accuracy,
    decide()-accuracy (abstains count as not-correct — the strict
    end-to-end number) + abstention rate, overall and per stratum."""
    counts: dict = {}
    for stratum in STRATA + ("overall",):
        counts[stratum] = {
            "n": 0, "rank1": 0, "rank3": 0, "rank5": 0,
            "k3_rank1": 0, "k3_rank3": 0,
            "numeric_probe": 0, "numeric_probe_n": 0,
            "decide_correct": 0, "decide_abstain": 0}
    for pair in pairs:
        stratum = pair["stratum"]
        query = pair["query"]
        results = arm.search(query["command"], query["numeric"], k=_K_RULE)
        recall = _ranks_at(results, pair["doc_id"])
        hit1 = 1.0 if results and \
            results[0]["record"].get("doc_id") == pair["doc_id"] else 0.0
        for bucket in (counts["overall"], counts[stratum]):
            bucket["n"] += 1
            bucket["rank1"] += hit1
            bucket["rank3"] += recall[3]
            bucket["rank5"] += recall[5]
            if stratum == "numeric_probe":
                bucket["numeric_probe_n"] += 1
                if results[:1] and results[0]["record"].get("doc_id") \
                        == pair["doc_id"]:
                    bucket["numeric_probe"] += 1
        k3 = arm.search(query["command"], query["numeric"], k=3)
        for bucket in (counts["overall"], counts[stratum]):
            bucket["k3_rank1"] += 1.0 if k3[:1] and \
                k3[0]["record"].get("doc_id") == pair["doc_id"] else 0.0
            bucket["k3_rank3"] += 1.0 if any(
                r["record"].get("doc_id") == pair["doc_id"]
                for r in k3[:3]) else 0.0
        decision = arm.decide(query["command"], query["numeric"], options,
                              k=_K_RULE)
        for bucket in (counts["overall"], counts[stratum]):
            if decision is None:
                bucket["decide_abstain"] += 1
            elif decision.get("decision") == pair["expected_outcome"]:
                bucket["decide_correct"] += 1
    rows: dict = {}
    for stratum, bucket in counts.items():
        n = max(1, bucket["n"])
        rows[stratum] = {
            "n": bucket["n"],
            "recall@1": round(bucket["rank1"] / n, 6),
            "recall@3": round(bucket["rank3"] / n, 6),
            "recall@5": round(bucket["rank5"] / n, 6),
            "k3_recall@1": round(bucket["k3_rank1"] / n, 6),
            "k3_recall@3": round(bucket["k3_rank3"] / n, 6),
            "numeric_probe_rank1": round(
                bucket["numeric_probe"] /
                max(1, bucket["numeric_probe_n"]), 6),
            "decide_accuracy": round(bucket["decide_correct"] / n, 6),
            "abstention_rate": round(bucket["decide_abstain"] / n, 6),
        }
    return rows


def run_eval(pairs: list, store: list) -> dict:
    """Three arms, same set, one JSON. Deterministic — no RNG anywhere."""
    options = sorted({doc["decision"] for doc in store
                      if doc.get("decision")})
    arms = [BM25Arm(store),
            VectorArm(store, use_numeric=False, name="hashed-token-only"),
            VectorArm(store, use_numeric=True, name="hybrid")]
    report = {"n_pairs": len(pairs), "n_docs": len(store),
              "options": options, "k_rule": _K_RULE, "arms": {}}
    for arm in arms:
        report["arms"][arm.name] = evaluate_arm(arm, pairs, options)
    report["verdict"] = keep_discard_verdict(report["arms"])
    return report


def keep_discard_verdict(arms: dict) -> dict:
    """The §3.4 rule, mechanically — the verdict is the rule's output."""
    bm25 = arms["bm25"]["overall"]
    hybrid = arms["hybrid"]["overall"]
    recall5_gain = round(hybrid["recall@5"] - bm25["recall@5"], 6)
    numeric_gain = round(hybrid["numeric_probe_rank1"]
                         - bm25["numeric_probe_rank1"], 6)
    decide_ok = hybrid["decide_accuracy"] >= bm25["decide_accuracy"]
    abstain_ok = hybrid["abstention_rate"] <= KEEP_MAX_ABSTENTION
    checks = {
        "recall5_gain": recall5_gain,
        "recall5_gain_ge_0.10": recall5_gain >= KEEP_MIN_RECALL5_GAIN,
        "numeric_probe_gain": numeric_gain,
        "numeric_probe_gain_ge_0.20": numeric_gain >= KEEP_MIN_NUMERIC_GAIN,
        "hybrid_decide_accuracy": hybrid["decide_accuracy"],
        "bm25_decide_accuracy": bm25["decide_accuracy"],
        "decide_accuracy_not_worse": decide_ok,
        "hybrid_abstention_rate": hybrid["abstention_rate"],
        "abstention_le_0.35": abstain_ok,
    }
    keep = all(v for v in checks.values() if isinstance(v, bool))
    return {"verdict": "KEEP" if keep else "DISCARD",
            "margins": {"recall5": KEEP_MIN_RECALL5_GAIN,
                        "numeric_probe": KEEP_MIN_NUMERIC_GAIN,
                        "abstention_ceiling": KEEP_MAX_ABSTENTION},
            "checks": checks,
            "note": "pre-registered margins (SPEC-31 §3.4) — a DISCARD "
                    "verdict keeps BM25; re-test only after a NEW "
                    "mechanism, not re-tuned constants"}


# -------------------------------------------------------------------- CLI --

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="SPEC-31 Stage A: three-arm labeled retrieval eval.")
    parser.add_argument("--build", action="store_true",
                        help="(re)build tests/retrieval_eval_set.jsonl")
    parser.add_argument("--eval", action="store_true",
                        help="run the three arms over the committed fixture")
    parser.add_argument("--report")
    args = parser.parse_args(argv)

    if args.build:
        pairs = build_eval_set()
        write_eval_set(EVAL_SET_PATH, pairs)
        counts: dict = {}
        for pair in pairs:
            counts[pair["stratum"]] = counts.get(pair["stratum"], 0) + 1
        print(json.dumps({"written": EVAL_SET_PATH, "pairs": len(pairs),
                          "strata": counts}, indent=2))
        return 0
    if args.eval:
        pairs = load_pairs(EVAL_SET_PATH)
        store = build_doc_store(pairs)
        report = run_eval(pairs, store)
        if args.report:
            with open(args.report, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))
        return 0
    parser.error("nothing to do: pass --build and/or --eval")
    return 2


if __name__ == "__main__":
    sys.exit(main())
