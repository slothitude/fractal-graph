#!/usr/bin/env python3
"""Numeric-probe decision organ — Numbat-ladder rung P2c.

ChatGPT build-order step #4 (2026-12-14): the aliasing experiments measured
that hashed-token state embeddings cannot read numbers (sim_mean >= 0.7
everywhere, top-1 agreement 18.4% flat / 19.0% feature-digest vs 19.7%
traditional). The ladder's next rung is a LINEAR PROBE over the
decision-relevant numeric rows features.domain_matrix() already builds —
no tokens, no embeddings: the numbers go in directly.

Design (per the experiment spec):
  * ``LinearProbe`` — multinomial logistic regression, pure python, no
    numpy. Small vector ops (dot / add_scaled / argmax), softmax with
    max-subtraction, fixed learning rate, deterministic fixed sample order
    (no shuffling, zero-init weights) — two identical training sequences
    give bit-identical weights.
  * ``ProbeOrgan`` — a registry of probes keyed by (domain,
    option-count-signature). ``observe`` adds one training row per
    candidate (the candidate's own feature row; label 1 for d1's chosen
    top, 0 for the others) and trains that key's probe ONLINE: each new
    decision block gets ``epochs`` SGD passes, warm-starting from the
    probe's existing weights (retrain-from-scratch per observe would be
    O(n^2) per store — minutes in pure python at episode scale; the
    incremental law keeps training in seconds and is still deterministic
    because the sample order is the observation order).
    ``predict_ranking`` scores each candidate row with the probe's
    positive-class probability and returns candidates sorted descending
    (ties keep input order).

Domain is read from the rows themselves: features.domain_matrix(D=16)
places the admit/cpu/disk/network one-hot at dims 12..16, so both observe
and predict keep the spec's (rows, ...) signatures without a separate
domain argument.

Untrained behaviour (deterministic, tested): ``ready()`` False, and
``predict_ranking`` raises ``UntrainedProbeError`` — the experiment turns
that into an explicit abstention rather than a guess.
"""
from __future__ import annotations

import math
from typing import Any, Sequence

# ---- vector ops (pure python, the spec's three primitives) ---------------

def dot(a: Sequence[float], b: Sequence[float]) -> float:
    """Dot product over equal-length prefixes (zip stops at the shorter)."""
    return sum(x * y for x, y in zip(a, b))


def add_scaled(target: list[float], src: Sequence[float], scale: float) -> None:
    """target[j] += scale * src[j], in place (src may be shorter)."""
    for j, s in enumerate(src):
        target[j] += scale * s


def argmax(xs: Sequence[float]) -> int:
    """Index of the maximum; strict > so ties resolve to the first index."""
    best = 0
    for i in range(1, len(xs)):
        if xs[i] > xs[best]:
            best = i
    return best


def softmax(scores: Sequence[float]) -> list[float]:
    """Numerically safe softmax: shift by the max before exponentiating."""
    m = max(scores)
    exps = [math.exp(s - m) for s in scores]
    total = sum(exps)
    if total <= 0.0:
        return [1.0 / len(scores)] * len(scores)
    return [e / total for e in exps]


# ---- LinearProbe ----------------------------------------------------------

class LinearProbe:
    """Multinomial logistic regression over fixed-width numeric rows.

    weights[ci] is [w_0 .. w_{n-1}, bias] for classes[ci]. train() runs
    per-sample SGD in the GIVEN sample order for ``epochs`` passes at a
    fixed ``lr`` — deterministic by construction.
    """

    def __init__(self, n_features: int, classes: Sequence[int] = (0, 1)):
        if n_features < 1:
            raise ValueError("n_features must be >= 1")
        if not classes:
            raise ValueError("classes must be non-empty")
        self.n_features = int(n_features)
        self.classes = [int(c) for c in classes]
        self.weights = [[0.0] * (self.n_features + 1) for _ in self.classes]
        self.n_updates = 0

    def _scores(self, row: Sequence[float]) -> list[float]:
        return [dot(w, row) + w[-1] for w in self.weights]
        # dot(w, row) stops at len(row); w[-1] is the bias term.

    def train(self, rows: Sequence[Sequence[float]], labels: Sequence[int],
              epochs: int = 200, lr: float = 0.05) -> None:
        """SGD on softmax cross-entropy, fixed order, zero-init weights."""
        if len(rows) != len(labels):
            raise ValueError("rows/labels length mismatch")
        class_index = {c: i for i, c in enumerate(self.classes)}
        for label in labels:
            if int(label) not in class_index:
                raise ValueError(f"label {label!r} not among classes {self.classes}")
        for _ in range(int(epochs)):
            for row, label in zip(rows, labels):
                if len(row) != self.n_features:
                    raise ValueError(f"row width {len(row)} != {self.n_features}")
                probs = softmax(self._scores(row))
                y = class_index[int(label)]
                for ci in range(len(self.classes)):
                    coef = lr * (probs[ci] - (1.0 if ci == y else 0.0))
                    if coef != 0.0:
                        add_scaled(self.weights[ci], row, -coef)
                    self.weights[ci][-1] -= coef
                self.n_updates += 1

    def predict(self, row: Sequence[float]) -> tuple[int, list[float]]:
        """(argmax class value, softmax probabilities aligned with classes)."""
        if len(row) != self.n_features:
            raise ValueError(f"row width {len(row)} != {self.n_features}")
        probs = softmax(self._scores(row))
        return self.classes[argmax(probs)], probs

    def score(self, row: Sequence[float], class_value: int) -> float:
        """P(class == class_value) for one row."""
        if len(row) != self.n_features:
            raise ValueError(f"row width {len(row)} != {self.n_features}")
        ci = self.classes.index(int(class_value))
        return softmax(self._scores(row))[ci]


# ---- ProbeOrgan -----------------------------------------------------------

# features.domain_matrix(D=16) dim map: 12 task features, then the 4-way
# domain one-hot (admit/cpu/disk/network) at dims 12..16, then memory_free_frac
# (16) and tick_norm (17, truncated away at D=16).
DOMAIN_ONEHOT_OFFSET = 12
DOMAIN_ONEHOT: dict[str, tuple[float, float, float, float]] = {
    "admit": (1.0, 0.0, 0.0, 0.0),
    "cpu": (0.0, 1.0, 0.0, 0.0),
    "disk": (0.0, 0.0, 1.0, 0.0),
    "network": (0.0, 0.0, 0.0, 1.0),
}
ONEHOT_TOL = 1e-6


class UntrainedProbeError(KeyError):
    """predict_ranking abstention: no trained probe covers (domain, arity)."""


class ProbeOrgan:
    """Per-(domain, option-count-signature) registry of linear probes.

    The option-count signature is the decision's candidate count (arity):
    d1's choice among many candidates is a different regime per arity, and
    the registry keeps those regimes separate. ``pool_by_domain=True``
    collapses the signature (diagnostic use: the data-starved large-arity
    keys are exactly where per-arity probes cannot generalise).
    """

    def __init__(self, n_features: int = 16, classes: Sequence[int] = (0, 1),
                 positive_class: int = 1, epochs: int = 200, lr: float = 0.05,
                 pool_by_domain: bool = False, pool_domains: bool = False,
                 domain_onehot_offset: int = DOMAIN_ONEHOT_OFFSET):
        self.n_features = int(n_features)
        self.classes = [int(c) for c in classes]
        self.positive_class = int(positive_class)
        if self.positive_class not in self.classes:
            raise ValueError("positive_class must be among classes")
        self.epochs = int(epochs)
        self.lr = float(lr)
        self.pool_by_domain = bool(pool_by_domain)   # collapse the arity signature
        self.pool_domains = bool(pool_domains)       # collapse the domain (global probes)
        self._onehot_offset = int(domain_onehot_offset)
        # key -> {"rows": [...], "labels": [...], "probe": LinearProbe | None}
        self._registry: dict[tuple[str, int], dict[str, Any]] = {}

    # ------------------------------------------------------------ internals

    def _domain_of(self, rows: Sequence[Sequence[float]]) -> str:
        """Domain name read from the rows' embedded one-hot (dims 12..16).

        Exact one-hot match first (raw domain_matrix rows). Fallback: argmax
        over the four dims — standardized rows carry (x - mean)/std there,
        which is constant per domain and still peaks on the row's own domain
        (1 - m_d)/s_d > 0 while every other dim is -m_j/s_j <= 0 — so train
        and test rows of the same domain land on the same registry key under
        any affine scaling of the features.
        """
        lo = self._onehot_offset
        hi = lo + len(DOMAIN_ONEHOT["admit"])
        if not rows or len(rows[0]) < hi:
            return "unknown"
        probe_vec = [float(rows[0][lo + i]) for i in range(hi - lo)]
        for domain, onehot in DOMAIN_ONEHOT.items():
            if all(abs(a - b) <= ONEHOT_TOL for a, b in zip(probe_vec, onehot)):
                return domain
        names = list(DOMAIN_ONEHOT)  # admit, cpu, disk, network order
        return names[argmax(probe_vec)]

    def _key(self, rows: Sequence[Sequence[float]], candidates: Sequence[str]) -> tuple[str, int]:
        domain = "all" if self.pool_domains else self._domain_of(rows)
        arity = 0 if self.pool_by_domain else len(candidates)
        return (domain, arity)

    @staticmethod
    def _checked_rows(rows: Sequence[Sequence[float]], n_features: int) -> list[list[float]]:
        out = []
        for row in rows:
            if len(row) != n_features:
                raise ValueError(f"row width {len(row)} != {n_features}")
            out.append([float(x) for x in row])
        return out

    # -------------------------------------------------------------- observe

    def observe(self, state_rows: Sequence[Sequence[float]], chosen_top: str,
                domain_candidates: Sequence[str]) -> int:
        """Add one training row per candidate; label 1 = the chosen top.

        ONLINE training law: the new decision block gets ``epochs`` SGD
        passes warm-started from the key's existing weights (fresh
        zero-init probe on the first observe). Deterministic: the sample
        order is the observation order, the weights start at zero, and
        there is no shuffling anywhere. Returns the store size for that
        key.
        """
        if len(state_rows) != len(domain_candidates):
            raise ValueError("state_rows/domain_candidates length mismatch")
        if chosen_top not in domain_candidates:
            raise ValueError("chosen_top must be among domain_candidates")
        rows = self._checked_rows(state_rows, self.n_features)
        key = self._key(rows, domain_candidates)
        entry = self._registry.setdefault(key, {"rows": [], "labels": [], "probe": None})
        new_labels = [1 if cand == chosen_top else 0 for cand in domain_candidates]
        entry["rows"].extend(rows)
        entry["labels"].extend(new_labels)
        if entry["probe"] is None:
            entry["probe"] = LinearProbe(self.n_features, self.classes)
        entry["probe"].train(rows, new_labels, epochs=self.epochs, lr=self.lr)
        return len(entry["rows"])

    # -------------------------------------------------------------- queries

    def ready(self, domain: str | None = None, arity: int | None = None) -> bool:
        """True when a trained probe covers the given key.

        No arguments: True when ANY probe is trained. ``arity=None`` checks
        any option-count signature within ``domain`` (and vice versa).
        """
        for (d, a), entry in sorted(self._registry.items()):
            if entry["probe"] is None:
                continue
            if domain is not None and d != domain:
                continue
            if arity is not None and a != arity:
                continue
            return True
        return False

    def probe(self, domain: str, arity: int) -> LinearProbe | None:
        """The trained probe for one key, or None (honours the pooling laws)."""
        key = ("all" if self.pool_domains else domain,
               0 if self.pool_by_domain else arity)
        entry = self._registry.get(key)
        return entry["probe"] if entry else None

    def score_candidates(self, state_rows: Sequence[Sequence[float]],
                         candidates: Sequence[str]) -> list[float]:
        """Positive-class probability per candidate row (probe order)."""
        if len(state_rows) != len(candidates):
            raise ValueError("state_rows/candidates length mismatch")
        if not candidates:
            raise ValueError("candidates must be non-empty")
        rows = self._checked_rows(state_rows, self.n_features)
        key = self._key(rows, candidates)
        entry = self._registry.get(key)
        if entry is None or entry["probe"] is None:
            raise UntrainedProbeError(
                f"no trained probe for domain={key[0]!r} arity={key[1]}")
        return [entry["probe"].score(row, self.positive_class) for row in rows]

    def predict_ranking(self, state_rows: Sequence[Sequence[float]],
                        candidates: Sequence[str]) -> list[str]:
        """Candidates sorted by positive-class probability, descending.

        Ties keep input order (stable index sort) — deterministic.
        Raises UntrainedProbeError when no probe covers (domain, arity).
        """
        scores = self.score_candidates(state_rows, candidates)
        order = sorted(range(len(candidates)), key=lambda i: (-scores[i], i))
        return [candidates[i] for i in order]
