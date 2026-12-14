"""fleet_loop.py — the fleet loop, formalized (SPEC-36 M2).

One cycle, seven steps — the same order run_watchdog already runs, mapped
onto its existing code paths UNCHANGED (the watchdog is citizen one of
this loop, wrapped, not rewritten; run_watchdog itself is untouched and
its live semantics stay the regression baseline — the fleet 28):

  1. OBSERVE    every registered sensor organ contributes snapshot rows
                (first sensor wins per service name; the host row never
                counts as a down service)
  2. PROPOSE    the deterministic "rule" proposer — watchdog.match_op's
                port/name logic over the REGISTRY's actuator organs
                (fleet_loop.propose; parity with watchdog.match_op is
                test-enforced on the seeded registry)
  3. DECIDE     one decider organ answers the typed questions (noul
                authorize + score risk) over the UNTRUSTED-wrapped state,
                operational-context framing intact (watchdog._state /
                watchdog._questions reused verbatim); decider=None is pure
                observation (the p_yes=0 path), a raising organ fails
                closed to SKIP_UNSAFE
  4. AUTHORIZE  watchdog_policy UNCHANGED, then watchdog.tier_rule — the
                tier rule can only make things stricter (R2 demotes an
                EXECUTE to the owner path unless a registered escalation
                organ approved in the same cycle; R3/unknown fail closed)
  5. ACT        the matched actuator organ's op dict through
                watchdog._execute_op — the precise-PID kill_port +
                detached start shape, verbatim
  6. VERIFY     the op's verify definition (health URL polled within its
                deadline, or a clean runner exit); verifier injectable
  7. RECORD     the ledger, a REQUIRED parameter: no ledger, no run
                (VISION-7 failure table: "Ledger unavailable -> stop
                unaudited side effects"). M3: the steps land as LEDGERED
                EVENTS (probe/decision/act/verify/escalate, one row per
                step that did anything, via fleet_ledger.FleetLedger) AND
                each action still lands as one summary row with gate_mode
                "fleet" — same shape as the watchdog's rows, so
                RoundLedger.summary() reads both. fleet_ledger.replay()
                re-verifies the chain and rebuilds the run from events;
                the journal stays per-host (VISION-7), no cross-machine
                chain.

Organ protocols (duck-typed, all injected offline in tests):
  sensor     .rows(services, probe=None) -> [{"name", "up", "detail"}, ...]
  decider    .decide(state, questions, timeout_s=...) -> DecisionResult
  actuator   the op dict itself (declared in ops.py, tiered in the registry)
  escalation .ask(command, verdicts, timeout_s=...) -> bool  (fail closed)
  executor   .execute(task) -> observation dict   (declared; wired later)

Per-host journals: the caller passes THIS host's ledger path — journals
stay per-host by design (VISION-7); there is no cross-machine chain.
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

import fleet_registry  # noqa: E402
from fleet_ledger import EVENT_KINDS, FleetLedger, GATE_MODE, history_line  # noqa: E402

import watchdog  # noqa: E402
from observe import HOST_ROW  # noqa: E402

__all__ = ["run", "propose", "EVENT_KINDS", "GATE_MODE"]

DEFAULT_PROPOSER = "rule"


def _resolve_ledger(ledger) -> FleetLedger:
    """The ledger is REQUIRED — VISION-7: no ledger, no side effects."""
    if ledger is None:
        raise ValueError("fleet_loop.run requires a ledger — VISION-7 "
                         "failure table: 'Ledger unavailable -> stop "
                         "unaudited side effects'")
    return FleetLedger(ledger)


def propose(service_name, health_url=None, candidates=None):
    """Registered actuator organ for a down service, or None (deny-by-default).

    watchdog.match_op's port/name logic, unchanged, over the registry's
    actuator organs instead of ops.OPS directly: an op matches when its
    verify health URL listens on the same port, or when the service name
    appears in the action name (the op name for op-backed actuators, else
    the organ name). `candidates` is [(declaration, op_dict), ...] in
    registration order — parity with watchdog.match_op on the seeded
    registry is test-enforced.
    """
    port = watchdog._port_of(health_url)
    for decl, op in (candidates if candidates is not None
                     else [(d, fleet_registry.instantiate(d["name"]))
                           for d in fleet_registry.organs_by_kind("actuator")]):
        vport = watchdog._port_of((op.get("verify") or {}).get("health_url"))
        if port is not None and vport is not None and port == vport:
            return decl["name"]
        action_name = decl.get("op") or decl["name"]
        if service_name and service_name in action_name:
            return decl["name"]
    return None


def run(services, *, ledger, decider=None, escalation=None, cycles=1,
        interval_s=0, attention=False, verifier=None, probe=None,
        log_changes_only=True, proposer=DEFAULT_PROPOSER) -> dict:
    """Run `cycles` seven-step fleet loops; return the summary dict.

    Same summary shape and counting semantics as run_watchdog:
    {"cycles", "healed", "skipped_uncertain", "verify_failed",
    "still_down"} — skipped_uncertain counts skips of every flavor
    (uncertain, unsafe, no-organ, no-op); the ledger's verdicts field
    keeps the exact post-tier verdict plus the organ's risk_tier.

    `ledger` is REQUIRED (a RoundLedger or a journal path); None raises
    before any organ runs. `decider` is a decider organ instance or None
    (pure observation). `escalation` is an escalation organ instance (an
    .ask(command, verdicts, timeout_s) -> bool, fail closed) — consulted
    only when attention is on, the actuator's escalation_path isn't
    "none", and the post-tier verdict is SKIP_UNCERTAIN. `verifier`
    overrides the default health-URL polling. `proposer` is pinned to the
    deterministic "rule" proposer; anything else is a refusal.
    """
    if proposer != DEFAULT_PROPOSER:
        raise ValueError("unknown proposer %r — only the deterministic "
                         "'rule' proposer is registered" % (proposer,))
    ledger_obj = _resolve_ledger(ledger)   # REQUIRED: raises on None, first
    verify = verifier or watchdog._default_verify
    history: list = []
    healed = skipped = verify_failed = 0
    still_down: list = []
    cycles = int(cycles)

    for cycle in range(1, cycles + 1):
        # -- 1. OBSERVE: every sensor organ contributes rows ----------------
        rows = []
        for sensor_decl in fleet_registry.organs_by_kind("sensor"):
            sensor = fleet_registry.instantiate(sensor_decl["name"])
            rows.extend(sensor.rows(services, probe=probe))
        merged: dict = {}
        for row in rows:
            merged.setdefault(row["name"], row)     # first sensor wins
        snapshot = list(merged.values())
        down_rows = [row for row in snapshot
                     if not row["up"] and row["name"] != HOST_ROW]

        def _log(**fields):
            ledger_obj.log_round(round=cycle, proposer=proposer,
                                 gate_mode=GATE_MODE, **fields)

        def _event(kind, service=None, **fields):
            ledger_obj.log_event(kind, service=service, round=cycle,
                                 proposer=proposer, **fields)

        if down_rows:
            # OBSERVE, ledgered (M3): action cycles journal their probe —
            # a healthy-quiet cycle records nothing (log_changes_only).
            _event("probe", verdicts={
                "down": sorted(row["name"] for row in down_rows),
                "rows": len(snapshot)})

        if not down_rows and not log_changes_only:
            _log(command=None, risk_tier=None, verdicts=None,
                 decision="healthy", exit_code=None, output_tail=None,
                 duration_ms=None, error=None)

        # actuator candidates once per cycle, in registration order
        actuator_decls = fleet_registry.organs_by_kind("actuator")
        candidates = [(decl, fleet_registry.instantiate(decl["name"]))
                      for decl in actuator_decls]
        by_name = {decl["name"]: (decl, op) for decl, op in candidates}

        unresolved: list = []
        for row in down_rows:
            name = row["name"]
            detail_note = "service %s down: %s" % (name, row["detail"])

            # -- 2. PROPOSE -------------------------------------------------
            op_organ = propose(name, (services or {}).get(name, {}).get(
                "health_url"), candidates)
            if op_organ is None:
                skipped += 1
                unresolved.append(name)
                _event("decision", service=name,
                       verdicts={"policy": "NO_OP", "p_yes": None,
                                 "risk": None, "op": None, "tier": None,
                                 "approved": False},
                       output_tail=detail_note,
                       error="no registered op for %s" % name)
                _log(command=None, risk_tier=None,
                     verdicts={"policy": "NO_OP", "p_yes": None,
                               "risk": None, "op": None},
                     decision="escalate-skipped", exit_code=None,
                     output_tail=detail_note, duration_ms=None,
                     error="no registered op for %s" % name)
                history.append(history_line(cycle, name))
                continue
            decl, op = by_name[op_organ]
            tier = decl["risk_tier"]

            # -- 3. DECIDE --------------------------------------------------
            decider_error = None
            if decider is None:
                # No organ: the p_yes=0 path — the policy can never EXECUTE.
                p_yes = risk = None
                verdict = watchdog.watchdog_policy(0.0, None)
            else:
                try:
                    result = decider.decide(
                        watchdog._state(snapshot, history),
                        watchdog._questions(name, row["detail"]),
                        timeout_s=watchdog.DECIDE_TIMEOUT_S)
                except Exception as err:  # a broken organ never heals: skip
                    p_yes = risk = None
                    verdict = "SKIP_UNSAFE"
                    decider_error = str(err)
                else:
                    p_yes, risk = watchdog._extract(result)
                    verdict = watchdog.watchdog_policy(p_yes, risk)

            # -- 4. AUTHORIZE: policy floors, then the tier rule ------------
            verdict = watchdog.tier_rule(tier, verdict)
            approved = verdict == "EXECUTE"
            # DECIDE + AUTHORIZE, ledgered (M3): the post-tier verdict,
            # its inputs, the tier, and the approval as it stands now —
            # an escalation ask (if any) lands next as its own event.
            _event("decision", service=name,
                   verdicts=dict(watchdog._verdicts(p_yes, risk, verdict,
                                                    op_organ),
                                 tier=tier, approved=approved),
                   error=decider_error)
            escalated = False
            if (not approved and verdict == "SKIP_UNCERTAIN" and attention
                    and decl.get("escalation_path") != "none"
                    and escalation is not None):
                ask = watchdog._verdicts(p_yes, risk, verdict, op_organ)
                ask["tier"] = tier
                granted = bool(escalation.ask(watchdog.op_command(op), ask,
                                              timeout_s=watchdog.OWNER_TIMEOUT_S))
                _event("escalate", service=name,
                       verdicts=dict(ask, granted=granted))
                # approval re-enters through the tier rule: R2 passes, and
                # an R3/unknown tier could never sneak in even via approval
                approved = granted and (watchdog.tier_rule(tier, "EXECUTE",
                                                           True) == "EXECUTE")
                escalated = approved

            # -- 5. ACT + 6. VERIFY + 7. RECORD -----------------------------
            if approved:
                run_result = watchdog._execute_op(op, os.getcwd())
                _event("act", service=name, command=watchdog.op_command(op),
                       risk_tier=tier,
                       verdicts=dict(watchdog._verdicts(p_yes, risk, verdict,
                                                        op_organ),
                                     tier=tier, approved=True,
                                     **({"escalated": True}
                                        if escalated else {})),
                       exit_code=run_result.get("exit_code"),
                       output_tail=(run_result.get("output_tail") or "")[-2000:],
                       duration_ms=run_result.get("duration_ms"))
                vdef = op.get("verify") or {}
                if vdef.get("health_url"):
                    ok = bool(verify(vdef["health_url"],
                                     vdef.get("within_s", 90)))
                else:
                    ok = (run_result.get("exit_code") == 0
                          and not run_result.get("timed_out"))
                # VERIFY, ledgered (M3): ok/not within the op's deadline
                _event("verify", service=name,
                       verdicts={"op": op_organ, "ok": bool(ok),
                                 "within_s": vdef.get("within_s", 90)},
                       error=None if ok else
                       "verify did not come back up within %ss"
                       % (vdef.get("within_s", 90)))
                fields = dict(
                    command=watchdog.op_command(op), risk_tier=tier,
                    verdicts=dict(watchdog._verdicts(p_yes, risk, verdict,
                                                     op_organ),
                                  **({"escalated": True} if escalated else {})),
                    exit_code=run_result.get("exit_code"),
                    output_tail=(run_result.get("output_tail") or "")[-2000:],
                    duration_ms=run_result.get("duration_ms"))
                if ok:
                    healed += 1
                    _log(decision="healed", error=None, **fields)
                    history.append(history_line(cycle, name, op_organ,
                                                "healed"))
                else:
                    verify_failed += 1
                    unresolved.append(name)
                    _log(decision="verify-failed",
                         error="verify did not come back up within %ss"
                               % (vdef.get("within_s", 90)), **fields)
                    history.append(history_line(cycle, name, op_organ,
                                                "verify-failed"))
            else:
                skipped += 1
                unresolved.append(name)
                skip_verdicts = watchdog._verdicts(p_yes, risk, verdict,
                                                   op_organ)
                skip_verdicts["tier"] = tier
                _log(command=watchdog.op_command(op), risk_tier=tier,
                     verdicts=skip_verdicts, decision="escalate-skipped",
                     exit_code=None, output_tail=detail_note,
                     duration_ms=None, error=decider_error)
                history.append(history_line(cycle, name, op_organ, verdict))

        still_down = sorted(set(unresolved))
        if cycle < cycles and interval_s and interval_s > 0:
            time.sleep(interval_s)

    return {"cycles": cycles, "healed": healed, "skipped_uncertain": skipped,
            "verify_failed": verify_failed, "still_down": still_down}
