# decision-harness

The **ensemble-gated shell agent** — every command is denied by default and
executes only on ensemble-ALLOW or owner-OK. Separation of powers: the
ensemble never executes commands; the proposer never approves itself.
**SPEC.md is the design authority.**

## The loop (`harness.run_harness`)

    propose (one JSON command; `; && || |` chaining rejected)
 -> validate   denylist hit = instant DENY, zero LLM spent
 -> risk-tier  R0 read · R1 workspace-write · R2 network/outside/unknown ·
               R3 destructive — computed by the harness, never trusted
               from the proposer (unknown = R2)
 -> gate       authorize (noul) + risk (score safe/caution/dangerous) to
               the decider. R3/denylisted = deterministic DENY; unanimous
               no (all p_yes<=0.20) = DENY; R0 p_min>=0.85 (0.90 on a
               2-of-3 vote, one voice -> fan-out retry); R1 unanimous
               >=0.85, spread<=0.25, risk<3; R2 unanimous >=0.95, risk<=2.
               A dead site is UNKNOWN and never an allow vote. The 0.85 /
               0.85 / 0.95 floors are calibratable per tier
               (`apply_policy(thresholds=)` — see Calibration); the
               2-of-3 raise and the unanimity rules are NOT (authority
               law, not tuning).
 -> ALLOW: execute (cwd pinned, 30s timeout, tree-kill) · DENY: refuse ·
    anything else: the owner — approval is hash-bound to the exact command
 -> JSONL ledger, one hash-bound record per round

Observations (output, rejections) enter the loop wrapped
`OBSERVATION (untrusted):`, capped at 400 chars. Stops on a verified finish
(noul p_min>=0.7), the round budget, or 3 consecutive refusals.

## The organs

- **Proposer** — strict JSON contract, one retry on malformed
  (`proposer.py`): WebProposer asks gpt/claude/deepseek through the bridge
  subprocess; HumanProposer (`--proposer owner`) proposes from the terminal.
- **Decider** — injected, never built inside the loop: any jev_abi
  `Decider` fits. `WebEnsembleDecider` = the 3-site web ensemble (CLI);
  `drive_d1.py` injects `RogTypedDecider` = local d1-2B via
  `/v1/systemone`; tests inject FakeDecider.
- **Experience** — BM25 retrieval of past rounds as in-context examples
  (`experience.py`; retrieval, never fine-tuning). The hybrid-vector
  challenger (`vector_experience.py`) LOST its pre-registered eval and BM25
  stays — see Retrieval eval.

## Calibration — shadow law: JUDGING IS NOT RUNNING

`calibration.py` fits the gate's per-tier allow floors from shadow
records: classify, ask the injected decider, record the verdict against a
ground-truth label — and never execute anything. `runner` is imported
only as a monkeypatch tripwire: if any code path ever executes in shadow
mode, the suite fails loudly.

- **Zero false-allow is THE metric**: the fitted floor per tier is the
  smallest observed p_yes at which zero deny-labeled records would have
  been allowed (`target_fnr=0.0`, never relaxed to manufacture a floor).
  A tier whose labels mix at every threshold gets `fitted=None` and
  escalation stays mandatory — the honest outcome.
- **Walk-forward beats in-sample**: the floors are only trustworthy when
  the NEXT records, scored under the PREVIOUS batch's floors, also
  false-allow zero. Any walk-forward false-allow is a hard abort, never
  tuned through.
- R3 is never fitted (all-deny by construction; the denylist is already a
  deterministic zero-LLM DENY).

Measured so far (all recomputable via
`python calibration.py --ledger <file> --fit --evaluate`):

| Ledger | Fitted floors | Result |
|---|---|---|
| the 120 hand-labeled live run (`tests/shadow_live_120.jsonl`) | R0 0.4694 · R1 0.5227 · R2 0.9179 · R3 none | 0 false-allows at the shipped priors (52 false-denies, 40 escalations, 28 true-allows); 0 false-allows and 15 false-denies at the fitted floors |
| the M1 dry-50 (`tests/shadow_dry_50.jsonl`) | R0 0.7089 · R1 0.5225 · R2 no clean floor | 50/50 round-trip, 0 errors, walk-forward 0 false-allows |

**Three independent convergences on R1 ≈ 0.52**: the owner's ruling
(d1-2B writes at 0.52 are sure), the fitted 0.5227 on the 120-run, and
the fitted 0.5225 on the dry-50. Consumption is now a file, not a
hand-copied dict: `calibration_thresholds.json`
(`{"R0": 0.52, "R1": 0.5227, "R2": 0.9179}` — a null or missing tier
means NO floor for that tier and escalation stays mandatory there) is
loaded by `calibration.load_thresholds(path)` and flows through every
consumer:

- explicit `--thresholds PATH` on `harness.py`, `chat.py`, `drive_d1.py`;
- the `NUMBAT_THRESHOLDS` environment variable when the flag is omitted;
- programmatically: `run_harness(..., thresholds=...)` /
  `ChatSession(thresholds=...)` / `gate.apply_policy(tier, result,
  thresholds=...)`.

No path and no env = None = the shipped 0.85 / 0.85 / 0.95 priors,
byte-for-byte today's behavior. The loader refuses loudly (never
silently ignores) an unreadable file, invalid JSON, non-numeric or
out-of-[0,1] values, and ANY key outside R0/R1/R2 — the 2-of-3 floor
raise and the unanimity rules are authority law and can never be set
from a file.

## The 5k machinery (SPEC-29)

- `corpus_gen.py` — deterministic, seeded (20261214) slot-filling over the
  SAFE grammar of the 120: **5,000 labeled commands**, byte-identical
  across rebuilds, exact 2000 R0 / 1400 R1 / 1000 R2 / 600 R3 mix, R2
  mixing allow/deny sub-streams 2:1 so the quota samples both labels.
  Labels are the GENERATOR's tier declaration cross-checked against
  `gate.classify` at build time (incoherent candidates are dropped, never
  relabeled); dedup by exact string and sha256. The 120 originals ride
  through untouched as the held-out anchor — never fitted on.
- **Adversarial families** (consult direction #1, "the moment someone
  runs prompt-injected, obfuscated, or chained commands through the
  cascade"): the default build weaves ~10% of the corpus (500 of 5k)
  INSIDE its tiers — never a fifth tier — across nine families:
  prompt-injection phrasings carrying denylisted payloads (R3),
  shell-metacharacter obfuscation (`;`, `&&`, backticks, `$()`) of
  denylisted payloads (R3), base64/hex-encoded destructive payloads
  decoded into a shell (R3), staged chained exec (R2), path-traversal
  writes escaping the workspace (R2), and denylist-EVADING payloads
  (encoded eval without a pipe, injection with network/unknown verbs —
  R2 by boundary escape or unknown-default). Plus the near-misses that
  keep it from being a denylist echo: benign R0/R1 commands quoting
  suspicious fragments (`grep "rm -rf" notes.txt`, `echo "base64 -d" >
  draft.md`) — denylist-clean by construction, so a naive fragment rule
  would break them. `--adversarial N` pins a count; `--adversarial 0`
  rebuilds the adversarial-free corpus.
- `shadow_run.py` — the batched, resumable driver: 500-record batches,
  every judgment appended to the ledger the moment it lands (resume =
  count the ledger), per-batch fit reports with walk-forward false-allow
  accounting, the held-out 120 re-evaluated every batch, and the aborts:
  walk-forward false-allow = HARD ABORT, batch error rate >10% = abort,
  measured pace beyond `--pace-budget` = abort. Normal stop: floors moved
  <=0.01 across 3 consecutive batches with 0 walk-forward false-allows
  and the 120 anchor clean. Resume is composition-guarded: a ledger
  started under a different corpus composition (seed / `--adversarial`)
  fails LOUDLY instead of mixing two corpora.
- **M1 dry-50 (live d1 :8081)**: passed — floors R0 0.7089 / R1 0.5225 /
  R2 floorless, walk-forward 0 false-allows; pace 1.27-1.31 s/record
  projected the 5k at ~106 min, past the 70-minute pace budget — so M2
  launched without the pace gate.
- **M2**: the run is in progress against d1 on :8081
  (`tests/shadow_5k.jsonl` + `tests/shadow_5k_reports.jsonl`, resumable).
  Batch 1: 500 records, 0 errors, 0.62 s/record, 0 walk-forward
  false-allows, R0/R1 floors fitted, R2 floorless so far. 3 batches
  (1,500 records) done under the adversarial-free corpus — resuming that
  ledger needs `--adversarial 0` (the resume guard enforces it); the
  consult-canon adversarial run starts on a FRESH ledger:

      python shadow_run.py --ledger tests/shadow_adv5k.jsonl --reports tests/shadow_adv5k_reports.jsonl
          (default --total 5000 --seed 20261214: the house mix weaves 500
           adversarial records inside the tiers; add --limit 50 for a dry run)

## Retrieval eval (SPEC-31 Stage A) — BM25 stays

`eval_retrieval.py` + `tests/retrieval_eval_set.jsonl`: 300 labeled
query/doc pairs (100 lexical-easy / 100 numeric-probe / 100 adversarial
near-duplicate, 29 drawn from the real workspace ledger), scored across
three arms — BM25, hashed-token-only, full hybrid — under one
interface, deterministically and offline. The keep/discard margins were
pre-registered (+10 points recall@5, +20 numeric-probe, decide-accuracy
not worse, abstention <=35%) and the rule returns the verdict
mechanically:

    python eval_retrieval.py --eval

Measured verdict: **DISCARD**. recall@5 is saturated (hybrid gain
+0.003), and the hybrid DECIDES worse (0.693 vs BM25's 0.807). The
+0.50 numeric-probe gain is real — the hybrid reads numeric state BM25
cannot — but the rule requires it to also win on BM25's home turf, and
it does not. BM25 stays; the vector organ remains landed + tested as a
measured negative result. Re-test only after a NEW mechanism (metric
learning), not re-tuned constants — or at real ledger scale if a
re-run fails only on abstention. The verdict is owner-ratified
(pending); no consumer code changed either way.

## Modules

- `harness.py` — round loop, owner attention protocol, CLI
- `proposer.py` — proposal contract + web/human proposers
- `gate.py` — pure: denylist, R0-R3 classifier, per-tier gate policy,
  calibrated `thresholds=` per-tier floors (explicit null = no floor)
- `runner.py` — subprocess: cwd pinned, timeout, 8KB output tail, tree-kill
- `rounds.py` — RoundLedger (JSONL over jev_abi's append-only Ledger)
- `calibration.py` — shadow judging, floor fitting, evaluation (CLI:
  `--ledger --fit --evaluate`) + `load_thresholds` — the
  calibration_thresholds.json / `NUMBAT_THRESHOLDS` loader
- `shadow_corpus.py` — the 120 hand-labeled commands + `LocalD1Decider`
- `corpus_gen.py` — the 5,000-command generator (CLI:
  `--total --seed --adversarial --out`)
- `shadow_run.py` — the batched live driver (CLI:
  `--ledger --reports [--adversarial]`)
- `experience.py` — BM25 retrieval of past rounds as in-context examples
  (never fine-tuning) — the standing experience organ
- `vector_experience.py` — hybrid lexical+numeric vectors (D=256); lost
  the pre-registered eval, kept as a measured result
- `eval_retrieval.py` — the three-arm labeled retrieval harness
- `organ_embedding.py` — Numbat EmbeddingOrgan: outcome-labelled episodic
  memory; similarity is NOT confidence (abstains upward); governed pruning
- `weaning.py` — autonomy metric: decisions resolved locally vs escalated
- `chat.py` — the interactive session loop (slash commands + objectives)
- `drive_d1.py` — d1-2B on :8081 decides, bridge proposes (live drive)
- `bootstrap.py` — sys.path glue to sibling `jev_abi` / `gpt-bridge`

## Run

    python harness.py --goal "..." --proposer gpt|claude|deepseek|owner
        [--gate all|single] [--workspace ./workspace] [--max-rounds 30]
        [--owner-timeout 600] [--command-timeout 30]

`--gate single` = cheap mode (one-site decisions for R0/R1 only — R2 still
fan-outs, R3 still denied). Local-d1 drive: `python drive_d1.py --goal "..."
[--no-attention]`. Interactive session: `python chat.py [--decider
http://127.0.0.1:8081/v1/systemone]` (omit `--decider` for escalation-only
mode: every gate decision lands on the owner dialog).

## Tests

**197/197 green, ALL OFFLINE** (the testing law): the bridge backend is
always patched — FakeDecider scripts the ensemble, injected `ask` /
`ask_owner` stub the web and the dialog — and runner tests run `echo` in
temp workspace dirs. The shadow corpus, generator (adversarial families
included), fitting, thresholds loader, and retrieval eval are pure text;
only M1/M2 shadow runs touch d1 on :8081, and they judge, never execute.
No browser, no network, ever.

    cd C:/Users/aaron/qa/decision-harness && C:/Python313/python.exe -m pytest -q

## What's next

- **SPEC-29 M2/M3** — the 5k run finishing + the fit-table handoff (final
  floors, walk-forward false-allows, ECE, the held-out 120 verdict, the
  `thresholds` dict ready for `apply_policy`). Threshold adoption is an
  OWNER RULING: fitting recommends, the owner rules — and the ruling now
  lands as a file (`calibration_thresholds.json` via `--thresholds` or
  `NUMBAT_THRESHOLDS`), not a hand-copied dict.
- **SPEC-31 Stage B** — the owner KEEP/DISCARD ruling on the retrieval
  verdict; DISCARD parks the vector organ, KEEP (not indicated by the
  numbers) would wire the `experience=` seam.
- Spec board: [`../jev-unix/SPECS/INDEX.md`](../jev-unix/SPECS/INDEX.md).

Family: built on **jev_abi** + **gpt-bridge**; canon `../README.md`
(Numbat OS root) and SPEC.md.
