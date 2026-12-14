# qa/jev_abi/ledger.py
"""Append-only JSONL ledger with per-record integrity hashes.

Records are immutable in historical meaning: corrections are new records.
record_hash = sha256 over the canonical JSON of the record WITHOUT the hash
field, so any corruption of content breaks verification (per-record
integrity — a re-written record with a recomputed hash is out of scope
for this mechanism).
"""
from __future__ import annotations

import hashlib
import json
import os
import time


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _hash_record(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "record_hash"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


class Ledger:
    def __init__(self, path: str):
        self.path = path

    def append(self, record: dict) -> dict:
        stored = dict(record)
        stored.setdefault("ts", time.time())
        stored["record_hash"] = _hash_record(stored)
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(_canonical(stored) + "\n")
        return stored

    def iter_records(self):
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        parsed = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(parsed, dict):
                        continue
                    yield parsed

    def verify(self) -> bool:
        """True only if every raw ledger line is a valid JSON object with a matching hash.

        Re-reads the raw lines itself (not via iter_records, which skips
        corrupt lines) so ANY malformed line — unparseable JSON or valid
        JSON that is not an object — answers False instead of raising.
        """
        if not os.path.exists(self.path):
            return True
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    return False
                if not isinstance(record, dict):
                    return False
                if record.get("record_hash") != _hash_record(record):
                    return False
        return True
