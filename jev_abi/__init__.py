# qa/jev_abi/__init__.py
"""jev_abi — provider-neutral decision ABI (noul/choice/score).

Shared by decision-harness (shell gating) and jev-unix gym (schedulers).
Core is stdlib-only; web.py adapts the gpt-bridge web ensemble.
"""
from jev_abi.types import (ABIError, Answer, DecisionResult, SiteAnswers,
                           validate_questions)
from jev_abi.agreement import compute_agreement
from jev_abi.decider import Decider, FakeDecider
from jev_abi.ledger import Ledger

__all__ = ["ABIError", "Answer", "compute_agreement", "DecisionResult",
           "Decider", "FakeDecider", "Ledger", "SiteAnswers",
           "validate_questions", "WebEnsembleDecider"]


def __getattr__(name):
    if name == "WebEnsembleDecider":  # lazily pulls gpt-bridge (venv-only)
        from jev_abi.web import WebEnsembleDecider
        return WebEnsembleDecider
    raise AttributeError(name)
