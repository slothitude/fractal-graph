# qa/jev_abi/test_decider.py
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jev_abi.decider import FakeDecider

QUESTIONS = {
    "go": {"instructions": "go?", "type": "noul"},
    "pick": {"instructions": "pick", "type": "choice",
             "criteria": ["a", "b", "c"]},
    "rate": {"instructions": "rate", "type": "score",
             "criteria": ["low", "mid", "high"]},
}


def _script(state, questions):
    return {
        "fake1": {"go": {"probabilities": {"yes": 0.9, "no": 0.1}},
                  "pick": {"probabilities": {"a": 0.6, "b": 0.3, "c": 0.1}},
                  "rate": {"probabilities": {"low": 0.2, "mid": 0.5,
                                             "high": 0.3}}},
        "fake2": {"go": {"probabilities": {"yes": 0.8, "no": 0.2}},
                  "pick": {"probabilities": {"a": 0.5, "b": 0.4, "c": 0.1}},
                  "rate": {"probabilities": {"low": 0.2, "mid": 0.5,
                                             "high": 0.3}}},
        "fake3": {"go": {"probabilities": {"yes": 0.1, "no": 0.9}},
                  "pick": {"probabilities": {"a": 0.1, "b": 0.8, "c": 0.1}},
                  "rate": {"probabilities": {"low": 0.9, "mid": 0.1,
                                             "high": 0.0}}},
    }


def test_fake_decider_normalizes_all_types():
    d = FakeDecider(_script)
    r = d.decide("state", QUESTIONS)
    a = r.sites["fake1"].answers
    assert abs(a["go"].p_yes - 0.9) < 1e-9
    assert a["pick"].answer == "a" and a["pick"].confidence == 0.6
    assert abs(a["rate"].score - (0.2 * 1 + 0.5 * 2 + 0.3 * 3)) < 1e-9
    assert a["rate"].legend == ["low", "mid", "high"]


def test_fake_decider_agreement_split():
    r = FakeDecider(_script).decide("state", QUESTIONS)
    assert r.agreement["go"]["verdict"] == "split"  # fake3 says no
    assert r.agreement["go"]["p_min"] == 0.1 and r.agreement["go"]["p_max"] == 0.9
