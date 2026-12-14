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
               A dead site is UNKNOWN and never an allow vote.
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

## Escalation (fail closed — silence denies)

Windows dialog (VLC alarm + MessageBox; OK=run, Cancel/timeout=deny) ·
Telegram pocket organ (`../fleet/telegram_organ.py`, same contract) ·
headless auto-deny (`attention=False` on `run_harness`; no CLI flag yet).

## Modules

- `harness.py` — round loop, owner attention protocol, CLI
- `proposer.py` — proposal contract + web/human proposers
- `gate.py` — pure: denylist, R0-R3 classifier, per-tier gate policy
- `runner.py` — subprocess: cwd pinned, timeout, 8KB output tail, tree-kill
- `rounds.py` — RoundLedger (JSONL over jev_abi's append-only Ledger)
- `experience.py` — BM25 retrieval of past rounds as in-context examples (never fine-tuning)
- `organ_embedding.py` — Numbat EmbeddingOrgan: outcome-labelled episodic memory; similarity is NOT confidence (abstains upward); governed pruning
- `weaning.py` — autonomy metric: decisions resolved locally vs escalated
- `bootstrap.py` — sys.path glue to sibling `jev_abi` / `gpt-bridge`

## Run

    python harness.py --goal "..." --proposer gpt|claude|deepseek|owner
        [--gate all|single] [--workspace ./workspace] [--max-rounds 30]
        [--owner-timeout 600] [--command-timeout 30]

`--gate single` = cheap mode (one-site decisions for R0/R1 only — R2 still
fan-outs, R3 still denied). Local-d1 drive: `python drive_d1.py --goal "..."`.

## Tests

**79/79 green, ALL OFFLINE** (the testing law): the bridge backend is
always patched — FakeDecider scripts the ensemble, injected `ask` /
`ask_owner` stub the web and the dialog — and runner tests run `echo` in
temp workspace dirs. No browser, no network, ever.

    cd C:/Users/aaron/qa/decision-harness && ../gpt-bridge/.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider

## Status

SPEC implemented through the final review's fix rounds (denylist
instant-DENY, chaining/substitution rejection, 2-of-3 >=0.90 floor,
word-boundary R0 anchoring, timeout clamp, audited error rounds).
Deferred: the `--no-attention` CLI flag (a one-liner — `attention=False`
already exists on `run_harness`).

Family: built on **jev_abi** + **gpt-bridge**; canon `../README.md`
(Numbat OS root) and SPEC.md.
