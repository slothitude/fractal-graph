# SPEC — Decision Agent Harness

**Date**: 2026-12-13 · **Status**: approved design, pre-implementation
**Inspiration**: JevAgentHarness (arXiv:2610.21412) — control-sharing between
decision models and LLMs, confidence-gated delegation. Three-way design
consult: ChatGPT, Claude, DeepSeek (convergent takes, 2026-12-13).

## Purpose

An agent loop where every shell command is **denied by default** and executes
only when the three-site web decision ensemble authorizes it — or the owner
does. Separation of powers: *the ensemble never executes commands; the
proposer never approves itself.*

## Components (all in `qa\decision-harness\`, imports `../gpt-bridge`)

| File | Role |
|---|---|
| `harness.py` | CLI + round loop |
| `proposer.py` | web/human proposers, strict JSON contract |
| `gate.py` | static denylist, risk classifier, gate policy (pure) |
| `runner.py` | command execution: cwd pinned, timeout, output cap |
| `rounds.py` | Round-record ledger (wraps jev_abi.Ledger; renamed from ledger.py 12-13 to kill the bare-name collision with jev_abi/ledger.py) |

## Round flow

1. **Validate** (deterministic, zero LLM): JSON schema; denylist hit → DENY
   instantly; shell chaining (`; && || |` at top level) → rejected proposal.
2. **Risk tier** computed by the harness, never trusted from the proposer:
   - **R3 destructive** — known-destructive patterns (`format`, `mkfs`, `dd`,
     `reg add HKLM`, `Remove-Item -Recurse` on paths outside workspace, …)
   - **R2 network/outside** — `curl wget ssh scp git push pip install npm
     install sudo`, any write outside the workspace
   - **R1 workspace-write** — writes inside the workspace (`> >> tee mv cp rm
     mkdir touch sed -i git init/commit`)
   - **R0 read-only** — `ls cat grep find dir pwd git status/log/diff`
   - Unknown patterns default to **R2** (escalation-heavy).
3. **Propose** — `--proposer gpt|claude|deepseek|owner`. Contract (strict;
   one retry on malformed, then escalate to owner-as-proposer):

   ```json
   {"command": "one shell command, no chaining",
    "rationale": "<=200 chars",
    "expected_effect": "<=200 chars",
    "risk_hint": "low|med|high",
    "finish": false,
    "summary": "required when finish=true"}
   ```

4. **Gate** (`--gate all|single`; both ask the ensemble the same typed
   questions: authorize = noul, risk = score[safe, caution, dangerous]).
   `--gate all` (default) = per-tier policy below. `--gate single` = cheap
   mode: single-site decisions for R0/R1 only — R2 still requires the full
   fan-out and R3 still goes to the human.
   - Aggregation: **min P(yes)** across responding sites; spread = max−min;
     a failed/timed-out site is *unknown* — **unknown is never an allow
     vote**; with only 2 of 3 sites, both must be ≥ 0.90.
   - **R0**: single-site, allow if ≥ 0.85, else re-decide with full fan-out.
   - **R1**: fan-out — unanimous yes, min ≥ 0.85, spread ≤ 0.25, risk median
     < 3.
   - **R2**: fan-out — unanimous yes, min ≥ 0.95, risk median ≤ 2.
   - **R3**: destructive/denylisted patterns are deterministic DENY — the
     ensemble is never consulted and no owner click can authorize them
     (final-review F-1 ruling, 2026-12-14: the ensemble may never authorize
     a destructive command). R3-by-shape without a denylist hit lands in
     R1/R2 policy and may still escalate.
   - **DENY** without human: unanimous no (every site p_yes ≤ 0.20) — deny
     reason is fed back to the proposer.
   - **Everything else → HUMAN**: music + MessageBox showing command and
     verdicts (owner attention protocol); OK = execute, Cancel = deny,
     10 minutes of silence = deny. Human approval is **hash-bound to the
     exact command string**.
   - Thresholds are starting values — fitted later from the ledger.
5. **Execute**: `subprocess.run(cmd, shell=True, cwd=workspace)`, 30s timeout
   (120s hard max), 8KB output cap, process tree killed on timeout.
6. **Ledger**: append one JSONL record per round:
   `{ts, round, proposer, command, command_hash, risk_tier, gate_mode,
   verdicts, decision, exit_code, output_tail, duration_ms}` where decision
   ∈ allow | deny | escalate-allowed | escalate-denied | refused | error.
7. **Stop**: proposer `finish=true` (verified by one fan-out noul "has the
   goal been achieved?"; a split/no feeds back "don't finish" once), 30-round
   budget (`--max-rounds`), or 3 consecutive gate refusals (ensemble DENY or
   human-denial — both count).

## CLI

    .venv\Scripts\python.exe harness.py --goal "..." --proposer gpt
        [--gate all] [--workspace ./workspace] [--max-rounds 30]
        [--owner-timeout 600] [--command-timeout 30]

## Failure modes we design against (from the consult)

Prompt injection through observations (wrapped as untrusted data) · shell
injection via chaining (rejected) · approval fatigue (denylist + learned
allow-rules in M2) · correlated site biases (spread + min-aggregation) ·
stale observations between approval and execution (hash-binding) · silent
unknowns from site failures (never allow votes) · background processes
surviving timeout (process-tree kill).

## M2 stubs (ledger is designed for them from day 1)

Shadow-mode threshold fitting (Brier scores, false-approvals,
unnecessary-escalations) · learned allow-rules from human approvals ·
workspace snapshot/rollback before R1+ · counterfactual verifier.

## Testing law

Pure pytest only; every test patches the bridge backend — **the suite can
never open a browser**. Runner tests use trivial commands (`echo`) in temp
workspace dirs.
