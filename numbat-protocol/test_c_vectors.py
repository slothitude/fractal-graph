# qa/numbat-protocol/test_c_vectors.py
"""SPEC-38 M5 (Python side): the Python-sealed envelope vectors the C kernel
must reproduce byte-identically.

Pure and offline (THE TESTING LAW). The C leg lives in numbat-os; these
tests pin the Python half it must agree with: deterministic vectors,
byte-identical canonical JSON (unicode raw, float formatting exact),
hash/signature recomputable from the envelope + key alone, and a live
server intake proving the sealed bytes are exactly what the wire accepts.
"""
import dataclasses
import hashlib
import json
import os
import sys

_QA_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (_QA_ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from agent_server import AgentServer
from c_vectors import (TEST_AUTHORITY_TOKEN, TEST_TASK_KEY, VECTOR_FILE,
                       _canonical, _hash_body, sealed_vectors, vectors_bytes)
from protocol import MessageEnvelope, sign, verify

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


def _by_name():
    return {v["name"]: v for v in sealed_vectors()}


def _key_bytes(v):
    return bytes.fromhex(v["key_hex"])


# --- determinism + the checked-in golden file --------------------------------

def test_vectors_are_deterministic_and_pin_the_golden_file():
    assert vectors_bytes() == vectors_bytes()          # stable across calls
    golden = os.path.join(PROJECT_DIR, VECTOR_FILE)    # the committed oracle
    with open(golden, "rb") as f:
        assert f.read() == vectors_bytes(), (
            "c-vectors.jsonl drifted from the generator — a canonical-JSON "
            "formatting change (float repr, unicode escaping) is exactly the "
            "M5 tripwire; if intentional, regenerate with c_vectors.py")


# --- the canonical-JSON tripwires + recompute-from-envelope-alone -------------

def test_canonical_bytes_unicode_and_float_are_exact():
    offer = _by_name()["task.offer.sealed"]
    raw = offer["canonical_json"].encode("utf-8")
    # non-ASCII stays RAW (ensure_ascii=False) — an escaping serializer fails
    assert "日本語".encode("utf-8") in raw
    assert "résult ünknown".encode("utf-8") in raw
    assert b"\\u" not in raw                    # no \\uXXXX escapes anywhere
    # the fractional timestamp prints in shortest-repr digits
    assert b"1765000000.5" in raw
    # canonical bytes are recoverable from the envelope alone (the property
    # that makes a C client possible: no hidden state, no side channel)
    env = MessageEnvelope(**offer["envelope"])
    assert _canonical(_hash_body(env)) == offer["canonical_json"]
    assert json.loads(json.dumps(offer["canonical_json"])) == offer["canonical_json"]


def test_hash_and_signature_recompute_from_envelope_plus_key():
    for name in ("task.offer.sealed", "agent.quarantine.sealed"):
        v = _by_name()[name]
        body = v["canonical_json"].encode("utf-8")
        key = _key_bytes(v)
        assert hashlib.sha256(body).hexdigest() == v["envelope_hash"]
        assert hashlib.sha256(body + key).hexdigest() == v["signature"]
        env = MessageEnvelope(**v["envelope"])
        assert env.signature == v["signature"]
        assert verify(env, key) is True
        # a one-byte tamper breaks the hash; the wrong key breaks verify
        tampered = body.replace(b'"version":1', b'"version":2', 1)
        assert hashlib.sha256(tampered).hexdigest() != v["envelope_hash"]
        assert verify(env, b"not-the-published-test-key") is False
    # both key families are covered, one envelope each
    names = {v["name"]: v["key_family"] for v in sealed_vectors()}
    assert names == {"task.offer.sealed": "task",
                     "agent.quarantine.sealed": "authority"}
    ctrl = _by_name()["agent.quarantine.sealed"]
    assert MessageEnvelope(**ctrl["envelope"]).node_id == "authority"


# --- the sealed bytes are exactly what the server accepts on the wire --------

def test_sealed_vectors_intake_clean_on_a_fresh_server(tmp_path):
    srv = AgentServer(ledger_path=str(tmp_path / "l.jsonl"),
                      task_key=TEST_TASK_KEY, authority_token=TEST_AUTHORITY_TOKEN,
                      now=lambda: 1765000002.0)
    for v in sealed_vectors():
        res = srv.submit(dict(v["envelope"]))
        assert res["status"] == 202, (v["name"], res)
        assert res["body"]["envelope_hash"] == v["envelope_hash"]
    # a C-client RETRY is deduped to the original message_id
    v0 = sealed_vectors()[0]
    res = srv.submit(dict(v0["envelope"]))
    assert res["status"] == 200 and res["body"]["duplicate"] is True
    assert res["body"]["message_id"] == v0["envelope"]["message_id"]
    # the quarantine vector really quarantined its target
    blocked = MessageEnvelope(**{**sealed_vectors()[0]["envelope"],
                                 "message_id": "f" * 32,
                                 "actor_id": "agent.heal",
                                 "payload": {"objective": "still offering?",
                                             "required_capabilities": [],
                                             "deadline": None,
                                             "idempotency_key": "post-quarantine"}})
    sign(blocked, TEST_TASK_KEY.encode("utf-8"))
    res = srv.submit(dataclasses.asdict(blocked))
    assert res["status"] == 403 and res["body"]["error"] == "actor-blocked"

    # under a WRONG authority token the control vector is refused, never applied
    other = AgentServer(ledger_path=str(tmp_path / "l2.jsonl"),
                        task_key=TEST_TASK_KEY, authority_token="a-different-organ",
                        now=lambda: 1765000002.0)
    ctrl = sealed_vectors()[1]
    res = other.submit(dict(ctrl["envelope"]))
    assert res["status"] == 401
    assert res["body"]["error"] == "control-no-authority"
    offer = sealed_vectors()[0]
    assert other.submit(dict(offer["envelope"]))["status"] == 202  # task family stands
