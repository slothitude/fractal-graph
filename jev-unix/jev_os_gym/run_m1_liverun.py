#!/usr/bin/env python3
"""SPEC-32 evidence fix: LIVE d1-2B re-run of the 4400-4403 seed family with
organ provenance ON — the run whose fallback census decides whether the
flagship d1 row is live d1 behaviour or fail-closed jev_cold fallback.

The M1 finding: the stored "live d1" episode files were byte-identical to the
jev_cold fallback trajectories and their ledgers carried no organ flag, so the
headline was UNVERIFIED. This runner repeats the exact v2 recipe the M1
baselines used (warmup 3, decision interval 2, sequential seeds), driving the
LIVE d1-2B systemone endpoint, and every decision now carries an organ_status
block; each result row carries an organ_census (d1 answered vs fallback) and
its plain verdict (LIVE >= 90%, MIXED, FELL BACK).

New files only (owner gate 2): results_live_d12b_liverun_seed<seed>.json with
raw ledgers in ledger_liverun/. No existing evidence file is touched.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import metrics
from flagship_table import CONTROLLER_TO_POLICY, census_verdict
from jev_os_gym import PersistentLedger, run_episode

AGGREGATE_METRICS = ["completed", "makespan", "weighted_completion_cost",
                     "deadline_misses", "mean_turnaround",
                     "p95_interactive_turnaround", "cpu_utilisation"]


def read_events(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description="SPEC-32 live d1-2B re-run with organ census")
    ap.add_argument("--seed-start", type=int, default=4400)
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--warmup-episodes", type=int, default=3)
    ap.add_argument("--decision-interval", type=int, default=2)
    ap.add_argument("--ledger-dir", type=Path, default=Path("ledger_liverun"))
    ap.add_argument("--out-dir", type=Path, default=Path("."))
    ap.add_argument("--base-url", default="http://192.168.0.33:8180")
    ap.add_argument("--model", default="d1-2B")
    args = ap.parse_args()

    args.ledger_dir.mkdir(parents=True, exist_ok=True)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    warm_path = args.ledger_dir / "jev_warm_persistent.jsonl"

    # The v2 recipe's warm-up phase (recipe parity with run_m1_baselines.py;
    # jev_typed itself is warm-independent — its fallback is cold).
    warmup_start = time.time()
    for warm_ep in range(max(0, args.warmup_episodes)):
        run_episode("jev_warm", args.seed_start + 100000 + warm_ep, warm_path,
                    decision_interval=args.decision_interval)
    print("warmup: %d episode(s) in %.2fs"
          % (args.warmup_episodes, time.time() - warmup_start))

    family_seeds: list[int] = []
    pace: list[float] = []
    for offset in range(max(1, args.seeds)):
        seed = args.seed_start + offset
        family_seeds.append(seed)
        seed_start = time.time()
        ledger_path = args.ledger_dir / f"jev_typed_seed{seed}.jsonl"
        pre = len(read_events(ledger_path)) if ledger_path.exists() else 0
        result, _ = run_episode("jev_typed", seed, ledger_path,
                                typed=(args.base_url, args.model),
                                decision_interval=args.decision_interval)
        episode_events = read_events(ledger_path)[pre:]
        elapsed = time.time() - seed_start
        pace.append(elapsed)

        # The census decides; decision_stats' escalation_rate uses the census
        # population (answered + fallback) — the ledger's decision-event count
        # also carries cached replays and empty domains, so it is the wrong
        # denominator for a live/fallback rate.
        census = dict(result.get("organ_census") or {})
        total = int(census.get("total_decisions") or 0)
        stats = metrics.episode_decision_stats(
            episode_events, wall_seconds=result["simulation_seconds"],
            escalated_decisions=None,
            d1_calls=census.get("d1_post_calls"),
            degrade_retries=census.get("degrade_retries"))
        stats["escalated_decisions"] = int(census.get("fallback") or 0)
        stats["escalation_rate"] = (round(stats["escalated_decisions"] / total, 4)
                                    if total else None)
        row = dict(result)
        row["policy"] = CONTROLLER_TO_POLICY["jev_typed"]
        row["workload_family"] = "standard-100"
        row["decision_stats"] = stats
        row["organ_census"] = census
        row["organ_verdict"] = census_verdict(census)

        grouped: dict[str, list[dict[str, Any]]] = {"jev_typed": [row]}
        summary: dict[str, Any] = {
            "experiment": "JEV-OS Gym v0.2",
            "spec": "SPEC-32 evidence fix: live d1-2B re-run (family %s)"
                    % (family_seeds if len(family_seeds) == args.seeds else [seed]),
            "tasks_per_episode": 100,
            "episodes": 1,
            "seed_start": seed,
            "warmup_episodes": args.warmup_episodes,
            "decision_interval": args.decision_interval,
            "endpoint": args.base_url,
            "model": args.model,
            "shared_seed_family": family_seeds,
            "ledger_dir": str(args.ledger_dir),
            "organ_provenance": True,
            "results": [row],
            "aggregate": {
                name: {metric: round(statistics.mean(
                    float(r[metric]) for r in grouped_rows
                    if r.get(metric) is not None), 4)
                    for metric in AGGREGATE_METRICS}
                for name, grouped_rows in grouped.items()},
        }
        out = args.out_dir / f"results_live_d12b_liverun_seed{seed}.json"
        out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps(summary["aggregate"], sort_keys=True))
        print("census seed %d: %s" % (seed, json.dumps(row["organ_census"], sort_keys=True)))
        print("seed %d: %d/%d answered (%.1f%%) -> %s | %.1fs -> %s"
              % (seed, census.get("d1_answered", 0), total,
                 100.0 * census.get("d1_answered", 0) / total if total else 0.0,
                 row["organ_verdict"], elapsed, out))

    if pace:
        print("\npace: %.1fs mean per seed (%s)"
              % (sum(pace) / len(pace), ", ".join("%.1fs" % p for p in pace)))


if __name__ == "__main__":
    main()
