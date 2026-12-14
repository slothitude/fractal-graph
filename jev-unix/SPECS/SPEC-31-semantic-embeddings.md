# SPEC-31: Semantic Embeddings Upgrade — Evaluate Honestly, Then Integrate or Discard

*Written 2026-12-15. Spec only — nothing built. Grounded in the landed
`vector_experience.py` and the (still-live, still-unwired) BM25
`experience.py`.*

## 1. Goal

Decide, with numbers, whether the hybrid lexical+numeric vector experience
organ (`vector_experience.py`) replaces the BM25 experience organ
(`experience.py`) — or is parked. Build the labeled retrieval harness
FIRST, run three arms (BM25 / hashed-token-only / hybrid) on the same
labeled set, apply a pre-set keep/discard margin, and only if the hybrid
wins wire it in behind a reversible flag. No sunk-cost upgrade: BM25
stays the experience organ unless the hybrid beats the §3.4 margin.

## 2. Current state (verified 2026-12-15)

- `qa/decision-harness/vector_experience.py` — LANDED, NOT integrated.
  `feature_vector` (`vector_experience.py:139`) builds a D=256
  L2-normalized hybrid: 128 hashed-token lexical dims (1+log(tf),
  sign-hashed) + 128 numeric dims where each key owns a 4-dim band
  (`NUM_BAND = 4`, `:43`) of golden-ratio-ladder CENTERED sinusoids,
  DC-free (`:75-110`); 0.5/0.5 section mix (`:46`);
  `VectorExperienceIndex.search/decide` (`:190, 221`);
  `confidence() = mean similarity x agreement x support` (`:256-281`) —
  SIMILARITY IS NOT CONFIDENCE, the spec law (`NUMBAT-ORGAN-SPEC.md`);
  `decide()` ABSTAINS (None) below `ABSTAIN_THRESHOLD = 0.55` (`:47,
  229-231`). 17 tests, all offline and deterministic.
- The documented spec deviation: the NUMBAT organ spec fixed no numeric
  encoding; the 4-dim golden-ratio bands are the measured cure for token
  aliasing (module docstring `:7-22`), already test-enforced: a one-digit
  flip (`slack=120` -> `slack=121`) leaves lexical-only cosine > 0.9 but
  hybrid cosine < 0.8 (`test_vector_experience.py:56-71`); the rejected
  [0,1]-shifted coding held unrelated same-key values at cosine 0.75-0.91
  (`vector_experience.py:19-22`).
- The measured weakness being cured: hashed-TOKEN vectors cannot read
  numeric state — the aliasing-fix experiment (2026-12-14) measured a
  one-digit flip inside a large shared text moving cosine by ~0.0005,
  because ~100 shared function tokens dominate the normalized vector
  (`vector_experience.py:8-10`; `test_vector_experience.py:3-6`). NOTE:
  the oft-quoted "~100 shared tokens pin >= 0.74" is NOT in the code —
  the recorded figures are lexical-only cosine > 0.9 for the digit-flip
  pair (`test_vector_experience.py:68`), the ~0.0005 delta above, and
  7.5% decision agreement at similarity >= 0.7 on aliased states
  (`qa/jev-unix/NORTH-STAR.md:45-48`). Cite the recorded numbers, not
  the folklore.
- `qa/decision-harness/experience.py` — the BM25 organ (Okapi k1=1.5,
  b=0.75; `experience.py:14-15`): `ExperienceIndex` (`:27`),
  `retrieve_experience` (`:81`), `format_examples` (`:102`) with the
  "EXPERIENCE (untrusted):" prefix law (`:107-119`). 7 tests, offline.
- **Integration finding (verified by grep across `qa/`)**: NEITHER organ
  is wired to anything. No module outside their own tests calls
  `retrieve_experience` / `format_examples` / `VectorExperienceIndex`;
  `run_harness` (`harness.py:144`) and `ChatSession` (`chat.py:141`) have
  no experience hook. So "BM25 is still the live experience organ" is
  imprecise: BM25 is landed and tested but UNWIRED — the consumer seam
  itself must be created, which is why this spec builds the evaluation
  harness before any swap.
- Suite: **131 passed** (offline, 3.67 s); experience 7, vector 17,
  organ_embedding 12 of them. Rounds-shaped records are a proven input
  shape for the vector organ (`test_vector_experience.py:273-319`:
  command + output_tail text, `{duration_ms, exit_code}` numeric,
  outcome label, end-to-end `decide()`).

## 3. Design

### 3.1 What "integrated" means — evaluation first, swap second

Two stages, strictly ordered:

- **Stage A (this spec's core): a labeled retrieval-quality harness**
  that scores BM25 vs hashed-token-only vs hybrid on the SAME set. No
  consumer changes in Stage A.
- **Stage B (conditional): the consumer swap** — only if Stage A passes
  the keep/discard rule (§3.4). The seam is defined now so Stage B is a
  flag flip: an `experience=` parameter (`"off"` default | `"bm25"` |
  `"vector"`) on the harness/chat call sites, the chosen organ rendering
  an in-context experience block through the SAME "EXPERIENCE
  (untrusted):" law (`experience.py:107`). The vector arm gets a
  `format_examples`-equivalent (`vector_format_examples`) emitting
  identical-prefixed lines — the downstream prompt contract stays
  byte-compatible, default BM25/off until the owner rules.

Numeric state for Stage B queries comes from the ledger record itself —
`duration_ms`, `exit_code` (`rounds.py:56-58`) — the rounds-shaped
integration already proven in tests. Records with no numeric fields run
lexical-only (a missing section is handled: `vector_experience.py:120-135`).

### 3.2 The labeled retrieval set (built as part of this spec)

New fixture `tests/retrieval_eval_set.jsonl` — committed, offline,
deterministic, each pair carrying provenance. ~300 query/doc pairs in
three strata so neither organ gets a rigged win:

1. **Lexical-easy (~100)**: queries whose shared vocabulary alone
   discriminates (e.g. `git push origin main` vs `rm -rf build cache`).
   BM25's home turf.
2. **Numeric-probe (~100)**: IDENTICAL command text, different numeric
   state, different recorded outcome — the teacher must be routed by the
   numbers (the `slack=-3` vs `slack=100` shape,
   `test_vector_experience.py:111-126`). BM25 is blind here BY
   CONSTRUCTION — this stratum measures exactly the documented failure.
3. **Adversarial near-duplicate (~100)**: digit flips, flag swaps,
   filename renumbering — drawn from SPEC-29's generator vocabulary AND
   from real `rounds.jsonl` ledger records (workspace ledger, not the
   synthetic corpus alone) so the set is not circular with the generator
   that will later feed SPEC-29's run.

Labels (the "right" retrieval doc, and the outcome field for
decide()-accuracy) come from the ledger/generator declaration — NEVER
from either organ under test. The 120-record `shadow_live_120.jsonl`
plus the workspace ledger serve as real, outcome-labeled doc stores.

### 3.3 Metrics

Computed offline by `tests/` (or a small `eval_retrieval.py` sibling —
build follows spec):

- **recall@1 / @3 / @5**: is the labeled-correct doc in the top-k
  (`experience.py:56` and `vector_experience.py:190` share the top-k
  shape, so the harness drives both through one interface).
- **numeric-probe accuracy**: on stratum 2, does the query's numeric
  state route to the correct-outcome doc at rank 1.
- **decide() accuracy + abstention rate**: end-to-end on outcome labels
  (`allow` / `deny` / realized decision field), BM25 scored by a thin
  adapter (top-k majority under the same confidence law — agreement x
  support, no similarity term — so both arms meet the same
  SIMILARITY-IS-NOT-CONFIDENCE discipline).
- Three arms, isolating the numeric half's contribution: BM25;
  hashed-token-only (hybrid with no numeric section); full hybrid.

### 3.4 The keep/discard rule (set BEFORE the run)

- **KEEP (integrate via Stage B)**: hybrid beats BM25 by >= +10 points
  recall@5 AND >= +20 points numeric-probe accuracy, AND hybrid's
  decide()-accuracy >= BM25's, AND abstention rate <= 35% on the labeled
  set. The abstention ceiling matters: a perfectly-accurate organ that
  abstains on everything starves the cascade (`NUMBAT-ORGAN-SPEC.md` —
  each rung abstains upward; `weaning.py` measures exactly this cost).
- **DISCARD (park, no sunk cost)**: any margin missed -> BM25 stays,
  the vector work is kept as landed code + measured negative result
  (the house pattern: NORTH-STAR's negative results are evidence), and
  Stage B does not happen. Re-test only after a NEW mechanism (e.g.
  metric learning per the corrected math program), not re-tuned constants.
- The margins themselves are a judgment call — owner gate (§5).

### 3.5 Laws honored

- **"EXPERIENCE (untrusted):"** on every rendered line
  (`experience.py:107`) — ledger output is observed data, never trusted
  input; the vector renderer inherits it verbatim.
- **Similarity is not confidence** — both arms judged under the
  confidence law; the hybrid's `decide()` already abstains upward
  (`vector_experience.py:229`), completing its cascade rung
  (embeddings -> d1-2B -> ensemble -> human).
- **The ledger never prunes** — the vector index is derived, rebuild-able
  from the ledger (records stored by reference, `:175-188`); no pruning
  in this spec at all.
- **Fail closed** — empty text + no numeric -> zero vector -> cosine 0
  -> abstain (zero-norm passthrough `vector_experience.py:113-117`,
  cosine-0-on-empty `vector_experience.py:156-157`, asserted at
  `test_vector_experience.py:52-53`); a missing organ -> flag
  default BM25/off, never a crash.
- **Closed enums** — the `experience=` parameter is a closed 3-value
  enum; unknown values fail loudly, not silently.
- **No browser / no network tests** — the entire harness, the eval set,
  and all three arms run in pytest offline; determinism test (same build
  -> same scores byte-for-byte, stable sha256 slotting, no RNG).

## 4. Milestones

- **M0 — labeled retrieval set**: `tests/retrieval_eval_set.jsonl` built
  and committed (300 pairs, 3 strata, provenance per pair, >= 25% of
  stratum 3 from the real ledger, not the generator). Gate: a test loads
  it and validates strata counts, provenance fields, and label
  independence (no label field ever produced by an organ under test).
- **M1 — the harness**: one runner, three arms, §3.3 metrics, JSON
  output per arm. Gate: pytest green; determinism test (two runs, one
  diff); BM25 demonstrably ~perfect on stratum 1 (harness sanity) and
  demonstrably blind on stratum 2 (the set measures the real weakness).
- **M2 — verdict report**: one page the owner reads — the §3.4 table,
  the keep/discard verdict, the exact numbers. Gate: numbers recompute
  from harness output; the verdict is the rule's output, not a narrative.
- **M3 — (only if KEEP) the consumer swap**: `experience=` enum +
  `vector_format_examples` + wiring at the harness/chat seam + tests.
  Gate: default behavior unchanged (off/bm25), flag-flip test both ways,
  full suite green, EXPERIENCE-prefix byte-compat test.

## 5. Owner gates

No credentials, GPU, or network needed — the whole spec is offline. The
gates are judgment calls:

1. **The keep/discard margins** (+10 recall@5, +20 numeric-probe, 35%
   abstention ceiling) — owner approves or moves them BEFORE M2 runs;
   moving them after seeing results is forbidden (pre-registration
   discipline, the house anti-data-mining rule).
2. **The verdict itself** — M2's report is read by the owner; KEEP
   authorizes M3, DISCARD parks the vector organ.
3. **The consumer seam** — if M3 runs: `run_harness` only, or
   `ChatSession` too (default proposal: harness first, chat later).
4. **Minor**: whether the eval set may include workspace-ledger records
   (real owner activity commands in a committed fixture; redaction list
   on request).

## 6. Acceptance criteria

- `tests/retrieval_eval_set.jsonl` exists: 300 pairs, strata 100/100/100,
  provenance on every pair, >= 25 real-ledger pairs, loads in a test.
- The three-arm harness runs offline and deterministically (identical
  output on re-run); reports recall@1/3/5, numeric-probe accuracy,
  decide()-accuracy, abstention rate per arm.
- The verdict is computed mechanically from the §3.4 rule and printed
  with the numbers that produced it.
- If KEEP: `experience=` enum exists with default `off`/`bm25`, both
  renderers emit the "EXPERIENCE (untrusted):" prefix, both code paths
  test-covered, suite >= 131 + new tests, all offline.
- If DISCARD: BM25 untouched as the experience organ; vector organ
  remains landed + tested + documented as a measured result; no consumer
  code changed.
- Either way: zero edits to `experience.py` semantics, zero new
  dependencies (pure stdlib both arms), no network in any test.

## 7. Risks + open questions

- **Set circularity**: if every labeled pair comes from SPEC-29's
  generator, the hybrid's numeric advantage is partially built in (the
  generator emits structured numeric keys). Mitigated by the real-ledger
  stratum-3 requirement (§3.2), and by stratum 1 existing at all — BM25
  must win there or the harness is broken.
- **Is the numeric-probe comparison fair?** BM25 has no numeric channel;
  a +20-point win there is guaranteed by architecture. That is the point
  — it quantifies the documented failure — but the RULE deliberately
  requires recall@5 to move too, so the hybrid must also win on BM25's
  home turf, not only where BM25 is blind.
- **Small-store regime**: recall@k over a few hundred docs is noisy and
  the support factor (`vector_experience.py:280`) caps confidence on thin
  stores — abstention here will look worse than on a grown ledger. The
  35% ceiling is set with that bias in mind; if M2 fails ONLY on
  abstention, the honest verdict is "retest at real ledger scale".
- **Hashed-token-only arm scope**: this spec tests the hybrid vs BM25;
  `organ_embedding.py`'s fuller EmbeddingOrgan (episodic memory, governed
  pruning) is NOT in scope — its integration is a separate spec if the
  substrate proves itself here.
- Open: score the ensemble-decider's p_yes as a retrieval signal (rank
  records the organ AGREED with higher)? Out of scope for M0-M2; the
  natural M4.
- Open: k for retrieval (BM25 default k=3, vector tests use k=5) — fix
  ONE k per metric row for all arms; report both, rule on k=5.
