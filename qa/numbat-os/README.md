# Numbat OS — the kernel in C

The Numbat OS kernel in C: the same decision contract as the Python kernel
(`../decision-harness`), ported to a second implementation language to prove
the mechanism — deny-by-default, typed decisions, calibrated authority, an
immutable ledger — is implementation-independent, not tied to Python.

## The modules

| File | What it does |
|---|---|
| `gate.c` | denylist (deterministic zero-model DENY — no owner click in the loop), shape check (one command, no `; && \|\| \|` `` ` `` `$()` chaining), R0-R3 classifier, policy (allow floor 0.85, deny at p ≤ 0.20, R2 never allowed by a single organ) |
| `sha256.c` + `ledger.c` | one JSON line per round in `rounds.jsonl`; each line carries the sha256 of its own content with `record_hash` empty — tamper-evident append-only |
| `d1decider.c` | the typed decider: POSTs noul/choice/score questions to `/v1/systemone` over libcurl and parses the typed answers back |
| `runner.c` | fork + `/bin/sh -c` in its own process group, non-blocking output drain, group-kill on timeout |
| `proposer.c` | one shell command per round via the gpt-bridge; never executes it, never approves itself; tolerant of fences, strict on the contract shape |
| `telegram.c` | TDLib `tdjson` escalation organ — APPROVE/DENY buttons, silence = DENY (see `TELEGRAM.md`) |
| `main.c` | the round loop: propose → shape → denylist → classify → decide → policy → execute → ledger |

## Build

```sh
gcc -O2 -Wall -o numbat *.c -lcurl -ljson-c -ldl         # Linux
gcc -O2 -Wall -DNUMBAT_STUB_DECIDER -o numbat_stub *.c -lcurl -ljson-c -ldl
./selftest.sh
```

The stub build swaps the decider and proposer for fixed offline answers, so
the full loop runs with no network and no model. `selftest.sh` always
rebuilds first (a stale binary never grades itself): 46 offline checks —
sha256 FIPS vectors, denylist/shape/classify/policy, ledger self-hash — plus
a stubbed run asserting `finish-verified` and a hash-stamped ledger.

## Run

```sh
./numbat --goal "..." [--rounds 10] [--workspace ./ws] \
         [--decider http://127.0.0.1:8081/v1/systemone] [--command-timeout 30] \
         [--telegram]
```

`ESCALATE_HUMAN` prints the command and the verdict numbers as DATA and asks
the owner `run? [y/N]` — default no. Finish attempts are verified by their
own typed question (p ≥ 0.7). With `--telegram` the ask goes to the owner's
Telegram instead; any missing piece, error, or silence is still DENY.

## Live-fire evidence

A 6-round drive on Lappy: 1 allow, 3 escalate-allowed, 1 chaining refusal
caught by the shape gate, finish verified at p 1.00 — with the d1 decider on
Rog answering typed questions over the LAN.

## Testing law

Everything here runs offline: tests never touch the network and never
execute outside a temp sandbox. The Telegram live path is owner-gated —
tdjson plus api credentials, env-only, never in the repo (`TELEGRAM.md`);
without them the suite prints `SKIP: tdjson not present` and asserts the
organ fails closed.

Root index: [`../README.md`](../README.md).
