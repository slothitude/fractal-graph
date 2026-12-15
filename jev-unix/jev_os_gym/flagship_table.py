#!/usr/bin/env python3
"""SPEC-32 flagship comparison-table generator (M0).

Builds THE policy comparison table (SPEC-32 §3.1) from a directory/list of
gym result JSONs in the existing "JEV-OS Gym v0.2" schema (plus, for new
runs, a per-row ``policy`` and ``decision_stats`` block). No metric is
hand-typed: every cell is computed here from the files.

Laws enforced by construction:
  * No metric mixes seed families. Non-reference policy rows whose seed set
    differs from the primary (most-populated) seed family are REFUSED in
    strict mode (default) — a hard check, not a convention. With
    --allow-mixed they are quarantined into an EXCLUDED section that
    contributes no cell.
  * Reference rows (qwen4 generative chat-completions, a different policy
    class) are marked reference-only and never enter the core comparison.
  * The canon-imprecision correction is printed with every table: the old
    "baseline ~70" claim compared unshared seed families; traditional's real
    measured p95 interactive on its own family is 74-93 (aggregate 83.6).

Deltas under the table: per-seed p95-interactive deltas vs the P4 d1-2B
reference with a bootstrap CI (10k resamples, seed 0) and a paired sign test
(SPEC-32 §3.1).

Recompute-verify mode recomputes a stored result file from its raw ledger
records and demands the stored p95/mean numbers to the decimal (M0 gate).

Usage:
  python flagship_table.py --results results_live_*.json --md-out flagship_table.md
  python flagship_table.py --recompute-ledger L.jsonl --expect-json results_live_d12b_typed.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import metrics

# controller name in result files -> canonical policy id.
# P2/P3 organ rows arrive with M2 (OrganController); P5 cascade with M3.
CONTROLLER_TO_POLICY: dict[str, str] = {
    "traditional": "P1_traditional",
    "jev_cold": "jev_cold",
    "jev_warm": "jev_warm",
    "jev_typed": "P4_d1_2B",
    "local_model": "REF_qwen4",
}

POLICY_LABELS: dict[str, str] = {
    "P1_traditional": "P1 traditional",
    "P2_embeddings": "P2 embeddings",
    "P3_numbat": "P3 Numbat",
    "P4_d1_2B": "P4 d1-2B (reference; LEGACY = proven jev_cold fallback)",
    "P5_cascade": "P5 cascade",
    "jev_cold": "jev_cold (heuristic)",
    "jev_warm": "jev_warm (heuristic)",
    "REF_qwen4": "qwen4 generative (reference-only)",
}

# Reference rows are a different policy CLASS; excluded from the core
# comparison by definition (SPEC-32 §6.1, §7.6).
REFERENCE_POLICIES = {"REF_qwen4"}

DELTA_REFERENCE = "P4_d1_2B"

# A run is LIVE only when d1 answered at least this fraction of the domain
# decisions its census recorded (SPEC-32 evidence re-run bar: 90%).
LIVE_THRESHOLD = 0.90


def census_verdict(census: dict[str, Any] | None,
                   threshold: float = LIVE_THRESHOLD) -> str:
    """Plain verdict from a run's fallback census — the census decides:
    (a) LIVE     — d1 answered >= threshold of recorded decisions;
    (b) MIXED    — d1 answered some but below threshold;
    (c) FELL BACK— d1 answered none (effectively absent);
    UNKNOWN      — the run recorded no census (pre-instrumentation evidence)."""
    if not isinstance(census, dict) or not census.get("total_decisions"):
        return "UNKNOWN"
    answered = int(census.get("d1_answered") or 0)
    fraction = answered / int(census["total_decisions"])
    if fraction >= threshold:
        return "LIVE"
    if answered > 0:
        return "MIXED"
    return "FELL BACK"


def merge_census(blocks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Sum a policy's per-seed organ_census blocks into one aggregate; None
    when no row recorded one (the cell stays n/a, never a fake zero)."""
    present = [b for b in blocks if isinstance(b, dict) and b.get("total_decisions")]
    if not present:
        return None
    answered = sum(int(b.get("d1_answered") or 0) for b in present)
    fallback = sum(int(b.get("fallback") or 0) for b in present)
    by_reason: dict[str, int] = defaultdict(int)
    for block in present:
        for reason, count in (block.get("fallback_by_reason") or {}).items():
            by_reason[str(reason)] += int(count)
    total = answered + fallback
    return {
        "d1_answered": answered,
        "fallback": fallback,
        "total_decisions": total,
        "answered_fraction": round(answered / total, 4) if total else None,
        "fallback_by_reason": dict(sorted(by_reason.items())),
        "verdict": census_verdict({"d1_answered": answered, "total_decisions": total}),
    }

CANON_CORRECTION_NOTE = (
    "Canon-imprecision correction (SPEC-32 §2 gap 2, fixed by M1): the "
    "earlier claim 'p95 interactive 21-31 vs baseline ~70' compared "
    "unshared seed families — the d1 rows ran seeds 4400-4403 while the "
    "baseline rows ran 4100-4104 — and '~70' was imprecise: traditional's "
    "measured p95 interactive on its own family is 74-93 (aggregate 83.6) "
    "and qwen4's is 40 (mean turnaround 71.01, the probable source of "
    "'~70'). Every core-table row below now shares seeds 4400-4403.")


# --------------------------------------------------------------- collection

def policy_of(row: dict[str, Any]) -> str:
    """Canonical policy id for a result row: the row's own ``policy`` field
    when present (new runs), else derived from the controller name."""
    if row.get("policy"):
        return str(row["policy"])
    controller = str(row.get("controller", ""))
    if controller not in CONTROLLER_TO_POLICY:
        raise ValueError(f"unmapped controller {controller!r} and no policy field")
    return CONTROLLER_TO_POLICY[controller]


def collect_results(paths: list[str | Path]) -> list[dict[str, Any]]:
    """Flatten result files into per-(policy, seed) rows, each carrying the
    stored summary metrics plus the row's decision_stats when present."""
    rows: list[dict[str, Any]] = []
    for raw in paths:
        path = Path(raw)
        payload = json.loads(path.read_text(encoding="utf-8"))
        for result in payload.get("results", []):
            row = dict(result)
            row["policy"] = policy_of(result)
            row["source_file"] = str(path)
            row["workload_family"] = str(result.get("workload_family", "standard-100"))
            rows.append(row)
    return rows


def _cell(values: list[float | None]) -> str:
    present = [v for v in values if v is not None]
    if not present:
        return "n/a"
    return f"{sum(present) / len(present):.4g}"


# ------------------------------------------------------------------ builder

def build_table(rows: list[dict[str, Any]], strict: bool = True,
                resamples: int = 10000, seed: int = 0) -> dict[str, Any]:
    """The canonical flagship table (SPEC-32 §3.1).

    strict=True refuses (ValueError) any non-reference policy whose seed set
    differs from the primary seed family; strict=False quarantines those
    rows into ``excluded`` where they contribute no metric.
    """
    by_policy: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_policy[row["policy"]].append(row)

    non_reference = {p: rs for p, rs in by_policy.items() if p not in REFERENCE_POLICIES}

    # Primary seed family = the DELTA_REFERENCE policy's seed set (the
    # flagship comparison is anchored on the d1-2B reference family); fall
    # back to the most-populated signature when the reference is absent.
    seed_sets = {p: frozenset(int(r["seed"]) for r in prows)
                 for p, prows in non_reference.items()}
    if not seed_sets:
        raise ValueError("no non-reference policy rows to compare")
    if DELTA_REFERENCE in seed_sets:
        primary = seed_sets[DELTA_REFERENCE]
    else:
        signature_policies: dict[frozenset[int], set[str]] = defaultdict(set)
        signature_rows: dict[frozenset[int], int] = defaultdict(int)
        for policy, sig in seed_sets.items():
            signature_policies[sig].add(policy)
            signature_rows[sig] += len(non_reference[policy])
        primary = max(signature_policies,
                      key=lambda s: (len(signature_policies[s]),
                                     signature_rows[s], sorted(s)))

    core_policies: dict[str, list[dict[str, Any]]] = {}
    excluded: list[dict[str, Any]] = []
    for policy, prows in sorted(non_reference.items()):
        sig = seed_sets[policy]
        if primary <= sig:
            # Ran the whole shared family: core cells come from the shared
            # seeds only; extra seeds this policy also ran are quarantined.
            core_policies[policy] = [r for r in prows
                                     if int(r["seed"]) in primary]
            excluded.extend(r for r in prows if int(r["seed"]) not in primary)
        elif strict:
            raise ValueError(
                "seed families differ: policy %s ran seeds %s but the core "
                "family is %s — refusing to mix (SPEC-32 §6.2 hard check)"
                % (policy, sorted(sig), sorted(primary)))
        else:
            excluded.extend(prows)

    # (policy, seed) uniqueness inside the core: two rows claiming the same
    # cell is a data-integrity error, not a family mismatch — always refuse.
    seen: dict[tuple[str, int], str] = {}
    for policy, prows in core_policies.items():
        for row in prows:
            key = (policy, int(row["seed"]))
            if key in seen:
                raise ValueError(
                    "duplicate result rows for (%s, seed %d) from %s and %s"
                    % (policy, key[1], seen[key], row["source_file"]))
            seen[key] = row["source_file"]

    reference: list[dict[str, Any]] = []
    for policy in REFERENCE_POLICIES:
        reference.extend(by_policy.get(policy, []))

    table: dict[str, Any] = {
        "experiment": "SPEC-32 flagship 4-policy comparison (shared-seed core)",
        "shared_seeds": sorted(primary),
        "core_policies": {},
        "reference_rows": [],
        "excluded_rows": [],
        "deltas": {},
        "notes": [CANON_CORRECTION_NOTE],
    }

    for policy, prows in sorted(core_policies.items()):
        table["core_policies"][policy] = _policy_row(policy, prows)

    if DELTA_REFERENCE in core_policies:
        ref_by_seed = {int(r["seed"]): r for r in core_policies[DELTA_REFERENCE]}
        for policy, prows in sorted(core_policies.items()):
            if policy == DELTA_REFERENCE:
                continue
            deltas: list[float] = []
            per_seed: dict[int, float] = {}
            for row in prows:
                seed_key = int(row["seed"])
                if seed_key in ref_by_seed:
                    mine = _p95i(row)
                    theirs = _p95i(ref_by_seed[seed_key])
                    if mine is not None and theirs is not None:
                        deltas.append(mine - theirs)
                        per_seed[seed_key] = round(mine - theirs, 4)
            ci = metrics.bootstrap_ci_delta(deltas, resamples=resamples, seed=seed)
            sign = metrics.paired_sign_test(
                [_p95i(r) or 0.0 for r in prows],
                [_p95i(ref_by_seed[int(r["seed"])]) or 0.0 for r in prows])
            table["deltas"][policy] = {
                "metric": "p95_interactive_turnaround vs %s" % DELTA_REFERENCE,
                "per_seed_delta": per_seed,
                "bootstrap_ci": ci,
                "sign_test": sign,
            }

    for row in reference:
        table["reference_rows"].append({
            "policy": row["policy"], "seed": int(row["seed"]),
            "p95_interactive": _p95i(row),
            "mean_turnaround": row.get("mean_turnaround"),
            "source_file": row["source_file"],
        })
    for row in excluded:
        table["excluded_rows"].append({
            "policy": row["policy"], "seed": int(row["seed"]),
            "policy_seed_set": sorted(seed_sets[row["policy"]]),
            "p95_interactive": _p95i(row),
            "mean_turnaround": row.get("mean_turnaround"),
            "source_file": row["source_file"],
        })
    if excluded:
        table["notes"].append(
            "EXCLUDED rows ran a seed family outside the shared core "
            "(%s); no core cell cites them." % ", ".join(
                str(s) for s in sorted({r["seed"] for r in table["excluded_rows"]})))
    return table


def _p95i(row: dict[str, Any]) -> float | None:
    """Per-seed p95 interactive turnaround: decision_stats first (raw-record
    recomputation), else the stored summary field."""
    stats = row.get("decision_stats") or {}
    inter = stats.get("turnaround_interactive") or {}
    if inter.get("p95") is not None:
        return float(inter["p95"])
    value = row.get("p95_interactive_turnaround")
    return float(value) if value is not None else None


def _policy_row(policy: str, prows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate one policy's same-seed rows into the §3.1 cells."""
    seeds = sorted({int(r["seed"]) for r in prows})
    families = sorted({r["workload_family"] for r in prows})

    p95i = _mean_or_none([_p95i(r) for r in prows])
    p50i = _mean_or_none([_stat_first(r, "turnaround_interactive", "p50") for r in prows])
    mean_t = _mean_or_none([r.get("mean_turnaround") for r in prows])
    jain = _mean_or_none([_stat_first(r, "jain_fairness") for r in prows])
    misses = _mean_or_none([r.get("deadline_misses") for r in prows])
    esc = _mean_or_none([_stat_first(r, "escalation_rate") for r in prows])
    ece = _mean_or_none([_stat_first(r, "ece") for r in prows])
    dps = _mean_or_none([_stat_first(r, "decisions_per_sec") for r in prows])
    wall = _mean_or_none([_stat_first(r, "cost", "wall_seconds") for r in prows])
    d1_values = [(_stat_first(r, "cost", "d1_calls") or 0) for r in prows
                 if _stat_first(r, "cost", "d1_calls") is not None]
    # unknown stays unknown: no d1_calls recorded anywhere -> None, not 0
    d1_calls = sum(d1_values) if d1_values else None
    census = merge_census([r.get("organ_census") for r in prows])
    # The LEGACY parenthetical described the pre-instrumentation evidence
    # (every P4 row then was a proven jev_cold fallback trajectory). A policy
    # whose merged census verdict says otherwise must not wear it: the census
    # decides live-vs-fallback, so the label follows the census. Rows with no
    # census (all historical evidence) keep the stored label byte-identically.
    label = POLICY_LABELS.get(policy, policy)
    if census and census.get("verdict") in ("LIVE", "MIXED"):
        label = label.replace(
            "LEGACY = proven jev_cold fallback",
            "%s: census %d/%d answered" % (census["verdict"],
                                           census["d1_answered"],
                                           census["total_decisions"]))
    return {
        "policy": policy,
        "label": label,
        "seeds": seeds,
        "families": families,
        "p95_interactive": round(p95i, 3) if p95i is not None else None,
        "p50_interactive": round(p50i, 3) if p50i is not None else None,
        "mean_turnaround": round(mean_t, 3) if mean_t is not None else None,
        "jain_fairness": round(jain, 4) if jain is not None else None,
        "deadline_misses": round(misses, 3) if misses is not None else None,
        "escalation_rate": round(esc, 4) if esc is not None else None,
        "ece": round(ece, 4) if ece is not None else None,
        "decisions_per_sec": round(dps, 2) if dps is not None else None,
        "cost": {"mean_wall_seconds": round(wall, 4) if wall is not None else None,
                 "total_d1_calls": d1_calls},
        "organ_census": census,
        "n_episodes": len(prows),
        "source_files": sorted({r["source_file"] for r in prows}),
    }


def _stat_first(row: dict[str, Any], *path: str) -> Any:
    node: Any = row.get("decision_stats")
    for key in path:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def _mean_or_none(values: list[Any]) -> float | None:
    present = [float(v) for v in values if v is not None]
    return sum(present) / len(present) if present else None


# ---------------------------------------------------------------- rendering

def render_markdown(table: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# SPEC-32 flagship comparison table (shared-seed core)")
    lines.append("")
    lines.append("Shared seeds: %s — every core row ran the SAME seeds; no "
                 "metric mixes seed families (hard check enforced by "
                 "flagship_table.build_table)." % ", ".join(
                     str(s) for s in table["shared_seeds"]))
    lines.append("")
    header = (f"{'policy':34s} {'seeds':>5s} {'fams':>4s} {'p95i(p50i)':>14s} "
              f"{'meanT':>7s} {'Jain':>6s} {'misses':>6s} {'esc%':>6s} "
              f"{'ECE':>6s} {'dec/s':>8s} {'live d1':>16s} {'cost':>14s}")
    lines.append("```")
    lines.append(header)
    lines.append("-" * len(header))
    for policy, row in table["core_policies"].items():
        p95 = row["p95_interactive"]
        p50 = row["p50_interactive"]
        cell = "n/a" if p95 is None else (
            f"{p95:g}" + ("(%s)" % f"{p50:g}" if p50 is not None else "(n/a)"))
        esc = "n/a" if row["escalation_rate"] is None else f"{row['escalation_rate']*100:.2f}%"
        ece = "n/a" if row["ece"] is None else f"{row['ece']:.4f}"
        jain = "n/a" if row["jain_fairness"] is None else f"{row['jain_fairness']:.4f}"
        misses = "n/a" if row["deadline_misses"] is None else f"{row['deadline_misses']:g}"
        mean_t = "n/a" if row["mean_turnaround"] is None else f"{row['mean_turnaround']:g}"
        dps = "n/a" if row["decisions_per_sec"] is None else f"{row['decisions_per_sec']:g}"
        census = row.get("organ_census")
        if census and census.get("total_decisions"):
            live = "%d/%d=%.1f%% %s" % (
                census["d1_answered"], census["total_decisions"],
                100.0 * census["d1_answered"] / census["total_decisions"],
                census["verdict"])
        else:
            live = "n/a"
        wall = row["cost"]["mean_wall_seconds"]
        cost = "n/a" if wall is None else (
            "w=%gs d1=%s" % (wall, "n/a" if row["cost"]["total_d1_calls"] is None
                             else row["cost"]["total_d1_calls"]))
        seeds = f"{len(row['seeds'])} ({row['seeds'][0]}-{row['seeds'][-1]})" if row["seeds"] else "0"
        lines.append(f"{row['label']:34s} {seeds:>5s} {len(row['families']):>4d} "
                     f"{cell:>14s} {mean_t:>7s} {jain:>6s} {misses:>6s} "
                     f"{esc:>6s} {ece:>6s} {dps:>8s} {live:>16s} {cost:>14s}")
    lines.append("```")
    lines.append("")

    censused = [(policy, row) for policy, row in table["core_policies"].items()
                if row.get("organ_census")]
    if censused:
        lines.append("## Fallback census (decisions answered by d1 vs fallback — the census decides live-vs-fallback)")
        lines.append("")
        lines.append("A run counts as LIVE only when d1 answered >= 90% of the domain "
                     "decisions its records show; every recorded decision carries an "
                     "organ_status block (jev_typed.FALLBACK_REASONS), so a fallback "
                     "trajectory can no longer pass as live-d1 evidence.")
        lines.append("")
        lines.append("```")
        for _policy, row in censused:
            census = row["organ_census"]
            reasons = ", ".join("%s=%d" % (k, v)
                                for k, v in census["fallback_by_reason"].items())
            lines.append("%s: d1_answered %d, fallback %d, total %d, live %.1f%% -> %s%s"
                         % (row["label"], census["d1_answered"], census["fallback"],
                            census["total_decisions"],
                            100.0 * census["d1_answered"] / census["total_decisions"],
                            census["verdict"],
                            " (reasons: %s)" % reasons if reasons else ""))
        lines.append("```")
        lines.append("")

    if table["deltas"]:
        lines.append("## Per-seed p95-interactive deltas vs %s" % DELTA_REFERENCE)
        lines.append("")
        lines.append("Bootstrap CI: 10k resamples, seed 0 (percentile method). "
                     "Sign test: two-sided exact binomial on per-seed deltas; "
                     "with this few seeds an overlapping CI means 'not yet "
                     "separable', not a winner (SPEC-32 §7.5).")
        lines.append("")
        lines.append("```")
        for policy, delta in table["deltas"].items():
            ci = delta["bootstrap_ci"]
            sign = delta["sign_test"]
            label = POLICY_LABELS.get(policy, policy)
            lines.append(
                "%s: mean delta %+g ticks, CI [%+g, %+g], "
                "sign W%d/L%d/T%d p=%s"
                % (label, ci["mean"], ci["ci_low"], ci["ci_high"],
                   sign["wins"], sign["losses"], sign["ties"],
                   "n/a" if sign["p_two_sided"] is None
                   else "%.4f" % sign["p_two_sided"]))
        lines.append("```")
        lines.append("")

    if table["reference_rows"]:
        lines.append("## Reference-only rows (different policy class — not comparable cells)")
        lines.append("")
        lines.append("```")
        for row in table["reference_rows"]:
            lines.append("%s seed %d: p95i %s meanT %s (%s)"
                         % (POLICY_LABELS.get(row["policy"], row["policy"]),
                            row["seed"], row["p95_interactive"],
                            row["mean_turnaround"], row["source_file"]))
        lines.append("```")
        lines.append("")

    if table["excluded_rows"]:
        lines.append("## EXCLUDED rows (seed family differs from the core — no cell may cite these)")
        lines.append("")
        lines.append("```")
        for row in table["excluded_rows"]:
            lines.append("%s seed %d (policy seed set %s): p95i %s meanT %s (%s)"
                         % (POLICY_LABELS.get(row["policy"], row["policy"]),
                            row["seed"], row["policy_seed_set"],
                            row["p95_interactive"], row["mean_turnaround"],
                            row["source_file"]))
        lines.append("```")
        lines.append("")

    for note in table["notes"]:
        lines.append("NOTE: %s" % note)
        lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------- recompute-verify

def recompute_verify(ledger_path: str | Path, expect_path: str | Path) -> dict[str, Any]:
    """Recompute one stored result file from its raw ledger records and
    demand the stored numbers to the decimal (M0 gate)."""
    events = [json.loads(line) for line in Path(ledger_path).read_text(
        encoding="utf-8").splitlines() if line.strip()]
    stored = json.loads(Path(expect_path).read_text(encoding="utf-8"))["results"][0]
    recomputed = metrics.recompute_from_ledger(
        events, wall_seconds=stored["simulation_seconds"])
    checks: dict[str, dict[str, Any]] = {}
    for field in ("completed", "deadline_misses", "mean_turnaround",
                  "p95_interactive_turnaround"):
        want, got = stored.get(field), recomputed.get(field)
        checks[field] = {"stored": want, "recomputed": got,
                         "match": want == got}
    new_fields = {
        "p50_interactive_turnaround": recomputed["p50_interactive_turnaround"],
        "p50_turnaround": recomputed["p50_turnaround"],
    }
    ok = all(c["match"] for c in checks.values())
    return {"ledger": str(ledger_path), "expect": str(expect_path),
            "ok": ok, "checks": checks, "new_fields": new_fields,
            "decision_stats": recomputed["decision_stats"]}


def write_derived_result(ledger_path: str | Path, expect_path: str | Path,
                         out_path: str | Path) -> dict[str, Any]:
    """Write a NEW derived result file for an existing evidence run: the
    stored row verbatim plus decision_stats recomputed from its raw ledger.

    Refuses to write unless the recompute-verify gate passes (stored p95 /
    mean / completed / misses must reproduce to the decimal), and never
    touches the cited original (owner gate 2)."""
    report = recompute_verify(ledger_path, expect_path)
    if not report["ok"]:
        raise ValueError(
            "recompute-verify failed for %s — not deriving" % expect_path)
    payload = json.loads(Path(expect_path).read_text(encoding="utf-8"))
    for row in payload.get("results", []):
        row["decision_stats"] = report["decision_stats"]
        row["derived"] = True
        row["derived_from_ledger"] = report["ledger"]
        row["recompute_verified"] = True
    payload["derived"] = True
    payload["derived_note"] = (
        "SPEC-32 M0 derived file: stored fields are the cited evidence file "
        "verbatim; decision_stats recomputed by metrics.recompute_from_ledger "
        "from the raw ledger after the stored p95/mean numbers verified to "
        "the decimal. The original file is untouched.")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return report


# ---------------------------------------------------------------------- CLI

def main() -> None:
    ap = argparse.ArgumentParser(description="SPEC-32 flagship comparison table")
    ap.add_argument("--results", nargs="*", default=[],
                    help="result JSONs (JEV-OS Gym v0.2 schema)")
    ap.add_argument("--md-out", default=None)
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--allow-mixed", action="store_true",
                    help="quarantine off-family rows instead of refusing")
    ap.add_argument("--note", action="append", default=[],
                    help="append a provenance/honesty note to the table (repeatable)")
    ap.add_argument("--recompute-ledger", default=None)
    ap.add_argument("--expect-json", default=None)
    ap.add_argument("--derive-out", default=None,
                    help="with --recompute-ledger/--expect-json: write a NEW "
                         "derived result file (stored row + recomputed "
                         "decision_stats); refuses unless verification passes")
    args = ap.parse_args()

    if args.recompute_ledger:
        if not args.expect_json:
            ap.error("--recompute-ledger requires --expect-json")
        if args.derive_out:
            report = write_derived_result(args.recompute_ledger,
                                          args.expect_json, args.derive_out)
            print(json.dumps(report, indent=2, sort_keys=True))
            print(f"Derived file written: {args.derive_out}")
            return
        report = recompute_verify(args.recompute_ledger, args.expect_json)
        print(json.dumps(report, indent=2, sort_keys=True))
        for field, check in report["checks"].items():
            print("%-28s stored=%s recomputed=%s %s"
                  % (field, check["stored"], check["recomputed"],
                     "OK" if check["match"] else "MISMATCH"))
        if not report["ok"]:
            sys.exit(1)
        return

    if not args.results:
        ap.error("--results is required (or use --recompute-ledger)")
    rows = collect_results(args.results)
    table = build_table(rows, strict=not args.allow_mixed)
    table["notes"].extend(args.note)
    markdown = render_markdown(table)
    print(markdown)
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(table, indent=2, sort_keys=True), encoding="utf-8")
        print(f"\nWrote {args.json_out}")
    if args.md_out:
        Path(args.md_out).write_text(markdown, encoding="utf-8")
        print(f"Wrote {args.md_out}")


if __name__ == "__main__":
    main()
