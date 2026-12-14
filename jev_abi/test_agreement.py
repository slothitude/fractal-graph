# qa/jev_abi/test_agreement.py
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jev_abi.agreement import compute_agreement
from jev_abi.types import Answer, DecisionResult, SiteAnswers


def _noul(p):
    return Answer(question_id="q", type="noul",
                  probabilities={"yes": p, "no": 1 - p},
                  p_yes=p, confidence=max(p, 1 - p))


def _result(per_site):
    sites = {}
    for site, p in per_site.items():
        if p is None:
            sites[site] = SiteAnswers(site=site, answers={},
                                      error="boom")
        else:
            sites[site] = SiteAnswers(
                site=site, answers={"q": _noul(p)})
    return DecisionResult(decision_id="d", question_types={"q": "noul"},
                          sites=sites)


def test_unanimous_with_spread():
    ag = compute_agreement(_result({"gpt": 0.9, "claude": 0.95,
                                    "deepseek": 0.85}))["q"]
    assert ag["verdict"] == "unanimous"
    assert ag["p_min"] == 0.85 and ag["p_max"] == 0.95
    assert abs(ag["spread"] - 0.1) < 1e-9
    assert ag["usable_sites"] == 3


def test_split_verdict():
    ag = compute_agreement(_result({"gpt": 0.9, "claude": 0.1,
                                    "deepseek": 0.9}))["q"]
    assert ag["verdict"] == "split"


def test_error_site_never_votes_and_two_sites_rule():
    ag = compute_agreement(
        _result({"gpt": 0.7, "claude": None, "deepseek": 0.6}))["q"]
    assert ag["usable_sites"] == 2
    assert "claude" not in ag["picks"]
    assert ag["verdict"] == "unanimous"  # 2 sites, same side of 0.5


def test_single_site_is_unknown():
    ag = compute_agreement(_result({"gpt": 0.9, "claude": None,
                                    "deepseek": None}))["q"]
    assert ag["verdict"] == "unknown"
