"""Numbat embedding decision organ — outcome-labelled episodic memory.

Implements the binding design spec `qa/jev-unix/NUMBAT-ORGAN-SPEC.md`
(three-way consult synthesis, 2026-12-14) as a pure-stdlib organ alongside
the BM25 ExperienceIndex (experience.py, untouched).

Classification (per spec): confidence-gated, episodic decision system —
case-based reasoning + Chow's selective prediction over a hashed
embedding substrate. It retrieves OUTCOME-LABELLED experiences and
computes the decision directly; it is not RAG.

The one essential correction (spec): **SIMILARITY IS NOT CONFIDENCE.**
Confidence = sim_mean x agree_factor x support_factor x variance_factor.
A close match with contradictory outcomes is LOW confidence, and the
organ abstains (decision=None) rather than lie about uncertainty:
sim_mean < 0.35 or confidence < 0.55 -> escalate upward. Each rung of
the cascade (embeddings -> d1-2B -> 3-site ensemble -> human) abstains
upward.

Pruning is GOVERNED, never automatic: merges only for near-duplicates
with CONSISTENT outcomes, same-state divergent-outcome clusters are
flagged "representation-deficient" (the hidden-variable hint) instead of
silently split or merged, protected anomaly-tier and decision-boundary
exemplars are never merged/deleted/decayed, per-call pruning is capped
at 10% of the store, and `prune(shadow=True)` dry-runs the whole plan
without mutating anything. The source ledger NEVER prunes — this organ
only maintains its own derived, rebuild-able exemplars and never opens,
reads or writes any ledger file.
"""
from __future__ import annotations

import hashlib
import math
import re

# ---- tokenizer law: identical to experience.py --------------------------
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_TAIL_LIMIT = 200

# ---- embedding ----------------------------------------------------------
D = 256          # fixed hashed-vector dimension
_SIGN_DOMAIN = b"numbat-sign:"   # second-hash domain separator for the sign bit

# ---- decide() thresholds ------------------------------------------------
TOP_K = 5                    # neighbours considered
SIM_FLOOR = 0.05             # neighbour admissibility floor
ABSTAIN_SIM_MEAN = 0.35      # below this -> abstain "low similarity"
ABSTAIN_CONFIDENCE = 0.55    # below this -> abstain "low confidence"
SUPPORT_CAP = 5              # support_factor saturates here
MAX_OUTCOME_VARIANCE = 0.25  # variance of a [0,1]-bounded variable

# ---- prune() law (spec table) -------------------------------------------
MERGE_COSINE = 0.95          # near-duplicate threshold
MERGE_MAX_VARIANCE = 0.05    # max pooled outcome variance for a merge
DECAY_FACTOR = 0.95          # per-epoch decay of unused exemplars
DELETE_BELOW_WEIGHT = 0.10   # decayed below this -> delete candidate
PRUNE_FRACTION_CAP = 0.10    # never prune more than 10% of the store/call

_SUCCESS_OUTCOMES = frozenset({"allow", "escalate-allowed"})
_FAILURE_OUTCOMES = frozenset({"deny", "escalate-denied", "refused", "error"})


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


class HashedVectorState:
    """Deterministic hashed "embedding" — no model, no network, test-law-safe.

    Each token hashes to a fixed-D slot (first 8 hex of sha256 mod D) with a
    sign taken from a second hash bit, occurrences weighted 1 + log(tf); the
    sum is L2-normalized so cosine similarity is a plain dot product.
    """

    def __init__(self, dim: int = D):
        self.dim = dim

    def embed(self, text: str) -> list[float]:
        tokens = _tokenize(text) if isinstance(text, str) else []
        vec = [0.0] * self.dim
        tf: dict[str, int] = {}
        for tok in tokens:
            tf[tok] = tf.get(tok, 0) + 1
        for tok, count in tf.items():
            raw = tok.encode("utf-8")
            slot = int(hashlib.sha256(raw).hexdigest()[:8], 16) % self.dim
            sign_bit = int(
                hashlib.sha256(_SIGN_DOMAIN + raw).hexdigest()[:8], 16) & 1
            sign = 1.0 if sign_bit else -1.0
            vec[slot] += sign * (1.0 + math.log(count))
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0.0:
            vec = [v / norm for v in vec]
        return vec

    def cosine(self, a: list[float], b: list[float]) -> float:
        """Cosine similarity = dot product (both vectors L2-normalized)."""
        return sum(x * y for x, y in zip(a, b))


class Exemplar:
    """One outcome-labelled experience (a derived copy of a ledger record).

    provenance is a LIST of ledger record_hash values: a fresh exemplar
    carries exactly one; a merged centroid carries one per absorbed record,
    so the merge count survives (spec MERGE rule). The source ledger record
    itself is never copied or mutated here.
    """

    def __init__(self, embedding: list[float], outcome, command: str = "",
                 question_answers: dict | None = None,
                 provenance=None, outcome_values: list | None = None,
                 protected: bool = False, weight: float = 1.0):
        self.embedding = embedding
        self.outcome = outcome                  # realized decision, may be None
        self.command = command
        self.question_answers = dict(question_answers or {})
        if provenance is None:
            provenance = []
        elif isinstance(provenance, str):
            provenance = [provenance]
        self.provenance = list(provenance)      # ledger record_hash list
        self.count = len(self.provenance)       # observations merged in
        self.use_count = 0                      # times consulted by decide()
        self.outcome_values = [float(v) for v in (outcome_values or [])]
        self.protected = bool(protected)        # anomaly tier -> untouchable
        self.weight = float(weight)             # decay-able, starts 1.0
        self.representation_deficient = False   # same-state divergent-outcome
        self._fresh = True                      # first epoch decay grace
        self._used_since_prune = False


def _outcome_values_from_record(record: dict) -> list[float]:
    """Realized outcome numbers, honestly derived, in priority order:

    1. explicit ``record["outcome_values"]`` (e.g. realized p_yes / risk),
    2. ensemble verdict picks (yes -> 1.0, no -> 0.0) from record["verdicts"],
    3. binary encoding of the realized decision
       (allow/escalate-allowed -> 1.0; deny/escalate-denied/refused/error -> 0.0),
    4. [] when nothing is known.
    """
    values = record.get("outcome_values")
    if isinstance(values, (list, tuple)) and values:
        return [float(v) for v in values if isinstance(v, (int, float))]
    verdicts = record.get("verdicts")
    if isinstance(verdicts, dict):
        picks_out = []
        for question in verdicts.values():
            picks = question.get("picks") if isinstance(question, dict) else None
            if isinstance(picks, dict):
                for pick in picks.values():
                    if pick == "yes":
                        picks_out.append(1.0)
                    elif pick == "no":
                        picks_out.append(0.0)
        if picks_out:
            return picks_out
    decision = record.get("decision")
    if decision in _SUCCESS_OUTCOMES:
        return [1.0]
    if decision in _FAILURE_OUTCOMES:
        return [0.0]
    return []


def _protected_from_record(record: dict) -> bool:
    """Anomaly-tier law: explicit anomaly/protected flags, or R3 tail events
    (rare-but-high-cost, spec KEEP rule) are protected from birth."""
    if record.get("protected") or record.get("anomaly"):
        return True
    return record.get("risk_tier") == "R3"


def _pooled_variance(values: list[float]) -> float:
    """Population variance of values clamped to [0,1]."""
    if not values:
        return 0.0
    clipped = [min(1.0, max(0.0, v)) for v in values]
    mean = sum(clipped) / len(clipped)
    return sum((v - mean) ** 2 for v in clipped) / len(clipped)


class EmbeddingOrgan:
    """Exemplar store + governed pruning per the Numbat spec."""

    def __init__(self, dim: int = D, k: int = TOP_K):
        self._embedder = HashedVectorState(dim)
        self._k = k
        self._exemplars: list[Exemplar] = []

    def __len__(self) -> int:
        return len(self._exemplars)

    @property
    def exemplars(self) -> list[Exemplar]:
        """Shallow copy — the Exemplar objects themselves are live."""
        return list(self._exemplars)

    # ------------------------------------------------------------- remember

    def remember(self, record: dict) -> Exemplar:
        """Build and store an exemplar from a ledger record dict.

        State source: goal + command + output_tail (tail truncated to the
        last 200 chars, same law as experience.py). The record's
        record_hash is the provenance pointer; the ledger is never touched.
        """
        record = record if isinstance(record, dict) else {}
        parts = []
        goal = record.get("goal")
        command = record.get("command")
        tail = record.get("output_tail")
        if goal is not None:
            parts.append(str(goal))
        if command is not None:
            parts.append(str(command))
        if tail is not None:
            parts.append(str(tail)[-_TAIL_LIMIT:])
        state_text = " ".join(parts)
        verdicts = record.get("verdicts")
        question_answers = {}
        if isinstance(verdicts, dict):
            for qid, question in verdicts.items():
                if isinstance(question, dict) and isinstance(
                        question.get("picks"), dict):
                    question_answers[qid] = dict(question["picks"])
        exemplar = Exemplar(
            embedding=self._embedder.embed(state_text),
            outcome=record.get("decision"),
            command=str(command) if command is not None else "",
            question_answers=question_answers,
            provenance=record.get("record_hash"),
            outcome_values=_outcome_values_from_record(record),
            protected=_protected_from_record(record),
        )
        self._exemplars.append(exemplar)
        return exemplar

    # --------------------------------------------------------------- decide

    def decide(self, state_text: str, options: list) -> dict | None:
        """Decide from outcome-labelled neighbours, or abstain upward.

        Returns None only when the store is empty. Otherwise a dict with
        decision (an option or None on abstention), probabilities over the
        options, confidence, n_support, agree, reason, sim_mean — the
        weaning-compatible shape the harness logs.
        """
        if not self._exemplars:
            return None
        options = list(options or [])
        query = self._embedder.embed(state_text)
        candidates = []
        for index, exemplar in enumerate(self._exemplars):
            if exemplar.outcome is None:
                continue  # never realized an outcome -> cannot vote
            sim = self._embedder.cosine(query, exemplar.embedding)
            if sim > SIM_FLOOR:
                candidates.append((sim, index, exemplar))
        if not candidates:
            return self._abstain(options, "low similarity")
        candidates.sort(key=lambda triple: (-triple[0], triple[1]))
        neighbours = candidates[:self._k]

        n_support = len(neighbours)
        sim_mean = sum(sim for sim, _, _ in neighbours) / n_support
        votes: dict = {}
        values: list[float] = []
        total_weight = 0.0
        for sim, _, exemplar in neighbours:
            exemplar.use_count += 1
            exemplar._used_since_prune = True
            vote = sim * max(0.0, exemplar.weight)
            total_weight += vote
            votes[exemplar.outcome] = votes.get(exemplar.outcome, 0.0) + vote
            values.extend(exemplar.outcome_values)

        agree = len(votes) == 1
        # THE ESSENTIAL CORRECTION: confidence is NOT similarity.
        agree_factor = (max(votes.values()) / total_weight
                        if total_weight > 0 else 0.0)
        support_factor = min(n_support, SUPPORT_CAP) / SUPPORT_CAP
        variance_factor = (1.0 - min(1.0, _pooled_variance(values)
                                     / MAX_OUTCOME_VARIANCE))
        confidence = min(1.0, max(0.0, sim_mean * agree_factor
                                  * support_factor * variance_factor))

        in_options = {outcome: vote for outcome, vote in votes.items()
                      if outcome in options}
        denom = sum(in_options.values())
        probabilities = {option: (in_options.get(option, 0.0) / denom
                                  if denom > 0 else 0.0)
                         for option in options}

        decision = None
        if denom <= 0:
            reason = "no neighbor outcome among options"
        elif sim_mean < ABSTAIN_SIM_MEAN:
            reason = "low similarity"
        elif confidence < ABSTAIN_CONFIDENCE:
            reason = "low confidence"
        else:
            best_option = None
            best_p = -1.0
            for option in options:  # ties -> first option given
                if probabilities[option] > best_p:
                    best_option, best_p = option, probabilities[option]
            decision = best_option
            reason = ("kNN majority over %d neighbor(s), sim_mean %.3f"
                      % (n_support, sim_mean))
        return {"decision": decision, "probabilities": probabilities,
                "confidence": confidence, "n_support": n_support,
                "agree": agree, "reason": reason, "sim_mean": sim_mean}

    def _abstain(self, options: list, reason: str) -> dict:
        return {"decision": None,
                "probabilities": {option: 0.0 for option in options},
                "confidence": 0.0, "n_support": 0, "agree": False,
                "reason": reason, "sim_mean": 0.0}

    # ---------------------------------------------------------------- prune

    def _boundary_exemplars(self) -> set:
        """Exemplars sitting on a decision boundary: their own outcome
        differs from at least one top-k neighbour outcome (local outcome
        disagreement). Never merged, deleted, or decayed (spec KEEP)."""
        boundary = set()
        for i, exemplar in enumerate(self._exemplars):
            near = []
            for j, other in enumerate(self._exemplars):
                if j == i:
                    continue
                sim = self._embedder.cosine(exemplar.embedding,
                                            other.embedding)
                if sim > SIM_FLOOR:
                    near.append((sim, other.outcome))
            near.sort(key=lambda pair: -pair[0])
            outcomes = {exemplar.outcome}
            outcomes.update(outcome for _, outcome in near[:self._k])
            outcomes.discard(None)
            if len(outcomes) >= 2:
                boundary.add(exemplar)
        return boundary

    def prune(self, shadow: bool = False) -> dict:
        """Governed self-pruning (spec table): MERGE consistent
        near-duplicates, FLAG divergent ones, DECAY unused weight, DELETE
        only spent derived exemplars. Never touches the source ledger.

        shadow=True computes and returns the exact plan without mutating
        any exemplar. At most 10% of the store (measured at call start) is
        removed per call; a blocked plan sets "capped". Protected anomaly
        exemplars and boundary exemplars are never merged, deleted, or
        decayed — a merge they blocked is reported as affected_protected.
        """
        n_before = len(self._exemplars)
        result = {"shadow": bool(shadow), "would_merge": 0, "would_delete": 0,
                  "merged": 0, "deleted": 0, "capped": False,
                  "affected_protected": 0, "flagged_deficient": 0,
                  "n_before": n_before, "n_after": n_before}
        if n_before == 0:
            return result
        cap = int(n_before * PRUNE_FRACTION_CAP)
        boundary = self._boundary_exemplars()

        # ---- MERGE / FLAG: deterministic pair scan in insertion order ----
        absorbed: set = set()
        merges: list = []          # (absorber, absorbed) exemplar pairs
        deficient: set = set()
        planned = 0
        for i in range(n_before):
            exemplar_i = self._exemplars[i]
            if exemplar_i in absorbed:
                continue
            for j in range(i + 1, n_before):
                exemplar_j = self._exemplars[j]
                if exemplar_j in absorbed:
                    continue
                sim = self._embedder.cosine(exemplar_i.embedding,
                                            exemplar_j.embedding)
                if sim <= MERGE_COSINE:
                    continue
                if (exemplar_i.outcome is None or exemplar_j.outcome is None
                        or exemplar_i.outcome != exemplar_j.outcome):
                    # SPLIT/FLAG rule: same-state divergent outcomes hint at
                    # a hidden variable — flag the representation, never
                    # merge (the premature-compression catastrophe).
                    deficient.add(exemplar_i)
                    deficient.add(exemplar_j)
                    continue
                if (exemplar_i.protected or exemplar_j.protected
                        or exemplar_i in boundary or exemplar_j in boundary):
                    result["affected_protected"] += 1
                    continue
                pooled = (exemplar_i.outcome_values
                          + exemplar_j.outcome_values)
                if _pooled_variance(pooled) > MERGE_MAX_VARIANCE:
                    continue  # inconsistent realized outcomes -> no merge
                if planned >= cap:
                    result["capped"] = True
                    break  # merge planning is over; flagging may continue
                merges.append((exemplar_i, exemplar_j))
                absorbed.add(exemplar_j)
                planned += 1

        result["would_merge"] = planned
        result["flagged_deficient"] = len(deficient)
        if not shadow:
            for exemplar in deficient:
                exemplar.representation_deficient = True
            for absorber, absorbed_exemplar in merges:
                self._merge(absorber, absorbed_exemplar)
            result["merged"] = planned

        # ---- DECAY / DELETE over survivors (absorbed ones are leaving) ---
        delete_candidates: list = []
        for exemplar in self._exemplars:
            if exemplar in absorbed:
                continue
            if exemplar.protected or exemplar in boundary:
                if not shadow:
                    exemplar._fresh = False
                    exemplar._used_since_prune = False
                continue
            if exemplar._fresh:
                # added since the last prune: one epoch of grace to be used
                if not shadow:
                    exemplar._fresh = False
                    exemplar._used_since_prune = False
                continue
            if exemplar._used_since_prune:
                if not shadow:
                    exemplar._used_since_prune = False
                continue
            new_weight = exemplar.weight * DECAY_FACTOR
            if new_weight < DELETE_BELOW_WEIGHT:
                delete_candidates.append(exemplar)
            elif not shadow:
                exemplar.weight = new_weight
                exemplar._used_since_prune = False
        result["would_delete"] = len(delete_candidates)
        applied_deletes = 0
        for exemplar in delete_candidates:
            if planned >= cap:
                result["capped"] = True
                break
            if not shadow:
                self._exemplars.remove(exemplar)
            planned += 1  # deletes share the per-call removal cap
            applied_deletes += 1
        if not shadow:
            result["deleted"] = applied_deletes
        result["n_after"] = len(self._exemplars)
        return result

    def _merge(self, absorber: Exemplar, absorbed: Exemplar) -> None:
        """Absorb `absorbed` into `absorber`: L2-normalized centroid
        embedding; count + provenance list grow; outcome_values pool;
        weight = max (decay/quality, not popularity — count carries
        popularity); use_count sums consultations."""
        merged = [a + b for a, b in zip(absorber.embedding,
                                        absorbed.embedding)]
        norm = math.sqrt(sum(v * v for v in merged))
        if norm > 0.0:
            merged = [v / norm for v in merged]
        absorber.embedding = merged
        absorber.provenance = absorber.provenance + absorbed.provenance
        absorber.count = len(absorber.provenance)
        absorber.outcome_values = (absorber.outcome_values
                                   + absorbed.outcome_values)
        absorber.weight = max(absorber.weight, absorbed.weight)
        absorber.use_count += absorbed.use_count
        absorber._used_since_prune = (absorber._used_since_prune
                                      or absorbed._used_since_prune)
        absorber._fresh = False
        absorber.representation_deficient = False
        self._exemplars.remove(absorbed)
