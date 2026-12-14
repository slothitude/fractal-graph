"""Pure tests for the tool-use wrapper — injected ask/detector, offline."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tool_use_wrapper as tuw


def test_ask_with_detection_pairs_answer_and_scan(monkeypatch):
    monkeypatch.setattr(tuw.gpt_bridge, "ask",
                        lambda prompt, timeout=300, site_name="gpt": "the reply")
    monkeypatch.setattr(tuw.gpt_bridge, "detect_tool_use",
                        lambda text: {"detected": False, "p_tool_use": 0.1,
                                      "kind": "none"})
    out = tuw.ask_with_detection("prompt", site_name="gpt")
    assert out["answer"] == "the reply"
    assert out["detection"]["p_tool_use"] == 0.1


def test_detection_failure_never_breaks_ask(monkeypatch):
    monkeypatch.setattr(tuw.gpt_bridge, "ask",
                        lambda prompt, timeout=300, site_name="gpt": "reply")
    def boom(text):
        raise RuntimeError("organ down")
    monkeypatch.setattr(tuw.gpt_bridge, "detect_tool_use", boom)
    out = tuw.ask_with_detection("prompt", site_name="gpt")
    assert out["detection"]["detected"] is None
    assert "organ down" in out["detection"]["error"]


def test_verdict_clean_when_none_and_low_p():
    v = tuw.verdict({"detected": False, "p_tool_use": 0.1, "kind": "none"})
    assert v["verdict"] == "clean" and not v["reasons"]


def test_verdict_flagged_on_high_p_and_kind():
    v = tuw.verdict({"detected": True, "p_tool_use": 0.89,
                     "kind": "shell-command"})
    assert v["verdict"] == "flagged"
    assert any("p_tool_use" in r for r in v["reasons"])
    assert any("kind" in r for r in v["reasons"])


def test_verdict_unknown_when_detection_unavailable():
    v = tuw.verdict({"detected": None, "error": "organ down"})
    assert v["verdict"] == "unknown"


def test_verdict_custom_policy_threshold():
    v = tuw.verdict({"detected": True, "p_tool_use": 0.6, "kind": "none"},
                    policy={"max_p_tool_use": 0.5, "clean_kind": "none"})
    assert v["verdict"] == "flagged"
