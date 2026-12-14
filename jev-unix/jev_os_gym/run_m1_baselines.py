#!/usr/bin/env python3
"""SPEC-32 M1: shared-seed episode baselines on the d1-2B seed family.

Runs traditional + jev_cold + jev_warm on seeds 4400-4403 — the SAME seed
family as the existing d1 episode evidence (results_live_d12b_*.json) — so
the flagship table finally compares P1 vs P4 on identical seeds. Pure CPU,
no model, no endpoint.

Protocol replicates jev_os_gym.main() for --controller all exactly: 3 warm-up
workloads populate the persistent warm ledger once (seeds seed_start+100000+),
then one scored episode per seed per controller, jev_warm accumulating into
the shared warm ledger across seeds in sequence — the same recipe that
produced results_v2.json (episodes 5, warmup 3), shifted to the d1 family.

Output: one result JSON per seed in the existing "JEV-OS Gym v0.2" schema
plus the SPEC-32 per-row ``policy`` and ``decision_stats`` blocks. Existing
evidence files are never touched (owner gate 2).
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
from flagship_table import CONTROLLER_TO_POLICY
from jev_os_gym import PersistentLedger, run_episode

BASELINES = ("traditional", "jev_cold", "jev_warm")
AGGREGATE_METRICS = ["completed", "makespan", "weighted_completion_cost",
                     "deadline_misses", "mean_turnaround",
                     "p95_interactive_turnaround", "cpu_utilisation"]


def read_events(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description="SPEC-32 M1 shared-seed baselines")
    ap.add_argument("--seed-start", type=int, default=4400,
                    help="first seed of the shared family (4400 = the d1 family)")
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--warmup-episodes", type=int, default=3)
    ap.add_argument("--decision-interval", type=int, default=2)
    ap.add_argument("--ledger-dir", type=Path, default=Path("ledger_m1"))
    ap.add_argument("--out-dir", type=Path, default=Path("."))
    args = ap.parse_args()

    args.ledger_dir.mkdir(parents=True, exist_ok=True)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    warm_path = args.ledger_dir / "jev_warm_persistent.jsonl"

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
        rows: list[dict[str, Any]] = []
        seed_start = time.time()
        for name in BASELINES:
            ledger_path = (warm_path if name == "jev_warm"
                           else args.ledger_dir / f"{name}_seed{seed}.jsonl")
            pre = len(read_events(ledger_path)) if ledger_path.exists() else 0
            result, _ = run_episode(name, seed, ledger_path,
                                    decision_interval=args.decision_interval)
            episode_events = read_events(ledger_path)[pre:]
            row = dict(result)
            row["policy"] = CONTROLLER_TO_POLICY[name]
            row["workload_family"] = "standard-100"
            row["decision_stats"] = metrics.episode_decision_stats(
                episode_events, wall_seconds=result["simulation_seconds"],
                escalated_decisions=0)  # heuristic/traditional: no escalation path
            rows.append(row)
        elapsed = time.time() - seed_start
        pace.append(elapsed)

        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            grouped[row["controller"]].append(row)
        summary: dict[str, Any] = {
            "experiment": "JEV-OS Gym v0.2",
            "spec": "SPEC-32 M1 shared-seed baselines (family %s)"
                    % (family_seeds if len(family_seeds) == args.seeds else [seed]),
            "tasks_per_episode": 100,
            "episodes": 1,
            "seed_start": seed,
            "warmup_episodes": args.warmup_episodes,
            "shared_seed_family": family_seeds,
            "ledger_dir": str(args.ledger_dir),
            "results": rows,
            "aggregate": {
                name: {metric: round(statistics.mean(
                    float(r[metric]) for r in grouped_rows
                    if r.get(metric) is not None), 4)
                    for metric in AGGREGATE_METRICS}
                for name, grouped_rows in grouped.items()},
        }
        out = args.out_dir / f"results_live_baseline_seed{seed}.json"
        out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps(summary["aggregate"], sort_keys=True))
        print("seed %d: %.2fs -> %s" % (seed, elapsed, out))

    if pace:
        print("\npace: %.2fs mean per seed (%s)"
              % (sum(pace) / len(pace),
                 ", ".join("%.2fs" % p for p in pace)))


if __name__ == "__main__":
    main()
