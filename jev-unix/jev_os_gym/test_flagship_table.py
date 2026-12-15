"""SPEC-32 M0 tests for flagship_table.py.

Synthetic result files in the existing "JEV-OS Gym v0.2" schema; every gate
(seed-set hard check, decimal regeneration, reference quarantine, delta
machinery) is exercised offline.
"""
from __future__ import annotations

import json

import pytest

import flagship_table as ft


def _result_file(path, controller, seed, p95, mean, policy=None,
                 decision_stats=None, misses=10):
    row = {"controller": controller, "seed": seed, "completed": 100,
           "total": 100, "deadline_misses": misses, "mean_turnaround": mean,
           "p95_interactive_turnaround": p95, "simulation_seconds": 2.0}
    if policy:
        row["policy"] = policy
    if decision_stats:
        row["decision_stats"] = decision_stats
    payload = {"experiment": "JEV-OS Gym v0.2", "tasks_per_episode": 100,
               "episodes": 1, "seed_start": seed, "warmup_episodes": 0,
               "results": [row],
               "aggregate": {controller: {"p95_interactive_turnaround": p95}}}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _stats(p50i=5.0, jain=0.8, esc=0.0, dps=100.0, wall=2.0, d1=0, ece=None):
    return {"turnaround": {"n": 100, "mean": 60.0, "p50": 55.0, "p95": 90.0},
            "turnaround_interactive": {"n": 20, "mean": 12.0, "p50": p50i,
                                       "p95": None},
            "jain_fairness": jain, "decisions": 700,
            "decisions_per_sec": dps, "escalated_decisions": int(esc * 700),
            "escalation_rate": esc, "ece": ece,
            "cost": {"d1_calls": d1, "degrade_retries": None,
                     "wall_seconds": wall, "ensemble_consults": 0}}


# ----------------------------------------------------------------- mapping

def test_policy_mapping_covers_known_controllers():
    assert ft.CONTROLLER_TO_POLICY["traditional"] == "P1_traditional"
    assert ft.CONTROLLER_TO_POLICY["jev_typed"] == "P4_d1_2B"
    assert ft.CONTROLLER_TO_POLICY["local_model"] == "REF_qwen4"
    assert ft.CONTROLLER_TO_POLICY["jev_cold"] == "jev_cold"
    assert ft.CONTROLLER_TO_POLICY["jev_warm"] == "jev_warm"


def test_policy_of_prefers_explicit_field_and_rejects_unknown():
    assert ft.policy_of({"controller": "traditional"}) == "P1_traditional"
    assert ft.policy_of({"controller": "organ", "policy": "P3_numbat"}) == "P3_numbat"
    with pytest.raises(ValueError):
        ft.policy_of({"controller": "mystery"})


# ------------------------------------------------- the seed-family hard check

def test_strict_refuses_mixed_seed_families(tmp_path):
    files = []
    for seed in (4400, 4401):
        files.append(_result_file(tmp_path / f"d1_{seed}.json", "jev_typed",
                                  seed, 22, 61.0))
    files.append(_result_file(tmp_path / "trad_4100.json", "traditional",
                              4100, 74, 56.0))
    rows = ft.collect_results(files)
    with pytest.raises(ValueError, match="seed families differ"):
        ft.build_table(rows, strict=True)


def test_allow_mixed_quarantines_without_contributing_cells(tmp_path):
    files = []
    for seed in (4400, 4401):
        files.append(_result_file(tmp_path / f"d1_{seed}.json", "jev_typed",
                                  seed, 22, 61.0))
        files.append(_result_file(tmp_path / f"trad_{seed}.json",
                                  "traditional", seed, 74, 56.0))
    files.append(_result_file(tmp_path / "legacy.json", "traditional", 4100,
                              93, 62.0))
    rows = ft.collect_results(files)
    table = ft.build_table(rows, strict=False)
    assert sorted(table["shared_seeds"]) == [4400, 4401]
    assert "P1_traditional" in table["core_policies"]
    assert all(r["seed"] == 4100 for r in table["excluded_rows"])
    # the quarantined row's numbers appear nowhere in the core cells
    core_p95 = [r["p95_interactive"] for r in table["core_policies"].values()]
    assert 93.0 not in core_p95
    assert any("EXCLUDED" in note for note in table["notes"])


def test_reference_rows_are_marked_not_core(tmp_path):
    files = [_result_file(tmp_path / "qwen4.json", "local_model", 4300, 40,
                          71.01)]
    files.append(_result_file(tmp_path / "d1.json", "jev_typed", 4400, 22,
                              61.55))
    table = ft.build_table(ft.collect_results(files), strict=True)
    assert "REF_qwen4" not in table["core_policies"]
    assert table["reference_rows"][0]["policy"] == "REF_qwen4"
    assert table["reference_rows"][0]["p95_interactive"] == 40.0


# ---------------------------------------------- regeneration to the decimal

def test_table_regenerates_stored_p95_and_mean_to_the_decimal(tmp_path):
    """M0 gate: the table's cells reproduce the stored evidence numbers."""
    stored = [(22, 61.55), (21, 56.89), (26, 62.60), (31, 64.49)]
    files = [_result_file(tmp_path / f"d1_{4400 + i}.json", "jev_typed",
                          4400 + i, p95, mean)
             for i, (p95, mean) in enumerate(stored)]
    table = ft.build_table(ft.collect_results(files), strict=True)
    row = table["core_policies"]["P4_d1_2B"]
    assert row["p95_interactive"] == round(sum(s[0] for s in stored) / 4, 3)
    assert row["mean_turnaround"] == round(sum(s[1] for s in stored) / 4, 3)
    assert row["seeds"] == [4400, 4401, 4402, 4403]


def test_policy_row_uses_decision_stats_when_present(tmp_path):
    stats = _stats(p50i=5.0, jain=0.9, esc=0.1, dps=350.0, wall=2.0, d1=95,
                   ece=0.03)
    files = [_result_file(tmp_path / "d1.json", "jev_typed", 4400, 22, 61.55,
                          decision_stats=stats),
             _result_file(tmp_path / "trad.json", "traditional", 4400, 74,
                          56.0, decision_stats=_stats(esc=0.0))]
    table = ft.build_table(ft.collect_results(files), strict=True)
    p4 = table["core_policies"]["P4_d1_2B"]
    assert p4["jain_fairness"] == 0.9
    assert p4["escalation_rate"] == 0.1
    assert p4["decisions_per_sec"] == 350.0
    assert p4["cost"]["total_d1_calls"] == 95
    p1 = table["core_policies"]["P1_traditional"]
    assert p1["escalation_rate"] == 0.0


# ----------------------------------------------------------- delta machinery

def test_deltas_carry_bootstrap_ci_and_sign_test(tmp_path):
    files = []
    for i, seed in enumerate((4400, 4401, 4402, 4403)):
        files.append(_result_file(tmp_path / f"d1_{seed}.json", "jev_typed",
                                  seed, 20 + i, 60.0))
        files.append(_result_file(tmp_path / f"trad_{seed}.json",
                                  "traditional", seed, 74 + i, 57.0))
    table = ft.build_table(ft.collect_results(files), strict=True)
    delta = table["deltas"]["P1_traditional"]
    assert delta["bootstrap_ci"]["resamples"] == 10000
    assert delta["bootstrap_ci"]["seed"] == 0
    assert delta["bootstrap_ci"]["mean"] == pytest.approx(
        sum((74 + i) - (20 + i) for i in range(4)) / 4)
    assert delta["bootstrap_ci"]["ci_low"] <= delta["bootstrap_ci"]["mean"] <= \
        delta["bootstrap_ci"]["ci_high"]
    assert delta["sign_test"]["wins"] == 4
    assert delta["sign_test"]["losses"] == 0
    # 4 wins, 0 losses -> 2 * (1/16) = 0.125
    assert delta["sign_test"]["p_two_sided"] == pytest.approx(0.125)
    # deterministic: same inputs -> same CI
    again = ft.build_table(ft.collect_results(files), strict=True)
    assert again["deltas"] == table["deltas"]


# ------------------------------------------------- same-policy family split

def test_same_policy_rows_split_core_from_legacy_family(tmp_path):
    """The legacy baseline family (4100s) and the M1 family (4400s) share
    policy ids: core cells must come from the shared-family rows only."""
    files = []
    for seed in (4400, 4401, 4402, 4403):
        files.append(_result_file(tmp_path / f"d1_{seed}.json", "jev_typed",
                                  seed, 20, 60.0))
        files.append(_result_file(tmp_path / f"trad_{seed}.json",
                                  "traditional", seed, 75, 57.0))
    for seed in (4100, 4101, 4102, 4103, 4104):
        files.append(_result_file(tmp_path / f"legacy_{seed}.json",
                                  "traditional", seed, 90, 62.0))
    table = ft.build_table(ft.collect_results(files), strict=True)
    p1 = table["core_policies"]["P1_traditional"]
    assert p1["seeds"] == [4400, 4401, 4402, 4403]
    assert p1["p95_interactive"] == 75.0  # the shared-family value, not 90
    assert sorted(r["seed"] for r in table["excluded_rows"]) == \
        [4100, 4101, 4102, 4103, 4104]


def test_unknown_d1_calls_stay_unknown_not_zero(tmp_path):
    files = [_result_file(tmp_path / "d1.json", "jev_typed", 4400, 22, 61.55)]
    table = ft.build_table(ft.collect_results(files), strict=True)
    row = table["core_policies"]["P4_d1_2B"]
    assert row["cost"]["total_d1_calls"] is None
    files.append(_result_file(tmp_path / "trad.json", "traditional", 4400, 74,
                              56.0, decision_stats=_stats(d1=7)))
    table = ft.build_table(ft.collect_results(files), strict=True)
    # only rows that recorded the field contribute
    assert table["core_policies"]["P4_d1_2B"]["cost"]["total_d1_calls"] is None


# ------------------------------------------------------------ markdown shape

def test_render_markdown_contains_cells_and_correction(tmp_path):
    files = [_result_file(tmp_path / "d1.json", "jev_typed", 4400, 22, 61.55,
                          decision_stats=_stats()),
             _result_file(tmp_path / "trad.json", "traditional", 4400, 74,
                          56.0, decision_stats=_stats(esc=0.0))]
    text = ft.render_markdown(ft.build_table(ft.collect_results(files)))
    for needle in ("P1 traditional", "P4 d1-2B (reference; LEGACY = proven jev_cold fallback)",
                   "Canon-imprecision correction", "Shared seeds: 4400"):
        assert needle in text


# ----------------------------------------------------- fallback census + verdict

def _with_census(path, controller, seed, p95, mean, census):
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"controller": controller, "seed": seed, "completed": 100, "total": 100,
           "deadline_misses": 10, "mean_turnaround": mean,
           "p95_interactive_turnaround": p95, "simulation_seconds": 2.0,
           "organ_census": census}
    path.write_text(json.dumps({"experiment": "JEV-OS Gym v0.2",
                                "tasks_per_episode": 100, "episodes": 1,
                                "seed_start": seed, "warmup_episodes": 0,
                                "results": [row]}), encoding="utf-8")
    return path


def test_census_verdict_thresholds():
    assert ft.census_verdict({"d1_answered": 700, "total_decisions": 712}) == "LIVE"
    assert ft.census_verdict({"d1_answered": 9, "total_decisions": 10}) == "LIVE"
    assert ft.census_verdict({"d1_answered": 8, "total_decisions": 10}) == "MIXED"
    assert ft.census_verdict({"d1_answered": 1, "total_decisions": 712}) == "MIXED"
    assert ft.census_verdict({"d1_answered": 0, "total_decisions": 712}) == "FELL BACK"
    assert ft.census_verdict(None) == "UNKNOWN"
    assert ft.census_verdict({"d1_answered": 0, "total_decisions": 0}) == "UNKNOWN"


def test_policy_row_merges_census_and_renders_live_column(tmp_path):
    files = []
    for i, seed in enumerate((4400, 4401)):
        files.append(_with_census(tmp_path / f"d1_{seed}.json", "jev_typed", seed,
                                  22 + i, 61.0,
                                  {"d1_answered": 340 + i, "fallback": 10,
                                   "fallback_by_reason": {"timeout": 8, "filtered": 2},
                                   "total_decisions": 350 + i}))
    files.append(_result_file(tmp_path / "trad_4400.json", "traditional", 4400, 74,
                              56.0, decision_stats=_stats(esc=0.0)))
    files.append(_result_file(tmp_path / "trad_4401.json", "traditional", 4401, 75,
                              57.0, decision_stats=_stats(esc=0.0)))
    table = ft.build_table(ft.collect_results(files), strict=True)
    census = table["core_policies"]["P4_d1_2B"]["organ_census"]
    assert census["d1_answered"] == 681 and census["fallback"] == 20
    assert census["total_decisions"] == 701
    assert census["answered_fraction"] == round(681 / 701, 4)
    assert census["fallback_by_reason"] == {"filtered": 4, "timeout": 16}
    assert census["verdict"] == "LIVE"
    # rows without a census stay n/a, never a fake zero
    assert table["core_policies"]["P1_traditional"]["organ_census"] is None
    text = ft.render_markdown(table)
    assert "681/701=97.1% LIVE" in text
    assert "-> LIVE" in text
    assert "Fallback census" in text
    assert "reasons: filtered=4, timeout=16" in text


def test_census_relabels_the_legacy_parenthetical(tmp_path):
    """The 'LEGACY = proven jev_cold fallback' parenthetical described the
    pre-instrumentation P4 evidence; a row whose census verdict says LIVE (or
    MIXED) must not wear it — the label follows the census. No-census rows
    (all historical evidence) keep the stored label byte-identically."""
    legacy = ft.build_table(ft.collect_results([
        _result_file(tmp_path / "d1.json", "jev_typed", 4400, 22, 61.55)]))
    assert "LEGACY = proven jev_cold fallback" in \
        legacy["core_policies"]["P4_d1_2B"]["label"]
    live = ft.build_table(ft.collect_results([
        _with_census(tmp_path / "live.json", "jev_typed", 4400, 82, 62.5,
                     {"d1_answered": 231, "fallback": 0,
                      "total_decisions": 231})]))
    label = live["core_policies"]["P4_d1_2B"]["label"]
    assert "LIVE: census 231/231 answered" in label
    assert "LEGACY" not in label


def test_fell_back_census_renders_verdict_not_live(tmp_path):
    _with_census(tmp_path / "d1.json", "jev_typed", 4400, 22, 61.55,
                 {"d1_answered": 0, "fallback": 712,
                  "fallback_by_reason": {"http-error": 712},
                  "total_decisions": 712})
    table = ft.build_table(ft.collect_results([tmp_path / "d1.json"]), strict=True)
    census = table["core_policies"]["P4_d1_2B"]["organ_census"]
    assert census["verdict"] == "FELL BACK"
    text = ft.render_markdown(table)
    assert "0/712=0.0% FELL BACK" in text
    assert "-> LIVE" not in text


# --------------------------------------------------------- recompute-verify

def test_recompute_verify_passes_on_consistent_ledger(tmp_path):
    events = [
        {"event": "decision", "domain": "admit"},
        {"event": "completion", "kind": "interactive", "turnaround": 4,
         "on_time": True},
        {"event": "completion", "kind": "interactive", "turnaround": 22,
         "on_time": False},
        {"event": "completion", "kind": "compile", "turnaround": 60,
         "on_time": True},
    ]
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
    stored = {"results": [{"controller": "jev_typed", "seed": 4400,
                           "completed": 3, "deadline_misses": 1,
                           "mean_turnaround": round(86 / 3, 3),
                           "p95_interactive_turnaround": 22,
                           "simulation_seconds": 1.0}]}
    expect = tmp_path / "expect.json"
    expect.write_text(json.dumps(stored), encoding="utf-8")
    report = ft.recompute_verify(ledger, expect)
    assert report["ok"] is True
    assert report["checks"]["p95_interactive_turnaround"]["match"] is True
    assert report["new_fields"]["p50_interactive_turnaround"] == 4.0


def test_recompute_verify_fails_on_drift(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({"event": "completion", "kind": "interactive",
                                  "turnaround": 9, "on_time": True}),
                      encoding="utf-8")
    expect = tmp_path / "expect.json"
    expect.write_text(json.dumps({"results": [{
        "completed": 1, "deadline_misses": 0, "mean_turnaround": 9.0,
        "p95_interactive_turnaround": 44, "simulation_seconds": 1.0}]}),
        encoding="utf-8")
    report = ft.recompute_verify(ledger, expect)
    assert report["ok"] is False
    assert report["checks"]["p95_interactive_turnaround"]["match"] is False


def test_write_derived_result_gate_and_content(tmp_path):
    events = [{"event": "completion", "kind": "interactive", "turnaround": 4,
               "on_time": True},
              {"event": "completion", "kind": "compile", "turnaround": 60,
               "on_time": False}]
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
    expect = tmp_path / "expect.json"
    expect.write_text(json.dumps({"results": [{
        "controller": "jev_typed", "seed": 4400, "completed": 2,
        "deadline_misses": 1, "mean_turnaround": 32.0,
        "p95_interactive_turnaround": 4, "simulation_seconds": 0.5}]}),
        encoding="utf-8")
    out = tmp_path / "derived" / "derived.json"
    report = ft.write_derived_result(ledger, expect, out)
    assert report["ok"] is True
    derived = json.loads(out.read_text(encoding="utf-8"))
    row = derived["results"][0]
    # stored fields verbatim, stats recomputed, provenance recorded
    assert row["p95_interactive_turnaround"] == 4
    assert row["decision_stats"]["turnaround_interactive"]["p95"] == 4.0
    # nearest-rank p50 of [4, 60]: ceil(1)=1 -> index 0 -> 4
    assert row["decision_stats"]["turnaround"]["p50"] == 4.0
    assert row["derived"] is True and row["recompute_verified"] is True
    assert derived["results"][0]["derived_from_ledger"].endswith("ledger.jsonl")
    # the cited original is untouched (no decision_stats inside it)
    original = json.loads(expect.read_text(encoding="utf-8"))
    assert "decision_stats" not in original["results"][0]
    # a drifting ledger must refuse to derive
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({"event": "completion", "kind": "interactive",
                               "turnaround": 99, "on_time": True}),
                   encoding="utf-8")
    with pytest.raises(ValueError, match="recompute-verify failed"):
        ft.write_derived_result(bad, expect, tmp_path / "nope.json")
