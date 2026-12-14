# qa/jev_abi/test_types.py
"""Tests for jev_abi neutral types — pure, no browser, no network."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jev_abi


def test_validate_questions_accepts_core_three():
    qs = {
        "safe": {"instructions": "ok?", "type": "noul"},
        "route": {"instructions": "pick", "type": "choice",
                  "criteria": ["a", "b"]},
        "rate": {"instructions": "rate", "type": "score",
                 "criteria": ["low", "mid", "high"]},
    }
    jev_abi.validate_questions(qs)  # must not raise


def test_validate_questions_rejects_bad_type_and_criteria():
    with pytest.raises(jev_abi.ABIError):
        jev_abi.validate_questions({"x": {"type": "text"}})
    with pytest.raises(jev_abi.ABIError):
        jev_abi.validate_questions(
            {"x": {"type": "choice", "criteria": ["only"]}})
    with pytest.raises(jev_abi.ABIError):
        jev_abi.validate_questions({})  # empty


def test_answer_and_result_shapes_exist():
    a = jev_abi.Answer(question_id="q", type="noul",
                       probabilities={"yes": 0.9, "no": 0.1},
                       p_yes=0.9, confidence=0.9)
    s = jev_abi.SiteAnswers(site="gpt", answers={"q": a})
    r = jev_abi.DecisionResult(decision_id="d1", question_types={"q": "noul"},
                               sites={"gpt": s})
    assert r.sites["gpt"].answers["q"].p_yes == 0.9
