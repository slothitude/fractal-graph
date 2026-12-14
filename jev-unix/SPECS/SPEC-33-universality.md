# SPEC-33: Five-Environment Universality Test — One Organ, Five Bodies

*Written 2026-12-15. Spec only — nothing built. Grounded in the qa tree as
it exists on disk today (every path below was listed/read while writing) and
in VISION-6-JEVOS.md §8 + NORTH-STAR.md, which name the five environments
and the universality claim this spec turns into a test.*

## 1. Goal

Prove the Numbat/jev wrapper is environment-universal: ONE decision organ —
same typed envelope, same endpoint, ZERO per-environment training — drives
FIVE different environments through thin adapters, and every decision lands
in the same hash-bound ledger shape. Per VISION-6-JEVOS.md:61: measure
"whether the same decision engine and Ledger coordinate the entire operation
without domain-specific harnesses". If an environment needs its own prompt
engineering, its own thresholds, or its own trained model, universality
failed and the report says so.

## 2. Current state (verified 2026-12-15)

**The organ contract exists and is tested** — `qa/jev_abi/` (15 tests):

- Closed question types `TYPES = ("noul", "choice", "score")`
  (`qa/jev_abi/types.py:7`); `validate_questions` (`types.py:14`) enforces
  >=2 named unique criteria for choice, 2–10 ordered levels for score.
- `Decider` protocol: `decide(state, questions, timeout_s) -> DecisionResult`
  (`qa/jev_abi/decider.py:15-19`); `FakeDecider` for offline tests;
  `WebEnsembleDecider` (`web.py`) adapts the gpt-bridge three-site ensemble.
- `compute_agreement` → `unanimous` / `split` / `unknown` per question;
  single site answers with verdict `unknown` by design — gate on
  `p_min`/`p_max`, not the verdict (`qa/jev_abi/README.md`).
- Append-only hash-chained ledger, `record_hash = sha256` over the record
  minus the hash field (`qa/jev_abi/ledger.py`); `verify()` re-reads the file.
- NUMBAT is the TRAINING-FREE law: "No training: the prompt contract,
  tolerant parsing, normalization, agreement verdicts and hashed ledger do
  the conversion" (`qa/jev_abi/README.md`).

**The five environments, canon names vs what exists on disk today:**

| # | Canon env (VISION-6-JEVOS.md:53-59) | Capabilities named | Exists today at | Status |
|---|---|---|---|---|
| E1 | Virtual computer | CPU, memory, storage, tasks | `qa/jev-unix/jev_os_gym/` (gym + `jev_typed.py` d1 driver; question shape `jev_typed.py:214-219`) | EXISTS, live-proven — Milestone 1: d1-2B drove it, 100/100 × 4 seeds, p95 21–31 (NORTH-STAR.md:38). 42 tests green |
| E2 | Software environment | Git, compiler, tests, agents | `qa/jev-unix/minion-c/minion.c` (C11 coding-agent loop, tool calls behind approval gates, headless) — plus the two kernels that already gate real shell work: `qa/decision-harness/` (Python) and `qa/numbat-os/` (C, `selftest.sh` = 46 offline checks) | EXISTS as harnesses; no single organ currently drives a real git/compiler task end-to-end through one adapter |
| E3 | Local AI environment | d1, Qwen, GLM, vision, OCR | `qa/decision-harness/` (`drive_d1.py`, `gate.py`, `calibration.py`, `weaning.py`, `organ_embedding.py`, `vector_experience.py`; 131 tests) + `qa/fleet/` (`llama_decider.py`, `watchdog.py`, `minion_organ.py`, `telegram_organ.py`; 28 tests) | EXISTS — the watchdog already judges through a framed organ and heals (NORTH-STAR.md:85-87) |
| E4 | External environment | APIs and remote services | `qa/gpt-bridge/` (`system_one.py` typed web deciders, `api_server.py`, `mcp_server.py`; 137 tests) + `qa/numbat-protocol/` (`protocol.py`, `ledger_bridge.py`; 14 tests) | EXISTS — external APIs are consumed AS decision organs today; not yet consumed as an environment an organ acts UPON |
| E5 | Simulated physical world | Sensors, motors, equipment | closest existing: `qa/numbat-godot/` (Godot demo world `demo/demo.tscn`, seam server `server.py` on 127.0.0.1:8123, `gate_stub.py` canned verdicts, headless `verify_suite.gd`; 0 pytest tests — verified via the headless suite) | **DOES NOT EXIST as a decision environment.** Spec'd as M4 below |

**Honest accounting: four of five exist.** E5 is the missing one; the spec
below builds the smallest fixture that makes the claim testable.

**Where the other two candidates from the family tree sit** (both real, both
NOT counted as environments): `qa/numbat-os/` is the C port of the KERNEL —
it is the implementation-independence proof ("identical contract in Python
and C", NORTH-STAR.md:42) and serves here as E2's second-language harness.
The Telegram organ is the operator surface, and canon forbids counting it as
a decider: "Telegram is the authority organ's transport, never an organ
itself" (`qa/jev-unix/TDLIB-DESIGN.md` verdict section).

## 3. Design

**The loop every environment must complete (identical shape, already proven
twice — `qa/numbat-os/README.md` main.c round loop and the gym's tick loop):**

```
snapshot -> state string + typed questions (closed enums)
         -> ONE organ (jev_abi Decider) -> DecisionResult
         -> adapter maps top pick to the env action, gated (deny-by-default)
         -> env executes -> outcome observed
         -> outcome appended to the ledger (never edits history)
```

**Components (all NEW code lives in `qa/jev-unix/universality/`; every
existing project is READ-ONLY reuse, driven only via import/HTTP/subprocess
— the `experiment_aliasing_fix.py:29-31` precedent):**

- `battery.py` — the shared decision battery runner: takes an adapter, runs
  the same question-template battery (N noul + N choice + N score per
  snapshot), records DecisionResult + action + outcome per decision.
- `adapter protocol` — five small objects, one per environment:
  `snapshot() -> str` (state budget respected: the live d1 server rejects
  >512-token batches; gym law `FEATURE_STATE_MAX_CHARS`, `jev_typed.py:63`),
  `questions() -> dict` (closed enums from the snapshot only),
  `apply(answer) -> action` (deny on abstain/low-confidence/disagreement),
  `outcome() -> dict` (what actually happened), `ledger_path`.
- `organ.py` — the ONE organ under test: d1-2B via `/v1/systemone` wrapped
  in a `jev_abi.Decider`. A second configuration (WebEnsembleDecider) may be
  run as a comparison column, never as the claim.
- `report.py` — the universality table (§3.1).

**§3.1 The universality table (the deliverable):**

```
env  questions  noul/choice/score  answered  escalated  denied  wall_s  adapter_LOC  training_runs
E1   ...        ...                ...       ...        ...     ...     ...          0
E2   ...        ...                ...       ...        ...     ...     ...          0
E3   ...        ...                ...       ...        ...     ...     ...          0
E4   ...        ...                ...       ...        ...     ...     ...          0
E5   ...        ...                ...       ...        ...     ...     ...          0
```

Plus one ledger-verify line per env: `verify() == True`.

**Universality metric (hard definitions):**

1. ONE organ binary/endpoint serves all five rows — same `Decider`
   instance, same question-shape code path, no env branches in `organ.py`.
2. ZERO per-env training runs — the `training_runs` column is 0 for every
   env; the organ answers from its fixed contract (NUMBAT law).
3. Adapter budget: each adapter <= 300 lines and contains NO thresholds of
   its own beyond the shared gate policy; any env-specific constant found in
   an adapter is a review failure.
4. Same gate policy file everywhere: allow floor / deny ceiling / R-tier
   rules as in the kernels (`qa/numbat-os/README.md` gate.c row: allow
   floor 0.85, deny at p <= 0.20, R2 never allowed by a single organ).
5. Every refusal, escalation, and outcome is ledgered; a failed organ call
   is an error field, never an exception (`jev_abi` `SiteAnswers.error`).

**Per-environment fixture design (same battery, per-env adapters):**

- **E1 gym** — the existing snapshot/question shapes
  (`jev_typed.py:197-232`); battery = one 100-task episode, choice questions
  per non-empty domain, outcome = `episode_summary`.
- **E2 software** — a real but tiny task (e.g. run the project's test suite,
  read the failure, choose the next command) proposed as typed questions;
  execution goes through the existing gate/runner paths (decision-harness
  Python or numbat-os C) so the deny-by-default law is enforced by code that
  already exists. Outcome = command exit + test result.
- **E3 local AI** — the organ decides WHICH local model/capability handles a
  job (d1 vs qwen vs heuristic fallback; the router decision, VISION-5) and
  whether a sick organ gets healed or stopped (the watchdog decision, already
  live in `qa/fleet/watchdog.py`). Outcome = the capability's real reply.
- **E4 external** — the organ decides whether to spend an external call
  (which web site to consult, retry or give up — the consult-budget
  decision), then the outcome is the real reply latency/quality. This makes
  external APIs the ENVIRONMENT while the gpt-bridge machinery stays
  read-only.
- **E5 physical world (to build)** — smallest Godot fixture inside
  `qa/jev-unix/universality/env5_godot/`: the demo world already has a
  scene with movable objects (`qa/numbat-godot/demo/demo.tscn`); the fixture
  exposes a tick loop where the organ must decide, per tick, which of N
  objects moves next and at what speed tier (choice + score), and whether an
  obstacle trigger is safe to ignore (noul). Driven headless via the seam
  pattern (`server.py` loopback bus, `gate_stub.py` replaced by the real
  organ). Outcome = post-tick world state digest.

**Laws honored:** closed enums (`validate_questions`); no-training;
fail-closed (silence/low-confidence = deny + escalate, never guess);
hash-bound append-only ledger everywhere; the proposer never approves itself
and the ensemble never executes (NORTH-STAR law 7); hash-bound human
approval only where the env can act destructively (E2).

## 4. Milestones

- **M0 — battery + organ shell.** `battery.py` + `organ.py` +
  FakeDecider-driven offline test of the full loop on a synthetic adapter.
  *Gate:* battery test green offline (no network); jev_abi 15 tests still
  green.
- **M1 — E1 + E3 adapters.** Two environments, same battery, live d1.
  *Gate:* table rows for E1/E3 real; both ledgers verify; zero training
  runs; adapter LOC within budget.
- **M2 — E2 software adapter.** One real gated command cycle (run tests ->
  read output -> next command) through the existing kernel gate.
  *Gate:* the executed command, its gate verdict, and its outcome are in
  one ledger; a deny path demonstrated (bad proposal refused with zero
  execution).
- **M3 — E4 external adapter.** Consult-budget decisions over the real
  three-site bridge. *Gate:* spend/no-spend + which-site choices ledgered
  with real outcomes; a forced site-outage run fails closed.
- **M4 — E5 Godot fixture (the missing fifth).** Build `env5_godot/` inside
  the jev-unix project; headless Godot drives the tick loop; the organ
  answers through the same battery. *Gate:* headless suite green twice in a
  row (the Godot gate law), battery row real, zero training.
- **M5 — the universality report.** §3.1 table + per-env ledger verifies +
  the one-line claim with evidence. *Gate:* owner accepts; README.md
  research-environments section updated to cite it.

## 5. Owner gates

1. Live d1-2B time on Lappy :8180 for M1–M4 runs (shared queued endpoint).
2. E4 spends real external consults through the gpt-bridge logged-in
   sessions (Chrome windows open on Rog; per-consult cost).
3. E2 executes real shell commands — even gated, the owner picks the
   workspace the software env operates on (a scratch repo; never another
   project — boundary law).
4. E5 needs Godot headless runs on Rog (Godot 4.x already installed from
   the numbat-godot work) and creates a new folder under `qa/jev-unix/` —
   owner hand-over of that path.
5. A live Telegram leg is OUT of scope (needs a bot token); the Telegram
   organ stays the escalation surface only, so no new credentials are
   required by this spec. If the owner later wants TG-in-the-loop, that is a
   new gate.
6. No new hardware required. No writes to any existing project folder.

## 6. Acceptance criteria

1. Five rows in the §3.1 table, each produced by a real run of the same
   battery against the same organ endpoint — no simulated rows.
2. `training_runs == 0` for all five; adapter LOC each <= 300; no
   env-specific thresholds outside the shared policy file.
3. All five ledgers pass `verify()`; every escalation and denial has a
   ledger line; at least one escalation and one denial demonstrated per env
   (injected fault is acceptable and labeled).
4. Each env answered all three question types (noul + choice + score) —
   the typed envelope is exercised fully, not just choice.
5. The report states the claim exactly: "one organ, five environments, zero
   per-environment training" — and if any row needed env-specific tuning,
   the row is marked FAILED, not omitted.
6. E1's numbers must not regress the existing Milestone 1 evidence: the gym
   suite (42) and the flagship records stay intact.

## 7. Risks + open questions

1. **E5 is a build, not a test** — the fifth environment is the one new
   artifact. If the owner wants a cheaper fifth, the alternative is a pure
   Python "conveyor/warehouse" discrete-event world (same shape as the gym
   but with physical failure modes); the Godot fixture is preferred because
   VISION-8's Control Deck already exists and the demo world is real.
2. **Question templates can smuggle env intelligence.** If an adapter's
   template encodes the answer, the test proves nothing. Mitigation:
   templates carry only state-derived strings from a fixed vocabulary;
   review checklist item in M0; the organ side must have zero env
   conditionals.
3. **d1's 512-token batch cap** bounds state strings and candidate counts
   (gym law, `jev_typed.py:46-63`); E2/E4 states must be summarised by the
   adapter, and summarisation rules are part of the fixture, not the organ.
4. **score-type limit** is 2–10 levels (`jev_abi/types.py:27`) — E5 speed
   tiers and E4 retry budgets must be designed inside that range.
5. **Nondeterminism of E4** (web sites change) — outcomes are recorded as
   observed; agreement verdicts may be `unknown`; the gate keys on
   `p_min`/`p_max` per the jev_abi README, so verdict ambiguity is handled
   by policy, not by special cases.
6. **One organ vs the ensemble.** The universality claim uses the single
   d1-2B organ. The web ensemble is a valid second organ (it is what NUMBAT
   wraps), but running it as the claim invites "which organ?" ambiguity.
   Comparison columns only.
7. **Scope of "environment"** — E3 and E4 are both model-adjacent. The
   distinction that keeps them honest: E3's decisions are about local
   capabilities (routing/healing), E4's are about spending external
   resources. If the owner prefers canon-purer environments (e.g. a vessel
   or microgrid sim per NORTH-STAR.md:166-181), those replace E4/E5 without
   changing the contract.
