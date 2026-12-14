# qa/numbat-protocol/agent_server.py
"""AgentServer — the numbat-protocol server core (SPEC-38 M0-M2).

One process that speaks the typed envelope vocabulary over a wire: it
validates, verifies, dedups, routes, leases, records. It never executes
work and never calls a model.

Stateless-core law: ALL durable state lives in the hash-bound jev_abi
ledger (NUMBAT_AGENT_LEDGER, default workspace/agent-ledger.jsonl beside
this file). In-memory only: inbox queues, the live lease table, the dedup
index, the pause/quarantine set, the delivery cursor — each rebuilt by
boot replay at construction (M2), from intake_records alone.

Fail-loud law: a bad/missing signature is a 401 PLUS a server.refusal
ledger record; a control envelope without a valid authority signature is
NEVER dispatched. Closed enums on the wire; no free prose from deciders.
The server invents no task content: a re-offer replays the ORIGINAL
objective verbatim with the same correlation_id and a FRESH idempotency
key (cap 3 re-offers per correlation_id, then a task-failed ledger record).

Task identity: a task.offer whose envelope.task_id is None takes its own
message_id as the task_id — the offered envelope is delivered verbatim
(the bytes a client hashes are the bytes it posts), so an agent learns the
task_id from the offer's message_id and cites it in task.accept and friends.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

_QA_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _QA_ROOT not in sys.path:
    sys.path.insert(0, _QA_ROOT)
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jev_abi import Ledger

import ledger_bridge
from protocol import (CONTROL_TYPES, ENVELOPE_VERSION, TASK_TYPES, Lease,
                      MessageEnvelope, ProtocolError, _validate_payload,
                      envelope_hash, lease_valid, sign, verify)

SERVER_IMPL = "numbat-agent-server"
DEFAULT_PORT = 8140
DEFAULT_HOST = "127.0.0.1"

# policy numbers (SPEC-38 §5.3: proposed defaults from existing canon,
# owner-tunable, never magic)
INBOX_MAX = 200              # seam precedent (numbat-godot deque 200)
MAX_INFLIGHT = 2             # fleet canon per-agent in-flight default
MAX_LEASE_S = 1800.0
DELEGATION_DEPTH_MAX = 2
REOFFER_CAP = 3              # re-offers per correlation_id before task-failed
MAX_WAIT_S = 20.0            # long-poll ceiling

# closed error enums on the wire (SPEC-38 §3.2). "unknown-path" and
# "internal" are routing/transport-level (no such endpoint, unexpected
# server fault); every envelope-level failure uses the spec's nine.
ERRORS = ("bad-json", "bad-envelope", "unknown-key", "bad-signature",
          "control-no-authority", "actor-blocked", "unknown-task",
          "lease-conflict", "inbox-overflow", "unknown-path", "internal")
# refusal reasons that get a server.refusal ledger record
REFUSAL_REASONS = ("bad-signature", "control-no-authority", "actor-blocked",
                   "inbox-overflow")

_ENV_FIELDS = ("message_id", "type", "version", "timestamp", "actor_id",
               "node_id", "task_id", "correlation_id", "causation_id",
               "payload", "previous_hash", "signature")


def _err(status, error, detail=""):
    assert error in ERRORS, error          # closed enums, loud at dev time
    return {"status": status,
            "body": {"ok": False, "error": error, "detail": str(detail)[:300]}}


def _accepted(env, task_id, queued):
    return {"status": 202,
            "body": {"ok": True, "duplicate": False,
                     "message_id": env.message_id,
                     "task_id": task_id,
                     "envelope_hash": envelope_hash(env),
                     "queued": bool(queued)}}


def _key_bytes(key, name):
    if isinstance(key, str):
        key = key.encode("utf-8")
    if not isinstance(key, (bytes, bytearray)) or not key:
        raise RuntimeError(
            "%s must be non-empty str/bytes — keys are minted by the OWNER "
            "out-of-band and never accepted from a client (SPEC-38 §3.4)" % name)
    return bytes(key)


def _iso_to_unix(s):
    """ISO-8601 -> unix seconds; None if unparsable. Naive strings = UTC."""
    try:
        dt = datetime.datetime.fromisoformat(str(s).strip())
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


class ManifestError(RuntimeError):
    """The agent manifest file is malformed — the registry fails loud."""


class AgentManifest:
    """Static agent registry (SPEC-38 §3.6), owned by the fleet manager.

    agent_id -> {"capabilities": frozenset, "max_concurrent_tasks": int,
    "max_lease_s": float}. Immutable once loaded; a changed file becomes a
    NEW manifest at the next drain (reload-on-mtime), never a mutation.
    """

    def __init__(self, agents, path=None):
        self.agents = agents
        self.path = path
        self.mtime = os.stat(path).st_mtime if path else None

    def max_lease_s(self, agent_id, default):
        entry = self.agents.get(agent_id)
        return entry["max_lease_s"] if entry else default

    def inflight_cap(self, agent_id, default):
        entry = self.agents.get(agent_id)
        return entry["max_concurrent_tasks"] if entry else default


def load_manifest(path, max_inflight=MAX_INFLIGHT, max_lease_s=MAX_LEASE_S):
    """Parse the manifest JSON — fail loud on any shape fault.

    Closed shape: {"agents": [{"agent_id", "capabilities"[,
    "max_concurrent_tasks", "max_lease_s"]}]} — unknown keys, duplicate
    agent_ids and bad types are ManifestError, never silently repaired.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except OSError as exc:
        raise ManifestError("manifest %s unreadable: %s" % (path, exc))
    except ValueError as exc:
        raise ManifestError("manifest %s is not valid JSON: %s" % (path, exc))
    if (not isinstance(raw, dict) or set(raw) != {"agents"}
            or not isinstance(raw["agents"], list)):
        raise ManifestError('manifest %s must be {"agents": [...]}' % path)
    agents = {}
    for i, ent in enumerate(raw["agents"]):
        if not isinstance(ent, dict):
            raise ManifestError("manifest agent #%d must be an object" % i)
        unknown = set(ent) - {"agent_id", "capabilities",
                              "max_concurrent_tasks", "max_lease_s"}
        if unknown:
            raise ManifestError("manifest agent #%d has unknown keys %s"
                                % (i, sorted(unknown)))
        aid = ent.get("agent_id")
        if not isinstance(aid, str) or not aid.strip():
            raise ManifestError("manifest agent #%d needs a non-empty agent_id" % i)
        if aid in agents:
            raise ManifestError("manifest lists agent %r twice" % aid)
        caps = ent.get("capabilities", [])
        if (not isinstance(caps, list)
                or not all(isinstance(c, str) and c.strip() for c in caps)):
            raise ManifestError("manifest agent %r: capabilities must be a "
                                "list of non-empty strings" % aid)
        cap_n = ent.get("max_concurrent_tasks", max_inflight)
        if isinstance(cap_n, bool) or not isinstance(cap_n, int) or cap_n < 1:
            raise ManifestError("manifest agent %r: max_concurrent_tasks must "
                                "be an integer >= 1" % aid)
        mls = ent.get("max_lease_s", max_lease_s)
        if isinstance(mls, bool) or not isinstance(mls, (int, float)) or mls <= 0:
            raise ManifestError("manifest agent %r: max_lease_s must be a "
                                "positive number" % aid)
        agents[aid] = {"capabilities": frozenset(caps),
                       "max_concurrent_tasks": int(cap_n),
                       "max_lease_s": float(mls)}
    return AgentManifest(agents, path=path)


def _offer_env_from_record(rec):
    """Rebuild the offer envelope template from its intake ledger record.

    The record carries the offer verbatim (objective, required_capabilities,
    deadline) plus every hashed envelope field, so the server invents no
    task content. A record missing any of it is a broken ledger — fail loud.
    """
    try:
        payload = {"objective": rec["objective"],
                   "required_capabilities": rec["required_capabilities"],
                   "deadline": rec.get("deadline"),
                   "idempotency_key": rec["idempotency_key"]}
        return MessageEnvelope(
            message_id=rec["decision_id"], type="task.offer",
            version=ENVELOPE_VERSION, timestamp=float(rec["timestamp"]),
            actor_id=rec["actor_id"], node_id=rec["node_id"],
            task_id=rec.get("task_id"), correlation_id=rec.get("correlation_id"),
            causation_id=rec.get("causation_id"), payload=payload)
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("boot replay: malformed task.offer ledger record "
                           "%r: %s" % (rec.get("decision_id"), exc))


def default_ledger_path():
    env = os.environ.get("NUMBAT_AGENT_LEDGER")
    if env:
        return env
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "workspace", "agent-ledger.jsonl")


def _envelope_from_dict(raw):
    """Flat JSON object -> MessageEnvelope, fail loud on any shape fault."""
    if not isinstance(raw, dict):
        return None, _err(400, "bad-envelope",
                          "body must be ONE flat envelope JSON object")
    unknown = set(raw) - set(_ENV_FIELDS)
    if unknown:
        return None, _err(400, "unknown-key",
                          "unknown top-level keys %s" % sorted(unknown))
    missing = [f for f in _ENV_FIELDS[:10] if f not in raw]
    if missing:
        return None, _err(400, "bad-envelope",
                          "missing envelope fields %s" % missing)
    if not isinstance(raw["message_id"], str) or not raw["message_id"].strip():
        return None, _err(400, "bad-envelope", "message_id must be a non-empty string")
    if not isinstance(raw["type"], str):
        return None, _err(400, "bad-envelope", "type must be a string")
    if isinstance(raw["version"], bool) or not isinstance(raw["version"], int):
        return None, _err(400, "bad-envelope", "version must be an integer")
    if isinstance(raw["timestamp"], bool) or not isinstance(raw["timestamp"], (int, float)):
        return None, _err(400, "bad-envelope", "timestamp must be unix seconds")
    for f in ("actor_id", "node_id"):
        if not isinstance(raw[f], str) or not raw[f].strip():
            return None, _err(400, "bad-envelope", "%s must be a non-empty string" % f)
    for f in ("task_id", "correlation_id", "causation_id", "previous_hash", "signature"):
        if raw.get(f) is not None and not isinstance(raw[f], str):
            return None, _err(400, "bad-envelope", "%s must be a string or null" % f)
    if not isinstance(raw["payload"], dict):
        return None, _err(400, "bad-envelope", "payload must be an object")
    env = MessageEnvelope(**{f: raw.get(f) for f in _ENV_FIELDS})
    return env, None


class _Task:
    __slots__ = ("task_id", "correlation_id", "originator", "state",
                 "offer_env", "reoffers", "fresh_needed", "delegate_depth")

    def __init__(self, task_id, correlation_id, originator, offer_env):
        self.task_id = task_id
        self.correlation_id = correlation_id
        self.originator = originator
        self.offer_env = offer_env
        self.state = "queued"          # queued|offered|leased|done|failed|cancelled
        self.reoffers = 0
        self.fresh_needed = False
        self.delegate_depth = 0


class AgentServer:
    """The server core: intake, dedup, leases, routing, refusal records.

    now is injectable (tests freeze the clock); dispatch is an injectable
    delivery sink — signature dispatch(agent_id, envelope), returning False
    to mean "not delivered" (inbox overflow). The default sink delivers
    into bounded per-agent inboxes drained by poll_inbox.
    """

    def __init__(self, ledger_path=None, task_key=None, authority_token=None,
                 now=None, dispatch=None, max_lease_s=MAX_LEASE_S,
                 max_inflight=MAX_INFLIGHT, inbox_max=INBOX_MAX,
                 delegation_depth_max=DELEGATION_DEPTH_MAX,
                 reoffer_cap=REOFFER_CAP, manifest_path=None):
        self._task_key = _key_bytes(task_key, "NUMBAT_TASK_KEY")
        self._authority_token = _key_bytes(authority_token, "NUMBAT_AUTHORITY_TOKEN")
        self.now = now or time.time
        self.max_lease_s = float(max_lease_s)
        self.max_inflight = int(max_inflight)
        self.inbox_max = int(inbox_max)
        self.delegation_depth_max = int(delegation_depth_max)
        self.reoffer_cap = int(reoffer_cap)
        self.ledger = Ledger(ledger_path or default_ledger_path())
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._dispatch = dispatch or self._deliver
        # in-memory state, rebuilt by boot replay at construction (M2)
        self._dedup = {}           # (actor_id, type, idempotency_key) -> message_id
        self._tasks = {}           # task_id -> _Task
        self._leases = {}          # lease_id -> Lease (live only)
        self._dead_leases = set()  # expired/completed lease_ids — never re-validate
        self._blocked = set()      # paused/quarantined/revoked actor_ids
        self._suspended = set()    # overflow-suspended from new offers
        self._known_agents = set()
        self._inboxes = {}         # agent_id -> [(seq, envelope)]
        self._seq = 0
        self._acked = {}           # agent_id -> highest acked inbox seq
        self._manifest = (load_manifest(manifest_path,
                                        max_inflight=self.max_inflight,
                                        max_lease_s=self.max_lease_s)
                          if manifest_path else None)
        self._boot_replay_locked()

    # --- intake (§3.3) ------------------------------------------------------

    def submit(self, raw):
        """Intake one envelope (dict from the wire or MessageEnvelope).

        Returns {"status": int, "body": dict} — the HTTP layer writes it
        as-is; core tests assert on it directly.
        """
        with self._cond:
            self._sweep_locked()
            return self._intake_locked(raw)

    def _intake_locked(self, raw):
        if isinstance(raw, MessageEnvelope):
            env = raw
        else:
            env, err = _envelope_from_dict(raw)
            if err is not None:
                return err
        # 1. shape: closed type family + protocol version
        if env.type not in TASK_TYPES and env.type not in CONTROL_TYPES:
            return _err(400, "bad-envelope", "unknown type %r" % (env.type,))
        if env.version != ENVELOPE_VERSION:
            return _err(400, "bad-envelope",
                        "unsupported envelope version %r" % (env.version,))
        # 2. payload validation via the existing PAYLOAD_SPECS
        try:
            _validate_payload(env.type, dict(env.payload))
        except ProtocolError as exc:
            return _err(400, "bad-envelope", exc)
        idem = env.payload.get("idempotency_key")
        if not isinstance(idem, str) or not idem.strip():
            return _err(400, "bad-envelope",
                        "payload requires a non-empty idempotency_key")
        # 3. family branch: task key vs authority token; failure = 401 + refusal
        if env.type in TASK_TYPES:
            if not verify(env, self._task_key):
                return self._refused_locked(
                    401, "bad-signature", env,
                    "task envelope fails verify() under the task key")
        else:
            if not verify(env, self._authority_token):
                return self._refused_locked(
                    401, "control-no-authority", env,
                    "control envelope fails verify() under the authority "
                    "token — never dispatched")
        # 4. idempotency: duplicate -> 200 duplicate, nothing re-executed
        dkey = (env.actor_id, env.type, idem)
        dup = self._dedup.get(dkey)
        if dup is not None:
            return {"status": 200,
                    "body": {"ok": True, "duplicate": True, "message_id": dup}}
        # 5. actor state: paused/quarantined -> 403 + refusal
        if env.actor_id in self._blocked:
            return self._refused_locked(
                403, "actor-blocked", env,
                "actor %r is paused/quarantined" % env.actor_id)
        # task scoping: every non-offer task type must cite a known task
        if env.type == "task.offer":
            task_id = env.task_id or env.message_id
            existing = self._tasks.get(task_id)
            if existing is not None and existing.offer_env.message_id != env.message_id:
                return _err(400, "bad-envelope",
                            "task_id %r already belongs to another offer" % task_id)
        elif env.type in CONTROL_TYPES and env.type != "task.cancel":
            task_id = None
        else:
            task_id = env.task_id
            if not task_id or task_id not in self._tasks:
                return _err(409, "unknown-task", "no known task %r" % (task_id,))
        # 6. accept: ONE intake ledger record IS the durable dedup record
        rec = ledger_bridge.intake_records([env], task_ids={env.message_id: task_id})[0]
        self.ledger.append(rec)
        self._dedup[dkey] = env.message_id
        # 7. route and/or apply the control effect
        return self._route_locked(env, task_id)

    def _refused_locked(self, status, reason, env, detail):
        assert reason in REFUSAL_REASONS, reason
        self.ledger.append(ledger_bridge.refusal_record(
            reason, actor_id=env.actor_id, env_hash=envelope_hash(env),
            task_id=env.task_id, detail=detail))
        return _err(status, reason, detail)

    # --- routing (§3.6: manifest registry + capability match, M2) ------------

    def _route_locked(self, env, task_id):
        if env.type == "task.offer":
            return self._offer_locked(env, task_id)
        if env.type == "task.accept":
            return self._accept_locked(env, task_id)
        if env.type == "task.progress":
            return self._progress_locked(env, task_id)
        if env.type == "task.delegate":
            return self._delegate_locked(env, task_id)
        if env.type == "task.proposal":
            return self._forward_locked(env, task_id)
        if env.type == "task.review":
            return self._forward_locked(env, task_id)
        if env.type == "task.outcome":
            return self._outcome_locked(env, task_id)
        return self._control_locked(env, task_id)

    def _pick_agent_locked(self, required_capabilities=()):
        """M2 routing: a manifest agent COVERING required_capabilities, under
        its in-flight cap, not blocked, not suspended. None -> the task stays
        queued (retried on every inbox drain and manifest reload).

        Without a configured manifest the loopback default stands (the v0.1
        pick: first known eligible agent, fleet caps) — the manifest is the
        fleet manager's artifact, optional on a single-loopback rig.
        """
        required = frozenset(required_capabilities or ())
        if self._manifest is not None:
            for agent_id in sorted(self._manifest.agents):
                entry = self._manifest.agents[agent_id]
                if not required <= entry["capabilities"]:
                    continue
                if self._ineligible_locked(agent_id,
                                           entry["max_concurrent_tasks"]):
                    continue
                return agent_id
            return None
        for agent_id in sorted(self._known_agents):
            if not self._ineligible_locked(agent_id, self.max_inflight):
                return agent_id
        return None

    def _ineligible_locked(self, agent_id, cap):
        """Blocked / overflow-suspended / at its in-flight cap -> no new offers."""
        if agent_id in self._blocked or agent_id in self._suspended:
            return True
        live = sum(1 for l in self._leases.values() if l.agent_id == agent_id)
        return live >= cap

    def _dispatch_offer_locked(self, task):
        """Try to move a queued task to an agent's inbox. True if delivered."""
        if task.state != "queued":
            return False
        required = task.offer_env.payload.get("required_capabilities") or ()
        target = self._pick_agent_locked(required)
        if target is None:
            return False                     # stays queued, retried on every drain
        if task.fresh_needed:
            env = self._mint_reoffer_locked(task)
        else:
            env = task.offer_env
        if self._dispatch(target, env) is False:
            return False                     # overflow refusal already ledgered
        task.state = "offered"
        return True

    def _mint_reoffer_locked(self, task):
        """Re-offer the ORIGINAL objective verbatim: same correlation_id,
        fresh idempotency_key, fresh message_id — signed with the task key."""
        orig = task.offer_env
        payload = dict(orig.payload)
        payload["idempotency_key"] = uuid.uuid4().hex
        env = MessageEnvelope(
            message_id=uuid.uuid4().hex, type="task.offer",
            version=ENVELOPE_VERSION, timestamp=float(self.now()),
            actor_id=orig.actor_id, node_id=orig.node_id,
            task_id=task.task_id, correlation_id=task.correlation_id,
            causation_id=orig.message_id, payload=payload, previous_hash=None)
        sign(env, self._task_key)
        self.ledger.append(ledger_bridge.intake_records(
            [env], task_ids={env.message_id: task.task_id})[0])
        self._dedup[(env.actor_id, env.type, payload["idempotency_key"])] = env.message_id
        task.fresh_needed = False
        return env

    def _offer_locked(self, env, task_id):
        task = self._tasks.get(task_id)
        if task is None:
            task = _Task(task_id, env.correlation_id, env.actor_id, env)
            self._tasks[task_id] = task
        delivered = self._dispatch_offer_locked(task)
        return _accepted(env, task_id, queued=not delivered)

    def _accept_locked(self, env, task_id):
        task = self._tasks[task_id]
        if task.state != "offered":
            return _err(409, "lease-conflict",
                        "task %r is %s, not open for acceptance" % (task_id, task.state))
        lease_id = env.payload["lease_id"]
        if lease_id in self._leases or lease_id in self._dead_leases:
            return _err(409, "lease-conflict",
                        "lease_id %r is already used (live or dead)" % lease_id)
        live = sum(1 for l in self._leases.values() if l.agent_id == env.actor_id)
        if live >= self.max_inflight:
            return _err(409, "lease-conflict",
                        "agent %r is at the in-flight cap (%d)"
                        % (env.actor_id, self.max_inflight))
        expires = _iso_to_unix(env.payload["expiry"])
        now = float(self.now())
        max_lease = (self._manifest.max_lease_s(env.actor_id, self.max_lease_s)
                     if self._manifest else self.max_lease_s)
        if expires is None or not (now < expires <= now + max_lease):
            return _err(409, "lease-conflict",
                        "expiry must be ISO-8601 with now < expiry <= now + %gs"
                        % max_lease)
        self._leases[lease_id] = Lease(lease_id=lease_id, task_id=task_id,
                                       agent_id=env.actor_id, expires=expires,
                                       idempotency_key=env.payload["idempotency_key"])
        task.state = "leased"
        self._dispatch(task.originator, env)
        return _accepted(env, task_id, queued=False)

    def _progress_locked(self, env, task_id):
        task = self._tasks[task_id]
        lease = self._leases.get(env.payload["lease_id"])
        if lease is None or lease.task_id != task_id:
            return _err(409, "lease-conflict",
                        "no live lease %r for task %r"
                        % (env.payload["lease_id"], task_id))
        lease.expires = float(self.now()) + self.max_lease_s   # progress RENEWS
        self._dispatch(task.originator, env)
        return _accepted(env, task_id, queued=False)

    def _delegate_locked(self, env, task_id):
        task = self._tasks[task_id]
        task.delegate_depth += 1
        if task.delegate_depth > self.delegation_depth_max:
            task.delegate_depth -= 1
            return _err(400, "bad-envelope",
                        "delegation depth exceeds %d" % self.delegation_depth_max)
        self._dispatch(env.payload["to_agent"], env)
        return _accepted(env, task_id, queued=False)

    def _forward_locked(self, env, task_id):
        """proposal / review: work-in-progress traffic to the originator."""
        task = self._tasks[task_id]
        self._dispatch(task.originator, env)
        return _accepted(env, task_id, queued=False)

    def _outcome_locked(self, env, task_id):
        task = self._tasks[task_id]
        if task.state in ("done", "failed", "cancelled"):
            return _err(409, "lease-conflict",
                        "task %r is already %s" % (task_id, task.state))
        task.state = "done" if env.payload["outcome"] in ("success", "partial") else "failed"
        self._close_lease_locked(task_id)
        self._dispatch(task.originator, env)
        return _accepted(env, task_id, queued=False)

    def _control_locked(self, env, task_id):
        target = env.payload["target"]
        if env.type == "task.cancel":
            task = self._tasks[task_id]
            if task.state in ("done", "failed", "cancelled"):
                return _err(409, "lease-conflict",
                            "task %r is already %s" % (task_id, task.state))
            task.state = "cancelled"
            self._close_lease_locked(task_id)
            inbox_target = task.originator      # the task's originator learns of it
        else:
            if env.type in ("agent.pause", "agent.quarantine", "agent.revoke"):
                self._blocked.add(target)
            elif env.type == "agent.resume":
                self._blocked.discard(target)
            inbox_target = target
        delivered = self._dispatch(inbox_target, env) is not False
        return _accepted(env, task_id, queued=not delivered)

    def _close_lease_locked(self, task_id):
        for lease_id, lease in list(self._leases.items()):
            if lease.task_id == task_id:
                del self._leases[lease_id]
                self._dead_leases.add(lease_id)

    # --- sweeper (§3.6): expiry at every intake and drain -------------------

    def _sweep_locked(self):
        now = float(self.now())
        for lease_id, lease in list(self._leases.items()):
            if lease_valid(lease, now):
                continue
            del self._leases[lease_id]           # an expired lease never revives
            self._dead_leases.add(lease_id)
            task = self._tasks.get(lease.task_id)
            self.ledger.append({
                "event_type": "lease.expired",
                "task_id": lease.task_id,
                "lease_id": lease_id,
                "agent_id": lease.agent_id,
                "correlation_id": task.correlation_id if task else None,
            })
            if task is None or task.state != "leased":
                continue
            self._requeue_locked(task)

    def _requeue_locked(self, task):
        """Retry-elsewhere (§3.6): the task returns to the pool for a re-offer
        of the ORIGINAL objective verbatim with a FRESH idempotency key; past
        the cap it closes with a ledger task-failed record."""
        if task.reoffers >= self.reoffer_cap:
            task.state = "failed"
            self.ledger.append({
                "event_type": "task-failed",
                "task_id": task.task_id,
                "correlation_id": task.correlation_id,
                "reason": "reoffer-cap-exceeded",
            })
            return
        task.reoffers += 1
        task.fresh_needed = True
        task.state = "queued"                # back to the pool

    def _drain_locked(self):
        self._maybe_reload_manifest_locked()
        for task_id in sorted(self._tasks):
            self._dispatch_offer_locked(self._tasks[task_id])

    def _maybe_reload_manifest_locked(self):
        """Retry queued offers on manifest reload (§3.6): a changed manifest
        file swaps the registry and the next drain offers to the new targets.
        A vanished file keeps the last registry; a malformed one fails loud."""
        m = self._manifest
        if m is None or m.path is None:
            return
        try:
            mtime = os.stat(m.path).st_mtime
        except OSError:
            return
        if m.mtime is not None and mtime == m.mtime:
            return
        self._manifest = load_manifest(m.path, max_inflight=self.max_inflight,
                                       max_lease_s=self.max_lease_s)

    # --- M2 boot replay (§3.3): the ledger is the only durable state --------

    def _boot_replay_locked(self):
        """Rebuild ALL durable state from the hash-bound ledger at boot: the
        dedup index, the pause/quarantine set, the task table (offers with
        their objective/capabilities/deadline verbatim from intake_records).
        Tasks with an offer but no outcome/cancel record return to the pool
        and are re-offered with FRESH idempotency keys — a restart never
        re-executes a delivered message and never strands a task."""
        offer_counts = {}
        for rec in self.ledger.iter_records():
            et = rec.get("event_type")
            if et in TASK_TYPES or et in CONTROL_TYPES:
                key = rec.get("idempotency_key")
                if isinstance(key, str) and key:
                    self._dedup[(rec.get("actor_id"), et, key)] = rec.get("decision_id")
            if et == "task.offer":
                task_id = rec.get("task_id") or rec.get("decision_id")
                self._tasks[task_id] = _Task(
                    task_id, rec.get("correlation_id"), rec.get("actor_id"),
                    _offer_env_from_record(rec))
                offer_counts[task_id] = offer_counts.get(task_id, 0) + 1
            elif et == "task.outcome":
                task = self._tasks.get(rec.get("task_id"))
                if task is not None:
                    task.state = ("done" if rec.get("outcome") in ("success", "partial")
                                  else "failed")
            elif et == "task.cancel":
                task = self._tasks.get(rec.get("task_id"))
                if task is not None:
                    task.state = "cancelled"
            elif et == "task-failed":
                task = self._tasks.get(rec.get("task_id"))
                if task is not None:
                    task.state = "failed"
            elif et == "task.delegate":
                task = self._tasks.get(rec.get("task_id"))
                if task is not None:
                    task.delegate_depth += 1
            elif et in ("agent.pause", "agent.quarantine", "agent.revoke"):
                if rec.get("target"):
                    self._blocked.add(rec["target"])
            elif et == "agent.resume":
                self._blocked.discard(rec.get("target"))
        for task in self._tasks.values():
            if task.state in ("done", "failed", "cancelled"):
                continue
            reoffers = offer_counts.get(task.task_id, 1) - 1  # already ledgered
            if reoffers >= self.reoffer_cap:
                task.reoffers = reoffers
                task.state = "failed"
                self.ledger.append({
                    "event_type": "task-failed",
                    "task_id": task.task_id,
                    "correlation_id": task.correlation_id,
                    "reason": "reoffer-cap-exceeded",
                })
            else:
                task.reoffers = reoffers
                task.state = "queued"            # back to the pool...
                task.fresh_needed = True         # ...re-offered, FRESH key

    # --- delivery sink + inbox (§3.2 /v1/inbox) ------------------------------

    def _deliver(self, agent_id, env):
        """Default dispatch sink: bounded per-agent inbox. Overflow NEVER
        drops silently (§3.6): the refusal is ledgered, the agent is
        suspended from new offers until it drains, and the oldest unacked
        task.offer returns to the pool to be re-offered elsewhere."""
        with self._cond:
            self._known_agents.add(agent_id)
            inbox = self._inboxes.setdefault(agent_id, [])
            if len(inbox) >= self.inbox_max:
                self._overflow_locked(agent_id, inbox, env)
                return False
            self._seq += 1
            inbox.append((self._seq, env))
            self._cond.notify_all()
            return True

    def _overflow_locked(self, agent_id, inbox, incoming):
        """Overflow: loud refusal + suspension; the OLDEST UNACKED offer
        (an ack is a poll with since past its seq) goes back to the pool."""
        acked = self._acked.get(agent_id, 0)
        evicted = None
        for pair in inbox:                   # inbox order == delivery order
            if pair[0] <= acked:
                continue                     # already consumed by the client
            if pair[1].type == "task.offer":
                evicted = pair
                break                        # only the oldest unacked offer
        detail = ("inbox full at %d envelopes; agent suspended from new offers"
                  % self.inbox_max)
        if evicted is not None:
            inbox.remove(evicted)
            held = evicted[1]
            task = self._tasks.get(held.task_id or held.message_id)
            if task is not None and task.state == "offered":
                self._requeue_locked(task)
            detail += ("; oldest unacked offer %s returned to the pool"
                       % held.message_id)
        self.ledger.append(ledger_bridge.refusal_record(
            "inbox-overflow", actor_id=agent_id,
            env_hash=envelope_hash(incoming), detail=detail))
        self._suspended.add(agent_id)

    def poll_inbox(self, agent_id, since=0, wait_s=0.0):
        """Long-poll one agent's inbox: {"events": [envelope...], "last": cursor}.

        The delivery cursor is in-memory and resets at boot (§7): clients
        treat since=0 as "resync from the ledger view", not "replay".
        """
        since = int(since or 0)
        wait_s = min(max(float(wait_s or 0.0), 0.0), MAX_WAIT_S)
        deadline = time.time() + wait_s      # the WAIT is wall-clock; the
        with self._cond:                     # fake clock only drives lease math
            self._known_agents.add(agent_id)
            if since > self._acked.get(agent_id, 0):
                self._acked[agent_id] = since   # the client acked all seq <= since
            events = []
            while True:
                self._sweep_locked()
                self._drain_locked()
                inbox = self._inboxes.get(agent_id, [])
                events = [(s, e) for (s, e) in inbox if s > since]
                if events or time.time() >= deadline:
                    break
                self._cond.wait(max(0.0, min(0.25, deadline - time.time())))
            if agent_id in self._suspended and len(inbox) < self.inbox_max:
                self._suspended.discard(agent_id)   # drained -> offers resume
            last = since
            if inbox:
                last = max(last, max(s for s, _ in inbox))
            return {"events": [dataclasses.asdict(e) for _, e in events],
                    "last": last}

    # --- read views (§3.2) ---------------------------------------------------

    def task_view(self, task_id):
        """Result frame derived from the ledger + live lease; None if unknown."""
        with self._cond:
            self._sweep_locked()
            task = self._tasks.get(task_id)
            if task is None:
                return None
            lease = next((l for l in self._leases.values() if l.task_id == task_id),
                         None)
            lease_frame = None
            if lease is not None:
                lease_frame = {"lease_id": lease.lease_id,
                               "agent_id": lease.agent_id,
                               "expires": lease.expires,
                               "valid": lease_valid(lease, float(self.now()))}
            history = [{"type": r.get("event_type"), "ts": r.get("ts"),
                        "envelope_hash": r.get("envelope_hash")}
                       for r in self.ledger.iter_records()
                       if r.get("task_id") == task_id and r.get("event_type")]
            return {"task_id": task_id, "state": task.state,
                    "lease": lease_frame, "history": history}

    def leases_view(self, agent_id=None):
        """Live leases — in-memory only, empty after restart."""
        with self._cond:
            self._sweep_locked()
            out = []
            for lease_id in sorted(self._leases):
                lease = self._leases[lease_id]
                if agent_id and lease.agent_id != agent_id:
                    continue
                out.append({"lease_id": lease.lease_id, "task_id": lease.task_id,
                            "agent_id": lease.agent_id, "expires": lease.expires,
                            "idempotency_key": lease.idempotency_key,
                            "valid": lease_valid(lease, float(self.now()))})
            return {"leases": out}

    def health(self):
        with self._cond:
            self._sweep_locked()
            in_flight = sum(1 for t in self._tasks.values()
                            if t.state in ("queued", "offered", "leased"))
            return {"ok": True, "impl": SERVER_IMPL, "version": ENVELOPE_VERSION,
                    "agents": len(self._known_agents),
                    "tasks_in_flight": in_flight}

    def refusal_records(self):
        """All server.refusal records, read back from the ledger alone."""
        return [r for r in self.ledger.iter_records()
                if r.get("event_type") == "server.refusal"]

    def intake_records_of(self, event_type):
        return [r for r in self.ledger.iter_records()
                if r.get("event_type") == event_type]


# --- M1: the HTTP surface (§3.2) ---------------------------------------------
#
# HTTP/1.1 JSON, stdlib ThreadingHTTPServer, loopback-first (both wire
# precedents). The request body IS the envelope: flat, one envelope per
# request, no wrapper frame — the bytes a client hashes are the bytes it
# posts. Responses are small shaped dicts; error bodies carry the closed
# enums from ERRORS.

def make_handler(server):
    """Injectable handler (gpt-bridge precedent) so tests can boot the real
    HTTP stack on an ephemeral loopback port."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "numbat-agent-server/1"

        def log_message(self, fmt, *args):   # one compact line per request
            sys.stderr.write("[agent-server] %s\n" % (fmt % args))

        def _json(self, code, obj):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _result(self, result):
            self._json(result["status"], result["body"])

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path == "/health":
                    self._json(200, server.health())
                elif u.path == "/v1/inbox":
                    agent = (q.get("agent", [""])[0] or "").strip()
                    if not agent:
                        self._json(400, {"ok": False, "error": "bad-envelope",
                                         "detail": "inbox needs ?agent="})
                        return
                    try:
                        since = int(q.get("since", ["0"])[0])
                    except ValueError:
                        since = 0
                    try:
                        wait_s = float(q.get("wait_s", ["0"])[0])
                    except ValueError:
                        wait_s = 0.0
                    self._json(200, server.poll_inbox(agent, since=since,
                                                      wait_s=wait_s))
                elif u.path.startswith("/v1/task/"):
                    task_id = unquote(u.path[len("/v1/task/"):])
                    view = server.task_view(task_id)
                    if view is None:
                        self._json(404, {"ok": False, "error": "unknown-task",
                                         "detail": "no known task %r" % task_id})
                    else:
                        self._json(200, view)
                elif u.path == "/v1/leases":
                    agent = (q.get("agent", [""])[0] or "").strip() or None
                    self._json(200, server.leases_view(agent))
                else:
                    self._json(404, {"ok": False, "error": "unknown-path",
                                     "detail": u.path})
            except Exception as e:   # never leak a traceback as text/html
                self._json(500, {"ok": False, "error": "internal",
                                 "detail": "%s: %s" % (type(e).__name__, e)})

        def do_POST(self):
            u = urlparse(self.path)
            if u.path != "/v1/messages":
                self._json(404, {"ok": False, "error": "unknown-path",
                                 "detail": u.path})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8", "replace")
                envelope = json.loads(raw)
            except ValueError:
                self._json(400, {"ok": False, "error": "bad-json",
                                 "detail": "body is not valid JSON"})
                return
            try:
                self._result(server.submit(envelope))
            except Exception as e:   # never leak a traceback as text/html
                self._json(500, {"ok": False, "error": "internal",
                                 "detail": "%s: %s" % (type(e).__name__, e)})

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(prog="numbat-agent-server")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("NUMBAT_AGENT_PORT", DEFAULT_PORT)))
    ap.add_argument("--host", default=os.environ.get("NUMBAT_AGENT_HOST",
                                                     DEFAULT_HOST))
    ap.add_argument("--ledger", default=default_ledger_path())
    ap.add_argument("--agents", default=os.environ.get("NUMBAT_AGENTS"),
                    help="static agent manifest (SPEC-38 3.6); optional on a "
                         "single-loopback rig, required for capability routing")
    args = ap.parse_args(argv)
    task_key = os.environ.get("NUMBAT_TASK_KEY")
    authority = os.environ.get("NUMBAT_AUTHORITY_TOKEN")
    if not task_key or not authority:
        sys.stderr.write(
            "refusing to start: NUMBAT_TASK_KEY and NUMBAT_AUTHORITY_TOKEN "
            "are both required — keys are minted by the OWNER out-of-band, "
            "never on the wire, never accepted from a client (SPEC-38 3.4)\n")
        return 2
    server = AgentServer(ledger_path=args.ledger, task_key=task_key,
                         authority_token=authority, manifest_path=args.agents)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(server))
    sys.stderr.write("[agent-server] %s:%d ledger=%s\n"
                     % (args.host, httpd.server_address[1], args.ledger))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
