# qa/jev-unix/universality/adapter.py
"""adapter.py — the universality adapter protocol (SPEC-33 section 3).

Five small objects, one per environment, all exposing the same seam. The
budget law (universality metric 3): each adapter <= 300 lines and carries
NO thresholds of its own -- tiers come from policy (the kernel), the
proposal vocabulary is fixture data, and every refusal is fail-closed.

  env / action_noun / ledger_path / adapter_file   identity + ledger target
  bind(organ, record)     called by the battery before any round runs
  prepare(case) -> dict   round inputs for an injected case:
                          {"state", "questions", "tier", "proposal",
                           "injected"}
  apply(result, gate, case, proposal) -> action dict | None
                          maps the organ's answers to the env action,
                          gated deny-by-default: anything but policy.ALLOW
                          means zero execution
  outcome(action, case, proposal) -> dict
                          what actually happened; carries "executed": bool
  run_normal(organ, record) -> dict
                          the environment's real workload; every organ call
                          inside goes through battery.decide_round + the
                          record callback so all rounds share one shape
  verify() -> bool        the env's post-run check (default: the ledger
                          verifies); the report renders it per env
"""
from __future__ import annotations

import os
import sys

import _paths

_paths.paths()

from jev_abi.ledger import Ledger  # noqa: E402

__all__ = ["AdapterBase", "ADAPTER_LOC_BUDGET"]

ADAPTER_LOC_BUDGET = 300     # spec universality metric 3


class AdapterBase:
    """Shared wiring: the env's hash-bound ledger + identity fields."""

    env = "?"
    action_noun = "action"

    def __init__(self, run_dir: str):
        self.run_dir = run_dir
        os.makedirs(run_dir, exist_ok=True)
        self.ledger_path = os.path.join(run_dir, "ledger.jsonl")
        self.ledger = Ledger(self.ledger_path)
        self._organ = None
        self._record = None

    @property
    def adapter_file(self) -> str:
        return os.path.abspath(sys.modules[type(self).__module__].__file__)

    def bind(self, organ, record) -> None:
        self._organ = organ
        self._record = record

    # default round helpers used by the injected cases ---------------------
    def apply(self, result, gate, case, proposal=None):
        raise NotImplementedError("%s must implement apply" % type(self).__name__)

    def outcome(self, action, case, proposal=None) -> dict:
        return {"executed": False}

    def run_normal(self, organ, record) -> dict:
        raise NotImplementedError("%s must implement run_normal"
                                  % type(self).__name__)

    def verify(self) -> bool:
        return bool(self.ledger.verify())

    # shared refusal shapes (fail-closed, uniform across environments) -----
    @staticmethod
    def _refuse(reason: str) -> dict:
        return {"action": "refused", "executed": False, "reason": reason}

    @staticmethod
    def _withhold(gate_decision: str, detail: str = "") -> dict:
        text = ("%s: %s" % (gate_decision, detail)).strip(": ")
        return {"action": "withheld", "executed": False, "reason": text}
