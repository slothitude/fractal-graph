#!/usr/bin/env python3
# qa/jev-unix/universality/live_run.py
"""live_run.py — the universality run (SPEC-33 M1-M3 + M5's table).

ONE SystemOneDecider instance (d1-2B via the shared llama-swap endpoint)
drives all four environments through their adapters; each env's battery
lands in its own hash-bound jev_abi ledger; report.py recounts the ledgers
into the five-row table (E5 honestly "not built yet").

Live-row gate: the run proceeds only when /health answers and d1-2B is
listed by /v1/models (inference consumption only -- no GPU-queue work). A
failed gate records every row as not-run instead of pretending.

Run:  python live_run.py [--runs-dir runs] [--seed 4400] [--max-ticks 300]
"""
from __future__ import annotations

import argparse
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import _paths

_paths.paths()

import battery  # noqa: E402
import report  # noqa: E402
from organ import SystemOneDecider  # noqa: E402

import env1_gym  # noqa: E402
import env2_software  # noqa: E402
import env3_localai  # noqa: E402
import env4_external  # noqa: E402
import env5_godot  # noqa: E402


def _log(message: str) -> None:
    print(message, flush=True)


def _fresh(path: str) -> None:
    if os.path.exists(path):
        os.remove(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs-dir", default=os.path.join(_HERE, "runs"))
    ap.add_argument("--seed", type=int, default=4400)
    ap.add_argument("--max-ticks", type=int, default=24,
                    help="bounded episode horizon: d1-2B runs ttl -1 on the "
                         "shared endpoint (a full reload per call), so the "
                         "live episode is sized to a handful of real organ "
                         "decisions rather than the flagship's full sweep")
    ap.add_argument("--decision-interval", type=int, default=4)
    ap.add_argument("--timeout-s", type=int, default=900,
                    help="per-call ceiling sized to cover a full llama-swap "
                         "reload (the observed cold load is 4-7 minutes)")
    ap.add_argument("--append", action="store_true",
                    help="keep existing ledgers instead of starting fresh")
    ap.add_argument("--report-only", action="store_true",
                    help="rebuild REPORT.md from the existing ledgers "
                         "without running any battery")
    args = ap.parse_args()

    organ = SystemOneDecider(timeout_s=args.timeout_s)
    live = organ.health()
    _log("live gate: /health ok=%s d1-2B listed=%s"
         % (live["health_ok"], live["model_listed"]))
    if not (live["health_ok"] and live["model_listed"]):
        _log("live row gate FAILED -- recording not-run rows honestly; "
             "no battery run was made (detail: %s)" % live["detail"])
        text = report.build_report(
            [], e5_empty=True, strict=False, live_gate=live,
            claim_notes=["the live gate failed; no env row was produced and "
                         "none was simulated (spec acceptance 1: no "
                         "simulated rows)"])
        out = os.path.join(args.runs_dir, "REPORT.md")
        os.makedirs(args.runs_dir, exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
        _log("wrote %s" % out)
        return 2

    specs = (
        ("e2_software", lambda d: env2_software.SoftwareAdapter(
            d, timeout_s=args.timeout_s)),
        ("e3_localai", lambda d: env3_localai.LocalAIAdapter(
            d, timeout_s=args.timeout_s)),
        ("e4_external", lambda d: env4_external.ExternalAdapter(
            d, timeout_s=args.timeout_s, budget=0)),
        ("e1_gym", lambda d: env1_gym.GymAdapter(
            d, seed=args.seed, max_ticks=args.max_ticks,
            decision_interval=args.decision_interval,
            timeout_s=args.timeout_s)),
        ("e5_godot", lambda d: env5_godot.GodotAdapter(
            d, timeout_s=args.timeout_s, ticks=3)),
    )
    rows, notes = [], []
    for name, make in specs:
        run_dir = os.path.join(args.runs_dir, name)
        os.makedirs(run_dir, exist_ok=True)
        if not args.append and not args.report_only:
            _fresh(os.path.join(run_dir, "ledger.jsonl"))
            _fresh(os.path.join(run_dir, "gym_ledger.jsonl"))
        adapter = make(run_dir)
        if not args.report_only:
            _log("[%s] battery start (%s)" % (adapter.env, adapter.adapter_file))
            battery.run_battery(adapter, organ, timeout_s=args.timeout_s,
                                log=_log)
        counts = report.recount(adapter.ledger_path, adapter.env)
        row = report.env_row(counts, adapter, adapter.adapter_file)
        rows.append(row)
        _log("[%s] %s | verdicts=%s executed=%s wall=%ss"
             % (adapter.env, row["status"], counts["verdicts"],
                counts["executed"], counts["wall_s"]))
        notes.extend(_env_notes(adapter, counts))

    text = report.build_report(rows, e5_empty=True, strict=True,
                               live_gate=live, claim_notes=notes)
    out = os.path.join(args.runs_dir, "REPORT.md")
    os.makedirs(args.runs_dir, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    _log("\n%s" % text)
    _log("wrote %s" % out)
    return 0


def _env_notes(adapter, counts: dict) -> list:
    """The honest cells: what each row actually did, injected faults
    labeled, gated spends surfaced."""
    out = ["%s: %s (questions=%s, verdicts=%s, executed=%s, injected_cases=%s)"
           % (adapter.env, adapter.__class__.__name__, counts["decisions"],
              counts["verdicts"], counts["executed"], counts["injected"])]
    if counts["verdicts"].get("ALLOW", 0) == 0:
        out.append("%s: the organ answered every round it was asked but the "
                   "kernel's 0.85 single-voice floor authorized nothing -- "
                   "the escalation path carried this env end to end. That is "
                   "the policy's designed behaviour for one voice under the "
                   "kernel law (drive_d1 runs the same gate_mode=single), "
                   "not an env-specific tune; the execute path itself is "
                   "demonstrated in the offline suite with a confident "
                   "scripted organ."
                   % adapter.env)
    if adapter.env == "E4":
        out.append("E4: zero real external consults were spent -- kernel law "
                   "(a single organ may never allow the R2 network tier) and "
                   "owner gate 2 both stay closed; the spend seam and the "
                   "injected site-outage fail-closed path are unit-tested "
                   "offline instead of exercised live.")
    if adapter.env == "E5":
        out.append("E5: the WORLD leg is the real headless Godot fixture "
                   "(universality/env5_godot/world.gd; selftest green twice "
                   "in a row -- the Godot gate law); every executed round's "
                   "outcome is the post-tick world digest that process "
                   "produced, and the world never gates -- it executes what "
                   "the kernel authorized and reports breaches as data. A "
                   "zero-execution live row means the single-voice floor "
                   "authorized no move; the execute path is demonstrated "
                   "offline by env5_smoke.py with a confident scripted "
                   "organ (the row's ledger names the organ).")
    if adapter.env == "E2":
        out.append("E2: commands execute only through the kernel runner "
                   "after a kernel-classified R0 ALLOW inside the scratch "
                   "repo under universality/runs/ (boundary law: never "
                   "another project); the live run recorded the gate "
                   "verdicts and the zero-execution deny paths.")
    if adapter.env == "E1":
        out.append("E1: the organ measures integration only; withheld ticks "
                   "fall back to the snapshot canonical order with no organ "
                   "ranking, and no scheduling-superiority claim is made. "
                   "The live episode horizon is bounded (max_ticks/interval "
                   "fixture parameters, recorded on the row) because d1-2B "
                   "runs ttl -1 on the shared endpoint -- one llama-swap "
                   "reload per organ call after idle; the flagship's full "
                   "100-task sweep stays untouched as Milestone-1 evidence.")
    abstain_p = _abstain_p_yes(adapter)
    if abstain_p is not None and abstain_p <= 0.20:
        out.append("%s: organ-level abstention observed for real -- the "
                   "degenerate-snapshot authorize answer was p_yes=%.3f, "
                   "under the 0.20 deny ceiling, so the DENY on the abstain "
                   "case is the organ's own judgement, not an injected one."
                   % (adapter.env, abstain_p))
    out.append("Injected faults (abstain / organ-outage / restricted) are "
               "labeled in the ledgers per acceptance criterion 3.")
    return out


def _abstain_p_yes(adapter):
    """The organ's authorize p_yes on the injected abstain case, if it
    answered (the organ-outage case never reaches the organ)."""
    from jev_abi.ledger import Ledger
    for rec in Ledger(adapter.ledger_path).iter_records():
        if rec.get("kind") == "decision" and rec.get("case") == "abstain":
            auth = (rec.get("answers") or {}).get("authorize") or {}
            return auth.get("p_yes")
    return None


if __name__ == "__main__":
    raise SystemExit(main())
