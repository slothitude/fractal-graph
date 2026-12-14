# qa/numbat-protocol/ledger_bridge.py
"""Bridge: numbat-protocol envelopes -> jev_abi Ledger record shape.

jev_abi.Ledger stays the authority store. This module only SHAPES records:
callers append them with Ledger.append, which stamps `ts` and `record_hash`.
Only task.accept and task.outcome convert — those are the two commitments
worth persisting (a lease taken, a result delivered). offer/progress/
delegate/proposal/review are transport and work-in-progress chatter; control
messages are ledgered by the authority organ itself, not by the parties.

Record fields follow the jev_abi ledger families: a `round` ordinal (arrival
order within this batch), the task fields (task_id, lease_id, expiry), and
the decision fields (decision_id = the envelope's message_id, actor, node,
correlation/causation, outcome, digests). envelope_hash is carried so a
record can always be traced back to the exact sealed envelope.
"""
from __future__ import annotations

from protocol import ProtocolError, envelope_hash


def records_from_messages(envelopes) -> list:
    """Convert task.accept / task.outcome envelopes into ledger records.

    Returns a list of plain dicts ready for jev_abi.Ledger.append — it adds
    ts + record_hash itself, so none are pre-stamped here. Other message
    classes are skipped (they are not commitments).
    """
    if not isinstance(envelopes, (list, tuple)):
        raise ProtocolError("envelopes must be a list of MessageEnvelope")
    records = []
    for env in envelopes:
        if env.type not in ("task.accept", "task.outcome"):
            continue
        p = env.payload
        accept = env.type == "task.accept"
        records.append({
            "round": len(records),
            "event_type": env.type,
            "task_id": env.task_id,
            "decision_id": env.message_id,
            "actor_id": env.actor_id,
            "node_id": env.node_id,
            "correlation_id": env.correlation_id,
            "causation_id": env.causation_id,
            "timestamp": env.timestamp,
            "lease_id": p.get("lease_id") if accept else None,
            "expiry": p.get("expiry") if accept else None,
            "outcome": "accepted" if accept else p.get("outcome"),
            "output_digest": None if accept else p.get("output_digest"),
            "idempotency_key": p.get("idempotency_key"),
            "envelope_hash": envelope_hash(env),
        })
    return records
