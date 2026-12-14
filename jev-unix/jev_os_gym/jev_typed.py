#!/usr/bin/env python3
"""Typed decision controller for the JEV-OS Gym, driving the d1-2B systemone endpoint.

d1 is a non-generative typed decision model: a POST to ``{base}/v1/systemone``
carries a compact state string plus choice questions whose per-task
probabilities are converted into rankings. Small decisions keep the original
single combined call (one question per non-empty domain); large ones split into
per-domain calls capped at MAX_ASK candidates so the request fits the live
server's 512-token physical batch (unscored/unasked candidates are appended
deterministically). ``chat/completions`` is deliberately not used (d1 answers
it with 501).

Every decision records its organ provenance (``FALLBACK_REASONS``): which
organ answered (d1-2B or the cold heuristic fallback), why a fallback
happened, the top candidate probability and the call latency — exposed as
``last_organ_status`` per choose() and the episode ``census_snapshot()``.

Example:
  python jev_os_gym.py --controller jev_typed --episodes 1
  python jev_os_gym.py --controller jev_typed --use-features --episodes 1  # feature-rich per-domain states
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

import features
from jev_os_gym import DecisionController, HeuristicJEVController, PersistentLedger

Poster = Callable[[str, dict[str, Any]], dict[str, Any]]

DOMAIN_VIEWS: tuple[tuple[str, str], ...] = (
    ("admit", "ready"), ("cpu", "runnable"),
    ("disk", "disk_wait"), ("network", "network_wait"),
)
STATE_MAX_CHARS = 1200
HISTORY_TAIL = 8

# The live systemone build requires per-question "instructions" (HTTP 400
# otherwise; cf. decision-harness/drive_d1.py). One fixed, deterministic
# instruction per decision domain.
DOMAIN_INSTRUCTIONS: dict[str, str] = {
    "admit": "Which waiting task should be admitted into memory first?",
    "cpu": "Which runnable task should the CPU run first?",
    "disk": "Which disk-waiting task should be served first?",
    "network": "Which network-waiting task should be served first?",
}

# The live d1 server runs a 512-token physical batch: a combined 4-domain call
# with ~20+ candidates is rejected with HTTP 500. Small decisions keep the
# original single combined call; larger ones split into one call per domain,
# asking at most MAX_ASK candidates (snapshot canonical order) and degrading
# once to DEGRADE_ASK before falling back for that domain. Candidates beyond
# the ask are appended after d1's ranked subset, deterministically.
MAX_ASK = 12
DEGRADE_ASK = 6

# Organ provenance (SPEC-32 evidence fix). Every decision the typed controller
# makes carries an organ-status block on the ledger record — success AND
# fallback — so a fallback trajectory can never again be read as live-d1
# evidence. Block shape (additive; old ledgers without it still parse):
#   {"organ": "d1-2B" | "fallback",
#    "fallback_reason": null | "timeout" | "http-error" | "bad-answer" | "filtered",
#    "p": <top candidate p_yes or null>, "latency_ms": <int or null>}
FALLBACK_REASONS: tuple[str, ...] = ("timeout", "http-error", "bad-answer", "filtered")


def transport_reason(exc: BaseException) -> str:
    """Classify a failed POST for the organ-status block.

    urllib raises TimeoutError (socket.timeout on 3.10+) when the timeout is
    exceeded — including wrapped as URLError.reason during connect — and
    HTTPError/URLError for endpoint-level failures. Both are transport events:
    the reply never became a usable answer."""
    reason = getattr(exc, "reason", None)
    if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
        return "timeout"
    return "http-error"

# Feature-mode state budget (aliasing fix). The live systemone server rejects
# any request over a 512-token physical batch. The numeric digest lines
# tokenize far denser than the flat JSON dump (measured live: a 958-char
# digest + 12 criteria = 689 tokens; ~0.42 tokens/char), so the feature path
# fits the digest to a token-safe char budget before POSTing: whole lines are
# dropped from the LEAST-urgent tail (features.state_digest's own law) and a
# final hard clamp remains. 500 chars ~= 210 state tokens + 12 criteria
# (~252) + template overhead (~35) stays under the batch with margin.
FEATURE_STATE_MAX_CHARS = 500


def fit_state_budget(text: str, budget: int = FEATURE_STATE_MAX_CHARS) -> str:
    """Fit a digest to the live server's token budget without breaking its law."""
    if len(text) <= budget:
        return text
    lines = text.split("\n")
    body = lines[1:]
    while body:
        fitted = lines[0] + "\n" + "\n".join(body)
        if len(fitted) <= budget:
            return fitted
        body.pop()
    return text[:budget]


class JevTypedController(DecisionController):
    """Rank simulator actions through the d1-2B typed-decision endpoint."""

    name = "jev_typed"

    def __init__(self, base_url: str = "http://192.168.0.33:8180", model: str = "d1-2B",
                 timeout: float = 60.0, ledger: PersistentLedger | None = None,
                 poster: Poster | None = None, seed: int | None = None,
                 log_full: bool = False, full_log_path: str | Path | None = None,
                 use_features: bool = False) -> None:
        # poster: injectable callable (url, payload_dict) -> parsed dict.
        # Tests inject a fake; the live default is _post (urllib JSON POST).
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.poster = poster
        self.seed = seed
        # Flagship state capture (STEP 1): when log_full is True, every choose()
        # call appends one (seed, tick, domain_ranks, state_text) record to
        # full_log_path so an embeddings organ can be trained on
        # state -> per-candidate probabilities tuples.
        self.log_full = log_full
        self.full_log_path = Path(full_log_path) if full_log_path is not None else None
        # Aliasing-fix experiment (features.py wire point): when use_features is
        # True every domain POST carries features.state_digest(snapshot, view) —
        # the slack-first, decision-relevant per-domain state — instead of the
        # flat _compact_state dump. Default False keeps the flat collected
        # state_text byte-comparable with the flagship_v01 records.
        self.use_features = bool(use_features)
        self.fallback = HeuristicJEVController(ledger=ledger, warm=False)
        self.calls = 0
        self.errors = 0
        # Organ provenance: the per-domain status blocks of the most recent
        # choose() (read by the simulator for the ledger's decision records)
        # and the episode census that decides live-vs-fallback.
        self.last_organ_status: dict[str, dict[str, Any]] = {}
        self.census = {"d1_answered": 0, "fallback": 0, "fallback_by_reason": {}}
        self.post_calls = 0
        self.degrade_retries = 0

    def census_snapshot(self) -> dict[str, Any]:
        """The fallback census: domain decisions answered by d1 vs fell back.

        THE number that decides if an episode run is live d1 behaviour —
        consumed verbatim by the result rows' ``organ_census`` block."""
        answered = self.census["d1_answered"]
        fallback = self.census["fallback"]
        return {
            "d1_answered": answered,
            "fallback": fallback,
            "fallback_by_reason": dict(sorted(self.census["fallback_by_reason"].items())),
            "total_decisions": answered + fallback,
            "d1_post_calls": self.post_calls,
            "degrade_retries": self.degrade_retries,
        }

    def _note_domain(self, domain: str, answered: bool, reason: str | None,
                     probs: dict[str, float], latency_ms: int) -> None:
        """Finalise one domain's organ-status block and census counter."""
        if answered:
            self.census["d1_answered"] += 1
            self.last_organ_status[domain] = {
                "organ": self.model, "fallback_reason": None,
                "p": max(probs.values()), "latency_ms": latency_ms}
        else:
            self.census["fallback"] += 1
            reason = reason if reason in FALLBACK_REASONS else "bad-answer"
            self.census["fallback_by_reason"][reason] = (
                self.census["fallback_by_reason"].get(reason, 0) + 1)
            self.last_organ_status[domain] = {
                "organ": "fallback", "fallback_reason": reason,
                "p": None, "latency_ms": latency_ms}

    @staticmethod
    def _task_description(t: dict[str, Any], now: int) -> str:
        return (f"{t['kind']}, cpu_left {t['cpu_left']}, waited {t['age']} ticks, "
                f"deadline in {t['deadline'] - now}")

    @staticmethod
    def _compact_state(s: dict[str, Any]) -> str:
        tail = []
        for entry in s.get("recent_history", [])[-HISTORY_TAIL:]:
            tail.append({k: entry[k] for k in list(entry)[:4]})
        compact = {
            "tick": s["tick"],
            "resources": s["resources"],
            "counts": {key: len(s.get(key, [])) for _, key in DOMAIN_VIEWS},
            "recent_history": tail,
        }
        text = json.dumps(compact, separators=(",", ":"))
        if len(text) > STATE_MAX_CHARS:
            text = text[:STATE_MAX_CHARS]
        return text

    def _post(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def _send(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.post_calls += 1
        if self.poster is not None:
            return self.poster(url, payload)
        return self._post(url, payload)

    @staticmethod
    def _view_record(t: dict[str, Any]) -> dict[str, Any]:
        """Raw candidate task-view fields a ranking policy needs (flagship P1)."""
        return {"id": t.get("id"), "kind": t.get("kind"), "priority": t.get("priority"),
                "release": t.get("release"), "cpu_left": t.get("cpu_left"),
                "deadline": t.get("deadline"), "age": t.get("age")}

    def _append_full_record(self, record: dict[str, Any]) -> None:
        path = self.full_log_path
        if path is None:
            return
        if str(path.parent):
            path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")

    @staticmethod
    def _truncate_question(question: dict[str, Any], n: int) -> dict[str, Any]:
        keys = list(question["criteria"])[:n]
        return dict(question, criteria={k: question["criteria"][k] for k in keys})

    def _ranking_from_probs(self, items: list[dict[str, Any]], asked: list[str],
                            probs: dict[str, float]) -> list[str]:
        """d1-ranked subset first, then unscored asked IDs (sorted), then the
        never-asked tail in snapshot canonical order."""
        present = sorted((c for c in asked if c in probs), key=lambda c: (-probs[c], c))
        missing = sorted(c for c in asked if c not in probs)
        asked_set = set(asked)
        tail = [t["id"] for t in items if t["id"] not in asked_set]
        return present + missing + tail

    def _attempt(self, url: str, state_text: str, question_set: dict[str, dict[str, Any]],
                 ) -> tuple[Any, dict[str, list[str]], str | None] | tuple[None, None, str | None]:
        """POST one question set, degrading once to DEGRADE_ASK candidates per
        question on failure (the live server's 512-token batch). Returns
        (reply, asked-by-question-id, transport-reason); reason is None on
        success, else the classified reason of the FINAL failed attempt."""
        reason: str | None = None
        for ask_n in (None, DEGRADE_ASK):
            if ask_n is None:
                qs = question_set
            else:
                qs = {d: (self._truncate_question(q, ask_n)
                          if len(q["criteria"]) > ask_n else q)
                      for d, q in question_set.items()}
            try:
                result = self._send(url, {"model": self.model, "state": state_text,
                                          "questions": qs})
                return result, {d: list(q["criteria"]) for d, q in qs.items()}, None
            except Exception as exc:
                reason = transport_reason(exc)
                if ask_n is not None:
                    self.degrade_retries += 1
                continue
        return None, None, reason

    def choose(self, s: dict[str, Any]) -> dict[str, list[str]]:
        now = s["tick"]
        ranked: dict[str, list[str]] = {domain: [] for domain, _ in DOMAIN_VIEWS}
        domains: dict[str, list[dict[str, Any]]] = {}
        for domain, key in DOMAIN_VIEWS:
            items = list(s.get(key, []))
            if items:
                domains[domain] = items
        if not domains:
            # d1 rejects empty question sets: nothing to decide, no call.
            return ranked
        questions: dict[str, dict[str, Any]] = {}
        views_by_domain: dict[str, list[dict[str, Any]]] = {}
        asked_by_domain: dict[str, list[str]] = {}
        for domain, items in domains.items():
            views_by_domain[domain] = items
            asked_by_domain[domain] = [t["id"] for t in items[:MAX_ASK]]
            questions[domain] = {
                "id": domain,
                "instructions": DOMAIN_INSTRUCTIONS.get(domain, "Rank the supplied tasks."),
                "type": "choice",
                "criteria": {t["id"]: self._task_description(t, now) for t in items[:MAX_ASK]},
            }
        # Aliasing fix (features.py wire point): feature mode builds one
        # decision-relevant digest per non-empty domain (state_digest takes the
        # snapshot VIEW key: ready/runnable/disk_wait/network_wait); flat mode
        # keeps the original shared compact string untouched.
        state_by_domain: dict[str, str] = {}
        if self.use_features:
            state_by_domain = {
                domain: fit_state_budget(features.state_digest(s, view_key))
                for domain, view_key in DOMAIN_VIEWS if domain in domains
            }
            # Pooled top-level text for the log record only (per-domain states
            # cannot share one POST); held under the same state budget.
            state_text = "\n".join(state_by_domain[d] for d in domains)[:STATE_MAX_CHARS]
        else:
            state_text = self._compact_state(s)
        url = f"{self.base_url}/v1/systemone"
        probs_by_domain: dict[str, dict[str, float]] = {}
        fallback_by_domain: dict[str, bool] = {}
        self.last_organ_status = {}

        def probabilities_from(answer: Any, asked: list[str]) -> dict[str, float]:
            if not isinstance(answer, dict):
                raise ValueError("systemone reply is not an object")
            probs = answer.get("probabilities")
            if not isinstance(probs, dict):
                raise ValueError("systemone reply missing probabilities")
            return {c: float(probs[c]) for c in asked if c in probs}

        def settle(domain: str, answered: bool, reason: str | None,
                   latency_ms: int) -> None:
            """Finalise one domain: apply the filtered rule, then record the
            organ-status block + census counter (success AND fallback)."""
            if answered and not probs_by_domain.get(domain):
                # Gym safety shape: the reply's candidate IDs are filtered to
                # the asked set, so an answer naming zero askable candidates is
                # not an answer. Fail closed to the heuristic, visibly.
                answered = False
                reason = "filtered"
                probs_by_domain[domain] = {}
                fallback_by_domain[domain] = True
                self.errors += 1
            self._note_domain(domain, answered, reason,
                               probs_by_domain.get(domain, {}), latency_ms)

        total_ask = sum(len(a) for a in asked_by_domain.values())
        # calls counts decision cycles that attempted a d1 request (the
        # original pre-split semantics); errors counts fallback events.
        # The degrade-retry inside _attempt is visible via census.degrade_retries.
        self.calls += 1
        # Per-domain feature states cannot share one combined POST, so
        # use_features forces the per-domain split even for small decisions;
        # the flat protocol is byte-identical when use_features is False.
        if total_ask <= MAX_ASK and not self.use_features:
            # Small decision: the original protocol, one combined call.
            started = time.perf_counter()
            result, asked, transport = self._attempt(url, state_text, questions)
            latency_ms = int((time.perf_counter() - started) * 1000)
            if result is None:
                self.errors += 1
                for domain in domains:
                    fallback_by_domain[domain] = True
                    probs_by_domain[domain] = {}
                    settle(domain, False, transport, latency_ms)
            else:
                try:
                    if not isinstance(result, dict):
                        raise ValueError("systemone reply is not an object")
                    answers = result.get("answers")
                    if not isinstance(answers, dict) or not answers:
                        raise ValueError("systemone reply missing answers")
                    for domain in domains:
                        probs_by_domain[domain] = probabilities_from(
                            answers.get(domain), asked[domain])
                        fallback_by_domain[domain] = False
                    asked_by_domain.update(asked)
                except Exception:
                    self.errors += 1
                    for domain in domains:
                        fallback_by_domain[domain] = True
                        probs_by_domain[domain] = {}
                for domain in domains:
                    settle(domain, not fallback_by_domain.get(domain),
                           None if not fallback_by_domain.get(domain) else "bad-answer",
                           latency_ms)
        else:
            # Large decision (or per-domain feature states): one call per
            # domain, <= MAX_ASK candidates each; a domain that still fails
            # falls back for that domain only.
            for domain, question in questions.items():
                started = time.perf_counter()
                result, asked, transport = self._attempt(
                    url, state_by_domain.get(domain, state_text), {domain: question})
                latency_ms = int((time.perf_counter() - started) * 1000)
                if result is None:
                    self.errors += 1
                    fallback_by_domain[domain] = True
                    probs_by_domain[domain] = {}
                    settle(domain, False, transport, latency_ms)
                    continue
                try:
                    answers = result.get("answers") if isinstance(result, dict) else None
                    probs_by_domain[domain] = probabilities_from(
                        (answers or {}).get(domain), asked[domain])
                    fallback_by_domain[domain] = False
                    asked_by_domain[domain] = asked[domain]
                except Exception:
                    self.errors += 1
                    fallback_by_domain[domain] = True
                    probs_by_domain[domain] = {}
                    settle(domain, False, "bad-answer", latency_ms)
                    continue
                settle(domain, True, None, latency_ms)

        fallback_cache: dict[str, list[str]] | None = None
        for domain, items in domains.items():
            if fallback_by_domain.get(domain):
                if fallback_cache is None:
                    fallback_cache = self.fallback.choose(s)
                ranked[domain] = fallback_cache[domain]
            else:
                ranked[domain] = self._ranking_from_probs(
                    items, asked_by_domain[domain], probs_by_domain.get(domain, {}))
        if self.log_full:
            self._append_full_record({
                "seed": self.seed,
                "tick": s["tick"],
                "fallback": any(fallback_by_domain.values()),
                # Organ provenance (additive): one block per domain decision,
                # success AND fallback — see FALLBACK_REASONS.
                "organ_status": dict(self.last_organ_status),
                "domain_ranks": {
                    domain: {
                        "candidates": [t["id"] for t in views],
                        "asked": asked_by_domain.get(domain, []),
                        "probabilities": probs_by_domain.get(domain, {}),
                        "top": ranked.get(domain, [None])[0] if ranked.get(domain) else None,
                        "fallback": fallback_by_domain.get(domain, False),
                        "views": [self._view_record(t) for t in views],
                        # Feature mode: the decision-relevant digest this
                        # domain's POST actually carried (flat records stay
                        # without it, byte-comparable with the flagship).
                        **({"state_text": state_by_domain[domain]}
                           if self.use_features else {}),
                    }
                    for domain, views in views_by_domain.items()
                },
                "state_text": state_text,
            })
        return ranked
