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

from protocol import CONTROL_TYPES, TASK_TYPES, ProtocolError, envelope_hash


def intake_records(envelopes, task_ids=None) -> list:
    """Intake view (SPEC-38 §3.3 step 6): ONE ledger record per accepted envelope.

    This generalizes the records_from_messages filter (which keeps only the
    two commitments) to EVERY task-class envelope, and ledgers controls too
    (target + envelope_hash) so the pause/quarantine state survives restart.
    The record shape is the records_from_messages shape — same fixed keys —
    plus:

    - offer records carry the offer verbatim (`objective`,
      `required_capabilities`, `deadline`) so a boot replay (M2) can
      re-offer from the ledger alone; the server invents no task content;
    - control records and task.delegate carry `target` (payload target /
      to_agent).

    task_ids maps message_id -> assigned task_id for envelopes whose
    envelope.task_id is None (a task.offer defaults its task identity to
    its own message_id).
    """
    if not isinstance(envelopes, (list, tuple)):
        raise ProtocolError("envelopes must be a list of MessageEnvelope")
    records = []
    for env in envelopes:
        t = env.type
        if t not in TASK_TYPES and t not in CONTROL_TYPES:
            raise ProtocolError("intake_records: not a protocol envelope type %r" % (t,))
        p = env.payload
        accept = t == "task.accept"
        assigned = env.task_id
        if assigned is None and task_ids:
            assigned = task_ids.get(env.message_id)
        if assigned is None and t == "task.offer":
            assigned = env.message_id
        rec = {
            "round": len(records),
            "event_type": t,
            "task_id": assigned,
            "decision_id": env.message_id,
            "actor_id": env.actor_id,
            "node_id": env.node_id,
            "correlation_id": env.correlation_id,
            "causation_id": env.causation_id,
            "timestamp": env.timestamp,
            "lease_id": p.get("lease_id") if t in ("task.accept", "task.progress") else None,
            "expiry": p.get("expiry") if accept else None,
            "outcome": ("accepted" if accept
                        else p.get("outcome") if t == "task.outcome" else None),
            "output_digest": (p.get("output_digest")
                              if t in ("task.proposal", "task.outcome") else None),
            "idempotency_key": p.get("idempotency_key"),
            "envelope_hash": envelope_hash(env),
        }
        if t == "task.offer":
            rec["objective"] = p.get("objective")
            rec["required_capabilities"] = p.get("required_capabilities")
            rec["deadline"] = p.get("deadline")
        if t in CONTROL_TYPES or t == "task.delegate":
            rec["target"] = p.get("target") if t in CONTROL_TYPES else p.get("to_agent")
        records.append(rec)
    return records


def refusal_record(reason, actor_id=None, env_hash=None, task_id=None, detail="") -> dict:
    """A server.refusal record — refused traffic is visible forever (§3.4)."""
    return {
        "event_type": "server.refusal",
        "reason": reason,
        "actor_id": actor_id,
        "task_id": task_id,
        "envelope_hash": env_hash,
        "detail": str(detail)[:300],
    }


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
