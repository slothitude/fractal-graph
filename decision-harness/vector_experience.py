"""VectorExperienceIndex — hybrid lexical+numeric vector decision organ.

Upgrades the BM25 ExperienceIndex (experience.py, untouched — lexical
retrieval stays useful) to a hybrid vector space, per the Numbat spec
(`qa/jev-unix/NUMBAT-ORGAN-SPEC.md`).

THE MEASURED FAILURE (aliasing-fix experiment, 2026-12-14): hashed TOKEN
vectors cannot read numeric state — flipping one digit inside a large
shared text moved cosine by 0.0005, because ~100 shared function tokens
dominate the normalized vector. The cure: a HYBRID vector — lexical dims
(hashed tokens, 1+log(tf), sign-hashed, L2-normalized section) plus
NUMERIC dims, where each numeric key owns a fixed band of slots (offset
by a stable hash of the key name) and the value is encoded as a
multi-frequency centered sinusoidal code (|dim| <= 1, bounded; DC-free —
a [0,1]-shifted coding was measured to leave unrelated values of the
same keys at cosine 0.75-0.91, rebuilding the aliasing regime), section
L2-normalized. A one-dim-per-key section would L2-normalize magnitude
away entirely (cosine 1.0 for ANY value pair — worse than the token
aliasing), so each key gets a 4-dim band whose per-dim turnover rates
form a golden-ratio ladder scaled by a stable per-key factor: digit
flips stay visible at ANY magnitude (120 vs 121 separates as strongly
as -3 vs 100), while nearby values stay nearby.

THE ONE ESSENTIAL CORRECTION (spec law, binding): SIMILARITY IS NOT
CONFIDENCE. confidence() = mean similarity x agreement factor (do the
top neighbours' records carry the same outcome?) x support factor
(min(n, k)/k). Low agreement or thin support caps confidence even at
cosine ~1.0, and decide() ABSTAINS (returns None) below the threshold
rather than lie about uncertainty.

Pure stdlib; deterministic (stable sha256 slotting — no Python hash(),
no RNG, no model).
"""
from __future__ import annotations

import hashlib
import math
import re

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_SIGN_DOMAIN = b"numbat-sign:"

NUM_BAND = 4           # dims per numeric key
T_UNIT = 10.0          # numeric unit scale: base turnover = 1 cycle / 10 units
_GOLDEN = 1.6180339887498949
_WEIGHT_LEX = 0.5      # hybrid mix when BOTH sections exist (else 1.0/0.0)
ABSTAIN_THRESHOLD = 0.55   # decide() abstains below this confidence


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower()) if isinstance(text, str) else []


def _stable_int(domain: bytes, key: str) -> int:
    return int(hashlib.sha256(domain + key.encode("utf-8")).hexdigest()[:16],
               16)


def _lexical_section(text: str, dim: int) -> list[float]:
    """Hashed-token dims: slot + sign from stable hashes, 1 + log(tf),
    L2-normalized (same law as organ_embedding.HashedVectorState)."""
    vec = [0.0] * dim
    tf: dict[str, int] = {}
    for tok in _tokenize(text):
        tf[tok] = tf.get(tok, 0) + 1
    for tok, count in tf.items():
        raw = tok.encode("utf-8")
        slot = int(hashlib.sha256(raw).hexdigest()[:8], 16) % dim
        sign = 1.0 if int(hashlib.sha256(_SIGN_DOMAIN + raw)
                          .hexdigest()[:8], 16) & 1 else -1.0
        vec[slot] += sign * (1.0 + math.log(count))
    return _normalize(vec)


def _numeric_section(numeric, dim: int) -> tuple[list[float], bool]:
    """Numeric dims: each key owns a NUM_BAND-wide band of slots offset by a
    stable hash of the key name; the value turns through each band dim at
    frequency scale_k * golden**j / T_UNIT cycles per unit, phase-shifted by
    a stable per-(key, j) phase, and lands as the bare sinusoid.

    WHY CENTERED, not [0,1]-shifted: a 0.5*(sin+1) coding keeps every dim in
    [0,1] but carries a positive DC baseline — measured, unrelated values of
    the SAME keys then still land at cosine 0.75-0.91, i.e. the aliasing
    regime rebuilt inside the numeric half. The bare sinusoid is bounded
    (|dim| <= 1, so no unbounded value can dominate the L2 norm) and DC-free:
    identical states -> cosine 1.0, digit flips and alien values decorrelate.

    Returns (L2-normalized section, has_content).
    """
    vec = [0.0] * dim
    used = False
    if isinstance(numeric, dict):
        for key in sorted(numeric):  # sorted -> float-identical across runs
            try:
                value = float(numeric[key])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value):
                continue
            used = True
            scale = 0.75 + ((_stable_int(b"numbat-scale:", key) % 512)
                            / 512.0 * 0.5)
            base = _stable_int(b"numbat-slot:", key) % dim
            for j in range(NUM_BAND):
                freq = scale * (_GOLDEN ** j) / T_UNIT
                phase = ((_stable_int(b"numbat-phase:", "%s|%d" % (key, j))
                          / float(2 ** 64)) * 2.0 * math.pi)
                x = 2.0 * math.pi * freq * value + phase
                vec[(base + j) % dim] += math.sin(x)
    return _normalize(vec), used


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        return [v / norm for v in vec]
    return vec


def _mix(vec: list[float], lex: list[float], lex_ok: bool,
         num: list[float], num_ok: bool) -> None:
    """Assemble the hybrid vector in place: lexical dims first, then numeric,
    each section L2-normalized and scaled by sqrt(weight) so the whole
    vector is unit-length and plain dot product == weighted cosine.
    Weight 0.5/0.5 when both sections exist, else 1.0 on whichever does."""
    if lex_ok and num_ok:
        w_lex = _WEIGHT_LEX
    elif lex_ok:
        w_lex = 1.0
    else:
        w_lex = 0.0
    w_num = 1.0 - w_lex
    for i, v in enumerate(lex):
        vec[i] = math.sqrt(w_lex) * v
    for i, v in enumerate(num):
        vec[len(lex) + i] = math.sqrt(w_num) * v


def feature_vector(text: str, numeric: dict | None = None,
                   D: int = 256) -> list[float]:
    """The hybrid vector: lexical half + numeric half, D dims total,
    L2-normalized (cosine == plain dot product). Deterministic, no model."""
    lex_dims = max(1, D // 2)
    num_dims = max(1, D - lex_dims)
    lex = _lexical_section(text, lex_dims)
    num, num_used = _numeric_section(numeric, num_dims)
    lex_used = any(v != 0.0 for v in lex)
    vec = [0.0] * D
    _mix(vec, lex, lex_used, num, num_used)
    return vec


def _cosine(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


class VectorExperienceIndex:
    """Hybrid-vector experience store with cosine search and a
    confidence-gated decide() that abstains upward (spec cascade law)."""

    def __init__(self, dim: int = 256,
                 abstain_threshold: float = ABSTAIN_THRESHOLD):
        self._dim = dim
        self._abstain_threshold = abstain_threshold
        # per-doc: {"record", "numeric", "lex", "num", "lex_ok", "num_ok"}
        self._docs: list[dict] = []

    def __len__(self) -> int:
        return len(self._docs)

    def add(self, text: str, numeric: dict | None = None,
            record: dict | None = None) -> None:
        """Index one experience: state text + numeric state + its record
        (stored by reference, never copied — the ledger stays the source)."""
        lex_dims = max(1, self._dim // 2)
        num_dims = max(1, self._dim - lex_dims)
        lex = _lexical_section(text, lex_dims)
        num, num_ok = _numeric_section(numeric, num_dims)
        self._docs.append({
            "record": record if isinstance(record, dict) else {},
            "numeric": numeric if isinstance(numeric, dict) else None,
            "lex": lex, "num": num,
            "lex_ok": any(v != 0.0 for v in lex), "num_ok": num_ok,
        })

    def search(self, query_text: str, query_numeric: dict | None = None,
               k: int = 5) -> list[dict]:
        """Top-k as {"record", "score"}: cosine over the HYBRID space.

        Weighting is per PAIR: 0.5 lexical / 0.5 numeric when both sides
        carry both sections; otherwise 1.0 on whichever side exists in
        both (a numeric-only query scores purely on numeric state).
        Ties resolve to insertion order; stable and deterministic.
        """
        if not self._docs or k <= 0:
            return []
        lex_dims = max(1, self._dim // 2)
        q_lex = _lexical_section(query_text, lex_dims)
        q_num, q_num_ok = _numeric_section(query_numeric,
                                           self._dim - lex_dims)
        q_lex_ok = any(v != 0.0 for v in q_lex)
        scored = []
        for index, doc in enumerate(self._docs):
            both_num = q_num_ok and doc["num_ok"]
            full_pair = both_num and q_lex_ok and doc["lex_ok"]
            w_num = _WEIGHT_LEX if full_pair else (1.0 if both_num else 0.0)
            w_lex = 1.0 - w_num
            score = (w_lex * _cosine(q_lex, doc["lex"])
                     + w_num * _cosine(q_num, doc["num"]))
            scored.append((score, index, doc))
        scored.sort(key=lambda triple: (-triple[0], triple[1]))
        return [{"record": doc["record"], "score": score}
                for score, _, doc in scored[:k]]

    # -------------------------------------------------------------- decide

    def decide(self, query_text: str, query_numeric: dict | None,
               options: list, k: int = 5) -> dict | None:
        """EmbeddingDecisionOrgan-compatible decide: aggregate the
        neighbours' outcome fields into an option-probability distribution —
        or ABSTAIN (None) when confidence < abstain_threshold. The organ
        cannot lie about uncertainty (the spec law)."""
        results = self.search(query_text, query_numeric, k=k)
        if not results:
            return None
        conf = confidence(results, k=k)
        if conf < self._abstain_threshold:
            return None
        votes: dict = {}
        for result in results[:k]:
            outcome = result["record"].get("decision")
            if outcome is None or result["score"] <= 0.0:
                continue
            if outcome in options:
                votes[outcome] = votes.get(outcome, 0.0) + result["score"]
        denom = sum(votes.values())
        if denom <= 0:
            return None  # confident, but nothing lands in the options
        probabilities = {option: votes.get(option, 0.0) / denom
                         for option in options}
        decision = None
        best = -1.0
        for option in options:  # ties -> first option given
            if probabilities[option] > best:
                decision, best = option, probabilities[option]
        return {"decision": decision, "probabilities": probabilities,
                "confidence": conf, "n_support": min(len(results), k),
                "sim_mean": (sum(r["score"] for r in results[:k])
                             / min(len(results), k))}


def confidence(search_results: list, k: int = 5) -> float:
    """THE SPEC'S CORRECTION: similarity is NOT confidence.

    confidence = mean(neighbour similarity)
               x agreement factor  (score-weighted share of the modal
                                   outcome among decision-bearing, positive-
                                   scoring neighbours — contradictory
                                   outcomes at cosine ~1.0 stay LOW)
               x support factor    (min(n_results, k) / k — thin evidence
                                   caps confidence)
    Clamped to [0,1]; 0.0 for no results or k <= 0.
    """
    if not search_results or k <= 0:
        return 0.0
    neighbors = search_results[:k]
    mean_sim = sum(r["score"] for r in neighbors) / len(neighbors)
    votes: dict = {}
    for result in neighbors:
        outcome = result["record"].get("decision")
        if outcome is None or result["score"] <= 0.0:
            continue
        votes[outcome] = votes.get(outcome, 0.0) + result["score"]
    total = sum(votes.values())
    agreement = (max(votes.values()) / total) if total > 0 else 0.0
    support = min(len(neighbors), k) / k
    return min(1.0, max(0.0, mean_sim * agreement * support))
