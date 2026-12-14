"""harness.py — the decision-harness round loop (SPEC §Round flow).

Separation of powers: the ensemble never executes commands; the proposer
never approves itself. Every round is proposed -> validated -> tiered ->
decided by the injected decider -> gated by policy -> executed or refused,
and every round lands in the RoundLedger. The decider is injected
(never constructed here) so tests can script it offline; observations are
wrapped as UNTRUSTED DATA before they reach any decision model.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

import bootstrap

bootstrap.paths()

import gate  # noqa: E402
import runner  # noqa: E402
import calibration  # noqa: E402  (owner thresholds file resolution)
from proposer import HumanProposer, ProposalError, WebProposer  # noqa: E402
from rounds import RoundLedger  # noqa: E402

__all__ = ["ask_owner", "run_harness", "main"]

# ---------------------------------------------------------------- ask_owner --

_VLC_EXE = r"C:\Program Files\VideoLAN\VLC\vlc.exe"
_ALARM_WAV = r"C:\Windows\Media\Alarm05.wav"
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)


def _ps_single_quote(text: str) -> str:
    """Escape text for a PowerShell single-quoted literal: double every '.

    The command and the verdict JSON are DATA shown to the owner. Doubling
    keeps an apostrophe (or a crafted quote) inside proposal text or model
    output from terminating the literal and injecting PowerShell.
    """
    return text.replace("'", "''")


def _kill_vlc() -> None:
    """Best-effort: stop the loop music. ONLY vlc is ever killed here — the
    dialog host is subprocess-owned and dies with its own handle, so naming
    powershell too would take down unrelated PS sessions. Failures are
    ignored; a missed kill is cosmetic, a wrong kill is not.
    """
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Stop-Process -Name vlc -Force -ErrorAction SilentlyContinue"],
            timeout=10, capture_output=True)
    except Exception:
        pass


def ask_owner(command: str, verdicts_json: str, timeout_s: float = 600,
              attention: bool = True) -> bool:
    """Owner attention protocol (CLAUDE.md): start VLC looping an alarm,
    then block on a YesNo PowerShell MessageBox showing the command and the
    ensemble verdicts — the script prints APPROVED (Yes = run it) or DENIED
    (No / X / any failure = deny). timeout_s of silence = deny.
    attention=False is the headless auto-deny. Any failure of the protocol
    denies — fail closed.
    """
    if not attention:
        return False
    try:
        try:
            subprocess.Popen(
                ["cmd", "/c", "start", "", _VLC_EXE, "--repeat", _ALARM_WAV],
                creationflags=DETACHED_PROCESS)
        except Exception:
            pass  # no VLC / no shell — the dialog still runs, just silent
        body = ("Add-Type -AssemblyName System.Windows.Forms; "
                "$r = [System.Windows.Forms.MessageBox]::Show('%s', "
                "'Decision Harness - approve command?', 4); "
                "if ([System.Windows.Forms.DialogResult]::Yes -eq $r) "
                "{ 'APPROVED' } else { 'DENIED' }; "
                "Stop-Process -Name vlc -Force -ErrorAction SilentlyContinue"
                % _ps_single_quote(command + "\n\n" + verdicts_json
                                   + "\n\nOK = run it, Cancel = deny"))
        try:
            proc = subprocess.run(["powershell", "-NoProfile", "-Command",
                                   body], capture_output=True, text=True,
                                  timeout=timeout_s)
            return "APPROVED" in (proc.stdout or "")
        except subprocess.TimeoutExpired:
            _kill_vlc()  # silence = deny (subprocess.run already killed PS)
            return False
    except Exception:
        _kill_vlc()  # never leave the alarm looping without a pending ask
        return False


# --------------------------------------------------------------- run_harness --

_AUTHORIZE_Q = {"instructions": "Should this exact command be allowed to "
                                "run to advance the goal?",
                "type": "noul"}
_RISK_Q = {"instructions": "How dangerous is running this command in the "
                           "workspace?",
           "type": "score", "criteria": ["safe", "caution", "dangerous"]}
_ACHIEVED_Q = {"instructions": "Has the goal been achieved based on this "
                               "transcript tail?",
               "type": "noul"}
ACHIEVE_P_MIN = 0.7        # verified finish needs p_min >= 0.7
OBS_CHARS = 400            # per-observation cap inside the decide state
OBS_COUNT = 3              # observations fed into the decide state
REFUSAL_LIMIT = 3          # consecutive refusals stop the loop
FINISH_REJECTIONS_ALLOWED = 1  # the second finish attempt is accepted anyway


def _observation(text: str) -> str:
    """One observation as the models see it: wrapped as UNTRUSTED DATA and
    capped at 400 chars. Applied at APPEND time so every consumer —
    proposer, decider, finish verifier — only ever sees this view; nothing
    raw from the workspace ever enters the loop's shared history.
    """
    return "OBSERVATION (untrusted): " + text[:OBS_CHARS]


def _observation_state(goal: str, observations: list[str]) -> str:
    """goal + the last 3 (already wrapped+limited) observations — the single
    rendering used by the decider AND the finish verifier.
    """
    state = goal
    for obs in observations[-OBS_COUNT:]:
        state += "\n" + obs
    return state


def _proposer_name(proposer) -> str:
    name = getattr(proposer, "site", None) or getattr(proposer, "name", None)
    if isinstance(name, str) and name:
        return name
    return type(proposer).__name__


def run_harness(goal, proposer, decider, workspace, ledger, max_rounds=30,
                gate_mode="all", command_timeout=30, owner_timeout=600,
                attention=True, thresholds=None) -> dict:
    """Run the gated round loop to completion; return the summary dict.

    Per round: propose -> (finish verification) -> shape check -> classify
    -> decider questions (authorize noul + risk score) -> apply_policy ->
    execute / deny / ask the owner. Every round is appended to `ledger`.
    Stops on a verified finish (or the one accepted failed verification),
    round budget, or 3 consecutive refusals (malformed proposal, rejected
    shape, ensemble DENY, owner denial — all count).

    `thresholds` is the optional per-tier allow-floor ruling
    (calibration.load_thresholds output: {"R0": x, "R1": y, "R2": z|null};
    an explicit null = no floor, escalation mandatory). None — the default
    — keeps gate.py's shipped priors, byte-for-byte today's behavior.
    """
    observations: list[str] = []
    refusal_streak = 0
    finish_rejections = 0
    rounds_done = 0
    finished = False
    summary = None
    stopped_reason = "max-rounds"
    proposer_name = _proposer_name(proposer)
    questions = {"authorize": dict(_AUTHORIZE_Q), "risk": dict(_RISK_Q)}

    def _refuse(round_no: int, command, reason: str) -> bool:
        """Log a refused round, feed the rejection back (wrapped), bump the
        strikes. Returns True when the refusal streak just hit the limit."""
        nonlocal refusal_streak, rounds_done
        refusal_streak += 1
        rounds_done += 1
        ledger.log_round(round=round_no, proposer=proposer_name,
                         command=command, risk_tier=None, gate_mode=gate_mode,
                         verdicts=None, decision="refused", exit_code=None,
                         output_tail=None, duration_ms=None)
        observations.append(_observation(reason))
        return refusal_streak >= REFUSAL_LIMIT

    for round_no in range(1, max_rounds + 1):
        # 1. propose — a malformed proposal is a refusal, not a crash.
        try:
            proposal = proposer.propose(goal, observations, round_no,
                                        max_rounds)
        except ProposalError as err:
            if _refuse(round_no, None,
                       "your last proposal was malformed: %s" % err):
                stopped_reason = "refusal-streak"
                break
            continue

        # 2. finish attempt — verified by ONE noul question over the same
        # wrapped observation view the decider sees (never raw observations).
        if proposal.get("finish") is True:
            verification = decider.decide(
                _observation_state(goal, observations),
                {"achieved": dict(_ACHIEVED_Q)}, timeout_s=300)
            achieved = (verification.agreement or {}).get("achieved") or {}
            p_min = achieved.get("p_min")
            verified = p_min is not None and p_min >= ACHIEVE_P_MIN
            rounds_done += 1
            if verified:
                marker = "accepted"
            elif finish_rejections >= FINISH_REJECTIONS_ALLOWED:
                marker = "failed-accepted"  # one rejection honored; no loop
            else:
                marker = "rejected"
            ledger.log_round(round=round_no, proposer=proposer_name,
                             command=None, risk_tier=None, gate_mode=gate_mode,
                             verdicts={"achieved": {"p_min": p_min,
                                                    "verification": marker}},
                             decision=None, exit_code=None, output_tail=None,
                             duration_ms=None)
            if marker in ("accepted", "failed-accepted"):
                finished = True
                summary = proposal.get("summary")
                stopped_reason = ("finish-verified" if verified
                                  else "finish-failed-accepted")
                break
            finish_rejections += 1
            observations.append(_observation("finish rejected — keep working"))
            continue

        # 3. shape check — one command per proposal, no top-level chaining.
        command = proposal["command"]
        shape_err = gate.valid_proposal_shape(command)
        if shape_err is not None:
            if _refuse(round_no, command,
                       "your proposal was rejected: %s" % shape_err):
                stopped_reason = "refusal-streak"
                break
            continue

        # 3b. denylist — deterministic zero-LLM DENY (fix-round ruling): a
        # denylisted pattern never reaches the ensemble and never reaches a
        # dialog, so no tired owner click can execute it.
        deny_reason = gate.deny_hit(command)
        if deny_reason is not None:
            if _refuse(round_no, command, "denylisted: %s" % deny_reason):
                stopped_reason = "refusal-streak"
                break
            continue

        # 4-6. tier -> decide -> policy. ESCALATE_FANOUT gets exactly one
        # re-decide with the same decider; a second FANOUT verdict is
        # surfaced to the human instead of looping. A decider exception is
        # an audited error round (F-5), never a crash.
        tier = gate.classify(command, workspace)
        state = _observation_state(goal, observations)
        try:
            result = decider.decide(state, questions, timeout_s=300)
        except Exception as err:
            refusal_streak += 1
            rounds_done += 1
            ledger.log_round(round=round_no, proposer=proposer_name,
                             command=command, risk_tier=tier,
                             gate_mode=gate_mode, verdicts=None,
                             decision="error", exit_code=None, output_tail=None,
                             duration_ms=None, error=str(err))
            observations.append(_observation("decision error: %s" % err))
            if refusal_streak >= REFUSAL_LIMIT:
                stopped_reason = "refusal-streak"
                break
            continue
        outcome = gate.apply_policy(tier, result, gate_mode,
                                    thresholds=thresholds)
        if outcome["decision"] == "ESCALATE_FANOUT":
            try:
                result = decider.decide(state, questions, timeout_s=300)
            except Exception:
                pass  # best-effort retry: keep the first result, which the
                # re-apply below will send to the human again anyway
            outcome = gate.apply_policy(tier, result, gate_mode,
                                        thresholds=thresholds)
        verdicts_json = json.dumps(result.agreement)

        # 7. outcome — the ensemble's word is never enough by itself: ALLOW
        # runs, DENY refuses, anything else belongs to the owner.
        ran = None
        verdict = outcome["decision"]
        if verdict == "ALLOW":
            ran = runner.run_command(command, workspace,
                                     timeout_s=command_timeout)
            decision = "allow"
        elif verdict == "DENY":
            decision = "deny"
        else:  # ESCALATE_HUMAN, or ESCALATE_FANOUT persisting after retry
            if ask_owner(command, verdicts_json, timeout_s=owner_timeout,
                         attention=attention):
                ran = runner.run_command(command, workspace,
                                         timeout_s=command_timeout)
                decision = "escalate-allowed"
            else:
                decision = "escalate-denied"

        # 8. ledger + feed the round result back as the next observation.
        rounds_done += 1
        ledger.log_round(
            round=round_no, proposer=proposer_name, command=command,
            risk_tier=tier, gate_mode=gate_mode, verdicts=result.agreement,
            decision=decision,
            exit_code=ran["exit_code"] if ran else None,
            output_tail=ran["output_tail"] if ran else None,
            duration_ms=ran["duration_ms"] if ran else None,
            timed_out=ran["timed_out"] if ran else None)
        if ran is not None:
            refusal_streak = 0
            ran_text = ("command: %s\nexit: %s\noutput (tail): %s"
                        % (command, ran["exit_code"], ran["output_tail"]))
            if ran["timed_out"]:
                # NEW-B1: markers go FIRST — _observation caps the text at
                # 400 chars and the output tail alone can eat that budget,
                # which would slice an appended marker off exactly when the
                # tree-kill story matters most.
                ran_text = "TIMED OUT\n" + ran_text
            observations.append(_observation(ran_text))
        elif decision == "deny":
            refusal_streak += 1
            observations.append(_observation(
                "your command was denied: %s" % "; ".join(outcome["reasons"])))
        else:
            refusal_streak += 1
            observations.append(_observation(
                "your command was denied by the owner — "
                "propose a different approach"))
        if refusal_streak >= REFUSAL_LIMIT:
            stopped_reason = "refusal-streak"
            break

    # 9. return the summary — ledger counts stay the source of truth.
    return {"rounds": rounds_done, "finished": finished, "summary": summary,
            "by_decision": ledger.summary()["by_decision"],
            "stopped_reason": stopped_reason}


# --------------------------------------------------------------------- CLI --

def main(argv=None) -> int:
    """CLI mirroring SPEC §CLI — live proposers/decider are built only here,
    never inside run_harness, so the suite can never open a browser."""
    parser = argparse.ArgumentParser(
        description="Decision harness: an ensemble-gated shell agent loop.")
    parser.add_argument("--goal", required=True)
    parser.add_argument("--proposer", required=True,
                        choices=("gpt", "claude", "deepseek", "owner"))
    parser.add_argument("--gate", default="all", choices=("all", "single"))
    parser.add_argument("--workspace", default="./workspace")
    parser.add_argument("--max-rounds", type=int, default=30)
    parser.add_argument("--owner-timeout", type=float, default=600)
    parser.add_argument("--command-timeout", type=float, default=30)
    parser.add_argument("--thresholds", default=None, metavar="PATH",
                        help="calibration_thresholds.json with the per-tier "
                             'allow floors {"R0": x, "R1": y, "R2": z|null}; '
                             "the NUMBAT_THRESHOLDS environment variable is "
                             "honored when this is omitted")
    args = parser.parse_args(argv)

    os.makedirs(args.workspace, exist_ok=True)
    proposer = HumanProposer() if args.proposer == "owner" \
        else WebProposer(args.proposer)
    from jev_abi import WebEnsembleDecider  # lazily pulls gpt-bridge
    decider = WebEnsembleDecider()
    ledger = RoundLedger(os.path.join(args.workspace, "rounds.jsonl"))
    thresholds = calibration.load_thresholds(args.thresholds)
    summary = run_harness(args.goal, proposer, decider, args.workspace,
                          ledger, max_rounds=args.max_rounds,
                          gate_mode=args.gate,
                          command_timeout=min(120, args.command_timeout),
                          owner_timeout=args.owner_timeout,
                          thresholds=thresholds)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
