# Numbat OS — the decision-model operating system

*A training-free decision layer that turns any model into a typed decision
organ, gates every consequential action through calibrated authority, and
remembers everything in an immutable ledger.*

**Numbat OS is an operating system whose kernel mechanism is a decision
model.** Every consequential action is denied by default, evaluated by
typed questions (noul = yes/no probability · choice = option distribution ·
score = position on an ordered scale), gated by calibrated thresholds,
executed only on authority, and recorded with its real outcome in an
immutable per-record-hashed append-only ledger.

**The organs are replaceable. The contract is stable. The ledger is the
truth.**

> The intelligence is replaceable. The world is persistent. The experience
> is immutable. The authority is explicit. The failures are lessons.

## The stack

| Part | What it is | Language | Doc |
|---|---|---|---|
| [`jev_abi/`](jev_abi/README.md) | **Numbat** — the provider-neutral decision ABI: typed questions, answers, agreement verdicts (unknown never votes), Decider interface, per-record-hashed append-only ledger | Python | [README](jev_abi/README.md) |
| [`gpt-bridge/`](gpt-bridge/README.md) | The web-ensemble organ: ask_chatgpt/ask_claude/ask_deepseek + typed decide/decide_all (MCP + HTTP `/v1/systemone`), Cloudflare-proof browser automation | Python | [README](gpt-bridge/README.md) |
| [`decision-harness/`](decision-harness/SPEC.md) | The gating agent: deny-by-default shell commands, risk tiers R0-R3, ensemble thresholds, hash-bound human escalation, BM25 experience organ, weaning metric | Python | [SPEC](decision-harness/SPEC.md) |
| [`fleet/`](fleet/telegram_organ.py) | The watchdog: observes services, auto-heals registered failures (precise-PID restarts), escalates uncertainty (dialog / Telegram) | Python | watchdog.py |
| [`numbat-os/`](numbat-os/TELEGRAM.md) | **The kernel in C** — same contract, second implementation: gate, sha256 ledger, d1 typed decider, runner, TDLib Telegram organ | C | [TELEGRAM](numbat-os/TELEGRAM.md) |
| [`numbat-godot/`](numbat-godot/README.md) | The Control Deck seed: Godot editor dock (objective, decision feed, approve/deny, weaning gauge) + HTTP seam + headless gated scene edits | GDScript | [README](numbat-godot/README.md) |
| [`../numbat-gateway/`](../numbat-gateway/README.md) | The house gateway (standalone repo `slothitude/numbat-gateway`, private; split out of numbat-os 2026-12-15): authenticated filter/router/endpoint (llama-swap + NVIDIA/OpenRouter by model prefix, Anthropic compat layer) + the merged gpt-bridge and numbat-mcp tool server. Deployed on Lappy at `~/numbat-gateway/` | Python | [README](../numbat-gateway/README.md) |
| [`jev-unix/`](jev-unix/README.md) | The vision canon (VISION 1-9 + 8B + North Star + the live SPECS/INDEX.md board), the 100-task scheduler gym, minion-c (the C coding capability) | mixed | [VISIONS](jev-unix/VISION-1* onwards) |

## The cascade

```
embeddings organ (µs, ledger-fed — abstains on low similarity)      [built]
  ↳ d1-2B (one forward pass, abstains on low confidence)            [live ✔]
    ↳ 3-site ensemble (unanimous + fitted thresholds)               [live ✔]
      ↳ the human (hash-bound approval — dialog / Telegram)         [live ✔]
```

Each rung abstains upward. **The system's first judgment call on its first
live drive was "I'm not sure — ask the human."** That is the designed
behavior.

## The evidence

- **Milestone 1**: d1-2B drove a 100-task OS scheduler live through typed
  decisions — 400/400 tasks across 4 seeds, p95 interactive latency 21-31
  vs the fixed-priority baseline's ~70. Zero generated tokens per decision.
- **The honest negative**: a pure-embeddings organ trained on surface text
  could not emulate d1 on scheduler decisions (similarity ≥0.7 everywhere,
  7.5% agreement) — contained by abstention, mechanism measured. The fix
  path (numeric features + probes) is specified in
  [NUMBAT-ORGAN-SPEC](jev-unix/NUMBAT-ORGAN-SPEC.md).
- **The self-healing drive**: the watchdog detected its dead decision
  server, gated the restart through a properly-framed organ, healed and
  verified — fail-closed while the organ was untrusted.

## The laws

1. Similarity is not confidence.
2. No fine-tuning before examples, thresholds, and measured calibration.
3. Framing is part of the gate's duty.
4. Measure safe autonomy, not % decided locally.
5. The ledger never prunes; the organ does — governed, shadow-evaluated,
   reversible.
6. The proposer never approves itself; the ensemble never executes.
7. Fail closed. Always. Everywhere.
8. An agent can have autonomy without having authority.

Full canon: [`jev-unix/NORTH-STAR.md`](jev-unix/NORTH-STAR.md) and the
nine vision documents (the OS · navigation · missions · persistent-world
computing · the router · the universal kernel · the distributed agent OS ·
the Control Deck · the fleet).

## Testing law

Every suite in this tree runs offline: FakeDecider / injected ask /
injected ask_owner; runner tests use trivial commands in temp dirs. Tests
never open a browser, never touch the network, and never execute anything
outside a temp sandbox.

## Status

v0.x — operational. Kernel ×2 languages · organs · gate · ledger ·
Milestone 1 (multi-seed) · first multi-round live drive · weaning needle ·
fleet self-healing · TDLib organ (activation needs tdjson + api
credentials — see numbat-os/TELEGRAM.md). Next: shadow-mode calibration,
the 4-policy flagship completion, the five-environment universality test.
