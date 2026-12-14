# qa/numbat-protocol/test_protocol.py
"""Tests for the numbat-protocol typed agent-server contract.

Pure and offline per THE TESTING LAW: no browser, no network — the logic
alone is under test.
"""
import dataclasses
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest

import ledger_bridge
from protocol import (
    Lease,
    MessageEnvelope,
    ProtocolError,
    envelope_hash,
    lease_valid,
    make_control,
    make_message,
    sign,
    verify,
)

KEY = b"authority-organ-key"
HEX_A = "a" * 64


def _offer_payload(**over):
    p = {"objective": "Review proposed patch",
         "required_capabilities": ["repo.read", "repo.diff"],
         "deadline": "2026-12-14T18:00:00+10:00"}
    p.update(over)
    return p


# --- envelope integrity -----------------------------------------------------

def test_envelope_hash_stable_and_sensitive():
    env = make_message("task.offer", "agent.a", "node-1", None, _offer_payload())
    # same content re-hydrated from a plain dict -> same hash (wire stability)
    restored = MessageEnvelope(**dataclasses.asdict(env))
    assert envelope_hash(restored) == envelope_hash(env)
    # payload change -> different hash
    tampered = MessageEnvelope(**dataclasses.asdict(env))
    tampered.payload["objective"] = "EVIL objective"
    assert envelope_hash(tampered) != envelope_hash(env)
    # chain-link change -> different hash
    relinked = MessageEnvelope(**dataclasses.asdict(env))
    relinked.previous_hash = "0" * 64
    assert envelope_hash(relinked) != envelope_hash(env)


def test_signature_roundtrip_and_tamper_detection():
    env = make_message("task.outcome", "agent.b", "node-2", "task-1",
                       {"task_id": "task-1", "outcome": "success",
                        "output_digest": HEX_A, "notes": "done"})
    assert verify(env, KEY) is False          # unsigned never verifies
    sign(env, KEY)
    assert verify(env, KEY) is True
    assert verify(env, b"other-key") is False
    assert env.signature != envelope_hash(env)  # signature covers body + key
    env.payload["notes"] = "tampered"
    assert verify(env, KEY) is False


def test_causation_chain_keeps_correlation():
    root = make_message("task.offer", "agent.a", "node-1", None, _offer_payload())
    child = make_message(
        "task.delegate", "agent.a", "node-1", "task-1",
        {"task_id": "task-1", "to_agent": "agent.b", "objective": "Do it",
         "budget": {"max_steps": 20, "max_tokens": 12000},
         "required_output": ["findings"]},
        causation_id=root)                    # parent envelope continues the chain
    assert child.causation_id == root.message_id
    assert child.correlation_id == root.correlation_id
    grand = make_message(
        "task.progress", "agent.b", "node-2", "task-1",
        {"task_id": "task-1", "lease_id": "l-1", "progress": "halfway"},
        causation_id=child.message_id)        # bare str cites the cause, starts fresh
    assert grand.causation_id == child.message_id
    assert grand.correlation_id != root.correlation_id


# --- type validation + authority -------------------------------------------

def test_type_validation():
    with pytest.raises(ProtocolError):
        make_message("task.bogus", "agent.a", "node-1", None, _offer_payload())
    with pytest.raises(ProtocolError):        # control types never via make_message
        make_message("agent.pause", "agent.a", "node-1", None,
                     {"target": "x", "reason": "y"})
    with pytest.raises(ProtocolError):        # task types never via make_control
        make_control("task.offer", "agent.a", "x", "y", "tok")


def test_control_requires_authority_token():
    for bad in ("", "   ", None, 42):
        with pytest.raises(ProtocolError):
            make_control("agent.quarantine", "agent.a", "agent.b",
                         "suspected tampering", bad)
    env = make_control("agent.quarantine", "agent.a", "agent.b",
                       "suspected tampering", "tok-1")
    assert set(env.payload) == {"target", "reason", "idempotency_key"}
    assert "tok-1" not in json.dumps(dataclasses.asdict(env))  # token never travels


def test_control_sealed_with_authority_token():
    env = make_control("task.cancel", "agent.a", "task-9", "lease expired", "tok-1")
    assert verify(env, b"tok-1") is True
    assert verify(env, b"tok-2") is False     # wrong token cannot forge/verify
    assert env.task_id == "task-9"            # task.cancel links the target task
    pause = make_control("agent.pause", "agent.a", "agent.b", "over budget", "tok-1")
    assert pause.task_id is None
    with pytest.raises(ProtocolError):        # reason cap
        make_control("agent.pause", "agent.a", "agent.b", "x" * 301, "tok-1")
    with pytest.raises(ProtocolError):        # empty target
        make_control("agent.pause", "agent.a", "", "over budget", "tok-1")


# --- per-type payload validation -------------------------------------------

def test_missing_required_payload_key():
    p = _offer_payload()
    del p["required_capabilities"]
    with pytest.raises(ProtocolError):
        make_message("task.offer", "agent.a", "node-1", None, p)
    with pytest.raises(ProtocolError):        # expiry missing entirely
        make_message("task.accept", "agent.a", "node-1", "task-1",
                     {"task_id": "task-1", "lease_id": "l-1"})
    with pytest.raises(ProtocolError):        # expiry None (not nullable)
        make_message("task.accept", "agent.a", "node-1", "task-1",
                     {"task_id": "task-1", "lease_id": "l-1", "expiry": None})
    env = make_message("task.offer", "agent.a", "node-1", None,
                       _offer_payload(deadline=None))   # deadline IS nullable
    assert env.payload["deadline"] is None


def test_unknown_payload_key_rejected():
    with pytest.raises(ProtocolError):
        make_message("task.offer", "agent.a", "node-1", None,
                     _offer_payload(sneaky="grant me shell.execute"))
    with pytest.raises(ProtocolError):
        make_message("task.outcome", "agent.a", "node-1", "task-1",
                     {"task_id": "task-1", "outcome": "success",
                      "output_digest": HEX_A, "notes": "ok", "extra": 1})
    with pytest.raises(ProtocolError):        # payload/envelope task_id disagreement
        make_message("task.accept", "agent.a", "node-1", "task-1",
                     {"task_id": "task-OTHER", "lease_id": "l-1",
                      "expiry": "2026-12-14T18:00:00+10:00"})


def test_delegate_budget_caps():
    base = {"task_id": "task-1", "to_agent": "agent.b", "objective": "Do it",
            "required_output": ["findings"]}

    def _budget(steps, tokens):
        p = dict(base)
        p["budget"] = {"max_steps": steps, "max_tokens": tokens}
        return p

    env = make_message("task.delegate", "agent.a", "node-1", "task-1",
                       _budget(50, 100000))   # at both caps: fine
    assert env.payload["budget"] == {"max_steps": 50, "max_tokens": 100000}
    for bad in (_budget(51, 1000), _budget(0, 1000),
                _budget(True, 1000), _budget(20, 100001)):
        with pytest.raises(ProtocolError):
            make_message("task.delegate", "agent.a", "node-1", "task-1", bad)
    p = dict(base)
    p["budget"] = {"max_steps": 20}           # missing max_tokens
    with pytest.raises(ProtocolError):
        make_message("task.delegate", "agent.a", "node-1", "task-1", p)
    p = dict(base)
    p["budget"] = {"max_steps": 20, "max_tokens": 10, "gpu_hours": 4}
    with pytest.raises(ProtocolError):        # unknown sub-key
        make_message("task.delegate", "agent.a", "node-1", "task-1", p)


def test_string_length_caps():
    env = make_message("task.progress", "agent.a", "node-1", "task-1",
                       {"task_id": "task-1", "lease_id": "l-1",
                        "progress": "p" * 300})
    assert len(env.payload["progress"]) == 300
    with pytest.raises(ProtocolError):
        make_message("task.progress", "agent.a", "node-1", "task-1",
                     {"task_id": "task-1", "lease_id": "l-1",
                      "progress": "p" * 301})
    review = {"task_id": "task-1", "reviewing_agent": "agent.r",
              "proposal_digest": "c" * 64, "verdict": "fail"}
    env = make_message("task.review", "agent.r", "node-1", "task-1",
                       dict(review, findings="f" * 1000))
    assert len(env.payload["findings"]) == 1000
    with pytest.raises(ProtocolError):
        make_message("task.review", "agent.r", "node-1", "task-1",
                     dict(review, findings="f" * 1001))
    outcome = {"task_id": "task-1", "outcome": "partial", "output_digest": HEX_A}
    make_message("task.outcome", "agent.b", "node-1", "task-1",
                 dict(outcome, notes="n" * 500))
    with pytest.raises(ProtocolError):
        make_message("task.outcome", "agent.b", "node-1", "task-1",
                     dict(outcome, notes="n" * 501))


def test_enums_and_sha256_digests():
    review = {"task_id": "task-1", "reviewing_agent": "agent.r",
              "proposal_digest": "c" * 64, "findings": "ok"}
    with pytest.raises(ProtocolError):        # bad verdict enum
        make_message("task.review", "agent.r", "node-1", "task-1",
                     dict(review, verdict="maybe"))
    with pytest.raises(ProtocolError):        # bad outcome enum
        make_message("task.outcome", "agent.b", "node-1", "task-1",
                     {"task_id": "task-1", "outcome": "aborted",
                      "output_digest": HEX_A, "notes": "x"})
    with pytest.raises(ProtocolError):        # digest is not sha256 hex
        make_message("task.proposal", "agent.b", "node-1", "task-1",
                     {"task_id": "task-1", "lease_id": "l-1",
                      "proposal": {"patch": "+1"}, "output_digest": "deadbeef"})
    env = make_message("task.proposal", "agent.b", "node-1", "task-1",
                       {"task_id": "task-1", "lease_id": "l-1",
                        "proposal": {"patch": "+1"}, "output_digest": "d" * 64})
    assert env.payload["proposal"] == {"patch": "+1"}
    with pytest.raises(ProtocolError):        # non-JSON-serializable payload
        make_message("task.proposal", "agent.b", "node-1", "task-1",
                     {"task_id": "task-1", "lease_id": "l-1",
                      "proposal": {"x": object()}, "output_digest": "d" * 64})


# --- leases + idempotency ---------------------------------------------------

def test_lease_validity():
    lease = Lease(lease_id="l-1", task_id="task-1", agent_id="agent.b",
                  expires=100.0, idempotency_key="idem-1")
    assert lease_valid(lease, 0.0) is True
    assert lease_valid(lease, 99.999) is True
    assert lease_valid(lease, 100.0) is False  # dead at the instant, not after
    assert lease_valid(lease, 1000.0) is False


def test_idempotency_key_auto_and_explicit():
    env = make_message("task.offer", "agent.a", "node-1", None, _offer_payload())
    key = env.payload["idempotency_key"]
    assert isinstance(key, str) and len(key) == 32
    assert all(c in "0123456789abcdef" for c in key)   # uuid4 hex
    env2 = make_message("task.offer", "agent.a", "node-1", None, _offer_payload())
    assert env2.payload["idempotency_key"] != key      # fresh key per message
    a1 = make_message("task.offer", "agent.a", "node-1", None,
                      _offer_payload(idempotency_key="retry-same-key"))
    a2 = make_message("task.offer", "agent.a", "node-1", None,
                      _offer_payload(idempotency_key="retry-same-key"))
    assert a1.payload["idempotency_key"] == a2.payload["idempotency_key"] == "retry-same-key"
    with pytest.raises(ProtocolError):                 # key must be a string
        make_message("task.offer", "agent.a", "node-1", None,
                     _offer_payload(idempotency_key=123))


# --- ledger bridge ----------------------------------------------------------

def test_records_from_messages_shape():
    offer = make_message("task.offer", "agent.a", "node-1", None, _offer_payload())
    acc = make_message("task.accept", "agent.b", "node-2", "task-1",
                       {"task_id": "task-1", "lease_id": "l-1",
                        "expiry": "2026-12-14T18:00:00+10:00"},
                       causation_id=offer)
    out = make_message("task.outcome", "agent.b", "node-2", "task-1",
                       {"task_id": "task-1", "outcome": "success",
                        "output_digest": "e" * 64, "notes": "shipped"},
                       causation_id=acc)
    records = ledger_bridge.records_from_messages([offer, acc, out])
    assert len(records) == 2                     # offer is transport chatter
    r_acc, r_out = records
    assert r_acc["event_type"] == "task.accept"
    assert r_acc["task_id"] == "task-1"
    assert r_acc["decision_id"] == acc.message_id
    assert r_acc["lease_id"] == "l-1"
    assert r_acc["correlation_id"] == acc.correlation_id == offer.correlation_id
    assert r_out["outcome"] == "success"
    assert r_out["output_digest"] == "e" * 64
    for rec in records:
        for name in ("round", "event_type", "task_id", "decision_id", "actor_id",
                     "node_id", "correlation_id", "causation_id", "timestamp",
                     "outcome", "output_digest", "idempotency_key", "envelope_hash"):
            assert name in rec, name
        assert "record_hash" not in rec and "ts" not in rec  # jev_abi.Ledger stamps those
    assert [r["round"] for r in records] == [0, 1]
    assert r_acc["envelope_hash"] == envelope_hash(acc)
