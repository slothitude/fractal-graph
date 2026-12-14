# jev-unix — Numbat OS

The vision canon + research environments of **Numbat OS** (founded as JEV-UNIX): an operating
system whose kernel mechanism is a decision model — every consequential action denied by
default, judged by typed questions (noul/choice/score probabilities), gated on calibrated
confidence, executed only on explicit authority, and recorded with its real outcome in an
immutable hash-chained ledger. **The model is an organ. The OS is the body.**

**The story in one paragraph**: the OS perceives state and puts typed questions to a decision
model; d1-2B **converts** state into noul/choice/score answers, the authority **gate**
verifies every answer against calibrated thresholds (deny by default), the **spawner**
launches only what an ALLOW armed, the **cascade** escalates everything the model will not
own (organ → d1 → web ensemble → human), and every step lands in the **hash-bound ledger**
with its real outcome. Outcomes are the training data: the organ learns from states it
actually encountered, "% decided locally" is a first-class metric, and drift re-escalates.

Root index: [`../README.md`](../README.md).

## Doc index

- **NORTH-STAR.md** — the defining summary: what is proven vs promised, the laws, the
  corrected math program, the architecture amendment (owner, 2026-12-14) and the ADDENDUM
  (the futures round). Start here.
- **VISION.md … VISION-9-MISSIONS.md** — the nine visions, in order:
  1. VISION.md — the OS: the fundamental inversion and the JEV operating loop (WORLD →
     PERCEPTION → DECISION MODEL → AUTHORITY AND EXECUTION → LEDGER).
  2. VISION-2-NAV.md — future navigation: PAST/PRESENT/FUTURE, simulating branches before committing.
  3. VISION-3-PWDH.md — the Persistent World Decision Harness: the harness owns a world; the model decides.
  4. VISION-4-PWC.md — objectives, not commands, as the unit of computing.
  5. VISION-5-ROUTER.md — intelligence scheduled like CPU and memory.
  6. VISION-6-JEVOS.md — one OS, any environment; everything is a capability.
  7. VISION-7-DISTRIBUTED.md — agents on many machines under one authority kernel.
  8. VISION-8-CONTROL-DECK.md — Godot as the cockpit; **Part II is the living world** — from
     dashboard to operating environment (missions, agent ecology, the ledger as a place).
  9. VISION-9-MISSIONS.md — Numbat as an OS for an artificial workforce.
- **SPECS/INDEX.md** — **the live board**: nine specs (SPEC-29 … SPEC-38) with milestones
  and owner gates, the suggested run order, measured corrections to our own folklore, and
  the defects spec writers reported (reported, not fixed). What is left on the board is
  tracked there.
- **NUMBAT-ORGAN-SPEC.md** — the embeddings decision organ: case-based reasoning + selective
  prediction on an embedding substrate, three-consult hardened. Core law: *similarity is not
  confidence*.
- **TDLIB-DESIGN.md** — the Telegram organ, three-way consult synthesis: a bot account never
  a user account, and a separate always-on daemon owning TDLib.

## Research environments

- **jev_os_gym/** — the 100-task scheduler gym (see its README). A discrete-event virtual
  computer (4 cores, 64 memory units, 2 disk + 1 network channels). Controllers:
  `traditional` / `jev_cold` / `jev_warm` / `local` / `jev_typed`; `flagship_v01.py` is the
  4-policy comparison (traditional · embeddings-no-abstention · Numbat-with-abstention ·
  d1-2B reference) that measured the organ's aliasing failure.
- **jev_os_gym/flagship_table.md** — the shared-seed flagship table. **Read its NOTEs before
  citing any number — the HONEST finding (2026-12-15)**: the stored `live d1` episode rows
  were PROVEN to be fail-closed fallback trajectories (decision streams byte-identical to
  the jev_cold heuristic); the instrumented live re-run answered REAL d1 on 94.7% of domain
  decisions but was pace-capped before completing an episode — so the p95 21-31 episode
  headline is RETIRED, no live-d1 p95/p50 has been measured, and a complete live row waits
  on a batch session with the endpoint resident (owner gate).
- **minion-c/** — the C coding-agent capability: a compact C11 port of Minion's coding-agent
  loop (libcurl + json-c), tool calling with approval gates, resumable sessions, headless
  mode so a parent JEV runtime can host it as one registered capability.

## Universality (SPEC-33): one organ, five environments

**universality/** — the five-environment universality test ([SPECS/SPEC-33-universality.md](SPECS/SPEC-33-universality.md)):
ONE decision battery (the same typed question templates, the same kernel gate policy from
decision-harness, the same hash-bound ledger shape) put to ONE organ — d1-2B via
`/v1/systemone` wrapped as a `jev_abi.Decider` — through one thin adapter per environment
(each ≤300 lines, no thresholds of its own). No training, ever (the NUMBAT law): the envelope
does the conversion. Rows are RECOUNTED from the run ledgers by `report.py` — never trusted
from a run's own summaries — and live in [universality/runs/REPORT.md](universality/runs/REPORT.md).

| env | body (the adapter) | row (status OK, verify ✓, training_runs 0) |
|---|---|---|
| E1 | jev_os_gym, the virtual computer (`env1_gym.py`) | live: 9 rounds / 8 organ calls, 0 allowed · 7 escalated · 2 denied · 0 executed |
| E2 | the kernel runner on a scratch git repo, software (`env2_software.py`) | live: 6 rounds / 5 organ calls, 0 allowed · 4 escalated · 2 denied · 0 executed |
| E3 | local capability routing + watchdog rules, local AI (`env3_localai.py`) | live: 4 rounds / 3 organ calls, 0 allowed · 3 escalated · 1 denied · 0 executed |
| E4 | consult budget over the gpt-bridge sites, external (`env4_external.py`) | live: 4 rounds / 3 organ calls, 0 allowed · 3 escalated · 1 denied · 0 executed |
| E5 | **the headless Godot world**, simulated physical (`env5_godot.py` + `env5_godot/world.gd`) | offline: 6 rounds, 4 allowed · 1 escalated · 1 denied · **3 real world moves executed by Godot** |

The facts that matter (verified from the ledgers, 2026-12-14 live run): **19 real organ calls
across E1-E4, ONE organ uid on every live row (`d1-2B@http://192.168.0.33:8180#2b4e617ecf0`),
`training_runs=0` on every row of all five, and zero ALLOWs live** — the kernel's 0.85
single-voice floor authorized nothing, so the escalation path carried every live env end to
end (policy-as-designed for one voice, not an env tune; the executed path is demonstrated
offline with a confident scripted organ). E5 (M4, built 2026-12-15) is where execution is
real: at R0 a simulated-physical move is lawful, so the battery drove a real headless Godot
process (world selftest green twice in a row — the Godot gate law; the world never gates, it
executes what the kernel authorized and reports obstacle breaches as data).

Honest cells: the E1-E4 rows are the LIVE d1-2B run; the E5 row's WORLD leg is the real
headless Godot fixture while its ORGAN leg is the scripted confident organ (live d1-2B time
is owner gate 1) — the row's ledger names its organ, a live-organ E5 row stays optional, and
`live_run.py` already carries the E5 spec for the next live run. None of this makes a
scheduling-superiority claim and it regresses nothing: **read
[jev_os_gym/flagship_table.md](jev_os_gym/flagship_table.md)'s NOTEs before citing any gym
number** — the honest flagship finding (the retired live-d1 p95 headline, the fail-closed
fallback rows) is recorded there, and the Milestone-1 evidence stays untouched.

Run it: `python -m pytest` in `universality/` (67 offline tests — Godot-world tests skip
honestly if no Godot exe exists), `python env5_smoke.py` (the E5 gate: selftest ×2 + one
real-world battery + the five-row report), `python live_run.py` (the live five-environment
run; owner-gated d1-2B endpoint time).

## Gym build/test notes

Python 3.10+ standard library only — no third-party dependencies (`requirements.txt` is a
statement of that fact). Tests run with pytest or plain `python -m unittest`-style runners:
`test_features.py`, `test_flagship.py`, `test_jev_typed.py`, `test_aliasing_fix.py`.

## Sibling projects (the rest of the Numbat lane, one repo over)

[`decision-harness/`](../decision-harness/README.md) — the gate + weaning harness ·
[`numbat-os/`](../numbat-os/README.md) — the kernel in C, second implementation ·
[`numbat-protocol/`](../numbat-protocol/README.md) — the protocol speaks HTTP + the godot_seam proxy ·
[`fleet/`](../fleet/README.md) — the fleet subsystem ·
[`numbat-godot/`](../numbat-godot/README.md) — the Control Deck seed (editor dock + seam + smokes) ·
[`gpt-bridge/`](../gpt-bridge/README.md) — the web-ensemble lane (ChatGPT/Claude/DeepSeek deciders).
