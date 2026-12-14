# SPECS INDEX — what's left on the Numbat board

Written 2026-12-15 by six spec writers (read-only on code; each grounded in the
live tree, real test counts, real result files). Each spec: Goal / Current state
/ Design / Milestones with gates / Owner gates / Acceptance / Risks.

| Spec | One line | Milestones | Owner gates |
|---|---|---|---|
| [SPEC-29](SPEC-29-shadow-5k.md) | shadow calibration 120 → 5,000 (programmatic corpus, walk-forward false-allow floors, d1-only) | M0-M4 | Rog d1 time (~1 h) · threshold adoption ruling · R1 vocabulary scope |
| [SPEC-31](SPEC-31-semantic-embeddings.md) | hybrid vectors vs BM25: labeled eval FIRST, pre-registered keep/discard (+10 recall@5, +20 numeric, no decide-loss, abstain ≤35%) | Stage A/B | margin pre-registration · KEEP verdict · consumer seam |
| [SPEC-32](SPEC-32-flagship-4-policy.md) | flagship 4-policy run matrix completed on shared seeds + fairness/ECE metrics (P1-P4 defined at flagship_v01.py:9-16) | M0-M5 | Lappy d1 time · qwen4 re-runs · 4-policy definition ruling |
| [SPEC-33](SPEC-33-universality.md) | ONE organ, five environments; E5 (simulated world) does NOT exist — built as minimal Godot fixture, never faked | M0-M5 | d1 time · consult spend (E4) · new qa folder |
| [SPEC-34](SPEC-34-jev-nav-replay.md) | forecast.py joins the Deck: GET /forecast, nav_view scrub + MAPE bands, FORECAST/PROJECTION honesty laws, replay_digest determinism | M0-M4 | none (4 visual judgment calls) |
| [SPEC-35](SPEC-35-control-deck.md) | five remaining screens: Approvals → Nodes → Fleet → Work Queue → Telegram (priority by data-readiness) | per screen | TDLib creds · SSH keys · agent-identity schema · missions ownership |
| [SPEC-36](SPEC-36-fleet-subsystem.md) | fleet organs → ONE subsystem: deny-by-default registry, 7-step loop, watchdog = citizen one, hash-chained per-host journals | M0-M5 | bot token placement · SSH keys (optional M5) · resident loop say-so |
| [SPEC-37](SPEC-37-telegramd.md) | numbat-telegramd: one C daemon owning TDLib, kernels over NDJSON local socket, server-side hash-bound binding records, R2 typed-confirm | M0-M7 | tdjson install · api_id/api_hash · new-bot-vs-reuse (rec: NEW bot) · first bind · live-fire |
| [SPEC-38](SPEC-38-agent-server-protocol.md) | the protocol speaks: HTTP/1.1 JSON (stdlib, both wire precedents), stateless-core, dedup IN the ledger, authority-signed controls 401 loudly | M0-M5 | transport ruling (HTTP picked, reversible) · policy numbers tunable |

## Suggested run order (cheapest first, unblocking first)

1. **SPEC-35 M0** + **SPEC-34 M0-M2** — Deck work, zero owner gates, everything local.
2. **SPEC-29 M1** — one Rog d1 hour buys the calibration core (fitted R1 0.5227 already matches the owner's 0.52 ruling).
3. **SPEC-31 Stage A** — pure offline eval; discard rule pre-registered, BM25 stays if hybrid doesn't win.
4. **SPEC-38 M0-M1** + **SPEC-36 M0-M2** — protocol wire + fleet registry, both offline.
5. **SPEC-32 M0-M1** — metrics module + shared-seed runs (Lappy time).
6. **SPEC-33** — after 32's organ arm is real; E5 fixture last.
7. **SPEC-37** — only when the owner gates clear (tdjson + credentials + bot decision); SPEC-35 Telegram screen rides on it.

## Measured corrections to our own folklore (specs cite the recorded numbers)

- 120-run at shipped priors: 0 false-allows / **52** false-denies / 40 escalations — not 80.
- Fitted R1 floor 0.5227 ≈ the owner's 0.52 ruling (independent convergence).
- No "0.74" aliasing figure exists in any file — recorded values: lexical cosine >0.9 on the digit-flip pair, ~0.0005 numeric delta.
- Canon "vs baseline ~70" is imprecise: traditional p95 74-93, qwen4 p95 40 / mean 71.01, and the comparisons share no seeds (SPEC-32 M1 fixes).
- NEITHER experience module is wired to any consumer today — the seam is defined by SPEC-31, not assumed.

## Defects found by spec writers (reported, NOT fixed)

- qa\fleet\README.md:59 stale ("17/17"; actual 28) · telegram_organ.py:96-97 dead branch · ops.py tier-label inconsistency (R2-marked local restarts).
- numbat-godot: no standing OVERVIEW smoke (SPEC-35 M0 adds it) · verify_suite.gd near-trivial · chronicle_view.gd:351 non-numeric round-id sort · /chronicle re-reads the ledger every poll (server.py:251 — replay drift; SPEC-34 frozen-file law fixes).
- decision-harness\README.md:69 stale ("79/79"; actual 131).
- numbat-os\README.md:23 advertises a Windows MinGW build that cannot link — runner.c is fork//bin/sh POSIX-only.
