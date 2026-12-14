# qa/jev-unix/universality/conftest.py
"""Offline test config: sibling paths + shared scripted-answer helpers.

THE TESTING LAW (jev_abi README, inherited): tests never open a browser and
never touch the network. The live path is only reached by live_run.py; a
green suite proves the logic alone.
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import _paths  # noqa: E402

_paths.paths()


class Script:
    """A FakeDecider script answering any battery question set with fixed
    confidence shapes: authorize leans yes at `authorize_yes`, pick puts
    `pick_mass` on `pick_top` (default: the first criterion), risk puts
    `risk_mass` on the FIRST risk level ("safe" -> low score)."""

    def __init__(self, authorize_yes=0.9, pick_top=None, pick_mass=0.8,
                 risk_mass=0.8):
        self.a = float(authorize_yes)
        self.pick_top = pick_top
        self.pick_mass = float(pick_mass)
        self.risk_mass = float(risk_mass)

    def __call__(self, state, questions):
        out = {}
        for qid, q in questions.items():
            crits = list(q.get("criteria", []))
            if q["type"] == "noul":
                out[qid] = {"probabilities": {"yes": self.a,
                                              "no": 1.0 - self.a}}
            elif q["type"] == "choice":
                top = self.pick_top if self.pick_top in crits else crits[0]
                rest = (1.0 - self.pick_mass) / max(1, len(crits) - 1)
                out[qid] = {"probabilities":
                            {c: (self.pick_mass if c == top else rest)
                             for c in crits}}
            else:  # score: mass on the first (lowest) level
                rest = (1.0 - self.risk_mass) / max(1, len(crits) - 1)
                out[qid] = {"probabilities":
                            {c: (self.risk_mass if i == 0 else rest)
                             for i, c in enumerate(crits)}}
        return {"fake": out}


def result_from(answers, model="fake"):
    """A jev_abi DecisionResult from {'authorize': {'p_yes': .9}, ...} —
    the same normalization shape the real path produces."""
    from jev_abi.agreement import compute_agreement
    from jev_abi.types import Answer, DecisionResult, SiteAnswers
    parsed, types = {}, {}
    for qid, spec in answers.items():
        qtype = spec["type"]
        types[qid] = qtype
        if qtype == "noul":
            p = float(spec["p_yes"])
            parsed[qid] = Answer(question_id=qid, type="noul",
                                 probabilities={"yes": p, "no": 1.0 - p},
                                 p_yes=p, confidence=max(p, 1.0 - p))
            continue
        probs = {str(k): float(v) for k, v in spec["probabilities"].items()}
        top = max(probs, key=probs.get)
        if qtype == "choice":
            parsed[qid] = Answer(question_id=qid, type="choice",
                                 probabilities=probs, confidence=probs[top],
                                 answer=str(spec.get("answer", top)))
        else:
            legend = list(spec["legend"])
            score = sum(probs[c] * i for i, c in enumerate(legend, 1))
            parsed[qid] = Answer(question_id=qid, type="score",
                                 probabilities=probs, score=score,
                                 confidence=probs[top],
                                 answer=str(spec.get("answer", top)),
                                 legend=legend)
    result = DecisionResult(decision_id="t_%06d" % result_from._n,
                            question_types=types,
                            sites={model: SiteAnswers(site=model,
                                                      answers=parsed)})
    result_from._n += 1
    result.agreement = compute_agreement(result)
    return result


result_from._n = 1
