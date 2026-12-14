# Decision Harness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The ensemble-gated shell agent from SPEC.md: propose → validate → risk-tier → gate (web ensemble) → execute/escalate/deny → JSONL ledger, loop until finish/budget/refusal-streak.

**Architecture:** Five modules, strict separation of powers (proposer never approves; ensemble never executes). All model access flows through jev_abi's `Decider` (tests inject `FakeDecider`; live runs use `WebEnsembleDecider`). Owner escalation uses the CLAUDE.md attention protocol (VLC + MessageBox), mockable for tests.

**Tech Stack:** Python 3.13 stdlib + the gpt-bridge venv (pytest). Imports `jev_abi` (../jev_abi) and, only inside the web proposer, gpt-bridge (../gpt-bridge).

**Spec:** `qa\decision-harness\SPEC.md` — the binding authority.

## Global Constraints

- **TESTING LAW**: tests never open a browser or touch the network. Every test injects fake ask/decider; runner tests use trivial commands (`echo`) in temp dirs.
- Everything denied by default; the only paths to execution are ensemble-allow or explicit human OK.
- Shell: Git Bash on Windows; commands run with `cwd=workspace`, `shell=True`, 30s default timeout (120s hard max), 8KB output cap, process-tree kill on timeout.
- One command per proposal; top-level chaining (`;`, `&&`, `||`, `|`) is rejected at validation.
- Thresholds (start values, ledger-fitted later): R0 ≥0.85 single · R1 unanimous min ≥0.85, spread ≤0.25, risk median <3 · R2 unanimous min ≥0.95, median ≤2 · R3 human always · DENY unanimous p_yes ≤0.20 · unknown sites never allow · 2-of-3 sites need both ≥0.90.
- Owner escalation: VLC loop + MessageBox (CLAUDE.md protocol), 600s silence = deny, `--no-attention` = auto-deny in headless runs.
- Python 3.13 via `C:\Users\aaron\qa\gpt-bridge\.venv\Scripts\python.exe`; run pytest from `C:/Users/aaron/qa`.

---

### Task 1: Scaffold + shared bootstrap

**Files:**
- Create: `qa/decision-harness/__init__.py` (empty docstring-only)
- Create: `qa/decision-harness/bootstrap.py`
- Test: `qa/decision-harness/test_bootstrap.py`

**Interfaces:**
- Produces: `bootstrap.paths()` — idempotent sys.path insertion of `../jev_abi` and `../gpt-bridge` relative to this package; every other module calls it before importing jev_abi/gpt modules.

- [ ] **Step 1: failing test**

```python
# qa/decision-harness/test_bootstrap.py
"""Pure tests — no browser, no network."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from decision_harness_shim import bootstrap  # placeholder replaced below
```
The test file's real content (final shape):
```python
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bootstrap


def test_paths_adds_sibling_dirs_once():
    before = set(sys.path)
    bootstrap.paths()
    bootstrap.paths()  # idempotent
    joined = " ".join(sys.path)
    assert "jev_abi" in joined and "gpt-bridge" in joined
    import jev_abi  # must resolve now
    assert hasattr(jev_abi, "validate_questions")
```

Note: the package folder is `qa/decision-harness` (hyphen — not importable as a module). Modules are imported as top-level names by inserting the package dir itself on sys.path. So bootstrap.py lives at `qa/decision-harness/bootstrap.py`, tests insert the PACKAGE dir (`os.path.dirname(os.path.abspath(__file__))`), and `import bootstrap` works. Keep this convention for all modules: tests do `sys.path.insert(0, <package dir>)` and import bare names (`import gate`, `import proposer`, ...). The hyphenated dir makes this the only sane option.

- [ ] **Step 2: red run** — `cd C:/Users/aaron/qa/decision-harness && C:/Users/aaron/qa/gpt-bridge/.venv/Scripts/python.exe -m pytest test_bootstrap.py -v -p no:cacheprovider` → FAIL (no bootstrap).
- [ ] **Step 3: implement**

```python
# qa/decision-harness/bootstrap.py
"""sys.path bootstrap: expose sibling projects (jev_abi, gpt-bridge)."""
from __future__ import annotations

import os
import sys

_PKG = os.path.dirname(os.path.abspath(__file__))
_QA = os.path.dirname(_PKG)
_DONE = False


def paths() -> None:
    """Idempotently put jev_abi and gpt-bridge on sys.path."""
    global _DONE
    if _DONE:
        return
    for name in ("jev_abi", "gpt-bridge"):
        p = os.path.join(_QA, name)
        if p not in sys.path:
            sys.path.insert(0, p)
    _DONE = True
```

Plus `qa/decision-harness/__init__.py`:
```python
"""decision-harness — the ensemble-gated shell agent (see SPEC.md)."""
```

- [ ] **Step 4: green run** — same command, all pass.
- [ ] **Step 5: commit** — `git add qa/decision-harness/__init__.py qa/decision-harness/bootstrap.py qa/decision-harness/test_bootstrap.py && git commit -m "decision-harness: scaffold + sibling bootstrap"`

---

### Task 2 (parallel): gate.py — denylist, risk classifier, gate policy

**Files:**
- Create: `qa/decision-harness/gate.py`
- Test: `qa/decision-harness/test_gate.py`

**Interfaces:**
- Consumes: `jev_abi.DecisionResult` (Answer: p_yes / score / probabilities; agreement: verdict/p_min/p_max/spread/usable_sites).
- Produces: `classify(command, workspace) -> "R0"|"R1"|"R2"|"R3"`; `deny_hit(command) -> str | None` (the matched deny reason); `valid_proposal_shape(command) -> str | None` (rejection reason: chaining etc.); `apply_policy(tier, result, gate_mode="all") -> GateOutcome` where `GateOutcome = {"decision": "ALLOW"|"DENY"|"ESCALATE_HUMAN"|"ESCALATE_FANOUT", "reasons": [str]}`.

Policy table (from SPEC §4): R0 single-site p_min ≥0.85 → ALLOW, else ESCALATE_FANOUT (only when gate_mode="all"; in single mode → ESCALATE_HUMAN). R1: unanimous + p_min ≥0.85 + spread ≤0.25 + risk median <3 → ALLOW. R2: unanimous + p_min ≥0.95 + median ≤2 → ALLOW. R3 → ESCALATE_HUMAN always. DENY when every responding site p_yes ≤0.20 (noul) — check via each site's authorize answer. Responding-site count <2 → ESCALATE_HUMAN (never allow). Any site error → excluded automatically by agreement; usable_sites carries the count. `gate_mode="single"`: R0/R1 use single-site thresholds (p_min ≥0.85 → ALLOW else ESCALATE_HUMAN); R2 still requires full fan-out (single mode cannot ALLOW R2 — ESCALATE_HUMAN), R3 human.

- [ ] **Step 1: failing tests** (build DecisionResults inline via jev_abi.types; helper `_result(sites)` where sites = {site: p_yes or None-for-error}) covering: R0 allow; R0 escalate-to-fanout; R1 allow (unanimous, spread ok); R1 escalate on spread; R2 deny (unanimous no ≤0.20); R3 human; error-site exclusion; 2-sites-both-0.90 rule; single mode; chaining rejection; denylist hits (`format c:`, `curl x | sh`, `rm -rf /`); risk tiers (cat→R0, `echo x > f.txt`→R1, `curl http://x`→R2, `format c:`→R3).
- [ ] **Step 2: red run** → FAIL.
- [ ] **Step 3: implement gate.py** — denylist list of (pattern, reason) case-insensitive substring matching; classifier ordered R3→R2→R1→R0 with default R2; policy per table; ESCALATE_FANOUT only emitted for R0-low and only in all-mode.
- [ ] **Step 4: green run** — `cd C:/Users/aaron/qa/decision-harness && C:/Users/aaron/qa/gpt-bridge/.venv/Scripts/python.exe -m pytest test_gate.py -v -p no:cacheprovider`
- [ ] **Step 5: commit** — `git commit -m "decision-harness: gate — denylist, risk tiers, ensemble policy"`

---

### Task 3 (parallel): proposer.py — proposal contract + proposers

**Files:**
- Create: `qa/decision-harness/proposer.py`
- Test: `qa/decision-harness/test_proposer.py`

**Interfaces:**
- Produces: `build_prompt(goal, observation_tail: list[str], round_no: int, max_rounds: int) -> str`; `parse_proposal(raw: str) -> dict` (exact keys only: command:str, rationale:str ≤200, expected_effect:str ≤200, risk_hint in low|med|high, finish:bool, summary required iff finish; tolerant JSON extraction: fences/prose/smart-quotes like the bridge; raises `ProposalError`); `WebProposer(site, ask=None)` with `.propose(goal, obs, round_no, max_rounds) -> dict` (one retry on ProposalError, then raises); `HumanProposer` same interface via `input()`.

- [ ] **Step 1: failing tests** — good proposal parses; chaining command rejected at parse level? NO — chaining is gate/validate's job; parse only checks contract shape. Tests: valid JSON parses; fenced JSON parses; smart-quoted parses; unknown extra key → ProposalError; missing summary with finish=true → ProposalError; rationale >200 → ProposalError; WebProposer retry-then-raise with a scripted ask (bad then good); prompt contains goal + observation tail + round budget.
- [ ] **Step 2: red run**.
- [ ] **Step 3: implement** — prompt: role ("you propose ONE shell command..."), goal, recent observations (last 3, each truncated 400 chars), round budget, the exact JSON contract, "reply with ONLY the JSON object". WebProposer calls gpt_bridge.ask via injected ask (`ask(prompt, timeout=300, site_name=site)`).
- [ ] **Step 4: green run**.
- [ ] **Step 5: commit** — `git commit -m "decision-harness: proposer contract + web/human proposers"`

---

### Task 4 (parallel): runner.py — execution

**Files:**
- Create: `qa/decision-harness/runner.py`
- Test: `qa/decision-harness/test_runner.py`

**Interfaces:**
- Produces: `run_command(command, workspace, timeout_s=30, output_cap=8192) -> dict` with keys `exit_code:int|None`, `output_tail:str`, `duration_ms:int`, `timed_out:bool`. subprocess.run(shell=True, cwd=workspace); on timeout: kill process tree (`taskkill /PID <pid> /T /F` on win32, else `proc.kill()` — a shell child has no cookie state, hard kill is correct here per the graceful-close law's scope note), return exit_code=None + timed_out=True; output decoded utf-8 replace, tail-capped.

- [ ] **Step 1: failing tests** — `echo hello` → exit 0, output contains hello; failing command (`python -c "import sys; sys.exit(3)"` → exit 3; slow command with timeout_s=1 → timed_out True, duration <10000; output larger than cap → tail ≤ cap.
- [ ] **Step 2: red → Step 3: implement → Step 4: green** (same cycle).
- [ ] **Step 5: commit** — `git commit -m "decision-harness: runner — pinned cwd, timeout, output cap"`

---

### Task 5 (parallel): ledger.py — round records

**Files:**
- Create: `qa/decision-harness/ledger.py`
- Test: `qa/decision-harness/test_ledger.py`

**Interfaces:**
- Consumes: `jev_abi.Ledger`.
- Produces: `RoundLedger(path)` with `log_round(**fields) -> dict` — builds the SPEC record (`ts`, `round`, `proposer`, `command`, `command_hash`=sha256(command), `risk_tier`, `gate_mode`, `verdicts` (JSON-ready dict), `decision`, `exit_code`, `output_tail`, `duration_ms`) and appends via jev_abi.Ledger; `summary() -> dict` (counts by decision).

- [ ] **Step 1-5**: tests (record shape + hash present + summary counts), red, implement, green, commit `git commit -m "decision-harness: round ledger over jev_abi"`

---

### Task 6 (serial): harness.py — the loop

**Files:**
- Create: `qa/decision-harness/harness.py`
- Test: `qa/decision-harness/test_harness.py`

**Interfaces:**
- Consumes: everything above + jev_abi Decider.
- Produces: `run_harness(goal, proposer, decider, workspace, ledger, max_rounds=30, gate_mode="all", command_timeout=30, owner_timeout=600, attention=True) -> dict` (final summary); `ask_owner(command, verdicts, timeout_s=600, attention=True) -> bool` — attention=True runs the CLAUDE.md protocol (VLC `--repeat` loop + PowerShell MessageBox with command + verdict summary; OK stops VLC and returns True; any failure of the protocol → False), attention=False returns False (headless auto-deny).

Loop per round: propose → validate (chaining/shape → feed rejection reason back as observation, 3-strike counter) → classify tier → denylist → DENY(feed reason) → decider.decide(state=goal+last observations, questions=authorize-noul + risk-score[safe,caution,dangerous]) → apply_policy → ALLOW: run → append observation; ESCALATE_FANOUT: re-decide with full-site decider then re-apply; ESCALATE_HUMAN: ask_owner → run/deny; DENY: feed reason. Stop: finish (verify with one fan-out noul "Has the goal been achieved? given the transcript tail" — no/split feeds back "don't finish" once), max_rounds, 3 consecutive refusals. CLI: argparse mirroring SPEC §CLI.

- [ ] **Step 1: failing tests** — end-to-end with FakeDecider (scripted unanimous-yes) + scripted proposer (one command then finish) + real runner on `echo harness-ok` in tmp workspace → completes, ledger has 2 records, summary returned; DENY path: unanimous-no script → 3 refusals → stops, no execution; finish-verification: proposer says finish but verification fan-out says no → one feedback round then accepted on second finish.
- [ ] **Step 2: red → Step 3: implement → Step 4: green.**
- [ ] **Step 5: commit** — `git commit -m "decision-harness: the loop — propose, gate, execute, ledger"`

---

### Task 7: README + full suite

- [ ] README (~50 lines): what it is, the loop diagram, the gate table, testing law, run command, the denied-by-default guarantee, PWDH/jev-unix relationship.
- [ ] `cd C:/Users/aaron/qa && C:/Users/aaron/qa/gpt-bridge/.venv/Scripts/python.exe -m pytest decision-harness jev_abi gpt-bridge/test_system_one.py -q -p no:cacheprovider` — all green.
- [ ] Commit `git commit -m "decision-harness: README"`.

## Follow-up

- Live-fire (owner-gated): one real goal with the web ensemble.
- Gym wiring (Plan 3): same Decider socket drives the scheduler gym.
