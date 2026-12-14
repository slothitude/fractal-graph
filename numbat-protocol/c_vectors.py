# qa/numbat-protocol/c_vectors.py
"""SPEC-38 M5 (Python side): Python-sealed envelope vectors for the C kernel.

The M5 gate: "C client round-trips a Python-sealed envelope and verifies
the signature in C (byte-identical canonical JSON)". The C client lives in
numbat-os; THIS module is the Python half it must agree with — the sealed
envelopes, their EXACT canonical body bytes, hashes and signatures, pinned
deterministic (no uuid4, no wall clock) so both sides can be diffed byte
for byte, forever.

The two tripwires the spec names (§7: "if canonical-JSON bytes ever
diverge (float formatting, unicode), the M5 round-trip is the tripwire")
are baked in on purpose:

- a NON-ASCII objective (é, ü, 日本語) — canonical JSON keeps non-ASCII
  raw (`ensure_ascii=False`), so a C serializer that escapes it fails here;
- a FRACTIONAL unix timestamp (1765000000.5) — Python prints it via
  shortest-repr; a C double formatter must produce the same digits.

Vectors carry only the two PUBLISHED TEST KEYS (the same fixtures the test
suites use). They are test fixtures, never real fleet keys.

    cd C:/Users/aaron/qa
    C:/Python313/python.exe numbat-protocol/c_vectors.py            # -> numbat-protocol/c-vectors.jsonl
    C:/Python313/python.exe numbat-protocol/c_vectors.py --out PATH

Every record: {"name", "type", "key_family", "key_hex", "envelope" (full,
signed), "canonical_json" (the exact bytes to hash, as a JSON string),
"envelope_hash", "signature"}. A C client recovers `canonical_json` with
any conformant JSON parser, hashes sha256(utf8(canonical)), compares
`envelope_hash`, then sha256(utf8(canonical) || key_bytes) and compares
`signature` — the whole implementation-independence proof in one file.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import sys

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from protocol import (_canonical, _hash_body,  # the canonical-JSON rule itself
                      ENVELOPE_VERSION, envelope_hash, make_control,
                      make_message, sign, verify)

# PUBLISHED TEST KEYS — the same fixtures test_protocol.py et al use.
# Fixtures for cross-language vectors, NEVER real fleet keys.
TEST_TASK_KEY = "numbat-task-fleet-key"
TEST_AUTHORITY_TOKEN = "authority-organ-token"

# the pinned identity fields (deterministic; 32-hex like uuid4().hex)
_OFFER_ID = "5eed0001c0ffee00ba5e0001dead0001"
_QUARANTINE_ID = "5eed0002c0ffee00ba5e0002dead0002"
_CORRELATION = "cafe0001feed0001beef0001face0001"
_CORRELATION_CTRL = "cafe0002feed0002beef0002face0002"
_OFFER_TS = 1765000000.5                 # FRACTIONAL on purpose (float tripwire)
_QUAR_TS = 1765000001.0

VECTOR_FILE = "c-vectors.jsonl"


def _pin_and_seal(env, key, message_id, timestamp, correlation_id, key_field):
    """Pin every random field to a fixed value, then seal. Pinning happens
    BEFORE signing so the signature covers exactly the pinned bytes."""
    env.message_id = message_id
    env.timestamp = float(timestamp)
    env.correlation_id = correlation_id
    env.payload["idempotency_key"] = "idem-" + message_id[:24]
    return sign(env, key.encode("utf-8"))


def sealed_vectors():
    """The Python-sealed vectors, deterministic — the C kernel's oracle.

    Two envelopes, one per key family: a task.offer under the shared fleet
    task key and an agent.quarantine under the authority token (the control
    family is part of the wire and carries node_id="authority"). The
    constructors run first so fail-loud validation still applies; then all
    random fields are pinned and the envelopes are sealed.
    """
    # 1. task.offer — non-ASCII + fractional timestamp, the two tripwires
    offer = make_message(
        "task.offer", "numbat.seam", "seam-proxy", None,
        {"objective": "heal d1: down (résult ünknown — 日本語 prober)",
         "required_capabilities": ["fleet.heal"],
         "deadline": None})
    _pin_and_seal(offer, TEST_TASK_KEY, _OFFER_ID, _OFFER_TS,
                  _CORRELATION, "idem")

    # 2. agent.quarantine — the control family under the authority token
    quarantine = make_control("agent.quarantine", "numbat.watchdog",
                              "agent.heal", "organ misbehaving (probe p=0.42)",
                              TEST_AUTHORITY_TOKEN)
    _pin_and_seal(quarantine, TEST_AUTHORITY_TOKEN, _QUARANTINE_ID, _QUAR_TS,
                  _CORRELATION_CTRL, "idem")

    vectors = []
    for name, env, family, key in (
            ("task.offer.sealed", offer, "task", TEST_TASK_KEY),
            ("agent.quarantine.sealed", quarantine, "authority",
             TEST_AUTHORITY_TOKEN)):
        canonical = _canonical(_hash_body(env))   # the exact bytes to hash
        vectors.append({
            "name": name,
            "type": env.type,
            "key_family": family,
            "key_hex": key.encode("utf-8").hex(),
            "envelope": dataclasses.asdict(env),
            "canonical_json": canonical,
            "envelope_hash": envelope_hash(env),
            "signature": env.signature,
        })
    return vectors


def vectors_bytes() -> bytes:
    """The vector file bytes — one JSON object per line, deterministic."""
    lines = [json.dumps(v, sort_keys=True) for v in sealed_vectors()]
    return ("\n".join(lines) + "\n").encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="numbat-c-vectors")
    ap.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), VECTOR_FILE))
    args = ap.parse_args(argv)
    data = vectors_bytes()
    with open(args.out, "wb") as f:
        f.write(data)
    for v in sealed_vectors():
        sys.stderr.write("[c-vectors] %s hash=%s sig=%s\n"
                         % (v["name"], v["envelope_hash"][:16],
                            v["signature"][:16]))
    sys.stderr.write("[c-vectors] wrote %s (%d bytes)\n"
                     % (args.out, len(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
