# qa/numbat-protocol/watchdog_consumer.py
"""SPEC-38 M4: the fleet watchdog as a protocol citizen (§3.7.2).

The fleet watchdog (`qa/fleet/watchdog.py`) judges and heals locally: a
fleet_snapshot probe row `{"name", "up", "detail"}` per service, its own
stricter-than-gate policy, its own ledger vocabulary (`DECISIONS` = healed
/ escalate-skipped / verify-failed / healthy, logged to its own RoundLedger).
M4 lets it submit protocol traffic as well: an unhealthy organ becomes a
`task.offer` to a healing agent with THE PROBE STATE AS OBJECTIVE, the
healing agent's `task.outcome` lands on the WATCHDOG INBOX (instead of a
poll return), and `agent.quarantine` / `task.cancel` become available when
the watchdog holds the authority token (it already carries
stricter-than-gate authority by design — holding the token makes it an
authority organ for exactly those two verbs, and `make_control` stamps
`node_id="authority"` accordingly).

Laws this module keeps:

- **The watchdog's ledger vocabulary is unchanged.** This client is a
  CLIENT, like the seam proxy: it opens no ledger file, writes no records,
  mints no decision words. The watchdog's own ledger stays the watchdog's
  own (RoundLedger, its four decisions); the agent-server ledger carries
  the task side — protocol intake records only. Nothing in this module
  imports or writes a RoundLedger.
- **The server invents no task content; neither does this client invent
  more than the probe gives it.** The objective is derived verbatim from
  the probe row (`probe_objective`), capped like every objective.
- **Fail loud.** A refused submit raises with the server's closed-enum
  body; a control verb without the authority token raises before anything
  is built; a malformed probe row raises before anything is ledgered.
- Everything goes through `AgentServer.submit` — never a bypass.

BOUNDARY (owner law): the one-line wiring INSIDE `fleet/watchdog.py` (an
escalation arm that calls this client) is an edit to `qa/fleet/`, which is
READ-ONLY for numbat-protocol. This module is the ready-made client for
that arm; the wiring itself is the owner's call, reported, not done.
"""
from __future__ import annotations

import dataclasses
import os
import sys
import time

_QA_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _QA_ROOT not in sys.path:
    sys.path.insert(0, _QA_ROOT)
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from protocol import make_control, make_message, sign

WATCHDOG_ACTOR = "numbat.watchdog"        # the watchdog's identity on the wire
WATCHDOG_NODE = "watchdog"
FLEET_HEAL_CAPABILITY = "fleet.heal"      # what a healing agent must cover
OBJECTIVE_MAX = 2000                      # the protocol's objective cap

# the probe-row contract (fleet_snapshot rows, observe.py): fail loud on
# anything else — no silent repairs of fleet traffic
_ROW_KEYS = {"name", "up", "detail"}


def _validate_row(row):
    """A fleet_snapshot probe row: {"name", "up", "detail"} — fail loud on
    anything else; no silent repairs of fleet traffic. detail is optional."""
    if not isinstance(row, dict) or set(row) - _ROW_KEYS:
        raise RuntimeError(
            "escalate needs a fleet_snapshot probe row with keys "
            '{"name", "up"[, "detail"]}, got %r'
            % (sorted(row) if isinstance(row, dict) else row,))
    name = row.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError("probe row needs a non-empty string name")
    if not isinstance(row.get("up"), bool):
        raise RuntimeError("probe row %r: up must be a bool" % name)
    detail = row.get("detail", "")
    if not isinstance(detail, str):
        raise RuntimeError("probe row %r: detail must be a string" % name)
    return name, detail


def probe_objective(row) -> str:
    """The probe state verbatim as the offer objective (deterministic, capped).

    "heal <name>: down (<detail>)" — the healing agent must know exactly
    what the watchdog saw, nothing embellished.
    """
    name, detail = _validate_row(row)
    return ("heal %s: down (%s)" % (name, detail))[:OBJECTIVE_MAX]


class WatchdogProtocolClient:
    """The watchdog's mouth and ears on the agent-server wire.

    task_key seals the task envelopes (the shared fleet key, v0.1).
    authority_token is OPTIONAL and only arms quarantine/cancel — the
    watchdog holds it by design, but a token-less run keeps full escalate/
    listen capability and simply cannot control the fleet. now is
    injectable (tests freeze the clock). No state but the identity: task
    state lives in the server; outcomes arrive in the watchdog's inbox.
    """

    def __init__(self, server, task_key, authority_token=None,
                 actor_id=WATCHDOG_ACTOR, node_id=WATCHDOG_NODE,
                 heal_capability=FLEET_HEAL_CAPABILITY, now=None):
        key = task_key.encode("utf-8") if isinstance(task_key, str) else task_key
        if not isinstance(key, (bytes, bytearray)) or not key:
            raise RuntimeError("WatchdogProtocolClient needs the "
                               "NUMBAT_TASK_KEY bytes to seal envelopes — "
                               "keys are minted by the OWNER")
        self._task_key = bytes(key)
        self._authority_token = authority_token
        self.server = server
        self.actor_id = actor_id
        self.node_id = node_id
        self.heal_capability = heal_capability
        self.now = now or time.time

    # --- escalation: an unhealthy organ becomes task.offer traffic ----------

    def escalate(self, row):
        """Turn one probe row into `task.offer` traffic to a healing agent.

        A HEALTHY row escalates nothing (returns None — there is nothing to
        heal); an unhealthy row is minted into an offer (objective = the
        probe state, required_capabilities = the heal capability, deadline
        None), sealed with the task key, and submitted through the server.
        Each escalation is a genuinely NEW message (fresh idempotency key):
        re-escalating the same down service next cycle is a new offer, and
        the server's retry/re-offer discipline stays the server's.

        Returns {"task_id", "offer"} — the offer envelope is returned so
        the caller can cite its correlation_id / message_id; task state is
        the server's (GET /v1/task/<task_id>), never cached here.
        """
        if isinstance(row, dict) and row.get("up") is True:
            _validate_row(row)             # fail loud even on a healthy row
            return None                    # healthy -> no offer, no traffic
        objective = probe_objective(row)   # validates the row shape, fail loud
        offer = make_message(
            "task.offer", self.actor_id, self.node_id, None,
            {"objective": objective,
             "required_capabilities": [self.heal_capability],
             "deadline": None})
        sign(offer, self._task_key)
        res = self.server.submit(dataclasses.asdict(offer))
        if res["status"] != 202:
            raise RuntimeError("agent server refused the watchdog escalation "
                               "(%s): %s" % (res["status"], res["body"]))
        return {"task_id": res["body"]["task_id"], "offer": offer}

    # --- authority verbs: available only while the watchdog holds the token --

    def _control(self, msg_type, target, reason):
        if not isinstance(self._authority_token, str) or not self._authority_token.strip():
            raise RuntimeError(
                "%s needs the authority token (NUMBAT_AUTHORITY_TOKEN) — the "
                "watchdog without it can escalate and listen but cannot "
                "control the fleet" % msg_type)
        env = make_control(msg_type, self.actor_id, target, reason,
                           self._authority_token)
        res = self.server.submit(env)
        if res["status"] != 202:
            raise RuntimeError("agent server refused the watchdog %s (%s): %s"
                               % (msg_type, res["status"], res["body"]))
        return env

    def quarantine(self, agent_id, reason):
        """`agent.quarantine` — suspend an organ from the fleet (authority)."""
        return self._control("agent.quarantine", agent_id, reason)

    def cancel(self, task_id, reason):
        """`task.cancel` — close one of the watchdog's own tasks (authority)."""
        return self._control("task.cancel", task_id, reason)

    # --- the watchdog inbox: outcomes land here, not on a poll return --------

    def outcomes(self, since=0, wait_s=0.0):
        """Long-poll the WATCHDOG INBOX: every envelope routed to the
        originator of the watchdog's tasks — task.accept, task.progress,
        task.proposal, task.review and the healing agent's task.outcome.
        Shape is the server's own poll frame: {"events": [...], "last": N};
        pass `last` back as `since` for cursor discipline (no replay)."""
        return self.server.poll_inbox(self.actor_id, since=since, wait_s=wait_s)
