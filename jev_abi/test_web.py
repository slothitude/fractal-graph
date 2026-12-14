# qa/jev_abi/test_web.py
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "gpt-bridge"))

import jev_abi
from jev_abi.web import WebEnsembleDecider

QUESTIONS = {"go": {"instructions": "go?", "type": "noul"}}


def _fake_ask(prompt, timeout=300, site_name="gpt"):
    return json.dumps({"answers": {"go": {"probabilities":
                                          {"yes": 0.9, "no": 0.1}}}})


def test_web_ensemble_maps_to_abi_shapes():
    d = WebEnsembleDecider(sites=("gpt", "claude"),
                           ask=_fake_ask)
    r = d.decide("state", QUESTIONS)
    a = r.sites["gpt"].answers["go"]
    assert a.type == "noul" and abs(a.p_yes - 0.9) < 1e-9
    assert r.agreement["go"]["verdict"] == "unanimous"
    assert r.agreement["go"]["usable_sites"] == 2


def test_site_error_is_isolated_and_verdict_unknown():
    def _dying_ask(prompt, timeout=300, site_name="gpt"):
        if site_name == "claude":
            raise RuntimeError("dead")
        return json.dumps({"answers": {"go": {"probabilities":
                                              {"yes": 0.9, "no": 0.1}}}})

    d = WebEnsembleDecider(sites=("gpt", "claude"), ask=_dying_ask)
    r = d.decide("state", QUESTIONS)  # must NOT raise
    assert r.sites["claude"].error
    assert r.sites["claude"].answers == {}
    a = r.sites["gpt"].answers["go"]
    assert a.type == "noul" and abs(a.p_yes - 0.9) < 1e-9
    assert r.agreement["go"]["verdict"] == "unknown"
    assert r.agreement["go"]["usable_sites"] == 1
