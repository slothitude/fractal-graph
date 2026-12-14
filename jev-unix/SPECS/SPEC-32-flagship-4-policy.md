# SPEC-32: Flagship 4-Policy Comparison — the Completion Run Matrix

*Written 2026-12-15. Spec only — nothing built. Grounded in the live gym
code (`qa/jev-unix/jev_os_gym/`), the landed result files, and NORTH-STAR.md.
The gym test suite was run once while writing: 42 passed in 0.15s.*

## 1. Goal

Finish the flagship experiment so the architecture claim ("the Numbat cascade
beats a traditional scheduler and a raw decision model on identical
workloads") is measured, not asserted. Today the four policies have been
compared at DECISION granularity on exactly one train/test seed pair, and at
EPISODE granularity only d1-2B and the heuristic baselines have run — on
DIFFERENT seed sets, so no episode-level row of the comparison table is
currently comparable. This spec defines the missing run matrix, the metric
set (p95/p50 turnaround, fairness, decisions/sec, escalation rate,
calibration), the comparison table format, and the acceptance bar for
"flagship complete".

## 2. Current state (verified 2026-12-15)

**The four policies, as the code defines them** (`flagship_v01.py:9-16`,
emitted at `flagship_v01.py:337-342`):

| Policy | What it is | Code |
|---|---|---|
| P1 traditional | fixed `(-priority, release, id)` ordering | `TraditionalController`, `jev_os_gym.py:129`; replayed at `flagship_v01.py:126-130` |
| P2 embeddings-no-abstention | kNN over hashed-vector states, always answers | `EmbeddingRanker.predict`, `flagship_v01.py:163-197` |
| P3 Numbat (abstains) | P2 + escalate when `sim_mean < 0.35`, no comparable neighbour, or neighbour disagreement (`flagship_v01.py:84`, `:199-217`) | `EmbeddingRanker.decide` |
| P4 d1-2B (reference) | the collected d1 rankings themselves — emulation target, not a competitor | `d1_ranking`, `flagship_v01.py:105-123` |

**Live result inventory (what exists TODAY):**

- P4 d1-2B episode runs — 4 seeds, all 100/100 completed:
  `results_live_d12b_typed.json` (seed 4400: p95 22, mean_turn 61.55),
  `results_live_d12b_seed4401.json` (p95 21, 56.89),
  `results_live_d12b_seed4402.json` (p95 26, 62.60),
  `results_live_d12b_seed4403.json` (p95 31, 64.49). This is the canon
  evidence row — NORTH-STAR.md:38 "100/100 across 4 seeds, p95 interactive
  21–31 vs baseline ~70". The 21–31 range verifies exactly.
- Episode baselines — seeds 4100–4104, DIFFERENT seed family:
  `results_v2.json` (traditional / jev_cold / jev_warm × 5 seeds;
  traditional p95 74–93, aggregate 83.6; table also in
  `EXPERIMENT_NOTES.md:14-24`) and `results_live_qwen4.json` (generative
  `local_model`, seed 4300 ONLY: p95 40, mean_turn 71.01, 95 model calls,
  1687.7s wall).
- Decision-granularity comparison — ONE pair: `flagship_v01_report.json`
  (train seed 4500 / test seed 4501, 228 test domain units): P1 top1 19.74%
  tau −0.067 · P2 18.42% tau +0.065 · P3 top1 7.46%, abstention 68.86% ·
  P4 1.0 by construction.
- Ladder follow-ups on the same pair: aliasing fix NEGATIVE
  (`experiment_aliasing_fix.py`, report in
  `AppData/Local/Temp/experiment_aliasing_fix_report.json`: feature digest
  top1 19.03% vs 17.11% recomputed flat, sim_mean did NOT drop — mean 0.8396
  — and the organ's confidence gate abstained on 100% of test decisions);
  numeric probe per-(domain,arity) top1 18.32%
  (`experiment_probe_report.json` → `P2c_numeric_probe`); standardized
  domain-blind probe tau 0.1345, abstention 9.65% (best probe variant);
  1NN gauge top1 28.27%. `probe_organ.py` (`LinearProbe:78`,
  `ProbeOrgan:156`) and `features.py` (`domain_matrix:121`,
  `state_digest:158`) are landed and tested.
- A newer organ candidate is LANDED but not in the flagship:
  `qa/decision-harness/vector_experience.py` — hybrid hashed-token + numeric
  sinusoid bands (`NUM_BAND=4:43`, `feature_vector:139`),
  `confidence()` = similarity × agreement × support (`:256`),
  abstains below `ABSTAIN_THRESHOLD = 0.55` (`:47`), 17 tests. Spec-31 is
  its evaluation spec. It is the strongest P2/P3 organ arm available.

**Tests:** gym suite 42 passed (aliasing_fix 10, features 8, flagship 5,
forecast 9, jev_typed 4, probe_organ 6). decision-harness: 131 collected.

**Honest gaps found while verifying (report-only, per contract):**

1. **The canon's four policies are not the code's four policies.**
   NORTH-STAR.md:121-128 and `NUMBAT-ORGAN-SPEC.md` ("The flagship
   experiment") name: permanent ensemble / fixed trained model /
   embeddings-without-abstention / Numbat-with-abstention-and-pruning. The
   code implements traditional / embeddings / Numbat / d1-reference. P4 is a
   reference, not a competitor; the ensemble policy does not exist anywhere;
   no pruning cycles exist. Best-guess reading: `flagship_v01` is v0.1
   (emulation instrumentation) of the canon experiment, and completion means
   escalating to the canon set. Open question §7.1 — owner ruling needed.
2. **No shared seeds at episode level.** d1 runs are seeds 4400–4403;
   traditional/jev baselines are 4100–4104; qwen4 is seed 4300 alone. The
   "p95 21–31 vs ~70" claim mixes seed families, and "~70" is imprecise:
   traditional's measured p95 is 74–93 (agg 83.6) and qwen4's p95 is 40
   (mean 71.01 — probably the source of "~70").
3. **The organ has never driven the gym.** All P2/P3 numbers are offline
   scoring against d1's collected rankings (off-policy imitation, no outcome
   labels — `flagship_v01.py:371-376`). No `DecisionController` subclass
   wraps an organ.
4. **Metrics that do not exist anywhere:** fairness (no Jain index or
   per-task distribution), ECE/calibration, p50 turnaround
   (`jev_os_gym.py:477` computes only p95 interactive), decisions/sec (only
   `simulation_seconds` + `jev_typed.calls/errors`, `jev_typed.py:110-111`),
   episode-level escalation rate.
5. `EXPERIMENT_NOTES.md:48-50` already lists this exact debt: "stronger
   baselines, more seeds, confidence intervals, workload sweeps".

## 3. Design

**Components (all inside `qa/jev-unix/jev_os_gym/`; READ-ONLY reuse of
decision-harness per the `experiment_aliasing_fix.py:29-31` precedent):**

- `OrganController(DecisionController)` — wraps an organ
  (`EmbeddingRanker`, `ProbeOrgan`, or decision-harness
  `VectorExperienceIndex`) behind the existing controller interface
  (`jev_os_gym.py:122`). Per domain decision: organ answers or ABSTAINS.
  Abstention escalates DOWN the cascade one rung (organ → d1 → heuristic
  fallback), never guesses — NORTH-STAR law 8. Reuses `JevTypedController`
  internals (`jev_typed.py:167-195` ranking-from-probs, MAX_ASK=12 at
  `:52`, 512-token budget `:63`).
- `CascadeController` — the canon's "permanent ensemble" arm: organ → d1 →
  web ensemble (`jev_abi.web.WebEnsembleDecider`, the three-site consult) →
  scripted-human tier (fixed deterministic policy, no live human in the
  loop). Each rung's verdict + escalation is ledgered
  (`PersistentLedger`, `jev_os_gym.py:71`).
- `metrics.py` — pure functions over an episode record:
  `p50/p95_turnaround` (all tasks AND interactive-only), `jain_fairness`
  over per-task turnaround, `decisions_per_sec` (domain decisions / wall),
  `escalation_rate` (organ abstentions + d1 fallbacks / total domain
  decisions), `ece` (10-bin expected calibration error of organ confidence
  vs realised agreement), `cost` (d1 calls, degrade-retries, wall seconds,
  ensemble consults). The gym already logs per-decision records when
  `log_full=True` (`jev_typed.py:312-334`) — that is the raw feed.
- `flagship_table.py` — builds THE table (§3.1) from a directory of result
  JSONs; emits markdown + the JSON canonical form. No metric is hand-typed.

**Data shapes:** one result JSON per (policy, seed, workload-family), the
existing `JEV-OS Gym v0.2` schema plus a `policy` field and a
`decision_stats` block from `metrics.py`. Ledger lines stay append-only,
hash-bound (gym `PersistentLedger`; forecast discipline `forecast.py:105`).

**Laws honored:** typed decisions only — question types in the closed set
{noul, choice, score} (`qa/jev_abi/types.py:7`), choice criteria are named
strings (`types.py:22-28`); no fine-tuning before measured calibration
(NORTH-STAR law 3) — organs learn from collected ledger records only, fixed
hyperparameters; fail-closed escalation; determinism by seed (the gym is
deterministic — replay verification already proves byte-level state
reproduction, `experiment_probe_report.json` → `replay_verification.ok`).

**§3.1 The comparison table (the deliverable):**

```
policy            seeds  fams  p95i(p50i)    meanT  Jain  misses  esc%   ECE   dec/s  cost
P1 traditional    n      k     ...
P2 embeddings     n      k     ...
P3 Numbat         n      k     ...
P4 d1-2B          n      k     ...
P5 cascade        n      k     ...
(qwen4 reference) n      k     ...
```

Every cell comes from same-seed runs. Under the table: per-seed deltas with
bootstrap CIs (10k resamples, seed 0) and a paired sign test on p95.

## 4. Milestones

- **M0 — metrics + table machinery.** `metrics.py` + `flagship_table.py`
  + unit tests; recompute the existing 4 result files end-to-end from raw
  records where possible. *Gate:* new tests pass, gym suite still 42 green,
  the table regenerates the existing p95/mean numbers to the decimal.
- **M1 — shared-seed baselines.** Run traditional + jev_cold + jev_warm on
  seeds 4400–4403 (the d1 family) — pure CPU, no model. *Gate:* one result
  JSON per (baseline, seed); table M0 now has P1 vs P4 on identical seeds.
- **M2 — organ episode runs.** `OrganController` drives the gym live with
  the three organ arms (P2 embeddings, P3 Numbat-with-abstention,
  P3' vector-experience hybrid) on seeds 4400–4403. *Gate:* 100/100
  completed on every run; escalation counters non-zero and ledgered;
  ledger `verify()` true; no deadline deadlock (`deadlock_ticks` 0).
- **M3 — cascade arm.** `CascadeController` on ≥2 seeds. *Gate:* ≥1 real
  web-ensemble escalation executed and ledgered; deny-on-total-failure
  proven by an injected outage test.
- **M4 — decision-granularity battery, more pairs.** Re-collect ≥3
  train/test pairs with the `use_features` wire point ON
  (`features.py:20-31` documents it; `jev_typed.py:225-232` implements it —
  currently OFF, gated, see §5), score all organ arms + P1 vs P4.
  *Gate:* per-pair report JSONs committed; the flagship report's flat
  numbers stay reproducible from the kept flat records.
- **M5 — distribution shift + pruning cycle.** One shifted workload family
  (bursty arrivals or changed kind mix — `make_workload`, `jev_os_gym.py:261`)
  run before/after a governed prune of the organ's store
  (`NUMBAT-ORGAN-SPEC.md` prune rules), and recovery measured. *Gate:*
  shift + recovery numbers in the table; the catastrophe guard (no
  top1 collapse after prune) checked explicitly.
- **M6 — the completion report.** Table + significance + one-page honest
  read; README.md and NORTH-STAR.md evidence rows updated to cite it.
  *Gate:* owner accepts the table as THE flagship evidence.

## 5. Owner gates

1. Every LIVE d1-2B run (M2, M3, M4 collection) — the Lappy :8180 endpoint
   is the shared queued card; batch requests per session.
2. Any re-run of existing seeds (4400–4403, 4100–4104, 4300, 4500/4501) —
   existing result files are cited evidence; they are never overwritten,
   only added to.
3. Turning `use_features` ON for collection (M4) — changes collected
   `state_text` bytes; `features.py:20-27` deliberately keeps it OFF for
   byte-comparability with the flagship records.
4. qwen4 reference re-runs — ~28 min wall each (`results_live_qwen4.json`
   `simulation_seconds` 1687.7) and resident-model law on :8180.
5. Cascade arm's real web-ensemble consults — uses the gpt-bridge logged-in
   sessions (Chrome windows, per-consult cost).
6. The 4-policy definition ruling (§7.1) before M3 is built.
7. Any new folder beyond `qa/jev-unix/jev_os_gym/` (boundary law).

## 6. Acceptance criteria

1. The §3.1 table exists with every cell filled from result files on disk,
   and every policy row shares ≥3 seeds and ≥2 workload families with every
   other row (qwen4 exempted to ≥1 seed, marked reference-only).
2. No metric mixes seed families; the table generator refuses rows whose
   seed sets differ (hard check, not a convention).
3. Each of p95/p50 interactive turnaround, mean turnaround, Jain fairness,
   deadline misses, escalation rate, ECE, decisions/sec, cost is computed
   by `metrics.py` with a unit test pinning its formula.
4. Organ deltas carry bootstrap CIs; any "X beats Y" sentence in the
   completion report cites a CI or is deleted.
5. The organ arms demonstrably fail SAFE: every abstention/escalation is
   ledgered, and an injected organ-outage run completes 100/100 via the
   cascade (fail-closed, NORTH-STAR law 8).
6. Gym suite green (42 + new), all result JSONs hash-verifiable, and
   NORTH-STAR.md:36-44 evidence table updated with the new numbers.

## 7. Risks + open questions

1. **OPEN — which four policies?** Code's set (P4 = reference) vs canon's
   set (ensemble included, pruning cycles required). This spec proceeds with
   BOTH: code's four as the core matrix, cascade as P5, pruning in M5.
   Owner ruling collapses or confirms P5/M5.
2. **The organ may lose at episode level too.** All current organ top1 is
   ≤ 28% (`experiment_probe_report.json`); a losing flagship is a VALID
   result (the aliasing negative already is), but the report must say so
   plainly rather than re-tune until it wins.
3. Off-policy labels: organ training data is d1's own behaviour; realised
   outcome labels need IPS/doubly-robust care (flagged in
   `flagship_v01.py:376-378`). M5's shift family partially covers this;
   full off-policy evaluation stays future work.
4. MAX_ASK=12 truncation (`jev_typed.py:52`) means P4 rankings carry a
   deterministic tail — every ranking metric inherits it; keep reporting
   `interactive_first_rate` alongside top1/tau as the tie-breaker signal.
5. Small-n significance: 3 seeds minimum, 5 target. If CIs overlap on the
   headline metric, the honest output is "not yet separable", not a winner.
6. qwen4 as a "policy" is a different *class* (generative, chat-completions);
   it stays a reference row so the "typed beats generative" claim
   (NORTH-STAR.md:39) stays honest.
