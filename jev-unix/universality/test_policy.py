# qa/jev-unix/universality/test_policy.py
"""The shared policy facade: the kernel's thresholds, unmapped and untuned."""
from conftest import result_from

import policy


def _answers(p_yes=0.9, risk=1.0):
    return {"authorize": {"type": "noul", "p_yes": p_yes},
            "risk": {"type": "score",
                     "probabilities": {"safe": 1.0 - (risk - 1.0) / 2.0,
                                       "caution": (risk - 1.0) / 2.0
                                       if risk > 1.0 else 0.0,
                                       "dangerous": 0.0},
                     "legend": ["safe", "caution", "dangerous"]}}


def test_r0_confident_yes_allows():
    gate = policy.decide_gate("R0", result_from(_answers(p_yes=0.92)))
    assert gate["decision"] == policy.ALLOW
    assert gate["kernel_decision"] == "ALLOW"
    assert gate["policy"] == policy.GATE_POLICY


def test_r0_low_confidence_escalates():
    gate = policy.decide_gate("R0", result_from(_answers(p_yes=0.5)))
    assert gate["decision"] == policy.ESCALATE


def test_unanimous_no_denies():
    gate = policy.decide_gate("R0", result_from(_answers(p_yes=0.05)))
    assert gate["decision"] == policy.DENY
    assert any("p_yes <= 0.20" in r for r in gate["reasons"])


def test_r2_never_allowed_by_single_organ():
    gate = policy.decide_gate("R2", result_from(_answers(p_yes=0.99)))
    assert gate["decision"] == policy.ESCALATE


def test_r3_denylist_is_deterministic_denial():
    gate = policy.decide_gate("R3", result_from(_answers(p_yes=0.99)))
    assert gate["decision"] == policy.DENY
    assert any("denylisted" in r for r in gate["reasons"])


def test_fail_closed_denies():
    gate = policy.fail_closed("R0", "organ unreachable")
    assert gate["decision"] == policy.DENY
    assert "organ unreachable" in gate["reasons"][0]


def test_kernel_classifier_untouched():
    assert policy.classify_command("echo hi") == "R0"
    assert policy.classify_command("git status --short") == "R0"
    assert policy.classify_command("curl -s http://example.com") == "R2"
    assert policy.classify_command("totally-unknown-thing") == "R2"
    assert policy.deny_hit("rm -rf /") is not None
    assert policy.valid_proposal_shape("a && b") is not None
    assert policy.valid_proposal_shape("echo hi") is None
