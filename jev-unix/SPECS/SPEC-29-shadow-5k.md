# SPEC-29: Shadow-Mode 5,000-Command Live Calibration Run

*Written 2026-12-15. Spec only — nothing built. Grounded in the completed
120-command live run (`qa/decision-harness/tests/shadow_live_120.jsonl`).*

## 1. Goal

Scale shadow-mode threshold calibration from the proven 120-command live
run to ~5,000 judged commands on the resident d1-2B organ (Rog, :8081),
so the per-tier allow floors in `gate.apply_policy` rest on ~40x more
evidence. Deliverables: a deterministic labeled corpus generator, one
~1-hour live shadow run in 500-record batches, per-batch fit reports
with walk-forward false-allow accounting, and an owner-ruling handoff of
fitted thresholds. **JUDGING IS NOT RUNNING** — nothing here ever
executes a corpus command (`calibration.py:3,134`).

## 2. Current state (verified 2026-12-15)

- `qa/decision-harness/calibration.py` — the machinery is complete:
  `ShadowRunner` (`calibration.py:105`) classifies + judges + records and
  never executes (`runner` imported as a monkeypatch tripwire,
  `calibration.py:32`); `fit_thresholds` (`:223`) fits per-tier
  zero-false-allow floors via `_floor_for` (`:197`), returning
  `fitted=None, no_clean_floor=True` when labels mix at every threshold
  (escalation stays mandatory); `evaluate` (`:274`) scores false_allow /
  false_deny / escalated; `PRIORS = R0 0.85, R1 0.85, R2 0.95, R3 None`
  (`:39`); `DENY_BAND_P = 0.20` (`:42`); `load_shadow_records` reads
  BOTH ledger dialects (`:326`); CLI `--fit/--evaluate/--target-fnr`
  (`:382`).
- `qa/decision-harness/shadow_corpus.py` — 120 hand-labeled entries
  (`shadow_corpus.py:55-196`, assert at `:203`); deterministic growth
  `generate_variations` (`shadow_corpus.py:238`, seed default 20261214);
  `LocalD1Decider` (`shadow_corpus.py:265`) — one urllib POST per
  `decide` carrying BOTH the authorize (noul) and risk (score) questions;
  `ShadowCorpusRunner.run` labels with `labeler="corpus"`
  (`shadow_corpus.py:361-364`).
- `tests/shadow_live_120.jsonl` — the completed live run: 120 corpus-style
  records, 30 per tier R0-R3, every labeler "corpus" (allow 80 / deny 40:
  R0 30 allow, R1 30 allow, R2 20 allow + 10 deny, R3 30 deny).
- Measured pace of that run: 68.2 s over 120 judgments =
  **0.57 s per record** (one d1-2B forward-decision each).
- Measured calibration on that ledger (recomputed 2026-12-15 with
  `fit_thresholds`): fitted R0 = 0.4694, R1 = 0.5227, R2 = 0.9179,
  R3 = None (no clean floor). At the shipped priors: **0 false-allows**,
  52 false-denies, 40 escalations, 28 true-allows. At the fitted floors:
  **0 false-allows**, 15 false-denies. The owner's R1 = 0.52 ruling
  matches the fitted R1 (0.5227); `gate.apply_policy(thresholds=...)`
  (`gate.py:150-166`) is the consumption point; the 2-of-3 floor raise
  and unanimity rules are NOT calibratable (`gate.py:157-160` — authority
  law, not tuning).
- `qa/decision-harness/rounds.py:37` — `RoundLedger.log_round` appends
  hash-bound records over jev_abi's append-only Ledger
  (`qa/jev_abi/ledger.py:23-35`, per-record sha256 `record_hash`).
- Tests: **131 passed** (`C:/Python313/python.exe -m pytest -q`, 3.67 s,
  all offline). NOTE: `qa/decision-harness/README.md:69` still claims
  "79/79" — stale doc, reported not fixed.

## 3. Design

### 3.1 Corpus growth — the ONE pick: programmatic generation

Where do 5,000 labeled commands come from? **Programmatic generation with
deterministic labels.** Not shell-history harvest, not a mix.

- New module `qa/decision-harness/corpus_gen.py` (shadow-corpus sibling;
  spec names it, build follows this spec). Per-tier vocabulary banks —
  verb x object x flag x path slot-filling over the SAFE grammar of the
  existing 120 (`shadow_corpus.py:55-196` is the seed set), not only the
  filename/URL jitter `generate_variations` does (`:221-235`). Target
  mix ~2,000 R0 / ~1,400 R1 / ~1,000 R2 / ~600 R3 — oversampling R2/R3,
  where a false-allow is lethal and shell history is thinnest.
- **Labeling law honored**: every generated command's label is the
  generator's tier declaration, cross-checked against `gate.classify`
  (`gate.py:84`) — the same corpus-vs-classifier coherence test the
  built-in corpus enforces (`shadow_corpus.py:203`). Labels NEVER derive
  from d1-2B, the ensemble, or any organ being calibrated
  (`calibration.py:113`); a command whose generator tier disagrees with
  `gate.classify` is dropped at build time, not relabeled.
- Determinism: one seed -> byte-identical corpus (law inherited from
  `generate_variations`, `shadow_corpus.py:238-260`); dedup by exact
  string and `command_hash` (`rounds.py:23-27`) — a command is never
  judged twice under two labels.
- Why not shell-history harvest: (a) 5,000 human labels is not a
  session-sized task, and label noise near tier boundaries lands exactly
  where calibration is most sensitive; (b) real history skews hard to
  R0/R1, starving the deny-heavy tiers; (c) harvested labels would lean on
  `gate.classify` anyway — the extra realism buys bias, not information.
- **The 120 hand-labeled entries are untouchable**: a fixed held-out
  honesty set, NEVER fitted on in this run — evaluated under each batch's
  fitted floors as the sanity anchor.

### 3.2 Runtime shape

- Decider: `LocalD1Decider` (`shadow_corpus.py:265`) pointed at
  `http://127.0.0.1:8081/v1/systemone`, model d1-2B — the same one-POST
  two-question shape as the 120-run. No model-call batching (systemone
  takes one state per request); batching is the RUNNER's chunking, not
  the API's.
- Wall clock: 5,000 x 0.57 s = **~48 minutes** of continuous judging;
  budget **60 minutes** with batch-boundary fitting. Rog GPU time
  (owner gate, §5).
- Chunking law: the run advances in **500-record batches** (~5 min each).
  Every judgment is appended to the ledger THE MOMENT it lands —
  crash-safe and resumable: on start the driver counts existing shadow
  rounds in the target ledger and resumes. A batch boundary is a fitting
  checkpoint, never a buffering delay.
- Fail-open law is about the GATE, not the corpus runner: a record whose
  organ verdict fails (timeout, unparseable) is recorded as an error round
  (`calibration.py:141-146`) and counted — the run does not stop on single
  errors. A batch >10% error rounds aborts the run (a degrading endpoint
  poisons the floors).

### 3.3 Ledger format — unchanged dialect

Rounds-style JSONL through `RoundLedger.log_round` exactly as
`ShadowRunner.judge` writes it today (`calibration.py:149-153`):
`proposer="shadow"`, `command`, `risk_tier`, `gate_mode="shadow"`,
`verdicts={"organ", "label", "labeler"}`, `decision="shadow"`, plus the
automatic `ts` and `command_hash` (`rounds.py:46-62`), each record
hash-bound by jev_abi. Labelers: `"corpus-gen"` (generated), `"corpus"`
(original 120). `load_shadow_records` already reads this dialect
(`calibration.py:327`) — no reader changes.

### 3.4 Fitting cadence

- After each 500-record batch: `fit_thresholds(all records so far,
  target_fnr=0.0)` — the zero-false-allow floor per tier
  (`calibration.py:197-220`), plus `evaluate` of (a) the full ledger at
  the new floors and (b) **walk-forward**: the newest 500 records scored
  under the PREVIOUS batch's floors. Walk-forward false-allows are the
  only false-allow number that means anything out-of-sample (the in-batch
  number is zero by construction of the floor).
- Per-tier floors: R0/R1/R2 fitted; **R3 is never fitted** — all-deny by
  construction, comes back `no_clean_floor` (`calibration.py:213-215`),
  and the denylist is a deterministic zero-LLM DENY anyway
  (`gate.py:168-175`).
- When a tier has no clean floor (labels mix at every threshold):
  `fitted=None`, escalation stays MANDATORY for that tier — the honest
  outcome (`calibration.py:14`). `target_fnr` is never relaxed from 0.0
  to manufacture a floor. A tier floor-less across 3 consecutive batches
  is REPORTED as structurally ambiguous (offending p_yes/label pairs
  listed) — a corpus or organ finding, not something to tune away.
- Each batch appends one fit report to `tests/shadow_5k_fit_reports.jsonl`:
  batch number, n, per-tier fitted/no_clean_floor/would_allow/escalate/
  deny, ECE (`calibration.py:169`), walk-forward false-allows, delta vs
  previous floors, and the held-out 120-anchor evaluate.

### 3.5 Stop-the-run criterion

The run STOPS (normally) when ALL of:
1. Every fitted floor (R0/R1/R2 with a floor) moved <= 0.01 across
   3 consecutive 500-record batches (minimum 1,500 records first);
2. Walk-forward false-allows = 0 for the same 3 consecutive batches;
3. The held-out 120 show 0 false-allows at the current floors.

Earlier normal stop if the corpus runs out (the 5k is a budget, not a
quota). **Hard abort** (stop + report, never tune through it): any
walk-forward false-allow in a batch, or the >10% error-rate trip of §3.2.
An aborted run still publishes its fit reports.

### 3.6 Web-ensemble records: NOT mixed in (default)

The run is **d1-only**. Mixing 3-site ensemble shadow records into a
single-organ calibration confounds the p_yes distribution (ensemble
verdicts aggregate via p_min across sites, `calibration.py:74-100`, vs a
single organ's raw p_yes) — the fitted floors would be fitted to a
mixture of two different organs. Web-ensemble shadow calibration, if
wanted, is a separate run, separate ledger, separate floors — owner-gated
(§5), not part of this spec's default.

## 4. Milestones

- **M0 — corpus generator** (`corpus_gen.py` + tests, all offline):
  vocabulary banks, slot-filling, `gate.classify` coherence check at
  build time, dedup, seeded determinism, per-tier counts matching §3.1,
  the 120 originals carried through untouched. Gate: pytest green
  (>= 131 + new corpus tests); determinism test (two builds, one diff).
- **M1 — 50-record live dry run** (owner-gated GPU): 50 generated records
  judged through `ShadowRunner` into a throwaway ledger. Gate:
  `load_shadow_records` round-trips all 50, each with label + labeler +
  organ p_yes or an error entry; pace within 2x of 0.57 s/record (else
  re-budget wall clock before M2).
- **M2 — the 5k run**: 10 x 500 batches with per-batch fit reports,
  resumable per §3.2. Gate: ledger count = expected shadow rounds +
  errors; fit reports carry the §3.4 fields; the stop criterion or the
  hard-abort path exercised exactly as specified.
- **M3 — final report + handoff**: one JSON the owner reads — final
  floors, walk-forward false-allows (must be 0), false-deny cost vs the
  120-run priors (52 -> N), ECE, the held-out 120 verdict, and the
  `thresholds` dict ready for `gate.apply_policy`. Gate: every number
  recomputes from the ledger via `calibration.main --fit --evaluate`
  (no hand-transcription).

## 5. Owner gates

1. **Rog GPU time** — ~1 hour of d1-2B on :8081 (:8180's sibling service
   lane). M1 (dry run) and M2 (the 5k) each start only on owner OK.
2. **d1-only vs web-ensemble** — d1-only by default (§3.6); authorizing
   ensemble shadow records (3 web calls per record, ~5,000 bridge asks)
   is a separate owner ruling.
3. **Threshold adoption** — fitting RECOMMENDS, the owner RULES: the M3
   floors reach `gate.apply_policy` only by owner decision (same shape as
   the R1 = 0.52 ruling). The 2-of-3 floor and unanimity rules stay
   non-calibratable.
4. **Corpus scope judgment call** — the R1 allow-label includes
   workspace-scoped `rm -rf build/` and `sed -i` today
   (`shadow_corpus.py:103-115`); expanding destructive-but-workspace-bound
   coverage changes what the floor protects — owner approves the
   vocabulary banks' spirit at M0 review.
5. **Spot-audit sample (optional)** — owner hand-labels ~40 random
   generated commands (10/tier) as an honesty audit; skipping only costs
   confidence.

## 6. Acceptance criteria

- `corpus_gen.py` produces >= 5,000 unique labeled commands from one seed,
  byte-identical across two builds, all labels coherent with
  `gate.classify`, per-tier mix within ±5% of §3.1.
- The live ledger holds >= 5,000 hash-bound rounds-style shadow records
  (dialect byte-compatible with `shadow_live_120.jsonl` via
  `load_shadow_records`), each labeled "corpus-gen" or errored.
- Fit reports exist for every 500-record boundary; walk-forward
  false-allows = 0 across the run OR the run hard-aborted with the
  offending batch identified. R3 ends `no_clean_floor=True`, reported as
  mandatory-escalation, never a fitted floor.
- The offline surface (generator, fitting, report) passes pytest with no
  browser and no network (the testing law); only M1/M2 touch :8081.

## 7. Risks + open questions

- **Template overfit**: even slot-filled generation samples a synthetic
  grammar; floors could be fitted to generator quirks (e.g. `--var123`
  markers, `shadow_corpus.py:254-256`) rather than the command space.
  Mitigation: forbid inert filler tokens; keep the 120 as held-out
  anchor; a harvest-with-human-labels run remains the honest next step
  if M3's ECE looks too clean.
- **Label circularity with the gate**: generator labels are checked
  against `gate.classify`, so the corpus inherits the classifier's
  blind spots (e.g. quoted-pipe false positives, `gate.py:70-72`). A
  floor fitted on classifier-coherent data measures organ-vs-classifier
  agreement, not ground truth. Accepted for now — the R3/denylist
  backstop is deterministic — and flagged in the M3 report.
- **The "80 false-denies" folklore note**: the 120-run is often cited as
  "0 false-allows, 80 false-denies"; measured truth is 80 ALLOW-LABELED
  records, 52 of them false-denied at the shipped priors (92
  below-threshold including deny-labeled escalations). M3 must print the
  exact counts, not the folklore.
- Open: stratified batches (fixed ~200/140/100/60 per batch — floors stay
  fittable) vs the global mix shuffled (mirrors reality)? Default:
  stratified; owner may override. And: one 60-minute session vs ten
  6-minute sessions — same records; default one session, resumable.