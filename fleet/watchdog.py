"""watchdog.py — the Numbat OS fleet loop: observe -> decide -> heal.

A SEPARATE loop from gate.apply_policy ON PURPOSE: single-organ R2 can
never auto-act through the ensemble gate (by design), so the watchdog
carries its own stricter-than-allow auto-heal rule — EXECUTE only when
the organ says yes at p_yes >= 0.90 AND rates the op risk <= 2. Anything
less is skipped and logged (uncertainty may escalate through the owner
attention path when `attention=True`; attention=False auto-denies). The
decider is injected and may be absent: `decider=None` is pure
observation mode where nothing ever executes.

Execution is sibling-safe: restart ops declare `kill_port`, and the
loop kills PRECISELY the PID listening on that port (netstat -ano ->
taskkill /F /PID <pid>) before launching the op's `start_cmd` detached —
never an image-name kill, since d1 and green-chicken are the same
llama-server.exe and an /IM kill would take down both.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from urllib.parse import urlparse

# Path prologue (see observe.py): bare fleet imports + sibling qa/ projects.
_FLEET_DIR = os.path.dirname(os.path.abspath(__file__))
_DH_DIR = os.path.join(os.path.dirname(_FLEET_DIR), "decision-harness")
for _p in (_FLEET_DIR, _DH_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bootstrap

bootstrap.paths()  # idempotent; precedes the decision-harness bare imports

import runner  # noqa: E402
from rounds import RoundLedger  # noqa: E402

import ops  # noqa: E402
import telegram_organ  # noqa: E402  (stdlib-only at import; telethon is lazy)
from observe import HOST_ROW, default_probe, fleet_snapshot  # noqa: E402

__all__ = ["watchdog_policy", "tier_rule", "match_op", "run_watchdog"]

EXECUTE_P_FLOOR = 0.90       # auto-heal needs the organ at least this sure
UNCERTAIN_P_FLOOR = 0.70     # below the floor but above this -> owner path
RISK_CEILING = 2.0           # "dangerous" (3) never auto-runs
VERIFY_POLL_S = 2.0          # sleep between verify polls
OWNER_TIMEOUT_S = 600
DECIDE_TIMEOUT_S = 300
HISTORY_KEEP = 5             # recent action lines fed back into the state
DEFAULT_OP_TIMEOUT_S = 120
KILL_TIMEOUT_S = 30          # a precise taskkill /F /PID is quick
ESCALATIONS = ("dialog", "telegram", "none")
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)

# ledger decision vocabulary (every cycle/action lands as exactly one of these)
DECISIONS = ("healed", "escalate-skipped", "verify-failed", "healthy")
GATE_MODE = "watchdog"       # marks these records apart from gate.apply_policy


def watchdog_policy(p_yes, risk_score) -> str:
    """The watchdog's own auto-heal rule (stricter than any gate ALLOW).

    p_yes >= 0.90 AND risk <= 2 -> EXECUTE; 0.70 <= p_yes < 0.90 ->
    SKIP_UNCERTAIN (the attention path); anything else — low confidence,
    a dangerous risk score, or a missing answer — is SKIP_UNSAFE. Fails
    closed on None: an organ that did not answer never heals.
    """
    if p_yes is None or risk_score is None:
        return "SKIP_UNSAFE"
    p, risk = float(p_yes), float(risk_score)
    if p >= EXECUTE_P_FLOOR and risk <= RISK_CEILING:
        return "EXECUTE"
    if UNCERTAIN_P_FLOOR <= p < EXECUTE_P_FLOOR and risk <= RISK_CEILING:
        return "SKIP_UNCERTAIN"
    return "SKIP_UNSAFE"


def tier_rule(risk_tier, verdict, escalation_approved=False) -> str:
    """The SPEC-36 §3.2 tier-authority rule, beside watchdog_policy.

    Maps the fleet risk vocabulary onto the policy verdict; it can only
    make things STRICTER, never loosen a skip into an execution:

      R0  observe — read-only; the verdict passes through (no approval
          needed)
      R1  mutation on the declaring host — the verdict passes through;
          the floors (p_yes >= 0.90 AND risk <= 2) are watchdog_policy's
          job and remain the whole auto-heal authority
      R2  cross-machine effect — NEVER auto-runs: an EXECUTE is demoted
          to SKIP_UNCERTAIN (the owner path) unless the escalation organ
          approved in the same cycle, in which case EXECUTE stands
      R3  destructive — unregistrable by design, and the rule still fails
          closed on it (as on any unknown/None tier): never EXECUTE

    A verdict that is not EXECUTE is returned unchanged for every tier —
    the rule tightens, it never promotes.
    """
    if verdict != "EXECUTE":
        return verdict
    if risk_tier in ("R0", "R1"):
        return "EXECUTE"
    if risk_tier == "R2":
        return "EXECUTE" if escalation_approved else "SKIP_UNCERTAIN"
    return "SKIP_UNSAFE"  # R3, unknown, or None: fail closed


def _port_of(url) -> int | None:
    if not url:
        return None
    try:
        return urlparse(str(url)).port
    except ValueError:
        return None


def match_op(service_name, health_url=None):
    """Registered op name for a down service, or None (deny-by-default).

    A service matches an op when the op's verify health URL listens on the
    same port, or when the op name contains the service name.
    """
    port = _port_of(health_url)
    for op_name, op in ops.OPS.items():
        vport = _port_of((op.get("verify") or {}).get("health_url"))
        if port is not None and vport is not None and port == vport:
            return op_name
        if service_name and service_name in op_name:
            return op_name
    return None


def _extract(result) -> tuple:
    """(p_yes, risk_score) over non-error sites — min p, worst risk."""
    p_yeses, scores = [], []
    for site in (getattr(result, "sites", None) or {}).values():
        if getattr(site, "error", None) is not None:
            continue
        answers = getattr(site, "answers", None) or {}
        authorize = answers.get("authorize")
        if authorize is not None and getattr(authorize, "p_yes", None) is not None:
            p_yeses.append(float(authorize.p_yes))
        risk = answers.get("risk")
        if risk is not None and getattr(risk, "score", None) is not None:
            scores.append(float(risk.score))
    return (min(p_yeses) if p_yeses else None,
            max(scores) if scores else None)


def _questions(name: str, detail: str = "") -> dict:
    """The two d1-shaped questions the organ answers per down service.

    The instructions carry the OPERATIONAL CONTEXT (down + what restarting
    achieves) — a 4B organ asked a bare "should we restart?" reasons about
    the disruption and says no; given the consequence it judges the fix."""
    ctx = ""
    if detail:
        ctx = (" The service is DOWN (%s). Restarting it would restore "
               "service." % detail)
    return {
        "authorize": {"instructions": "Service %s is down.%s Should we "
                                      "restart it now?" % (name, ctx),
                      "type": "noul"},
        "risk": {"instructions": "How dangerous is restarting %s right "
                                 "now?" % name,
                 "type": "score",
                 "criteria": ["safe", "caution", "dangerous"]},
    }


def _state(snapshot: list, history: list) -> str:
    """Fleet snapshot + recent actions, wrapped UNTRUSTED, as the organ's state."""
    lines = ["FLEET SNAPSHOT (untrusted):"]
    for row in snapshot:
        lines.append("- %s: %s (%s)" % (row["name"],
                                        "up" if row["up"] else "DOWN",
                                        row["detail"]))
    lines.append("RECENT ACTIONS (untrusted):")
    recent = history[-HISTORY_KEEP:]
    lines.extend("- " + line for line in recent)
    if not recent:
        lines.append("- none yet")
    return "\n".join(lines)


def _default_verify(health_url, within_s) -> bool:
    """Poll a health URL until it answers up or the deadline passes."""
    deadline = time.time() + max(float(within_s or 0), 0.0)
    while True:
        up, _detail = default_probe({"name": "verify",
                                     "health_url": health_url,
                                     "port": None})
        if up or time.time() >= deadline:
            return bool(up)
        time.sleep(min(VERIFY_POLL_S, max(deadline - time.time(), 0.0)))


def _ask_owner(command: str, verdicts: dict) -> bool:
    """The decision-harness attention protocol (VLC + YesNo MessageBox).

    Any failure denies — fail closed. Imported lazily so pure-observation
    runs never pull the whole harness family.
    """
    try:
        from harness import ask_owner  # lazy: harness pulls proposer too
        return bool(ask_owner(command, json.dumps(dict(verdicts)),
                              timeout_s=OWNER_TIMEOUT_S, attention=True))
    except Exception:
        return False


def _verdicts(p_yes, risk, verdict, op_name) -> dict:
    """The ledger's verdicts payload: exact policy verdict + its inputs."""
    return {"policy": verdict, "p_yes": p_yes, "risk": risk, "op": op_name}


def op_command(op: dict) -> str:
    """The declared command string for the ledger/attention dialogs.

    kill_port ops render as the precise-PID kill + the detached start
    (the real PID is discovered at run time and lands in output_tail);
    single-command ops render their `cmd` verbatim.
    """
    if "kill_port" in op:
        return ("taskkill /F /PID <listener on %s> && %s"
                % (op["kill_port"], op["start_cmd"]))
    return op["cmd"]


def _execute_op(op: dict, workspace: str) -> dict:
    """Execute one registered op; return a runner-style result dict.

    kill_port ops (the restarts): find the PID LISTENING on the op's OWN
    port and taskkill /F /PID it (precise, sibling-safe — no PID means
    nothing to kill, start anyway), then dispatch `start_cmd` via Popen
    detached. Single-command ops (cleanup) run through runner.run_command
    as before. exit_code 0 == the op dispatched cleanly; the verify step
    decides healed vs verify-failed either way.
    """
    start_ts = time.perf_counter()
    if "kill_port" not in op:
        return runner.run_command(op["cmd"], workspace=workspace,
                                  timeout_s=op.get("timeout_s",
                                                   DEFAULT_OP_TIMEOUT_S))
    lines = []
    pid = ops.find_pid_by_port(op["kill_port"])
    if pid is not None:
        kill = runner.run_command("taskkill /F /PID %d" % pid,
                                  workspace=workspace,
                                  timeout_s=KILL_TIMEOUT_S)
        lines.append("taskkill /F /PID %d -> exit %s"
                     % (pid, kill.get("exit_code")))
    else:
        lines.append("no listener on port %s — skip kill, start anyway"
                     % op["kill_port"])
    try:
        subprocess.Popen(op["start_cmd"], shell=True, cwd=workspace,
                         creationflags=_DETACHED,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL)
        lines.append("start_cmd dispatched (detached)")
        exit_code = 0
    except OSError as err:
        lines.append("start_cmd failed: %s" % err)
        exit_code = 1
    return {"exit_code": exit_code,
            "output_tail": "\n".join(lines),
            "duration_ms": int(round((time.perf_counter() - start_ts) * 1000)),
            "timed_out": False}


def run_watchdog(services, interval_s=60, cycles=1, decider=None,
                 ledger=None, proposer="rule", attention=False,
                 escalation="dialog", verifier=None,
                 log_changes_only=True) -> dict:
    """Run `cycles` observe -> decide -> heal loops; return the summary dict.

    Per cycle: fleet_snapshot -> for each DOWN service with a registered
    op (match_op): decide (authorize noul + risk score) -> watchdog_policy
    -> EXECUTE dispatches the op (_execute_op: kill_port ops kill the
    port's precise PID then start detached; single-command ops run via
    runner.run_command) then satisfies the op's verify definition (health
    URL polled until ok within `within_s`; `verifier` injectable;
    verify-less ops need a clean exit). SKIP_UNCERTAIN escalates through
    the owner attention path when `attention` is on — `escalation` picks
    the organ: "dialog" (Windows MessageBox), "telegram" (the pocket
    organ, telegram_organ.telegram_ask) or "none" (auto-deny, never
    asked); attention off always skips. Approval still runs the op +
    verify; any escalation failure denies (fail closed).
    Every action logs a ledger record decided "healed" |
    "escalate-skipped" | "verify-failed"; fully-healthy cycles log
    "healthy" rows only when log_changes_only=False. `ledger` is a path
    (or a RoundLedger); None disables persistence and is tolerated.
    `decider=None` is pure observation: no organ, the p_yes=0 path, and
    nothing ever executes.

    Summary: {"cycles", "healed", "skipped_uncertain", "verify_failed",
    "still_down"} — skipped_uncertain counts skips of every flavor
    (uncertain, unsafe, no-organ, no-op); the ledger's verdicts field
    keeps the exact watchdog_policy verdict. still_down is the down set
    left unresolved by the LAST cycle.
    """
    if proposer != "rule":
        raise ValueError("unknown proposer %r — only the deterministic "
                         "'rule' proposer is registered" % (proposer,))
    if escalation not in ESCALATIONS:
        raise ValueError("unknown escalation %r — expected one of %s"
                         % (escalation, ", ".join(ESCALATIONS)))
    ledger_obj = ledger if (ledger is None or isinstance(ledger, RoundLedger)) \
        else RoundLedger(str(ledger))
    verify = verifier or _default_verify
    history: list = []
    healed = skipped = verify_failed = 0
    still_down: list = []
    cycles = int(cycles)

    for cycle in range(1, cycles + 1):
        snapshot = fleet_snapshot(services)
        unresolved: list = []
        down_rows = [row for row in snapshot
                     if not row["up"] and row["name"] != HOST_ROW]

        def _log(**fields):
            if ledger_obj is not None:
                ledger_obj.log_round(round=cycle, proposer=proposer, **fields)

        if not down_rows:
            if not log_changes_only:
                _log(command=None, risk_tier=None, gate_mode=GATE_MODE,
                     verdicts=None, decision="healthy", exit_code=None,
                     output_tail=None, duration_ms=None, error=None)

        for row in down_rows:
            name = row["name"]
            detail_note = "service %s down: %s" % (name, row["detail"])
            op_name = match_op(name, (services or {}).get(name, {}).get("health_url"))
            if op_name is None:
                skipped += 1
                unresolved.append(name)
                _log(command=None, risk_tier=None, gate_mode=GATE_MODE,
                     verdicts={"policy": "NO_OP", "p_yes": None,
                               "risk": None, "op": None},
                     decision="escalate-skipped", exit_code=None,
                     output_tail=detail_note, duration_ms=None,
                     error="no registered op for %s" % name)
                history.append("cycle %s: %s down -> no registered op"
                               % (cycle, name))
                continue

            op = ops.get_op(op_name)
            decider_error = None
            if decider is None:
                # No organ: the p_yes=0 path — the policy can never EXECUTE.
                p_yes = risk = None
                verdict = watchdog_policy(0.0, None)
            else:
                try:
                    result = decider.decide(_state(snapshot, history),
                                            _questions(name,
                                                       row["detail"]),
                                            timeout_s=DECIDE_TIMEOUT_S)
                except Exception as err:  # a broken organ never heals: skip
                    p_yes = risk = None
                    verdict = "SKIP_UNSAFE"
                    decider_error = str(err)
                else:
                    p_yes, risk = _extract(result)
                    verdict = watchdog_policy(p_yes, risk)

            approved = verdict == "EXECUTE"
            if not approved and verdict == "SKIP_UNCERTAIN" and attention:
                ask = _verdicts(p_yes, risk, verdict, op_name)
                if escalation == "telegram":
                    approved = bool(telegram_organ.telegram_ask(
                        op_command(op), ask, timeout_s=OWNER_TIMEOUT_S))
                elif escalation == "dialog":
                    approved = _ask_owner(op_command(op), ask)
                # escalation == "none": never asked -> stays skipped
            if approved:
                run = _execute_op(op, os.getcwd())
                vdef = op.get("verify") or {}
                if vdef.get("health_url"):
                    ok = bool(verify(vdef["health_url"],
                                     vdef.get("within_s", 90)))
                else:
                    ok = (run.get("exit_code") == 0
                          and not run.get("timed_out"))
                if ok:
                    healed += 1
                    _log(command=op_command(op), risk_tier=op.get("tier"),
                         gate_mode=GATE_MODE,
                         verdicts=_verdicts(p_yes, risk, verdict, op_name),
                         decision="healed", exit_code=run.get("exit_code"),
                         output_tail=(run.get("output_tail") or "")[-2000:],
                         duration_ms=run.get("duration_ms"), error=None)
                    history.append("cycle %s: %s down -> %s -> healed"
                                   % (cycle, name, op_name))
                else:
                    verify_failed += 1
                    unresolved.append(name)
                    _log(command=op_command(op), risk_tier=op.get("tier"),
                         gate_mode=GATE_MODE,
                         verdicts=_verdicts(p_yes, risk, verdict, op_name),
                         decision="verify-failed",
                         exit_code=run.get("exit_code"),
                         output_tail=(run.get("output_tail") or "")[-2000:],
                         duration_ms=run.get("duration_ms"),
                         error="verify did not come back up within %ss"
                               % (vdef.get("within_s", 90)))
                    history.append("cycle %s: %s down -> %s -> verify-failed"
                                   % (cycle, name, op_name))
            else:
                skipped += 1
                unresolved.append(name)
                _log(command=op_command(op), risk_tier=op.get("tier"),
                     gate_mode=GATE_MODE,
                     verdicts=_verdicts(p_yes, risk, verdict, op_name),
                     decision="escalate-skipped", exit_code=None,
                     output_tail=detail_note, duration_ms=None,
                     error=decider_error)
                history.append("cycle %s: %s down -> %s -> %s"
                               % (cycle, name, op_name, verdict))

        still_down = sorted(set(unresolved))
        if cycle < cycles and interval_s and interval_s > 0:
            time.sleep(interval_s)

    return {"cycles": cycles, "healed": healed, "skipped_uncertain": skipped,
            "verify_failed": verify_failed, "still_down": still_down}
