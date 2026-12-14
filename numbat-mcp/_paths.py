# qa/numbat-mcp/_paths.py
"""sys.path bootstrap for the numbat-mcp server (READ-ONLY sibling reuse).

Replicates qa/jev-unix/universality/_paths.py: idempotent TAIL-APPEND only --
never head-inserting a sibling ahead of stdlib (jev_abi carries a types.py
that must never win the module scan ahead of stdlib, and qa/ may gain
bare-named .py files -- the decision-harness bootstrap law). Everything a
sibling path adds is READ-ONLY reuse: numbat-mcp imports siblings and reads
their ledger files; it never writes into another project (the project
boundary law).

Siblings resolved:
  qa/                     -> import jev_abi (the decision ABI: ledger, types)
  qa/decision-harness     -> bootstrap, gate, calibration (the kernel gate law;
                             must be on sys.path for `import bootstrap` and
                             `import gate` to resolve -- no bootstrap.py lives
                             in qa/ itself, so the tail-append is unambiguous)
  qa/fleet                -> fleet_registry (the 8-organ registry, read-only)
  qa/jev-unix/jev_os_gym  -> the gym's forecast organ (the projection's data)
  qa/numbat-godot         -> the dock's READ-ONLY projections (telegram_report,
                             forecast_report, ledger_tail). Loaded by FILE under
                             the unique module name `numbat_seam`, because
                             `server` is a generic name any site-package could
                             shadow; the file path keeps the import deterministic.
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_QA = os.path.dirname(_HERE)

DECISION_HARNESS = os.path.join(_QA, "decision-harness")
FLEET = os.path.join(_QA, "fleet")
NUMBAT_GODOT = os.path.join(_QA, "numbat-godot")
JEV_UNIX_GYM = os.path.join(_QA, "jev-unix", "jev_os_gym")

# The harness's live rounds ledger -- the default jev_abi-style hash-chain
# ledger on this machine (env NUMBAT_LEDGER overrides, the seam's own law).
HARNESS_LEDGER_DEFAULT = os.path.join(DECISION_HARNESS, "workspace",
                                      "rounds.jsonl")

SEAM_SERVER_FILE = os.path.join(NUMBAT_GODOT, "server.py")
SEAM_MODULE_NAME = "numbat_seam"

_SIBLINGS = (
    _QA,                    # resolves `import jev_abi`
    DECISION_HARNESS,       # bootstrap, gate, calibration, rounds
    FLEET,                  # fleet_registry (READ-ONLY import)
    NUMBAT_GODOT,           # projections + fixture paths
    JEV_UNIX_GYM,           # the gym (the seam's forecast module lives here)
)

_DONE = False


def paths() -> None:
    """Idempotently tail-append the sibling project paths."""
    global _DONE
    if _DONE:
        return
    for p in _SIBLINGS:
        if p not in sys.path:
            sys.path.append(p)
    _DONE = True
