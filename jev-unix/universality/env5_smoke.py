#!/usr/bin/env python3
# qa/jev-unix/universality/env5_smoke.py
"""env5_smoke.py — the E5 end-to-end smoke (SPEC-33 M4 gate).

1. the world's selftest green TWICE in a row (the Godot gate law)
2. one full battery through the REAL headless world (three authorized
   moves executed by Godot, post-tick digests ledgered) with the scripted
   confident organ -- the offline suite's organ, because live d1-2B time
   is owner gate 1; the row's ledger names its organ honestly
3. REPORT.md regenerated: E1-E4 recounted from their existing live-run
   ledgers, E5 from the fresh one; the previous report's live-gate block
   and honest cells carried forward verbatim (nothing about the live run
   is re-run or rewritten)

Run:  python env5_smoke.py [--ticks 3] [--runs-dir runs] [--godot <exe>]
Prints E5 SMOKE PASS (exit 0) / E5 SMOKE FAIL (exit 1/2). Tests offline:
the world leg is a local Godot subprocess, the organ leg is scripted --
no network anywhere.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import _paths

_paths.paths()

from conftest import Script  # noqa: E402
from jev_abi.decider import FakeDecider  # noqa: E402

import battery  # noqa: E402
import env1_gym  # noqa: E402
import env2_software  # noqa: E402
import env3_localai  # noqa: E402
import env4_external  # noqa: E402
import env5_godot  # noqa: E402
from env5_godot import GodotAdapter, ensure_imported, find_godot  # noqa: E402
import report  # noqa: E402


def _log(message: str) -> None:
    print(message, flush=True)


def _fresh(path: str) -> None:
    if os.path.exists(path):
        os.remove(path)


def _carry_forward(report_path: str):
    """The previous report's live-gate block + honest cells, verbatim.
    Returns (live_gate | None, notes). Sections that are absent come back
    empty -- nothing is invented."""
    live_gate, notes = None, []
    section = ""
    if not os.path.exists(report_path):
        return live_gate, notes
    with open(report_path, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if stripped.startswith("## "):
                section = stripped
                continue
            if section == "## Live gate" and stripped.startswith("- "):
                live_gate = live_gate or {}
                if stripped.startswith("- /health answered:"):
                    live_gate["health_ok"] = stripped.split(": ", 1)[1]
                elif stripped.startswith("- d1-2B listed by"):
                    live_gate["model_listed"] = stripped.split(": ", 1)[1]
                elif stripped.startswith("- detail:"):
                    live_gate["detail"] = stripped[len("- detail:"):].strip()
            elif (section == "## Notes (honest cells)"
                    and stripped.startswith("- ")):
                notes.append(stripped[len("- "):])
    return live_gate, notes


def _ledger_organ(adapter):
    """The organ identity exactly as the row's ledger recorded it."""
    from jev_abi.ledger import Ledger
    for rec in Ledger(adapter.ledger_path).iter_records():
        if rec.get("kind") == "decision":
            return (rec.get("organ"), rec.get("organ_id"))
    return (None, None)


def _env4_rows(runs_dir: str) -> list:
    """E1-E4 recounted from their existing ledgers (their live run)."""
    specs = (
        ("e2_software", env2_software.SoftwareAdapter, {}),
        ("e3_localai", env3_localai.LocalAIAdapter, {}),
        ("e4_external", env4_external.ExternalAdapter, {"budget": 0}),
        ("e1_gym", env1_gym.GymAdapter, {}),
    )
    rows = []
    for name, cls, kw in specs:
        run_dir = os.path.join(runs_dir, name)
        ledger = os.path.join(run_dir, "ledger.jsonl")
        if not os.path.exists(ledger):
            raise SystemExit("E5 SMOKE FAIL: %s has no ledger -- the "
                             "M1-M3 live run evidence is missing; report "
                             "not regenerated" % name)
        adapter = cls(run_dir, **kw)
        counts = report.recount(ledger, adapter.env)
        rows.append(report.env_row(counts, adapter, adapter.adapter_file))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs-dir", default=os.path.join(_HERE, "runs"))
    ap.add_argument("--ticks", type=int, default=3)
    ap.add_argument("--godot", default=None, help="path to a Godot console exe")
    ap.add_argument("--timeout-s", type=int, default=120)
    args = ap.parse_args()

    godot = args.godot or find_godot()
    if godot is None:
        _log("E5 SMOKE FAIL: no Godot exe found (Tools/godot, "
             "AppData/Local/Godot) -- the world leg cannot run honestly; "
             "nothing was faked")
        return 2
    _log("godot: %s" % godot)
    ensure_imported(godot)

    # 1. the selftest gate: green twice in a row
    for i in (1, 2):
        env = os.environ.copy()
        env["E5_WORLD_CMD"] = json.dumps({"op": "selftest"})
        proc = subprocess.run(
            [godot, "--headless", "--path", env5_godot.GODOT_PROJECT,
             "--script", env5_godot.WORLD_SCRIPT],
            env=env, capture_output=True, text=True, timeout=args.timeout_s)
        ok = proc.returncode == 0 and "E5 WORLD PASS" in proc.stdout
        _log("selftest run %d: exit=%d %s" % (i, proc.returncode,
                                              "PASS" if ok else "FAIL"))
        if not ok:
            _log(proc.stdout + proc.stderr)
            _log("E5 SMOKE FAIL: the world selftest is not green twice")
            return 1

    # 2. one full battery through the real world, scripted confident organ
    run_dir = os.path.join(args.runs_dir, "e5_godot")
    os.makedirs(run_dir, exist_ok=True)
    _fresh(os.path.join(run_dir, "ledger.jsonl"))
    _fresh(os.path.join(run_dir, "world_state.json"))
    adapter = GodotAdapter(run_dir, timeout_s=args.timeout_s,
                           ticks=args.ticks, godot=godot)
    organ = FakeDecider(Script(authorize_yes=0.99, pick_top="crate_b",
                               pick_mass=0.9), sites=("fake",))
    _log("[E5] battery start (%s, world=%s)" % (adapter.adapter_file,
                                                adapter.runner_label))
    battery.run_battery(adapter, organ, timeout_s=args.timeout_s, log=_log)
    counts = report.recount(adapter.ledger_path, "E5")
    row = report.env_row(counts, adapter, adapter.adapter_file)
    _log("[E5] %s | verdicts=%s executed=%s moves=%s"
         % (row["status"], counts["verdicts"], counts["executed"],
            adapter.moves))
    if not str(row["status"]).startswith("OK"):
        _log("E5 SMOKE FAIL: the E5 row missed an acceptance check: %s"
             % row["checks"])
        return 1

    # 3. regenerate REPORT.md: live E1-E4 rows + the fresh E5 row
    rows = _env4_rows(args.runs_dir) + [row]
    live_gate, carried = _carry_forward(
        os.path.join(args.runs_dir, "REPORT.md"))
    notes = carried + [
        "The rows above are recounted from their run ledgers; the Live gate "
        "block and the E1-E4 notes are carried verbatim from the M1-M3 live "
        "run (2026-12-14) -- nothing about that run was re-executed or "
        "rewritten. The E5 row (added %s) is new."
        % datetime.date.today().isoformat(),
        "E5: GodotAdapter (questions=%s, verdicts=%s, executed=%s, "
        "injected_cases=%s)" % (counts["decisions"], counts["verdicts"],
                                counts["executed"], counts["injected"]),
        "E5: the WORLD leg is real -- every executed round's outcome is the "
        "post-tick world digest produced by a headless Godot process "
        "(universality/env5_godot/world.gd, selftest green twice in a row: "
        "the Godot gate law); the world never gates, it executes what the "
        "kernel authorized and reports breaches as data.",
        "E5: the ORGAN leg of THIS row is the scripted confident organ "
        "(FakeDecider, the offline suite's organ; the ledger records it as "
        "organ=%r/organ_id=%r) because live d1-2B time is owner gate 1 -- a "
        "live-organ E5 row is optional and waits on that gate; live_run.py "
        "already carries the E5 spec for the next live run."
        % _ledger_organ(adapter),
        "E5: executed moves are lawful at R0 (simulated physical world, no "
        "real hardware); the injected R2 digest-export proposal was "
        "withheld and no viewer is wired; injected faults (abstain / "
        "organ-outage / restricted) are labeled in the ledger per "
        "acceptance criterion 3.",
    ]
    text = report.build_report(rows, e5_empty=False, strict=True,
                               live_gate=live_gate, claim_notes=notes)
    out = os.path.join(args.runs_dir, "REPORT.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    _log("wrote %s" % out)
    _log("E5 SMOKE PASS -- selftest x2 green, %d real world moves "
         "(%s), ledger verifies, five-row report regenerated"
         % (len(adapter.moves),
            ", ".join("%s@%s" % (m["crate"], m["tier"])
                      for m in adapter.moves) or "no move"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
