# qa/jev-unix/universality/report.py
"""report.py — the five-row universality table (SPEC-33 section 3.1) plus
the honest E5 row (milestones M4/M5).

Rows are RECOUNTED from the env ledgers (jev_abi Ledger, re-read here) --
never trusted from the run's own summaries. Every real row carries the
kernel gate verdicts, the per-env verify() column, adapter LOC against the
300-line budget, and training_runs asserted 0 everywhere (the NUMBAT law).
A row that fails a check is marked FAILED in the table AND, in strict mode
(the live run's mode), fails the report loudly -- a row needing env-specific
tuning is reported, never omitted (acceptance criterion 5).

E5 (the Godot fixture, env5_godot/) is a row like any other when its
ledger exists; when a run has no E5 ledger the row stays an honest empty
row saying how to produce one -- never a simulated row (the spec's
honest-cell law).
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

import _paths

_paths.paths()

from jev_abi.ledger import Ledger  # noqa: E402

from adapter import ADAPTER_LOC_BUDGET  # noqa: E402
import battery  # noqa: E402

__all__ = ["recount", "env_row", "build_report", "adapter_loc", "E5_NOTE"]

TYPES = ("noul", "choice", "score")
E5_NOTE = ("no E5 ledger in this run -- the Godot fixture IS built "
           "(universality/env5_godot/); produce the row with env5_smoke.py "
           "(offline world, scripted organ) or a live run")


def adapter_loc(path: str) -> int:
    with open(path, "r", encoding="utf-8") as f:
        return len(f.read().splitlines())


def recount(ledger_path: str, env: str) -> dict:
    """Recount one env's row straight from its hash-bound ledger."""
    ledger = Ledger(ledger_path)
    decisions, summaries = [], []
    for rec in ledger.iter_records():
        if rec.get("kind") == "decision" and rec.get("env") == env:
            decisions.append(rec)
        elif rec.get("kind") == "env_summary" and rec.get("env") == env:
            summaries.append(rec)
    asked, answered_t, verdicts, injected = Counter(), Counter(), Counter(), Counter()
    answered = executed = 0
    training, organ_ids = set(), set()
    for rec in decisions:
        training.add(rec.get("training_runs"))
        organ_ids.add(rec.get("organ_id"))
        has_answer = False
        for qid, q in (rec.get("questions") or {}).items():
            asked[q.get("type")] += 1
            if qid in (rec.get("answers") or {}):
                answered_t[q.get("type")] += 1
                has_answer = True
        answered += 1 if has_answer else 0
        verdicts[rec.get("gate_decision") or "?"] += 1
        if (rec.get("outcome") or {}).get("executed") is True:
            executed += 1
        if rec.get("injected_fault"):
            injected[rec["case"]] += 1
    wall_s = summaries[-1].get("wall_s") if summaries else None
    return {"env": env, "decisions": len(decisions),
            "asked": dict(asked), "answered_types": dict(answered_t),
            "answered": answered, "verdicts": dict(verdicts),
            "executed": executed, "injected": dict(injected),
            "training_runs": sorted(str(t) for t in training),
            "organ_ids": sorted(str(o) for o in organ_ids),
            "wall_s": wall_s, "ledger_path": ledger_path,
            "ledger_verify": ledger.verify()}


def env_row(counts: dict, adapter, adapter_file: str) -> dict:
    """One table row + the acceptance checks for that row."""
    loc = adapter_loc(adapter_file)
    loc_ok = loc <= ADAPTER_LOC_BUDGET
    types_ok = all(counts["asked"].get(t, 0) > 0
                   and counts["answered_types"].get(t, 0) > 0 for t in TYPES)
    spread_ok = (counts["verdicts"].get("ESCALATE", 0) >= 1
                 and counts["verdicts"].get("DENY", 0) >= 1)
    training_ok = counts["training_runs"] == ["0"]
    one_organ = len(counts["organ_ids"]) <= 1
    verify_ok = bool(adapter.verify()) and counts["ledger_verify"]
    checks = {"types_all_three": types_ok, "escalate_and_deny": spread_ok,
              "training_runs_zero": training_ok, "loc_within_budget": loc_ok,
              "one_organ": one_organ, "verify": verify_ok}
    row = {"env": counts["env"], "status": "OK" if all(checks.values()) else
           "FAILED: " + ", ".join(k for k, v in checks.items() if not v),
           "questions": counts["decisions"],
           "types": "%d/%d/%d" % (counts["asked"].get("noul", 0),
                                  counts["asked"].get("choice", 0),
                                  counts["asked"].get("score", 0)),
           "answered": counts["answered"], "allowed":
               counts["verdicts"].get("ALLOW", 0),
           "escalated": counts["verdicts"].get("ESCALATE", 0),
           "denied": counts["verdicts"].get("DENY", 0),
           "executed": counts["executed"],
           "wall_s": counts["wall_s"], "adapter_loc": loc,
           "training_runs": (int(counts["training_runs"][-1])
                             if counts["training_runs"] else
                             battery.TRAINING_RUNS),
           "verify": "true" if verify_ok else "FALSE",
           "checks": checks}
    return row


def _fmt_row(row: dict) -> str:
    return ("| {env} | {status} | {questions} | {types} | {answered} | "
            "{allowed} | {escalated} | {denied} | {executed} | {wall_s} | "
            "{adapter_loc} | {training_runs} | {verify} |").format(**row)


HEADER = ("| env | status | questions | noul/choice/score | answered | "
          "allowed | escalated | denied | executed | wall_s | adapter_LOC | "
          "training_runs | verify() |")
RULE = "|---|---|---|---|---|---|---|---|---|---|---|---|---|"


CLAIM = ("\"One organ, five environments, zero per-environment training\" -- "
         "the SAME battery (question templates, kernel gate policy, "
         "hash-bound ledger shape) answered through thin adapters; every "
         "row is recounted from its own ledger, nothing is simulated. Which "
         "organ answered each row is recorded in the row's ledger and named "
         "in the notes. This measures ORGAN INTEGRATION only: it makes no "
         "scheduling-superiority claim and regresses nothing in the gym's "
         "Milestone-1 evidence.")


def build_report(rows, e5_empty=True, strict=True, live_gate=None,
                 claim_notes=None, claim=None) -> str:
    """Render the universality table + claim; strict mode fails loudly when
    a real row misses an acceptance check (the definition of done). The
    honest empty E5 row renders only when the rows carry no real E5 row."""
    lines = [
        "SPEC-33 M0-M5 -- universality run report",
        "generated %s" % datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%MZ"),
        "",
        "## Universality table (section 3.1)",
        "",
        HEADER, RULE,
    ]
    lines.extend(_fmt_row(r) for r in rows)
    if e5_empty and not any(str(r.get("env")) == "E5" for r in rows):
        lines.append(_fmt_row({"env": "E5", "status": E5_NOTE,
                               "questions": "-", "types": "-", "answered": "-",
                               "allowed": "-", "escalated": "-", "denied": "-",
                               "executed": "-", "wall_s": "-",
                               "adapter_loc": "-", "training_runs": 0,
                               "verify": "n/a"}))
    failed = [r["env"] for r in rows if not str(r["status"]).startswith("OK")]
    if strict and failed:
        raise AssertionError("universality acceptance failed for rows: %s"
                             % ", ".join(failed))
    lines.extend(["", "## The claim", "", claim or CLAIM, ""])
    if live_gate:
        lines.extend(["## Live gate", "",
                      "- /health answered: %s" % live_gate.get("health_ok"),
                      "- d1-2B listed by /v1/models: %s" % live_gate.get("model_listed"),
                      "- detail: %s" % live_gate.get("detail"), ""])
    if claim_notes:
        lines.extend(["## Notes (honest cells)", ""])
        lines.extend("- %s" % n for n in claim_notes)
    return "\n".join(lines) + "\n"
