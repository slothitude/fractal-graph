# SPEC-32 flagship comparison table (shared-seed core)

Shared seeds: 4400, 4401, 4402, 4403 — every core row ran the SAME seeds; no metric mixes seed families (hard check enforced by flagship_table.build_table).

```
policy                             seeds fams     p95i(p50i)   meanT   Jain misses   esc%    ECE    dec/s          live d1           cost
-----------------------------------------------------------------------------------------------------------------------------------------
P1 traditional                     4 (4400-4403)    1       84(20.5)   60.81 0.7130   39.5  0.00%    n/a  1978.66              n/a w=0.3355s d1=0
P4 d1-2B (reference; LEGACY = proven jev_cold fallback) 4 (4400-4403)    1       25(15.5)  61.383 0.6839     32    n/a    n/a   194.54              n/a w=3.9605s d1=0
jev_cold (heuristic)               4 (4400-4403)    1       25(15.5)  61.383 0.6839     32  0.00%    n/a  1618.85              n/a w=0.4637s d1=0
jev_warm (heuristic)               4 (4400-4403)    1    35.75(18.5)  61.765 0.6890   32.5  0.00%    n/a   838.38              n/a w=0.8746s d1=0
```

## Per-seed p95-interactive deltas vs P4_d1_2B

Bootstrap CI: 10k resamples, seed 0 (percentile method). Sign test: two-sided exact binomial on per-seed deltas; with this few seeds an overlapping CI means 'not yet separable', not a winner (SPEC-32 §7.5).

```
P1 traditional: mean delta +59 ticks, CI [+56.5, +61.5], sign W4/L0/T0 p=0.1250
jev_cold (heuristic): mean delta +0 ticks, CI [+0, +0], sign W0/L0/T4 p=n/a
jev_warm (heuristic): mean delta +10.75 ticks, CI [+5, +16.5], sign W4/L0/T0 p=0.1250
```

## Reference-only rows (different policy class — not comparable cells)

```
qwen4 generative (reference-only) seed 4300: p95i 40.0 meanT 71.01 (results_live_qwen4.json)
```

## EXCLUDED rows (seed family differs from the core — no cell may cite these)

```
P1 traditional seed 4100 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 74.0 meanT 56.78 (results_v2.json)
P1 traditional seed 4101 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 77.0 meanT 58.01 (results_v2.json)
P1 traditional seed 4102 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 84.0 meanT 58.41 (results_v2.json)
P1 traditional seed 4103 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 93.0 meanT 62.82 (results_v2.json)
P1 traditional seed 4104 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 90.0 meanT 62.48 (results_v2.json)
jev_cold (heuristic) seed 4100 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 20.0 meanT 58.52 (results_v2.json)
jev_cold (heuristic) seed 4101 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 25.0 meanT 58.29 (results_v2.json)
jev_cold (heuristic) seed 4102 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 19.0 meanT 61.13 (results_v2.json)
jev_cold (heuristic) seed 4103 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 20.0 meanT 61.98 (results_v2.json)
jev_cold (heuristic) seed 4104 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 22.0 meanT 60.48 (results_v2.json)
jev_warm (heuristic) seed 4100 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 21.0 meanT 57.86 (results_v2.json)
jev_warm (heuristic) seed 4101 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 25.0 meanT 58.25 (results_v2.json)
jev_warm (heuristic) seed 4102 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 26.0 meanT 61.34 (results_v2.json)
jev_warm (heuristic) seed 4103 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 28.0 meanT 62.21 (results_v2.json)
jev_warm (heuristic) seed 4104 (policy seed set [4100, 4101, 4102, 4103, 4104, 4400, 4401, 4402, 4403]): p95i 26.0 meanT 60.86 (results_v2.json)
```

NOTE: Canon-imprecision correction (SPEC-32 §2 gap 2, fixed by M1): the earlier claim 'p95 interactive 21-31 vs baseline ~70' compared unshared seed families — the d1 rows ran seeds 4400-4403 while the baseline rows ran 4100-4104 — and '~70' was imprecise: traditional's measured p95 interactive on its own family is 74-93 (aggregate 83.6) and qwen4's is 40 (mean turnaround 71.01, the probable source of '~70'). Every core-table row below now shares seeds 4400-4403.

NOTE: EXCLUDED rows ran a seed family outside the shared core (4100, 4101, 4102, 4103, 4104); no core cell cites them.

NOTE: M1 provenance: the traditional/jev_cold/jev_warm rows on seeds 4400-4403 are SPEC-32 M1 shared-seed runs (run_m1_baselines.py, the results_v2 recipe — warmup 3, decision interval 2 — shifted to the d1 seed family; raw ledgers in ledger_m1/). New files only; no existing evidence file was touched.

NOTE: P4 provenance (REWRITTEN after the 2026-12-15 live re-run): the P4_d1_2B row's stored fields come from results_live_d12b_derived_seed*.json (M0 derived files; stored evidence verbatim, decision_stats recomputed from the raw ledgers by metrics.recompute_from_ledger after the stored p95/mean verified to the decimal; originals untouched). This row is now PROVEN to be the fail-closed jev_cold fallback trajectory, NOT live d1: its full-episode decision streams matched jev_cold byte-identically, while the instrumented live d1 re-run disagreed with jev_cold on 71 of 75 same-tick decisions (94.7% different; ticks 0-38, seed 4400). Its p95/p50/mean numbers are therefore jev_cold's; the row stays in the core only as the d1 arm's fail-closed baseline and its live-d1 census cell is n/a.

NOTE: EVIDENCE FINDING (2026-12-15, M1): the stored P4_d1_2B episode files (results_live_d12b_typed.json, _seed4401/_4402/_4403) have decision streams byte-identical to the M1 jev_cold ledgers (only the controller-name field differs; verified per seed 4400-4403). JevTypedController silently falls back to the cold heuristic when a d1 call fails and the plain gym ledger records no fallback flag, so these rows are indistinguishable from a total-fallback run; matching by answer would require d1 to reproduce the heuristic ranking on ~1500 domain decisions, which the decision-granularity flagship data (P1 top1 19.74% vs d1) makes implausible. The p95 21-31 'live d1' episode row is therefore UNVERIFIED as live d1 behaviour and pending a live re-run (owner gate 1); until then read it as the fail-closed jev_cold fallback trajectory.

NOTE: LIVE RE-RUN (2026-12-15, run_m1_liverun.py — jev_typed with organ_status on every decision record; recipe = the M1 v2 recipe, warmup 3, decision interval 2): d1-2B answered LIVE at the :8180 endpoint — census 71 answered / 4 fallback / 75 total domain decisions = 94.7% live (>= the 90% LIVE bar), fallbacks all timeout during endpoint stalls; warm d1 latency p50 92ms, p90 296ms. The run was then STOPPED by the pace cap (~25 min into seed 4400 at episode tick 39): llama-swap evicted/unloaded d1-2B mid-run twice and each reload stalled 4-8+ min, projecting >1h per seed. VERDICT: LIVE on the census, but NO complete live episode exists, so the p95 21-31 episode headline stays RETIRED — no live-d1 p95/p50 has been measured. A complete live row needs a batch session on a quiet endpoint (owner gate 1); when results_live_d12b_liverun_seed*.json land complete, the live-d1 row renders here with its census automatically. Partial evidence: ledger_liverun/jev_typed_seed4400_PARTIAL_ABORTED_pacecap.jsonl.
