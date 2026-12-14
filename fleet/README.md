# fleet — the Numbat OS fleet subsystem

*The OS managing its own host: observe the services, decide on the fix,
heal only on authority, remember it. As of SPEC-36 M0-M4 the organs are
ONE declared system — registry, loop, ledger — and `watchdog.py` is
citizen one of that loop, not the whole system.*

`watchdog.py` runs **observe → decide → heal** under its own policy,
deliberately stricter than any gate ALLOW:

1. **observe** — `observe.py` `fleet_snapshot`: pure-read rows (HTTP GET
   on each health URL, TCP fallback, a host row with C: free disk).
2. **decide** — a down service with a registered op (`match_op`) gets two
   typed questions; `llama_decider.py` chat-wraps the organ (qwen35-4b on
   Lappy's llama-swap, think OFF) into a jev_abi DecisionResult.
3. **gate** — `watchdog_policy`: EXECUTE at p_yes ≥ 0.90 AND risk ≤ 2 ·
   SKIP_UNCERTAIN 0.70–0.90 → owner escalation · SKIP_UNSAFE (dangerous
   risk, missing answer, low confidence). Fails closed on None.
4. **heal** — precise-PID restart: `netstat -ano` finds the PID LISTENING
   on the op's own port, `taskkill /F /PID` exactly that one, then the
   declared `start_cmd` detached — never an image-name kill (d1 and
   green-chicken are the SAME llama-server.exe; an /IM kill would take
   down both siblings). Health polled until it answers, else
   verify-failed.
5. **remember** — every action lands in the hash-chained ledger
   (gate_mode `watchdog`): healed | escalate-skipped | verify-failed
   (healthy rows too, when `log_changes_only=False`).

`run_watchdog`'s semantics are UNCHANGED by the subsystem work — it is
wrapped, not rewritten, and stays the live regression baseline.

## The subsystem (SPEC-36)

**Registry — deny-by-default (`fleet_registry.py`).** ops.py declares the
fleet's ACTIONS; the registry declares its ORGANS — every sensor, decider,
actuator, escalation path and executor declared once (name, kind, host,
transport, health probe, risk tier, escalation path, capacity). The
registry IS the allowlist: `get_organ` refuses any undeclared name,
`register` refuses a duplicate name and refuses ANY R3 entry outright — a
destructive organ can never exist here to be executed later. Eight organs
are seeded from exactly what runs today: observe-rog (sensor, R0) ·
d1-rog and llama-lappy (deciders, R0 — deciding never mutates) ·
restart_d1_rog / restart_green_chicken_rog / cleanup_tmp_gym (actuators,
R1) · telegram-owner (escalation) · minion-c-lappy (executor, R2 —
cross-machine SSH). Zero I/O at import: `make` callables are stored,
never called; `instantiate(name)` is the only caller. `HOST_CAPACITY`
carries the honest capacity table (Rog CPU-only, Lappy 6GB GPU + queue
law, Ryan idle, Pi offline) — declarations only, placement decisions not
built.

**Loop — seven steps (`fleet_loop.py`).** One cycle:
observe → propose → decide → authorize → act → verify → record — the same
order run_watchdog already runs, mapped onto its code paths unchanged
(match_op parity and the UNTRUSTED-wrapped, consequence-framed questions
are reused verbatim; parity is test-enforced). `decider=None` is pure
observation; a raising organ fails closed to SKIP_UNSAFE. **The ledger is
a REQUIRED parameter** — `ledger=None` raises before any organ runs
(VISION-7 failure table: "Ledger unavailable → stop unaudited side
effects"), unlike run_watchdog's tolerated None. Only the deterministic
"rule" proposer is registered; anything else is a refusal.

**Ledger — one chain, two row shapes (`fleet_ledger.py`).** Same
jev_abi hash-chained append-only Ledger as everything else, no new chain
format: summary rows (the watchdog decision vocabulary, gate_mode
`fleet`) plus one EVENT row per loop step that did anything. Six event
kinds, deny-by-default (`log_event` refuses anything else):
registry-change · probe · decision · escalate · act · verify.
`replay(path)` re-verifies the chain and rebuilds the run summary FROM
EVENTS — reproducing healed / skip / verify-failed counts EXACTLY (proven
on mid-cycle kills); counts come from events, never summary rows, so the
two cannot double-count. A ONE-BYTE mutation of any record breaks that
record's hash: verification flips False and replay raises — replay never
reports over a journal it cannot prove. Fail-closed on a missing or
malformed journal. Journals stay per-host (VISION-7): no cross-machine
chain; only gate_mode `fleet` rows are read, watchdog/gate rows sharing
the file are ignored.

**Tier rule (`watchdog.tier_rule`, beside the policy).** The deny-by-
default vocabulary mapped onto authority; it can only make things
STRICTER, never promote a skip into an execution:

| Tier | Meaning | Authority |
|---|---|---|
| R0 | observe — read-only | runs, no approval |
| R1 | mutation on the declaring host | auto-runs only under the floors (p_yes ≥ 0.90 AND risk ≤ 2) |
| R2 | cross-machine effect | NEVER auto-runs — owner approval through a registered escalation organ in the same cycle, else skip |
| R3 | destructive | UNREGISTRABLE — the registry refuses, and the rule still fails closed on it |

## Ops registry — deny-by-default (`ops.py`)

Only **restart_d1_rog** (kill the :8081 listener + relaunch d1-2B,
verify /health within 90s), **restart_green_chicken_rog** (R1, :8082) and
**cleanup_tmp_gym** (rmtree Temp/gym_typed*, judged by a clean exit) exist
— all three tier **R1** (SPEC-36 migration: a Rog-local restart is the
same class as the local temp cleanup; the old R2 label now means
cross-machine effect and never auto-runs — the re-tier is a tightening,
and the organ's risk score stays the second brake). The registry IS the
allowlist — `get_op` refuses anything else. Nothing destructive is
declared, so nothing destructive is executable (test-enforced: every
declared string is denylist-clean; no R3 op exists).

## Declared organs

- **telegram** (`telegram_organ.py`) — the pocket organ: Bot API over
  plain HTTPS, stdlib only, inline ✅ APPROVE / ❌ DENY buttons, silence
  denies. Registered as the telegram-owner escalation organ (fail-closed
  inherited, not reimplemented).
- **minion-c** (`minion_organ.py`) — the execution organ wrapping Lappy's
  /opt/minion-c: one task, one process, hard timeout, read-only
  capability preamble; exit codes and stdout are OBSERVATIONS, `verified`
  stays False by construction. Registered as minion-c-lappy (executor,
  R2, cross-machine).
- **llama-lappy** (`llama_decider.py`) — qwen35-4b on Lappy's llama-swap
  chat-wrapped into a jev_abi DecisionResult, think OFF. Registered as a
  decider (R0), alongside d1-rog (the sibling `drive_d1.RogTypedDecider`).

## Escalation

`escalation=` **dialog** (Windows MessageBox, the harness attention
protocol) · **telegram** (`telegram_organ.py`: the pocket organ — exact
command + verdicts + Approve/Deny buttons; silence denies) · **none**
(auto-deny, never asked). Attention off always skips. Every path fails
closed: deny, silence, or any failure = no execution.

## Run it

The watchdog (citizen one; ledger optional here, escalation strings):

```python
import sys; sys.path[:0] = ["C:/Users/aaron/qa/fleet", "C:/Users/aaron/qa/decision-harness"]
from watchdog import run_watchdog
from llama_decider import LlamaDecider

SERVICES = {"d1": {"health_url": "http://127.0.0.1:8081/health", "port": 8081},
            "green-chicken": {"health_url": "http://127.0.0.1:8082/health", "port": 8082}}
summary = run_watchdog(SERVICES, cycles=4, decider=LlamaDecider(),
                       ledger="rounds.jsonl", attention=True, escalation="telegram")
```

The subsystem loop (ledger REQUIRED, escalation is an organ instance):

```python
from fleet_loop import run
from fleet_registry import instantiate

summary = run(SERVICES, ledger="fleet_journal.jsonl", decider=LlamaDecider(),
              escalation=instantiate("telegram-owner"), cycles=4, attention=True)
```

`decider=None` is pure observation: the p_yes=0 path, nothing executes.

## Tests — 114/114, fully offline

`test_fleet.py` (watchdog + observe, 27) · `test_fleet_registry.py` ·
`test_fleet_loop.py` · `test_fleet_ledger.py` · `test_minion_organ.py` —
every seam is injected: probes, deciders, verifiers, netstat text,
telegram poster, minion runner. No network, no browser, no real kill (the
testing law holds here too), and replay's tamper/tolerance behaviour is
tested on real journals.

    cd C:/Users/aaron/qa/fleet && C:/Python313/python.exe -m pytest -q

## The live evidence

d1 was killed by hand (PID 32476) and the watchdog healed it back,
verified on /health, with qwen35 saying yes at 0.95 — after the framing
fix. A bare "should we restart?" got a no: a 4B organ reasons about the
disruption; given the consequence ("the service is DOWN; restarting
would restore service") it judges the fix. **Framing is part of the
gate's duty** (law 3).

## The owner-present approval (SPEC-36 M4)

The offline tests prove the telegram organ fail-closed with an injected
poster; the ONE live single-button approval is deliberately an
owner-present action — one message, one tap, owner at the phone:

    cd C:/Users/aaron/qa/fleet && C:/Python313/python.exe telegram_organ.py "restart_d1_rog (test ask)" --timeout 600

One Telegram message with the command and ✅ APPROVE / ❌ DENY buttons.
Tapping APPROVE prints `APPROVED` (exit 0); silence, DENY, or any
transport failure prints `DENIED/timed out` — fail closed, always.

**Config law**: the token/chat come from real env first
(`NUMBAT_TG_TOKEN` / `NUMBAT_TG_CHAT`) or a `~/.env` line
(`TELEGRAM_BOT_TOKEN=` / `TELEGRAM_CHAT_ID=`), loaded WITHOUT overriding
real env vars — and nothing token-shaped ever enters the repo or the
registry file.

## What's next

- **M5 (owner-gated)** — a second host joins: one sensor or executor
  organ on Lappy or Ryan over SSH, declared cross-machine and journaled
  R2 with owner approval (any NEW SSH key is an owner action). Turning
  the watchdog from on-demand into a resident scheduled loop on Rog is
  likewise owner-gated — not built until the owner says.
- **SPEC-38 integration** — the watchdog submits protocol traffic to the
  numbat-protocol agent server (an unhealthy organ becomes `task.offer`
  to a healing agent; outcomes land on its inbox instead of poll-return;
  its own decision vocabulary stays in its own ledger).
- Spec board: [`../jev-unix/SPECS/INDEX.md`](../jev-unix/SPECS/INDEX.md).

Root canon: [`../README.md`](../README.md).
