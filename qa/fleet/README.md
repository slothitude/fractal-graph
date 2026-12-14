# fleet — the Numbat OS watchdog

*The OS managing its own host: observe the services, decide on the fix,
heal only on authority, remember it.*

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

## Ops registry — deny-by-default (`ops.py`)

Only **restart_d1_rog** (R2: kill the :8081 listener + relaunch d1-2B,
verify /health within 90s), **restart_green_chicken_rog** (R2, :8082) and
**cleanup_tmp_gym** (R1, rmtree Temp/gym_typed*) exist. The registry IS
the allowlist — `get_op` refuses anything else. Nothing destructive is
declared, so nothing destructive is executable (test-enforced: every
declared string is denylist-clean; no R3 op exists).

## Escalation

`escalation=` **dialog** (Windows MessageBox, the harness attention
protocol) · **telegram** (`telegram_organ.py`: the pocket organ — exact
command + verdicts + Approve/Deny buttons; silence denies) · **none**
(auto-deny, never asked). Attention off always skips. Every path fails
closed: deny, silence, or any failure = no execution.

## Run it

```python
import sys; sys.path[:0] = ["C:/Users/aaron/qa/fleet", "C:/Users/aaron/qa/decision-harness"]
from watchdog import run_watchdog
from llama_decider import LlamaDecider

SERVICES = {"d1": {"health_url": "http://127.0.0.1:8081/health", "port": 8081},
            "green-chicken": {"health_url": "http://127.0.0.1:8082/health", "port": 8082}}
summary = run_watchdog(SERVICES, cycles=4, decider=LlamaDecider(),
                       ledger="rounds.jsonl", attention=True, escalation="telegram")
```

`decider=None` is pure observation: the p_yes=0 path, nothing executes.

## Tests — 17/17, fully offline

`test_fleet.py` injects every seam — probes, deciders, verifiers, netstat
text — no network, no browser, no real kill (the testing law holds here
too). Run from the decision-harness dir:
`C:/Users/aaron/qa/gpt-bridge/.venv/Scripts/python.exe -m pytest ../fleet/test_fleet.py -v`

## The live evidence

d1 was killed by hand (PID 32476) and the watchdog healed it back,
verified on /health, with qwen35 saying yes at 0.95 — after the framing
fix. A bare "should we restart?" got a no: a 4B organ reasons about the
disruption; given the consequence ("the service is DOWN; restarting
would restore service") it judges the fix. **Framing is part of the
gate's duty** (law 3).

Root canon: [`../README.md`](../README.md).
