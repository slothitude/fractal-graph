# qa/jev_abi/web.py
"""Adapter: the gpt-bridge web ensemble as a Decider. The only place the
ABI touches gpt-bridge."""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BRIDGE = os.path.join(os.path.dirname(_HERE), "gpt-bridge")
if _BRIDGE not in sys.path:
    sys.path.insert(0, _BRIDGE)

import system_one  # noqa: E402  (gpt-bridge)

from jev_abi.agreement import compute_agreement  # noqa: E402
from jev_abi.types import (  # noqa: E402
    Answer, DecisionResult, SiteAnswers, validate_questions)


def _to_answer(qid, qtype, item):
    probs = item.get("probabilities", {})
    confidence = item.get("confidence")
    base = dict(probabilities=probs,
                confidence=float(confidence) if confidence is not None
                else 0.0)
    if qtype == "noul":
        return Answer(question_id=qid, type="noul", p_yes=item.get("p_yes"),
                      **base)
    if qtype == "choice":
        return Answer(question_id=qid, type="choice",
                      answer=item.get("answer"), **base)
    return Answer(question_id=qid, type="score", answer=item.get("answer"),
                  score=item.get("score"), legend=item.get("legend") or [],
                  **base)


class WebEnsembleDecider:
    def __init__(self, sites=("gpt", "claude", "deepseek"), ask=None,
                 state_version=0):
        self.sites = sites
        self.ask = ask  # injectable: tests pass a fake, live runs leave None
        self.state_version = state_version
        self._counter = 0

    def decide(self, state, questions, timeout_s=300):
        validate_questions(questions)
        self._counter += 1
        # decide_all for every site count: per-site error isolation is the
        # single choke point (a dead site lands in SiteAnswers.error, never
        # crashes the ensemble).
        out = system_one.decide_all(state, questions, timeout_s,
                                    sites=self.sites, ask=self.ask)
        sites = {}
        for site, res in out["sites"].items():
            if "error" in res:
                sites[site] = SiteAnswers(site=site, answers={},
                                          error=res["error"])
                continue
            answers = {qid: _to_answer(qid, questions[qid]["type"], item)
                       for qid, item in res["answers"].items()}
            sites[site] = SiteAnswers(site=site, answers=answers)
        result = DecisionResult(
            decision_id="d_%06d" % self._counter,
            question_types={q: q_["type"] for q, q_ in questions.items()},
            sites=sites,
            state_version=self.state_version)
        result.agreement = compute_agreement(result)
        return result
