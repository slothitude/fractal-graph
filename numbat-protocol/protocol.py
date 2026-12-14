# qa/numbat-protocol/protocol.py
"""The Numbat typed agent-server protocol (numbat-protocol v0.1).

VISION-7 §5 build stage 3: offers, acceptance, progress, proposals,
delegation, review, outcomes — schemas independent of any transport, so a
Python agent, a C kernel and a future node all speak the same bytes (the
only cross-language rule is byte-identical canonical JSON; see README.md).

Fail-loud law: make_message / make_control raise ProtocolError on any
malformed type or payload. Nothing is silently repaired or dropped.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import secrets
import time
import uuid
from dataclasses import dataclass, field

ENVELOPE_VERSION = 1

TASK_TYPES = (
    "task.offer",
    "task.accept",
    "task.progress",
    "task.delegate",
    "task.proposal",
    "task.review",
    "task.outcome",
)

CONTROL_TYPES = (
    "agent.pause",
    "agent.resume",
    "agent.quarantine",
    "agent.revoke",
    "task.cancel",
)

MAX_IDEMPOTENCY_KEY = 200


class ProtocolError(RuntimeError):
    """The message itself is malformed — fail loudly."""


# --- per-type payload specs -------------------------------------------------
#
# FieldSpec.kind:  "str" | "int" | "strlist" | "hex" | "enum" | "dict"
#   required  — the key must be present in the payload
#   nullable  — an explicit None value is allowed (deadline: str|None)
#   max_len   — strings are capped in characters (fail loud past the cap)
#   fields    — dict kind: exact required sub-keys, unknown sub-keys rejected

@dataclass(frozen=True)
class FieldSpec:
    kind: str
    required: bool = True
    nullable: bool = False
    max_len: int | None = None
    choices: tuple = ()
    min_value: int | None = None
    max_value: int | None = None
    fields: dict = field(default_factory=dict)   # nested specs (dict kind)


_BUDGET_SPEC = {
    "max_steps": FieldSpec("int", min_value=1, max_value=50),
    "max_tokens": FieldSpec("int", min_value=1, max_value=100000),
}

_TASK_ID = FieldSpec("str", max_len=200)
_LEASE_ID = FieldSpec("str", max_len=200)
_ACTOR = FieldSpec("str", max_len=200)

PAYLOAD_SPECS = {
    "task.offer": {
        "objective": FieldSpec("str", max_len=2000),
        "required_capabilities": FieldSpec("strlist"),
        "deadline": FieldSpec("str", nullable=True),   # ISO-8601 or None
    },
    "task.accept": {
        "task_id": _TASK_ID,
        "lease_id": _LEASE_ID,
        "expiry": FieldSpec("str", max_len=64),
    },
    "task.progress": {
        "task_id": _TASK_ID,
        "lease_id": _LEASE_ID,
        "progress": FieldSpec("str", max_len=300),
    },
    "task.delegate": {
        "task_id": _TASK_ID,
        "to_agent": _ACTOR,
        "objective": FieldSpec("str", max_len=2000),
        "budget": FieldSpec("dict", fields=_BUDGET_SPEC),
        "required_output": FieldSpec("strlist"),
    },
    "task.proposal": {
        "task_id": _TASK_ID,
        "lease_id": _LEASE_ID,
        "proposal": FieldSpec("dict"),                 # free-form, JSON only
        "output_digest": FieldSpec("hex"),
    },
    "task.review": {
        "task_id": _TASK_ID,
        "reviewing_agent": _ACTOR,
        "proposal_digest": FieldSpec("hex"),
        "verdict": FieldSpec("enum", choices=("pass", "fail")),
        "findings": FieldSpec("str", max_len=1000),
    },
    "task.outcome": {
        "task_id": _TASK_ID,
        "outcome": FieldSpec("enum", choices=("success", "failure", "partial")),
        "output_digest": FieldSpec("hex"),
        "notes": FieldSpec("str", max_len=500),
    },
}
# control messages: exactly one target + a bounded reason
for _t in CONTROL_TYPES:
    PAYLOAD_SPECS[_t] = {"target": _ACTOR, "reason": FieldSpec("str", max_len=300)}
# every payload carries an idempotency key (auto-filled at make-time if absent,
# dedup per VISION-7 §12)
for _spec in PAYLOAD_SPECS.values():
    _spec["idempotency_key"] = FieldSpec("str", required=False,
                                         max_len=MAX_IDEMPOTENCY_KEY)


def _fail(msg_type, key, problem):
    raise ProtocolError("%s payload key %r %s" % (msg_type, key, problem))


def _check_value(msg_type, key, value, spec):
    if spec.kind == "str":
        if not isinstance(value, str):
            _fail(msg_type, key, "must be a string")
        if not value.strip():
            _fail(msg_type, key, "must be a non-empty string")
        if spec.max_len is not None and len(value) > spec.max_len:
            _fail(msg_type, key, "exceeds %d characters" % spec.max_len)
    elif spec.kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            _fail(msg_type, key, "must be an integer")
        if spec.min_value is not None and value < spec.min_value:
            _fail(msg_type, key, "is below minimum %d" % spec.min_value)
        if spec.max_value is not None and value > spec.max_value:
            _fail(msg_type, key, "is above maximum %d" % spec.max_value)
    elif spec.kind == "strlist":
        if not isinstance(value, list):
            _fail(msg_type, key, "must be a list of strings")
        for i, item in enumerate(value):
            if not isinstance(item, str) or not item.strip():
                _fail(msg_type, key, "must be a list of non-empty strings (item %d)" % i)
    elif spec.kind == "hex":
        if (not isinstance(value, str) or len(value) != 64
                or any(c not in "0123456789abcdefABCDEF" for c in value)):
            _fail(msg_type, key, "must be a 64-character sha256 hex digest")
    elif spec.kind == "enum":
        if not isinstance(value, str) or value not in spec.choices:
            _fail(msg_type, key, "must be one of %s" % (list(spec.choices),))
    elif spec.kind == "dict":
        if not isinstance(value, dict):
            _fail(msg_type, key, "must be an object")
        try:
            json.dumps(value)
        except (TypeError, ValueError):
            _fail(msg_type, key, "must be JSON-serializable")
        if spec.fields:  # spec'd dict (budget); empty fields = free-form JSON
            for name, nested in spec.fields.items():
                if name not in value:
                    _fail(msg_type, key, "is missing required sub-key %r" % name)
                _check_value(msg_type, "%s.%s" % (key, name), value[name], nested)
            unknown = set(value) - set(spec.fields)
            if unknown:
                _fail(msg_type, key, "has unknown sub-keys %s" % sorted(unknown))
    else:  # pragma: no cover - spec table is static
        raise ProtocolError("internal: unknown field kind %r" % spec.kind)


def _validate_payload(msg_type, payload):
    spec = PAYLOAD_SPECS.get(msg_type)
    if spec is None:
        raise ProtocolError("unknown message type %r" % msg_type)
    if not isinstance(payload, dict):
        raise ProtocolError("%s payload must be a dict" % msg_type)
    unknown = set(payload) - set(spec)
    if unknown:
        raise ProtocolError("%s payload has unknown keys %s" % (msg_type, sorted(unknown)))
    for key, fs in spec.items():
        if key not in payload:
            if fs.required:
                raise ProtocolError("%s payload missing required key %r" % (msg_type, key))
            continue
        value = payload[key]
        if value is None:
            if not fs.nullable:
                _fail(msg_type, key, "must not be None")
            continue
        _check_value(msg_type, key, value, fs)


# --- the envelope -----------------------------------------------------------

@dataclass
class MessageEnvelope:
    message_id: str
    type: str
    version: int
    timestamp: float                  # unix seconds
    actor_id: str
    node_id: str
    task_id: str | None
    correlation_id: str | None        # trace root
    causation_id: str | None          # direct parent message_id
    payload: dict
    previous_hash: str | None = None  # caller-chained ledger link
    signature: str | None = None


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _hash_body(env) -> dict:
    return {f.name: getattr(env, f.name)
            for f in dataclasses.fields(MessageEnvelope) if f.name != "signature"}


def envelope_hash(env) -> str:
    """sha256 hex over the canonical JSON of the envelope EXCLUDING signature.

    The per-message integrity hash: any change to any field (payload, chain
    link, ids) changes it. previous_hash links envelopes into a chain.
    """
    return hashlib.sha256(_canonical(_hash_body(env)).encode("utf-8")).hexdigest()


def sign(env, key: bytes) -> MessageEnvelope:
    """Seal the envelope: signature = sha256(canonical body bytes + key)."""
    if not isinstance(key, (bytes, bytearray)) or not key:
        raise ProtocolError("signing key must be non-empty bytes")
    body = _canonical(_hash_body(env)).encode("utf-8")
    env.signature = hashlib.sha256(body + bytes(key)).hexdigest()
    return env


def verify(env, key: bytes) -> bool:
    """True only if the signature matches the envelope body under this key."""
    if not isinstance(key, (bytes, bytearray)) or not key:
        return False
    if not isinstance(env.signature, str) or not env.signature:
        return False
    body = _canonical(_hash_body(env)).encode("utf-8")
    expected = hashlib.sha256(body + bytes(key)).hexdigest()
    return secrets.compare_digest(expected, env.signature)


# --- constructors -----------------------------------------------------------

def _require_actor(msg_type, actor_id):
    if not isinstance(actor_id, str) or not actor_id.strip():
        raise ProtocolError("%s: actor_id must be a non-empty string" % msg_type)


def make_message(msg_type, actor_id, node_id, task_id, payload, causation_id=None):
    """Build + validate a task envelope (unsigned; call sign() to seal it).

    causation_id may be the parent MessageEnvelope — then causation_id is its
    message_id and the parent's correlation_id continues the trace — or a
    bare message_id string (cites the cause, starts a fresh trace), or None.
    """
    if msg_type not in TASK_TYPES:
        raise ProtocolError(
            "make_message needs a task type in %s (got %r); control types go "
            "through make_control" % (list(TASK_TYPES), msg_type))
    _require_actor(msg_type, actor_id)
    if not isinstance(node_id, str) or not node_id.strip():
        raise ProtocolError("%s: node_id must be a non-empty string" % msg_type)
    correlation_id = None
    if isinstance(causation_id, MessageEnvelope):
        correlation_id = causation_id.correlation_id
        causation_id = causation_id.message_id
    elif causation_id is not None and (not isinstance(causation_id, str)
                                       or not causation_id.strip()):
        raise ProtocolError("causation_id must be a non-empty string, a parent "
                            "MessageEnvelope, or None")
    payload = dict(payload)
    _validate_payload(msg_type, payload)
    if "idempotency_key" not in payload:
        payload["idempotency_key"] = uuid.uuid4().hex
    if task_id is None:
        task_id = payload.get("task_id")
    elif payload.get("task_id") not in (None, task_id):
        raise ProtocolError("payload task_id %r disagrees with envelope task_id %r"
                            % (payload.get("task_id"), task_id))
    if task_id is not None and not isinstance(task_id, str):
        raise ProtocolError("task_id must be a string or None")
    return MessageEnvelope(
        message_id=uuid.uuid4().hex,
        type=msg_type,
        version=ENVELOPE_VERSION,
        timestamp=time.time(),
        actor_id=actor_id,
        node_id=node_id,
        task_id=task_id,
        correlation_id=correlation_id or uuid.uuid4().hex,
        causation_id=causation_id,
        payload=payload,
    )


def make_control(msg_type, actor_id, target, reason, authority_token):
    """Build + seal a CONTROL envelope. Control is authority-gated.

    The authority organ's token is REQUIRED (non-empty str) and it is the
    signing key: an agent holding no token can neither create nor forge a
    control message, and receivers verify control envelopes with the
    authority key. The token itself never travels on the wire.
    task.cancel additionally links envelope.task_id to the target task.
    """
    if msg_type not in CONTROL_TYPES:
        raise ProtocolError("make_control needs a control type in %s (got %r)"
                            % (list(CONTROL_TYPES), msg_type))
    if not isinstance(authority_token, str) or not authority_token.strip():
        raise ProtocolError(
            "%s: control messages REQUIRE a non-empty authority_token — "
            "agents cannot fabricate control messages" % msg_type)
    _require_actor(msg_type, actor_id)
    payload = {"target": target, "reason": reason}
    _validate_payload(msg_type, payload)
    payload["idempotency_key"] = uuid.uuid4().hex
    env = MessageEnvelope(
        message_id=uuid.uuid4().hex,
        type=msg_type,
        version=ENVELOPE_VERSION,
        timestamp=time.time(),
        actor_id=actor_id,
        node_id="authority",          # issued on behalf of the authority organ
        task_id=target if msg_type == "task.cancel" else None,
        correlation_id=uuid.uuid4().hex,
        causation_id=None,
        payload=payload,
    )
    return sign(env, authority_token.encode("utf-8"))


# --- leases -----------------------------------------------------------------

@dataclass
class Lease:
    lease_id: str
    task_id: str
    agent_id: str
    expires: float                    # unix seconds; dead at/after this instant
    idempotency_key: str = ""


def lease_valid(lease, now) -> bool:
    """True only while now < expires — an expired lease never revives."""
    return float(now) < float(lease.expires)
