"""sys.path bootstrap: expose sibling projects (jev_abi, gpt-bridge)."""
from __future__ import annotations

import os
import sys

_PKG = os.path.dirname(os.path.abspath(__file__))
_QA = os.path.dirname(_PKG)
_DONE = False


def paths() -> None:
    """Idempotently put qa (parent), jev_abi and gpt-bridge on sys.path."""
    global _DONE
    if _DONE:
        return
    # os.path.dirname(_PKG) == _QA — the parent dir that resolves
    # `import jev_abi` (jev_abi/__init__ does absolute `from jev_abi.x import`).
    for name in (os.path.dirname(_PKG), "jev_abi", "gpt-bridge"):
        p = name if name == _QA else os.path.join(_QA, name)
        if p not in sys.path:
            # Tail-append only: jev_abi carries a types.py that must never win
            # the scan ahead of stdlib, and qa/ may gain bare-named .py files.
            sys.path.append(p)
    _DONE = True
