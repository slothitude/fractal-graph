# SPECS INDEX — what's left on the Numbat board

Written 2026-12-15 by six spec writers (read-only on code; each grounded in the
live tree, real test counts, real result files). Each spec: Goal / Current state
/ Design / Milestones with gates / Owner gates / Acceptance / Risks.

## Completion note — 2026-12-15 (the wave landed)

Statuses below were swept after the 12-15 completion wave, honestly:
closed milestones are closed; ABORTs, parked states and owner gates are
named, not glossed. Highlights:

- SPEC-29 M0-M2 done — the adversarial 5k run HARD-ABORTED at batch 4
  (walk-forward false-allow = 1, 2,000/5,000 records) and still published
  its fit reports (the spec's ABORT-then-evidence law, exercised for
  real); anchor floors are adopted, refit vetoed until a clean pass.
- SPEC-31 ruled: DISCARD (owner-ratified, 3/3) — BM25 stays, the vector
  organ is parked as a measured negative.
- SPEC-33 through SPEC-36: their buildable milestones are real — five
  environments (E5 included), the forecast lane on real data, six Deck
  screens live, the fleet subsystem on its deny-by-default registry.
- SPEC-37 M0-M6 done, M7 partial: the live Lappy ledger carries
  `chat-bind`, the escalation round trip and the chat lane; the negative
  pair is parked by the owner.
- SPEC-38 M0-M5 done: the watchdog consumes the protocol and the
  C-vectors oracle is live; the C-client leg is queued.

| Spec | One line | Status (post 12-15 wave) | Milestones | Owner gates |
|---|---|---|---|---|
| [SPEC-29](SPEC-29-shadow-5k.md) | shadow calibration 120 → 5,000 (programmatic corpus, walk-forward false-allow floors, d1-only) | **M0-M2 done.** Adversarial 5k HARD-ABORTED at batch 4 (walk-forward false-allow = 1, 2,000/5,000) — fit reports published anyway (ABORT-then-evidence). R2 floor weakness named. Refit vetoed pending a clean pass | M0-M4 | Rog d1 time (~1 h) · threshold adoption ruling · R1 vocabulary scope |
| [SPEC-31](SPEC-31-semantic-embeddings.md) | hybrid vectors vs BM25: labeled eval FIRST, pre-registered keep/discard (+10 recall@5, +20 numeric, no decide-loss, abstain ≤35%) | **RULED: DISCARD** (owner-ratified, 3/3). BM25 stays; the vector organ is parked as a measured negative — re-test only on a new mechanism or at real ledger scale | Stage A/B | margin pre-registration · KEEP verdict · consumer seam |
| [SPEC-32](SPEC-32-flagship-4-policy.md) | flagship 4-policy run matrix completed on shared seeds + fairness/ECE metrics (P1-P4 defined at flagship_v01.py:9-16) | **M0-M1 done** + honest correction; M2-M5 remain | M0-M5 | Lappy d1 time · qwen4 re-runs · 4-policy definition ruling |
| [SPEC-33](SPEC-33-universality.md) | ONE organ, five environments; E5 (simulated world) does NOT exist — built as minimal Godot fixture, never faked | **M0-M3 + E5 done** — five environments real (env1-env5 + the Godot fixture in `../universality/`) | M0-M5 | d1 time · consult spend (E4) · new qa folder |
| [SPEC-34](SPEC-34-jev-nav-replay.md) | forecast.py joins the Deck: GET /forecast, nav_view scrub + MAPE bands, FORECAST/PROJECTION honesty laws, replay_digest determinism | **M0-M4 done** — real forecast data | M0-M4 | none (4 visual judgment calls) |
| [SPEC-35](SPEC-35-control-deck.md) | five remaining screens: Approvals → Nodes → Fleet → Work Queue → Telegram (priority by data-readiness) | **Six screens live** (Overview, Approvals, Nodes, Nav, Chronicle, Telegram). Fleet blocked per spec. Work Queue + Telegram-canned superseded by the real ledger | per screen | TDLib creds · SSH keys · agent-identity schema · missions ownership |
| [SPEC-36](SPEC-36-fleet-subsystem.md) | fleet organs → ONE subsystem: deny-by-default registry, 7-step loop, watchdog = citizen one, hash-chained per-host journals | **M0-M4 done; M5 owner-gated** | M0-M5 | bot token placement · SSH keys (optional M5) · resident loop say-so |
| [SPEC-37](SPEC-37-telegramd.md) | numbat-telegramd: one C daemon owning TDLib, kernels over NDJSON local socket, server-side hash-bound binding records, R2 typed-confirm | **M0-M6 done; M7 partial** — round trip proven live on Lappy (`chat-bind`, `esc-open`→`esc-response`→`esc-resolved`→`notify-sent`, chat lane `proposal-in`/`digest-sent`); negative pair parked by owner | M0-M7 | tdjson install · api_id/api_hash · new-bot-vs-reuse (rec: NEW bot) · first bind · live-fire |
| [SPEC-38](SPEC-38-agent-server-protocol.md) | the protocol speaks: HTTP/1.1 JSON (stdlib, both wire precedents), stateless-core, dedup IN the ledger, authority-signed controls 401 loudly | **M0-M5 done** — watchdog consumer + C-vectors oracle live; C-client leg queued | M0-M5 | transport ruling (HTTP picked, reversible) · policy numbers tunable |

## Suggested run order (the 12-15 wave consumed most of this; kept as written)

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
