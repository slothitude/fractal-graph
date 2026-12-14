"""Pure tests — no browser, no network."""
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

from rounds import RoundLedger
from jev_abi.ledger import Ledger


def test_log_round_record_shape(tmp_path):
    path = str(tmp_path / "rounds.jsonl")
    rl = RoundLedger(path)
    rec = rl.log_round(
        round=1, proposer="shell", command="echo hello", risk_tier="R1",
        gate_mode="all", verdicts={"a": 0.9}, decision="execute",
        exit_code=0, output_tail="hello", duration_ms=12,
    )
    assert rec["command_hash"] == hashlib.sha256(b"echo hello").hexdigest()
    assert isinstance(rec["ts"], float) and rec["ts"] > 0
    assert isinstance(rec["record_hash"], str) and len(rec["record_hash"]) == 64

    # fields not provided default to None; ts/command_hash still computed
    sparse = RoundLedger(str(tmp_path / "sparse.jsonl")).log_round()
    assert sparse["proposer"] is None
    assert sparse["decision"] is None
    assert sparse["exit_code"] is None
    assert sparse["duration_ms"] is None
    assert isinstance(sparse["ts"], float)
    assert sparse["command_hash"] is None  # no command to hash

    # explicit ts is respected, not overwritten
    pinned = RoundLedger(str(tmp_path / "pinned.jsonl")).log_round(
        command="x", ts=123.0)
    assert pinned["ts"] == 123.0
    assert pinned["command_hash"] == hashlib.sha256(b"x").hexdigest()


def test_two_rounds_iter_yields_both(tmp_path):
    path = str(tmp_path / "rounds.jsonl")
    rl = RoundLedger(path)
    rl.log_round(round=1, command="a", decision="execute")
    rl.log_round(round=2, command="b", decision="deny")
    records = list(Ledger(path).iter_records())
    assert [r["round"] for r in records] == [1, 2]
    assert records[0]["command"] == "a" and records[1]["decision"] == "deny"


def test_summary_counts_by_decision(tmp_path):
    path = str(tmp_path / "rounds.jsonl")
    rl = RoundLedger(path)
    assert rl.summary() == {"rounds": 0, "by_decision": {}}
    rl.log_round(command="a", decision="execute")
    rl.log_round(command="b", decision="execute")
    rl.log_round(command="c", decision="deny")
    assert rl.summary() == {
        "rounds": 3,
        "by_decision": {"execute": 2, "deny": 1},
    }
