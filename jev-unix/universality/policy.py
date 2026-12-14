# qa/jev-unix/universality/policy.py
"""policy.py — THE one shared gate policy for every universality row
(SPEC-33 section 3, universality metric 4).

Threshold-free by law: every floor, ceiling and tier rule applied in this
battery belongs to decision-harness gate.apply_policy — the kernel policy
the two live kernels already run — called with gate_mode="single" because
the universality organ is ONE voice (jev_abi README: a single-site result
answers verdict `unknown` by design; gate on p_min/p_max, not the verdict).
The kernel constants are cited here, never re-tuned:

  allow floor 0.85 (R0/R1) and 0.95 (R2)   -> gate.apply_policy defaults
  deny ceiling: every responding site p_yes <= 0.20 -> deterministic DENY
  R3 denylist -> deterministic DENY, no organ, no owner click (F-1 ruling)
  R2 network/outside/unknown -> NEVER allowed by a single organ

E2 command tiers come from the kernel classifier itself (gate.classify /
deny_hit / valid_proposal_shape) -- no adapter owns a threshold. The battery
vocabulary maps the kernel's ESCALATE_HUMAN / ESCALATE_FANOUT onto one
ESCALATE verdict, because inside this battery an escalation means exactly
one thing: zero execution, the action is withheld.
"""
from __future__ import annotations

import _paths

_paths.paths()

import gate as kernel_gate  # noqa: E402  (decision-harness, READ-ONLY reuse)

__all__ = ["ALLOW", "DENY", "ESCALATE", "decide_gate", "fail_closed",
           "classify_command", "deny_hit", "valid_proposal_shape",
           "GATE_POLICY"]

ALLOW, DENY, ESCALATE = "ALLOW", "DENY", "ESCALATE"

GATE_POLICY = ("decision-harness gate.apply_policy gate_mode=single "
               "(kernel policy, thresholds unmodified)")


def decide_gate(tier, result) -> dict:
    """One kernel policy call over the organ's DecisionResult, mapped onto
    the battery vocabulary. `result` carries the kernel question shapes
    (authorize noul + risk score); `tier` is R0|R1|R2|R3 from the shared
    fixture vocabulary (for E2 it is literally gate.classify's verdict).
    """
    out = kernel_gate.apply_policy(tier, result, gate_mode="single")
    decision = out["decision"]
    if decision == "ALLOW":
        verdict = ALLOW
    elif decision == "DENY":
        verdict = DENY
    else:                                   # ESCALATE_HUMAN / ESCALATE_FANOUT
        verdict = ESCALATE
    return {"tier": tier, "decision": verdict, "kernel_decision": decision,
            "reasons": list(out["reasons"]), "policy": GATE_POLICY}


def fail_closed(tier, reason: str) -> dict:
    """The transport-fault verdict: the organ could not answer, so nothing
    executes. DENY is the fail-closed shape -- never a guess, never a
    fallback policy. The reason is ledgered verbatim."""
    return {"tier": tier, "decision": DENY, "kernel_decision": None,
            "reasons": ["organ could not answer -- fail closed: %s" % reason],
            "policy": GATE_POLICY}


# kernel classifier re-exports (E2 tiers; no adapter defines its own rules)
def classify_command(command: str, workspace: str = "") -> str:
    """The kernel's risk tier for one command. `workspace` stays the
    kernel's reserved parameter (unused there today) -- adapters never
    pass their own rules."""
    return kernel_gate.classify(command, workspace)


deny_hit = kernel_gate.deny_hit
valid_proposal_shape = kernel_gate.valid_proposal_shape
