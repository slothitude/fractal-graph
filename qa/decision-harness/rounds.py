"""RoundLedger — round records over jev_abi's append-only Ledger."""
from __future__ import annotations

import hashlib
import os
import sys
import time

# Self-bootstrap: make `import bootstrap` resolve to THIS package's
# bootstrap.py from any cwd, ahead of the sibling dirs bootstrap.paths()
# tail-appends (jev_abi also carries a ledger.py that must not shadow us).
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import bootstrap

bootstrap.paths()

from jev_abi.ledger import Ledger  # noqa: E402


def _command_hash(command) -> str | None:
    """sha256 hexdigest of the command string; None when there is no command."""
    if command is None:
        return None
    return hashlib.sha256(str(command).encode("utf-8")).hexdigest()


class RoundLedger:
    """Writes/summarizes round records through the jev_abi append-only Ledger."""

    def __init__(self, path: str):
        self.path = path
        self._ledger = Ledger(path)

    def log_round(self, **fields) -> dict:
        """Fill round-record defaults, append via jev_abi, return stored record.

        Every round field absent from `fields` becomes None except ts
        (time.time()) and command_hash (sha256 of command; None when
        command is absent). A caller-supplied ts is respected. `timed_out`
        and `error` (fix round 2, F-5/F-6) carry runner-timeout and
        decision-error audit facts.
        """
        record = {
            "ts": fields.get("ts", time.time()),
            "round": fields.get("round"),
            "proposer": fields.get("proposer"),
            "command": fields.get("command"),
            "command_hash": _command_hash(fields.get("command")),
            "risk_tier": fields.get("risk_tier"),
            "gate_mode": fields.get("gate_mode"),
            "verdicts": fields.get("verdicts"),
            "decision": fields.get("decision"),
            "exit_code": fields.get("exit_code"),
            "output_tail": fields.get("output_tail"),
            "duration_ms": fields.get("duration_ms"),
            "timed_out": fields.get("timed_out"),
            "error": fields.get("error"),
        }
        return self._ledger.append(record)

    def summary(self) -> dict:
        """{"rounds": total, "by_decision": {decision: count}} from iter_records()."""
        counts: dict = {}
        total = 0
        for rec in self._ledger.iter_records():
            total += 1
            decision = rec.get("decision")
            counts[decision] = counts.get(decision, 0) + 1
        return {"rounds": total, "by_decision": counts}
