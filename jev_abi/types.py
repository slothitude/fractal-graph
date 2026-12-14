# qa/jev_abi/types.py
"""Neutral types + question validation for the JEV decision ABI."""
from __future__ import annotations

from dataclasses import dataclass, field

TYPES = ("noul", "choice", "score")


class ABIError(RuntimeError):
    """The decision request itself is malformed — fail loudly."""


def validate_questions(questions) -> None:
    if not isinstance(questions, dict) or not questions:
        raise ABIError("questions must be a non-empty {id: {...}} dict")
    for qid, q in questions.items():
        if not isinstance(q, dict) or q.get("type") not in TYPES:
            raise ABIError("question %r needs type in %s" % (qid, list(TYPES)))
        if q["type"] == "noul":
            continue
        crit = q.get("criteria")
        if (not isinstance(crit, list) or len(crit) < 2
                or not all(isinstance(c, str) and c.strip() for c in crit)):
            raise ABIError("question %r (%s) needs criteria: >=2 named strings"
                           % (qid, q["type"]))
        if q["type"] == "score" and len(crit) > 10:
            raise ABIError("question %r: score supports 2-10 levels" % qid)
        lowers = [c.strip().lower() for c in crit]
        if len(set(lowers)) != len(lowers):
            raise ABIError("question %r: criteria names must be unique" % qid)


@dataclass
class Answer:
    question_id: str
    type: str
    probabilities: dict
    confidence: float = 0.0
    p_yes: float | None = None      # noul
    answer: str | None = None       # choice/score top pick
    score: float | None = None      # score: 1-based probability-weighted mean level
    legend: list = field(default_factory=list)


@dataclass
class SiteAnswers:
    site: str
    answers: dict                   # qid -> Answer
    error: str | None = None        # set when the site failed outright


@dataclass
class DecisionResult:
    decision_id: str
    question_types: dict            # qid -> type
    sites: dict                     # site -> SiteAnswers
    state_version: int | None = None
    agreement: dict = field(default_factory=dict)  # qid -> verdict dict
