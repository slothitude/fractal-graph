# SPEC-32 flagship comparison table (shared-seed core)

Shared seeds: 4400, 4401, 4402, 4403 — every core row ran the SAME seeds; no metric mixes seed families (hard check enforced by flagship_table.build_table).

```
policy                             seeds fams     p95i(p50i)   meanT   Jain misses   esc%    ECE    dec/s          live d1           cost
-----------------------------------------------------------------------------------------------------------------------------------------
P1 traditional                     4 (4400-4403)    1       84(20.5)   60.81 0.7130   39.5  0.00%    n/a  1978.66              n/a w=0.3355s d1=0
P4 d1-2B (reference; LIVE: census 952/952 answered) 4 (4400-4403)    1      78.75(41)  63.608 0.7190  48.75  0.00%    n/a    32.24 952/952=100.0% LIVE w=19.4512s d1=933
jev_cold (heuristic)               4 (4400-4403)    1       25(15.5)  61.383 0.6839     32  0.00%    n/a  1618.85              n/a w=0.4637s d1=0
jev_warm (heuristic)               4 (4400-4403)    1    35.75(18.5)  61.765 0.6890   32.5  0.00%    n/a   838.38              n/a w=0.8746s d1=0
```

## Fallback census (decisions answered by d1 vs fallback — the census decides live-vs-fallback)

A run counts as LIVE only when d1 answered >= 90% of the domain decisions its records show; every recorded decision carries an organ_status block (jev_typed.FALLBACK_REASONS), so a fallback trajectory can no longer pass as live-d1 evidence.

```
P4 d1-2B (reference; LIVE: census 952/952 answered): d1_answered 952, fallback 0, total 952, live 100.0% -> LIVE
```

## Per-seed p95-interactive deltas vs P4_d1_2B

Bootstrap CI: 10k resamples, seed 0 (percentile method). Sign test: two-sided exact binomial on per-seed deltas; with this few seeds an overlapping CI means 'not yet separable', not a winner (SPEC-32 §7.5).

```
P1 traditional: mean delta +5.25 ticks, CI [-7.5, +18], sign W2/L2/T0 p=1.0000
jev_cold (heuristic): mean delta -53.75 ticks, CI [-64, -43.5], sign W0/L4/T0 p=0.1250
jev_warm (heuristic): mean delta -43 ticks, CI [-55.25, -33], sign W0/L4/T0 p=0.1250
```

NOTE: Canon-imprecision correction (SPEC-32 §2 gap 2, fixed by M1): the earlier claim 'p95 interactive 21-31 vs baseline ~70' compared unshared seed families — the d1 rows ran seeds 4400-4403 while the baseline rows ran 4100-4104 — and '~70' was imprecise: traditional's measured p95 interactive on its own family is 74-93 (aggregate 83.6) and qwen4's is 40 (mean turnaround 71.01, the probable source of '~70'). Every core-table row below now shares seeds 4400-4403.

NOTE: VERIFIED-LIVE provenance (SPEC-32 headline run, 2026-12-15): LIVE d1-2B via /v1/systemone drove the gym's jev_typed controller on the shared flagship family 4400-4403 at the PREREGISTERED FULL-SWEEP horizon (max_ticks=500, the Simulator default every historical row used; preregistration ledger_liverun/preregistration.json). The endpoint was resident and warm (probe: 128/36/72 ms per one-forward-pass decision, output_tokens 0); pace 19.2-20.2 s per 100-task episode.

NOTE: CENSUS (the fraud-catching law): seed 4400 d1_answered 231/fallback 0; seed 4401 231/0; seed 4402 234/0; seed 4403 256/0 — 952/952 domain decisions answered by d1-2B (100.0%, verdict LIVE on every episode), degrade_retries 0, fallback_by_reason {} everywhere. The ledgers' organ_status blocks match the census exactly (231/231/234/256 blocks, every one naming organ d1-2B); replayed cached decisions carry no organ_status by design.

NOTE: HEADLINE (exact admissible wording): 'On the shared flagship seeds 4400-4403 at the preregistered full-sweep horizon, a verified-live d1-2B organ (fallback=0 across all four complete episodes) answers every scheduling decision itself and completes 100/100 tasks per episode; its mean p95 interactive turnaround (78.75) is nominally below traditional's (84.00) but the per-seed delta CI straddles zero (2W/2L) — NOT separable as a win on this family — and its deadline misses are worse (mean 48.75 vs 39.50).' Any stronger 'beats baseline' sentence remains inadmissible without a wider seed family.

NOTE: SEAGATE-ERA comparison (the M1 finding, now proven live): the legacy rows cited as 'p95 interactive 21-31' (results_live_d12b_typed.json + seed4401-4403) carry NO census and are byte-identical to the jev_cold fallback trajectories — they were never live d1. The verified-live d1-2B rows measure p95i [82, 60, 74, 99] (mean 78.75) vs those fallback rows [22, 21, 26, 31] (mean 25.00): real live d1 scheduling behaviour differs from the cold heuristic it had silently degenerated to; the legacy numbers describe jev_cold, not the organ.

NOTE: Historical rows untouched: the cited flagship_table.md (and its result files) are unchanged evidence; this verified-live table is a NEW artifact (flagship_table_verified_live.md/.json) built by the same machinery from results_live_d12b_liverun_seed4400-4403.json + the M1 shared-seed baselines.
