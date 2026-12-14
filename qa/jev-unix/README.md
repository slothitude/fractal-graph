# jev-unix — Numbat OS

The vision canon + research environments of **Numbat OS** (founded as JEV-UNIX): an operating
system whose kernel mechanism is a decision model — every consequential action denied by
default, judged by typed questions (noul/choice/score probabilities), gated on calibrated
confidence, executed only on explicit authority, and recorded with its real outcome in an
immutable hash-chained ledger. **The model is an organ. The OS is the body.**

Root index: [`../README.md`](../README.md).

## Reading order

Start with **NORTH-STAR.md** — the defining summary (what is proven vs promised, the laws,
the math program, the futures). Then the visions 1-9 in order:

1. **VISION.md** — the OS: the fundamental inversion, the JEV operating loop, Milestone 1.
2. **VISION-2-NAV.md** — JEV-NAV: future navigation — PAST/PRESENT/FUTURE, simulating branches before committing.
3. **VISION-3-PWDH.md** — PWDH, the Persistent World Decision Harness: the harness owns a world; the model decides.
4. **VISION-4-PWC.md** — Persistent World Computing: objectives, not commands, as the unit of computing.
5. **VISION-5-ROUTER.md** — the model/capability router: intelligence scheduled like CPU and memory.
6. **VISION-6-JEVOS.md** — JEV OS, the universal kernel: one OS, any environment; everything is a capability.
7. **VISION-7-DISTRIBUTED.md** — the distributed agent OS: agents on many machines under one authority kernel (TDLib/Telegram as interface).
8. **VISION-8-CONTROL-DECK.md** — the Control Deck: Godot as the cockpit (live events via WebSocket, commands through the authority kernel).
9. **VISION-9-MISSIONS.md** — missions and the living deck: Numbat as an OS for an artificial workforce (event fabric + control plane).

## Research environments

- **NUMBAT-ORGAN-SPEC.md** — the embeddings decision organ: case-based reasoning + selective
  prediction on an embedding substrate, three-consult hardened. Core law: *similarity is not
  confidence*; self-pruning organ over an append-only ledger (merge/split/decay rules, the
  premature-compression catastrophe).
- **jev_os_gym/** — the 100-task scheduler gym (see its README). A discrete-event virtual
  computer (4 cores, 64 memory units, 2 disk + 1 network channels). **Milestone 1 proven:
  d1-2B drove it live — 100/100 across 4 seeds, p95 interactive 21-31 vs baseline ~70.**
  Controllers: `traditional` / `jev_cold` / `jev_warm` / `local` / `jev_typed`;
  `flagship_v01.py` is the 4-policy comparison (traditional · embeddings-no-abstention ·
  Numbat-with-abstention · d1-2B reference) that measured the organ's aliasing failure.
- **minion-c/** — the C coding-agent capability: a compact C11 port of Minion's coding-agent
  loop (libcurl + json-c), tool calling with approval gates, resumable sessions, headless
  mode so a parent JEV runtime can host it as one registered capability.

## Gym build/test notes

Python 3.10+ standard library only — no third-party dependencies (`requirements.txt` is a
statement of that fact). Tests run with pytest or plain `python -m unittest`-style runners:
`test_features.py`, `test_flagship.py`, `test_jev_typed.py`, `test_aliasing_fix.py`.
