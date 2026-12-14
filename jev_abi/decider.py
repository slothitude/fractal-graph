# qa/jev_abi/decider.py
"""Decider protocol + FakeDecider. WebEnsembleDecider lives in web.py so the
core ABI never imports gpt-bridge."""
from __future__ import annotations

from typing import Protocol

from jev_abi.types import Answer, DecisionResult, SiteAnswers, validate_questions


class Decider(Protocol):
    """Anything that can answer typed questions for a state."""

    def decide(self, state: str, questions: dict,
               timeout_s: int = 300) -> DecisionResult: ...


class FakeDecider:
    """Scripted decider for tests: script(state, questions) ->
    {site: {qid: {"probabilities": {...}}}}. Normalizes exactly like the
    web path so tests exercise real answer shapes."""

    def __init__(self, script, sites=("fake1", "fake2", "fake3"),
                 state_version=0):
        self.script = script
        self.sites = sites
        self.state_version = state_version
        self._counter = 0

    def decide(self, state, questions, timeout_s=300):
        validate_questions(questions)
        self._counter += 1
        raw = self.script(state, questions)
        sites = {}
        for site in self.sites:
            per = raw.get(site)
            if per is None:
                sites[site] = SiteAnswers(site=site, answers={},
                                          error="scripted site failure")
                continue
            answers = {qid: _normalize(qid, questions[qid], item)
                       for qid, item in per.items()}
            sites[site] = SiteAnswers(site=site, answers=answers)
        from jev_abi.agreement import compute_agreement
        result = DecisionResult(decision_id="d_%06d" % self._counter,
                                question_types={q: q_["type"] for q, q_ in
                                                questions.items()},
                                sites=sites,
                                state_version=self.state_version)
        result.agreement = compute_agreement(result)
        return result


def _normalize(qid, question, item):
    probs = {k: min(1.0, max(0.0, float(v)))
             for k, v in item["probabilities"].items()}
    total = sum(probs.values()) or 1.0
    probs = {k: v / total for k, v in probs.items()}
    top = max(probs, key=probs.get)
    qtype = question["type"]
    if qtype == "noul":
        p_yes = probs.get("yes", 0.0)
        return Answer(question_id=qid, type="noul", probabilities=probs,
                      p_yes=p_yes, confidence=max(p_yes, 1 - p_yes))
    if qtype == "choice":
        return Answer(question_id=qid, type="choice", probabilities=probs,
                      answer=top, confidence=probs[top])
    criteria = [c.strip() for c in question["criteria"]]
    lower = {k.strip().lower(): v for k, v in probs.items()}
    median = sum(lower.get(c.lower(), 0.0) * i for i, c in enumerate(criteria, 1))
    return Answer(question_id=qid, type="score", probabilities=probs,
                  answer=top, score=median, confidence=probs[top],
                  legend=list(question["criteria"]))
