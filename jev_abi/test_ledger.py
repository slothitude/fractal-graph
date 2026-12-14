# qa/jev_abi/test_ledger.py
"""Tests for the append-only JSONL ledger with per-record integrity hashes."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jev_abi.ledger import Ledger


def test_append_iter_and_hash(tmp_path):
    led = Ledger(str(tmp_path / "log.jsonl"))
    r1 = led.append({"round": 1, "command": "echo hi"})
    r2 = led.append({"round": 2, "command": "echo bye"})
    assert "record_hash" in r1 and r1["record_hash"] != r2["record_hash"]
    recs = list(led.iter_records())
    assert [r["round"] for r in recs] == [1, 2]
    assert led.verify() is True


def test_verify_detects_tampering(tmp_path):
    path = tmp_path / "log.jsonl"
    led = Ledger(str(path))
    led.append({"round": 1, "command": "echo hi"})
    text = path.read_text(encoding="utf-8").replace("echo hi", "echo EVIL")
    path.write_text(text, encoding="utf-8")
    assert Ledger(str(path)).verify() is False


def test_verify_and_iter_survive_corrupt_line(tmp_path):
    path = tmp_path / "log.jsonl"
    led = Ledger(str(path))
    led.append({"round": 1, "command": "echo hi"})
    with open(path, "a", encoding="utf-8") as f:
        f.write("not json{\n")
    led.append({"round": 2, "command": "echo bye"})
    fresh = Ledger(str(path))
    recs = list(fresh.iter_records())  # must not raise
    assert [r["round"] for r in recs] == [1, 2]
    assert fresh.verify() is False


def test_verify_and_iter_skip_non_object_line(tmp_path):
    path = tmp_path / "log.jsonl"
    led = Ledger(str(path))
    led.append({"round": 1, "command": "echo hi"})
    with open(path, "a", encoding="utf-8") as f:
        f.write("42\n")
    led.append({"round": 2, "command": "echo bye"})
    fresh = Ledger(str(path))
    recs = list(fresh.iter_records())  # must not raise
    assert [r["round"] for r in recs] == [1, 2]
    assert fresh.verify() is False
