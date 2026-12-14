"""chat.py — numbat chat: the interactive session loop for the decision harness.

The first way to actually TALK to Numbat OS. One persistent ChatSession owns
one RoundLedger; every line you type is either a slash command (handled in
-session, zero LLM) or an OBJECTIVE, which runs harness.run_harness with the
owner as proposer (HumanProposer) and an injected decider.

Decider attachment:
  - `decider=` param (tests inject fakes; the CLI injects RogTypedDecider
    for --decider <url>, or EscalateAllDecider for escalation-only mode).
  - decider=None (programmatic default): the live WebEnsembleDecider is
    lazily imported on first objective IF available; otherwise the session
    runs in escalation-only mode (no organ attached).

Escalation-only mode still runs the full gated loop — the denylist and the
shape checks stay deterministic, and every remaining decision lands on
ask_owner: the OWNER is the decider, nothing runs on model authority.

The TESTING LAW holds: tests inject everything; chat.py never opens a
browser or runs a command itself.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap  # noqa: E402

bootstrap.paths()

import harness  # noqa: E402
import calibration  # noqa: E402  (owner thresholds file resolution)
from jev_abi.agreement import compute_agreement  # noqa: E402
from jev_abi.ledger import Ledger  # noqa: E402
from jev_abi.types import Answer, DecisionResult, SiteAnswers  # noqa: E402
from proposer import HumanProposer  # noqa: E402
from rounds import RoundLedger  # noqa: E402
from weaning import wean_report  # noqa: E402

__all__ = ["ChatSession", "EscalateAllDecider", "repl", "main"]

ESCALATION_ONLY_NOTE = ("escalation-only - no organ attached; every gate "
                        "decision goes to the owner dialog")
HISTORY_DEFAULT = 10
GOAL_ECHO_CHARS = 80
COMMAND_CLIP = 60


# --------------------------------------------------- escalation-only organ --

class EscalateAllDecider:
    """The no-organ decider: one site that never allows and never denies.

    authorize answers p_yes 0.5 (not a no-vote, so no voice DENY) and risk
    scores 2. With one usable site the all-mode policy can never ALLOW
    (usable < 2) — R0 falls to the fan-out retry, everything else goes
    straight to ESCALATE_HUMAN. Under run_harness that means every command
    that survives the denylist and shape checks is decided by ask_owner.
    """

    name = "escalation-only"

    def __init__(self):
        self._counter = 0

    def decide(self, state: str, questions: dict,
               timeout_s: int = 300) -> DecisionResult:
        self._counter += 1
        answers = {}
        for qid, q in questions.items():
            if q["type"] == "noul":
                answers[qid] = Answer(
                    question_id=qid, type="noul",
                    probabilities={"yes": 0.5, "no": 0.5},
                    p_yes=0.5, confidence=0.0)
            elif q["type"] == "score":
                criteria = list(q["criteria"])
                answers[qid] = Answer(
                    question_id=qid, type="score",
                    probabilities={c: 1.0 / len(criteria) for c in criteria},
                    answer="caution", score=2.0, confidence=0.0,
                    legend=criteria)
            else:  # choice: abstain evenly, the policy still escalates
                criteria = list(q["criteria"])
                answers[qid] = Answer(
                    question_id=qid, type="choice",
                    probabilities={c: 1.0 / len(criteria) for c in criteria},
                    answer=criteria[0] if criteria else None,
                    confidence=0.0, legend=criteria)
        result = DecisionResult(
            decision_id="esc_%06d" % self._counter,
            question_types={qid: q["type"] for qid, q in questions.items()},
            sites={self.name: SiteAnswers(site=self.name, answers=answers)},
            state_version=self._counter)
        result.agreement = compute_agreement(result)
        return result


def _load_web_decider():
    """Lazily attach the live ensemble (pulls gpt-bridge — never in tests).

    Module-level so tests can monkeypatch this to force the escalation-only
    fallback or to assert the import never happens when a decider is given.
    """
    from jev_abi import WebEnsembleDecider
    return WebEnsembleDecider()


# -------------------------------------------------------------- rendering --

def _clip(text, limit: int) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[:limit] + "..."


def _record_line(rec: dict) -> str:
    command = rec.get("command")
    command_text = "-" if command is None else _clip(command, COMMAND_CLIP)
    return "round=%s decision=%s proposer=%s command=%s" % (
        rec.get("round"), rec.get("decision"),
        rec.get("proposer") or "-", command_text)


def _goal_counts(records: list) -> str:
    counts: dict = {}
    for rec in records:
        decision = rec.get("decision")
        counts[decision] = counts.get(decision, 0) + 1
    if not counts:
        return "none"
    return ", ".join("%s=%d" % (decision if decision is not None else "finish",
                                n) for decision, n
                     in sorted(counts.items(), key=lambda kv: str(kv[0])))


# ------------------------------------------------------------- the session --

class ChatSession:
    """One persistent chat over one RoundLedger.

    escalation: "dialog" (default) routes escalations through ask_owner's
    music + approve dialog; any other value fails closed — escalations
    auto-deny (run_harness attention=False, the headless stance).
    """

    def __init__(self, workspace, ledger_path, decider=None,
                 escalation="dialog", attention=True, thresholds=None):
        self.workspace = workspace
        self.ledger_path = ledger_path
        self.decider = decider
        self.escalation = escalation
        self.attention = bool(attention) and escalation == "dialog"
        # optional per-tier allow floors (calibration.load_thresholds
        # output); None = gate.py's shipped priors, unchanged behavior
        self.thresholds = thresholds
        os.makedirs(workspace, exist_ok=True)
        self.ledger = RoundLedger(ledger_path)
        self.done = False
        self._resolved = None  # (decider, mode) — resolved once, on demand

    # -- decider attachment ----------------------------------------------

    def _resolve_decider(self):
        """(decider, human-readable mode) — resolved once, cached."""
        if self._resolved is None:
            if isinstance(self.decider, EscalateAllDecider):
                self._resolved = (self.decider, ESCALATION_ONLY_NOTE)
            elif self.decider is not None:
                self._resolved = (
                    self.decider,
                    "injected organ (%s)" % type(self.decider).__name__)
            else:
                try:
                    self._resolved = (
                        _load_web_decider(),
                        "web ensemble (WebEnsembleDecider, 3-site fan-out)")
                except Exception as err:
                    self._resolved = (
                        EscalateAllDecider(),
                        ESCALATION_ONLY_NOTE + " (%s)" % err)
        return self._resolved

    # -- routing ----------------------------------------------------------

    def send(self, text: str) -> str:
        """One line in, one reply out. /-lines are commands; the rest is
        an OBJECTIVE for the gated harness loop."""
        line = text.strip()
        if self.done:
            return "session closed - start a new chat session."
        if not line:
            return "nothing to do - type an objective or /help."
        if line.startswith("/"):
            return self._slash(line)
        return self._objective(line)

    # -- objectives -------------------------------------------------------

    def _objective(self, goal: str) -> str:
        decider, mode = self._resolve_decider()
        try:
            start = len(self._records())
            run = harness.run_harness(
                goal=goal, proposer=HumanProposer(), decider=decider,
                workspace=self.workspace, ledger=self.ledger,
                attention=self.attention, thresholds=self.thresholds)
            records = self._records()[start:]
        except Exception as err:  # a failed objective must not kill the chat
            return "objective failed: %s" % err
        if run.get("finished"):
            finished = "finished: yes - %s" % (
                run.get("summary") or "(no summary given)")
        else:
            finished = "finished: no - stopped: %s" % run.get("stopped_reason")
        return "\n".join([
            "objective: %s" % _clip(goal, GOAL_ECHO_CHARS),
            finished,
            "rounds: %s" % run.get("rounds"),
            "decisions this goal: %s" % _goal_counts(records),
            "decider: %s" % mode,
        ])

    # -- slash commands (in-session, zero LLM) ----------------------------

    def _slash(self, line: str) -> str:
        parts = line.split()
        command = parts[0].lower()
        args = parts[1:]
        if command == "/status":
            return self._cmd_status()
        if command == "/history":
            return self._cmd_history(args)
        if command == "/why":
            return self._cmd_why(args)
        if command == "/help":
            return _HELP
        if command == "/quit":
            return self._cmd_quit()
        return "unknown command: %s (try /help)" % parts[0]

    def _records(self) -> list:
        return list(Ledger(self.ledger_path).iter_records())

    def _cmd_status(self) -> str:
        report = wean_report(self._records())
        overall = report["overall"]
        return "\n".join([
            "ledger: %s" % self.ledger_path,
            "rounds: %d" % self.ledger.summary()["rounds"],
            "by_decision: %s" % json.dumps(self.ledger.summary()["by_decision"],
                                           sort_keys=True),
            "weaning: verdict=%s local=%d escalated=%d errors=%d "
            "local_pct=%s escalation_rate=%s" % (
                report["verdict"], overall["local"], overall["escalated"],
                overall["errors"], overall["local_pct"],
                overall["escalation_rate"]),
        ])

    def _cmd_history(self, args: list) -> str:
        if not args:
            limit = HISTORY_DEFAULT
        else:
            try:
                limit = int(args[0])
            except ValueError:
                return "usage: /history [n]  (n = how many records, default %d)" \
                    % HISTORY_DEFAULT
            if limit < 1:
                return "usage: /history [n]  (n = how many records, default %d)" \
                    % HISTORY_DEFAULT
        records = self._records()[-limit:]
        if not records:
            return "ledger is empty - no rounds yet."
        return "last %d ledger record(s):\n%s" % (
            len(records), "\n".join(_record_line(rec) for rec in records))

    def _cmd_why(self, args: list) -> str:
        if len(args) != 1:
            return "usage: /why <round>"
        try:
            round_no = int(args[0])
        except ValueError:
            return "usage: /why <round>"
        matches = [rec for rec in self._records()
                   if rec.get("round") == round_no]
        if not matches:
            return "no ledger record for round %d (try /history)" % round_no
        rec = matches[-1]  # most recent occurrence across goals
        return "round %d ledger record (the raw evidence):\n%s" % (
            round_no, json.dumps(rec, indent=2, sort_keys=True, default=str))

    def _cmd_quit(self) -> str:
        self.done = True
        summary = self.ledger.summary()
        verdict = wean_report(self._records())["verdict"]
        return "session closed. rounds: %d by_decision: %s weaning verdict: %s" \
            % (summary["rounds"], json.dumps(summary["by_decision"],
                                             sort_keys=True), verdict)


_HELP = """commands:
  /status       weaning report over the session ledger
  /history [n]  last n ledger records, one line each (default 10)
  /why <round>  the full ledger record for that round (raw evidence)
  /help         this list
  /quit         end the session
anything else is an OBJECTIVE: it runs the gated harness loop with you as
the proposer (you will be prompted for one JSON command per round)."""


# -------------------------------------------------------------------- repl --

def repl(session: ChatSession, input_fn=input, print_fn=print):
    """The loop: read lines until /quit or EOF, print every reply.

    Fully testable: both the input and the printing are injected. Returns
    the /quit summary (or None on EOF).
    """
    while True:
        try:
            line = input_fn()
        except (EOFError, StopIteration):
            return None
        reply = session.send(line)
        print_fn(reply)
        if session.done:
            return reply


# --------------------------------------------------------------------- CLI --

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="numbat chat - an interactive session over the "
                    "decision harness.")
    parser.add_argument("--workspace", default="./workspace")
    parser.add_argument("--ledger", default=None,
                        help="ledger path (default <workspace>/rounds.jsonl)")
    parser.add_argument("--decider", default=None, metavar="URL",
                        help="live d1 organ endpoint (/v1/systemone); "
                             "omit for escalation-only mode")
    parser.add_argument("--thresholds", default=None, metavar="PATH",
                        help="calibration_thresholds.json with the per-tier "
                             'allow floors {"R0": x, "R1": y, "R2": z|null}; '
                             "the NUMBAT_THRESHOLDS environment variable is "
                             "honored when this is omitted")
    args = parser.parse_args(argv)

    ledger_path = args.ledger or os.path.join(args.workspace, "rounds.jsonl")
    if args.decider:
        from drive_d1 import RogTypedDecider  # imported live, here only
        decider = RogTypedDecider(endpoint=args.decider)
        note = None
        decider_line = "d1 organ @ %s" % args.decider
    else:
        decider = EscalateAllDecider()
        note = ("NO ORGAN ATTACHED - escalation-only mode: every command is "
                "decided by your dialog (the denylist still DENYs).")
        decider_line = "none (escalation-only)"
    thresholds = calibration.load_thresholds(args.thresholds)

    session = ChatSession(workspace=args.workspace, ledger_path=ledger_path,
                          decider=decider, thresholds=thresholds)
    print("NUMBAT CHAT - the decision harness, one conversation at a time")
    print("  workspace:  %s" % args.workspace)
    print("  ledger:     %s" % ledger_path)
    print("  decider:    %s" % decider_line)
    print("  escalation: dialog (alarm music + approve dialog)")
    print("  thresholds: %s" % (json.dumps(thresholds, sort_keys=True)
                                if thresholds else
                                "none (gate priors 0.85/0.85/0.95)"))
    if note:
        print(note)
    print("Type an objective, or /help for commands. /quit ends the session.")
    repl(session)
    return 0


if __name__ == "__main__":
    sys.exit(main())
