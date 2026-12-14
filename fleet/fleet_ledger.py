"""fleet_ledger.py — the fleet journal: per-step event kinds + replay.

SPEC-36 M3 (§3.3): reuse jev_abi's hash-chained append-only Ledger — NO new
chain format. The additions are (a) an EVENT KIND on fleet rows, so the
loop's steps land as ledgered events and not just the one summary row, and
(b) replay(path), which re-verifies the chain and rebuilds the per-run
summary counts FROM EVENTS.

One journal, two row shapes (both hashed by jev_abi's Ledger.append, so
the file stays one chain):

  summary row  — the M2 shape, unchanged: the DECISION vocabulary
                 ("healed" | "escalate-skipped" | "verify-failed" |
                 "healthy") through RoundLedger.log_round; gate_mode
                 "fleet" marks these apart from the watchdog's rows.
  event row    — one per loop step that did anything, carrying
                 "event": <kind> and "service": <name|None>; its
                 "decision" field is always None (outcomes live on
                 summary rows; replay pairs the events).

Event kinds (§3.3, deny-by-default — log_event refuses anything else):
  registry-change  a registry mutation (no loop emitter today: the loop
                   never mutates the registry mid-run; the kind exists so
                   registry changes CAN be journaled, e.g. a future
                   cross-host join)
  probe            the OBSERVE step: the cycle's down set (written for
                   ACTION cycles — cycles with down rows; a healthy-quiet
                   cycle records nothing, preserving M2's
                   log_changes_only contract)
  decision         DECIDE + AUTHORIZE: the post-tier verdict, its inputs,
                   the tier, and whether it was approved as-is
  escalate         an owner ask through a registered escalation organ,
                   with the granted verdict
  act              the ACT step: the op dispatched, its runner facts
  verify           the VERIFY step: ok/not, within the op's deadline

replay is fail-closed: a missing journal, a malformed line, or ANY hash
mismatch raises. A one-byte mutation of any record breaks that record's
hash (jev_abi per-record integrity), so replay never reports over a
journal it cannot prove. Only THIS host's fleet rows (gate_mode "fleet")
are read — watchdog/gate rows sharing the file are ignored (§7) — and
journals stay per-host (VISION-7): there is no cross-machine chain here.

Judgment calls (documented, both preserving M2):
  - per-step events are written for ACTION cycles only; a healthy-quiet
    cycle stays empty and a healthy-loud cycle records only its "healthy"
    summary row. So replay's `cycles` is the highest RECORDED round and
    `still_down` is the unresolved set as of the last recorded round.
  - counts come from events, never from summary rows, so the two can
    never double-count and a loop killed mid-cycle still replays
    honestly (an approved decision with no act, or an act with no verify
    outcome, lands in `unconfirmed` — counted nowhere, service still
    in still_down).
"""
from __future__ import annotations

import os
import sys
import time

# Path prologue (see observe.py): bare fleet imports + sibling qa/ projects.
_FLEET_DIR = os.path.dirname(os.path.abspath(__file__))
_DH_DIR = os.path.join(os.path.dirname(_FLEET_DIR), "decision-harness")
for _p in (_FLEET_DIR, _DH_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bootstrap

bootstrap.paths()  # idempotent; precedes the sibling bare imports

from jev_abi.ledger import Ledger  # noqa: E402
from rounds import RoundLedger, _command_hash  # noqa: E402

__all__ = ["EVENT_KINDS", "GATE_MODE", "FleetLedger", "history_line",
           "replay"]

GATE_MODE = "fleet"     # marks loop rows apart from the watchdog's (§3.3)

LEDGER_REQUIRED = ("fleet_loop.run requires a ledger — VISION-7 failure "
                   "table: 'Ledger unavailable -> stop unaudited side "
                   "effects'")

# §3.3 event kinds, in loop-step order (registry-change is registry-level).
EVENT_KINDS = ("registry-change", "probe", "decision", "act", "verify",
               "escalate")

_EVENT_EXTRA = ("event", "service")   # keys an event row adds to a summary row


# ------------------------------------------------------------- history --

def history_line(cycle, service, organ=None, outcome=None) -> str:
    """ONE line-builder for the loop's RECENT ACTIONS history and replay.

    The loop appends history with it and replay rebuilds history with it,
    so the two can never drift. organ=None AND outcome=None is the
    no-registered-op line; every other outcome carries the organ name.
    """
    if organ is None and outcome is None:
        return "cycle %s: %s down -> no registered op" % (cycle, service)
    return "cycle %s: %s down -> %s -> %s" % (cycle, service, organ, outcome)


# -------------------------------------------------------------- ledger --

class FleetLedger:
    """RoundLedger plus M3 event rows over the SAME jev_abi journal.

    Composes RoundLedger (summary rows keep their exact M2 shape, pinned
    by test) and appends event rows through the same underlying jev_abi
    Ledger, so one file stays ONE hash chain (§3.3: no new chain format).
    rounds.py sits outside this spec's write boundary, so the single
    private hop to its Ledger (`self._rounds._ledger`) is deliberate and
    the only one.
    """

    def __init__(self, ledger):
        if ledger is None:
            raise ValueError(LEDGER_REQUIRED)
        if isinstance(ledger, FleetLedger):
            ledger = ledger._rounds
        self._rounds = ledger if isinstance(ledger, RoundLedger) \
            else RoundLedger(str(ledger))

    @property
    def path(self) -> str:
        return self._rounds.path

    def log_round(self, **fields) -> dict:
        """The M2 summary row — shape unchanged, stored verbatim."""
        return self._rounds.log_round(**fields)

    def log_event(self, kind, service=None, round=None, proposer=None,
                  **fields) -> dict:
        """Append one event row; the kind is deny-by-default.

        Same field names as a summary row (so readers treat rows
        uniformly) plus `event` and `service`; `decision` is pinned None —
        the decision vocabulary belongs to summary rows, replay derives
        outcomes by pairing the events.
        """
        if kind not in EVENT_KINDS:
            raise ValueError("unknown event kind %r — expected one of %s"
                             % (kind, ", ".join(EVENT_KINDS)))
        record = {
            "ts": fields.get("ts", time.time()),
            "round": round,
            "proposer": proposer,
            "command": fields.get("command"),
            "command_hash": _command_hash(fields.get("command")),
            "risk_tier": fields.get("risk_tier"),
            "gate_mode": GATE_MODE,
            "event": kind,
            "service": service,
            "verdicts": fields.get("verdicts"),
            "decision": None,
            "exit_code": fields.get("exit_code"),
            "output_tail": fields.get("output_tail"),
            "duration_ms": fields.get("duration_ms"),
            "timed_out": fields.get("timed_out"),
            "error": fields.get("error"),
        }
        return self._rounds._ledger.append(record)


# --------------------------------------------------------------- replay --

def replay(path) -> dict:
    """Re-verify a fleet journal's hash chain; rebuild the run from events.

    Fail-closed: a missing journal, a malformed line, or ANY hash mismatch
    raises ValueError — replay never reports over a journal it cannot
    prove. The five run keys (cycles, healed, skipped_uncertain,
    verify_failed, still_down) rebuild from the EVENT stream so they match
    fleet_loop.run's summary for any run that finished its cycles, and
    stay honest for one killed mid-cycle:

      - act + verify(ok)      -> healed
      - act + verify(not ok)  -> verify_failed
      - decision not approved -> skipped_uncertain
      - approved with no act, or act with no verify outcome
                              -> `unconfirmed` (counted nowhere; the
                                 service stays in still_down)

    `cycles` is the highest RECORDED round and `still_down` the unresolved
    set as of the last recorded round (quiet healthy cycles record nothing
    by design — M2's log_changes_only). `history` is the RECENT ACTIONS
    lines rebuilt with the same history_line the loop appends with.
    """
    p = str(path)
    if not os.path.exists(p):
        raise ValueError("no fleet journal at %r — nothing to replay" % (p,))
    ledger = Ledger(p)
    if not ledger.verify():
        raise ValueError("fleet journal %r FAILED hash-chain verification "
                         "— a record was mutated or corrupted" % (p,))

    probe_down: dict = {}    # round -> {services seen down at OBSERVE}
    decided: dict = {}       # (round, service) -> decision facts
    acted: set = set()       # {(round, service)}
    verified: dict = {}      # (round, service) -> ok bool
    kind_counts: dict = {kind: 0 for kind in EVENT_KINDS}
    rounds: set = set()

    for rec in ledger.iter_records():
        if rec.get("gate_mode") != GATE_MODE:
            continue            # watchdog/gate rows share nothing with the loop
        kind = rec.get("event")
        if not kind:
            continue            # the M2 summary row: outcomes come from events
        round_no = rec.get("round")
        service = rec.get("service")
        kind_counts[kind] = kind_counts.get(kind, 0) + 1
        if round_no is not None:
            rounds.add(round_no)
        verdicts = rec.get("verdicts") or {}
        if kind == "probe":
            probe_down.setdefault(round_no, set()).update(
                verdicts.get("down") or ())
        elif kind == "decision":
            decided[(round_no, service)] = {
                "approved": bool(verdicts.get("approved")),
                "policy": verdicts.get("policy"),
                "op": verdicts.get("op")}
        elif kind == "escalate":
            facts = decided.setdefault((round_no, service),
                                       {"approved": False,
                                        "policy": verdicts.get("policy"),
                                        "op": verdicts.get("op")})
            facts["granted"] = bool(verdicts.get("granted"))
        elif kind == "act":
            acted.add((round_no, service))
        elif kind == "verify":
            verified[(round_no, service)] = bool(verdicts.get("ok"))
        # registry-change: journaled, census only — never a loop outcome

    healed = skipped = verify_failed = 0
    unconfirmed: set = set()
    history: list = []
    outcome: dict = {}   # (round, service) -> healed|verify-failed|<policy>|unconfirmed
    for (round_no, service), facts in decided.items():
        key = (round_no, service)
        if key in acted:
            if key in verified:
                if verified[key]:
                    healed += 1
                    outcome[key] = "healed"
                else:
                    verify_failed += 1
                    outcome[key] = "verify-failed"
            else:
                unconfirmed.add(service)
                outcome[key] = "unconfirmed"
        elif facts["approved"] or facts.get("granted"):
            unconfirmed.add(service)   # authorized; died before/at the act
            outcome[key] = "unconfirmed"
        else:
            skipped += 1
            outcome[key] = facts["policy"]
        if facts["op"] is None:
            history.append(history_line(round_no, service))
        else:
            history.append(history_line(round_no, service, facts["op"],
                                        outcome[key]))

    still_down: list = []
    cycles = max(rounds) if rounds else 0
    if rounds:
        last = max(rounds)
        seen = set(probe_down.get(last, ())) \
            | {s for (r, s) in decided if r == last} \
            | {s for (r, s) in acted if r == last}
        resolved = {s for (r, s), o in outcome.items()
                    if r == last and o == "healed"}
        still_down = sorted(seen - resolved)

    return {"path": p, "verified": True, "cycles": cycles,
            "healed": healed, "skipped_uncertain": skipped,
            "verify_failed": verify_failed, "still_down": still_down,
            "unconfirmed": sorted(unconfirmed), "events": kind_counts,
            "history": history}
