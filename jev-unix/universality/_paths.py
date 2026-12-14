# qa/jev-unix/universality/_paths.py
"""sys.path bootstrap for the universality package.

READ-ONLY reuse of the sibling qa projects named by SPEC-33: jev_abi (the
decision ABI), decision-harness (kernel gate policy + command runner),
fleet (the local-AI watchdog rules), gpt-bridge (the external consult
bridge, imported lazily by E4 only) and the jev-unix gym. Tail-append only
-- jev_abi carries a types.py that must never win the module scan ahead of
stdlib (the decision-harness bootstrap law).
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_JEV_UNIX = os.path.dirname(_HERE)
_QA = os.path.dirname(_JEV_UNIX)

_SIBLINGS = (
    _QA,                                      # resolves `import jev_abi`
    os.path.join(_QA, "decision-harness"),    # bootstrap, gate, runner
    os.path.join(_QA, "fleet"),               # watchdog rules (E3 reuse)
    os.path.join(_QA, "gpt-bridge"),          # system_one (E4 seam, lazy)
    os.path.join(_JEV_UNIX, "jev_os_gym"),    # the gym (E1 reuse)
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
