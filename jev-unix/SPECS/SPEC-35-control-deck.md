# SPEC-35: Control Deck — the remaining five screens

*Spec only — nothing built here. Grounded in live reads of
qa\numbat-godot and qa\jev-unix, 2026-12-15. Canon inputs:
VISION-8-CONTROL-DECK.md §3 (the seven screens) + Part II,
numbat-godot\BIBLE.md, SPEC-34 (NAV), SPEC-36 (the fleet subsystem).*

## 1. Goal

VISION-8 §3 names seven screens; A (Overview) and F (Ledger, delivered
as CHRONICLE) are built. SPEC-35 determines EXACTLY which five remain —
Approvals, Nodes, Agent Fleet, Work Queue, Telegram — and specs each
tight: purpose, data source (existing or to-add server.py endpoint),
Godot view file, the BIBLE laws it honours, test approach, and a
priority order by which screen unlocks the most.

## 2. Current state (verified)

Which seven, and which two are done:

| VISION-8 screen | State | Evidence |
|---|---|---|
| A Overview | DONE | qa\numbat-godot\addons\numbat\overview_view.gd — LIVE cyan, node table, activity tiles, ledger tail, event ticker |
| F Ledger | DONE as CHRONICLE (the seed) | addons\numbat\chronicle_view.gd — amber REPLAY, scrubber, STATE AT t. F's full causality-graph ambition (VISION-8 §3F) stays future work beyond this spec |
| E Approvals | remaining | its data already exists on the seam today |
| G Nodes | remaining | only demo-scene nodes exist today (misnomer, see §7) |
| B Agent Fleet | remaining | no agent identity in any ledger record |
| D Work Queue | remaining | no job/mission entity anywhere |
| C Telegram | remaining | no TDLib daemon, no telegram events |

Endpoints TODAY (qa\numbat-godot\server.py:399-510): GET /health
/events /state /weaning /chronicle /ledger-events; POST /objective
/approval /propose /apply /push.

Tests run 2026-12-15 (all headless, no window):

- `verify_suite.gd` → **SUITE PASS, exit 0** (7 nodes). Headless-safe:
  `extends SceneTree` (verify_suite.gd:1-4). Note: the suite is
  near-trivial — scene instantiation only — so the real per-view
  coverage lives in the per-view smokes: chronicle_smoke.gd **25/25
  PASS** today.
- `pytest test_forecast.py` in qa\jev-unix\jev_os_gym → **9 passed**.
- GAP (reported, not fixed): the OVERVIEW screen has **no standing
  smoke file** — its "31/31" exists only in commit message e8c1d8b1
  (one-off seam-functional checks; the message's "131 pytest" count
  belongs to other suites — numbat-godot has no pytest file of its
  own). M0 closes this gap.
- qa\fleet (the SPEC-36 subsystem): **28 tests passing** per SPEC-36
  §2 — the Deck's Nodes/Fleet screens should PROJECT that registry,
  not re-invent it.

## 3. Design — priority order, then the five screens

Priority rationale: **E first** — its data fully exists today, it
completes the authority centre (the deck's spine), and every later
screen's actions route through it. **G second** — a real machine
inventory unblocks everything cross-machine. **B third** — needs one
schema addition. **D fourth** — needs the missions concept. **C last** —
needs the TDLib daemon, the largest prerequisite chain (VISION-8 §7
itself makes that slice a separate build).

### 3.1 E — APPROVALS, the authority centre (priority 1)

- **Purpose**: every proposed action with who / what / risk / decision /
  evidence (VISION-8 §3E — "deliberately different from the others").
  Godot submits; Numbat verifies; no Godot button ever executes
  anything.
- **Data source (all EXISTS)**: GET /events?since= (approval_request
  carries id/round/command/tier/p — server.py:480-498; approval carries
  id/approved — 477-478); POST /approval {id, approved} (server.py:465-479
  — the server owns the pending map and rejects stale ids with 409);
  GET /ledger-events for decision history; the command digest is already
  client-computed md5[:8] in the dock (numbat_dock.gd:479-483).
- **View**: addons\numbat\approvals_view.gd — LIVE cyan header;
  approval CARDS (BIBLE.md 9D): full command in monospace (BIBLE 5
  typography), tier, p, round, risk badge (amber pending / green
  approved / red denied), decision + evidence lines. Buttons relay the
  click via POST /approval; the card moves to DECIDED only when the
  confirming approval event arrives on /events — the click is never
  treated as success (BIBLE 9D verbatim: "An approval button must never
  imply the approval succeeded before the server confirms"). Buttons
  disabled with nothing pending, mirroring the dock
  (numbat_dock.gd:454-457).
- **BIBLE laws**: 9D authority control · 5 semantic colours · 17
  confirmation for consequential actions · 16 stop polling when hidden.
  LIVE header, never amber.
- **Tests**: approvals_smoke.gd (headless, canned /events payloads:
  pending, approved, denied, stale-id) + a source-scan law with ONE
  relaxation: the view's only POST path may be /approval — it is the
  one screen allowed to relay. End-to-end stays gate_stub.py's job (it
  already drives propose→approve→apply, gate_stub.py:115-167).
- **GATE**: approvals smoke 2x green; gate_stub end-to-end still green.

### 3.2 G — NODES (priority 2)

- **Purpose**: every Numbat MACHINE — CPU/RAM · GPU + VRAM · model
  servers · runtimes · network · health (VISION-8 §3G).
- **Data source (TO ADD)**: GET /nodes. v1 is Rog-local and
  stdlib-only (the seam has no third-party deps, server.py:37-48):
  CPU count/load, RAM via ctypes GlobalMemoryStatusEx, disk free — plus
  a static inventory file (tests/nodes_fixture.json) declaring
  Lappy/Pi/Ryan as `unreachable` until remote telemetry is gated in.
  v2 = SSH probes for Lappy (`sudo nvidia-smi` per the GPU observation
  law) — owner-gated (§5.2). Cross-reference: SPEC-36's registry and
  capacity table (SPEC-36 §3.1, §3.4) are the declared source of truth
  for what each host runs — /nodes projects them, never re-declares.
- **View**: addons\numbat\nodes_view.gd — LIVE; one card per machine
  (BIBLE 9F); utilisation as text + simple drawn meters (BIBLE 13
  custom drawing — no artwork imports); unreachable hosts grey with the
  reason.
- **BIBLE laws**: 9F node topology · 5 palette (grey = inactive) · 13
  draw, don't picture · 16.
- **Tests**: nodes_smoke.gd on the fixture inventory (telemetry
  functions injectable so tests never touch real hardware) + curl
  shape checks.
- **GATE**: nodes smoke 2x green; Rog's live local row sanity-checked
  against system truth with loose bounds in the smoke.

### 3.3 B — AGENT FLEET (priority 3)

- **Purpose**: persistent agent identities, current task, performance;
  an agent need not be running to appear (VISION-8 §3B). Identity ≠
  runtime must be obvious (BIBLE 9B).
- **Data source (GAP + TO ADD)**: no ledger record carries an agent
  identity today (harness rounds carry round/decision/command/p/tier;
  jev_abi records are untyped dicts). Two additions: (a) ledger writers
  gain an optional `agent` field — a cross-project schema change owned
  by the jev-unix / decision-harness lanes (owner gate §5.3);
  (b) GET /fleet aggregates distinct agent ids from ledger records:
  identity, records seen, first/last ts, last command, allow/deny
  tally, and the deliberate `no runtime attached` state.
- **View**: addons\numbat\fleet_view.gd — v1 is the fleet TABLE
  (identity + empty runtime column rendered as a real state, not a
  blank). The fleet map (BIBLE 7 procedural network drawing) is a later
  increment, not v1.
- **BIBLE laws**: 9B fleet (identity ≠ runtime visible) · 5 · 16 · 17
  never colour-only status.
- **Tests**: fleet_smoke.gd on a fixture ledger carrying agent fields;
  curl aggregation checks (counts, tallies, ordering).
- **GATE**: fleet smoke 2x green; aggregation counts match a
  hand-counted fixture.
- **Blocked on**: the agent-field schema change (§5.3).

### 3.4 D — WORK QUEUE (priority 4)

- **Purpose**: the job board — Kanban Waiting → Offered → Leased →
  Running → Review → Blocked → Complete, with drill-in to a job's task
  and decision history (VISION-8 §3D; Part II missions).
- **Data source (TO ADD — biggest conceptual prerequisite)**: job
  records as LEDGER events (each transition appends a new record — the
  append-only law fits naturally), projected by GET /queue into
  latest-state-per-job_id. No job writer exists anywhere yet; this
  lands with the missions work and is deliberately NOT spec'd deeper
  here — the job record schema deserves its own spec once missions
  exist (owner gate §5.4).
- **View**: addons\numbat\queue_view.gd — columns as swim-lanes; job
  cards pooled (BIBLE 16); a state change animates meaningfully or not
  at all (BIBLE central rule).
- **BIBLE laws**: 9C mission control (task states + dependency
  connections) · 10 animation recipes (only meaningful transitions) ·
  16 pooling.
- **Tests**: queue_smoke.gd on a fixture of job-transition records;
  determinism — same fixture → same column layout (SPEC-34 §3.4's law
  reused).
- **GATE**: queue smoke 2x green on the fixture.
- **Blocked on**: job records existing (§5.4).

### 3.5 C — TELEGRAM (priority 5)

- **Purpose**: conversation list · message timeline · origin and
  routing info · every message tagged HUMAN COMMAND / AGENT MESSAGE /
  SYSTEM EVENT / APPROVAL REQUEST (VISION-8 §3C).
- **Data source (NONE today — the honest state)**: this screen has no
  feed until numbat-telegramd exists. VISION-8 §4 is the law: never
  TDLib inside GDScript — a separate daemon; §5: Godot never sees raw
  TDLib, the gateway converts to typed events. v0 (no daemon, no owner
  gate): render `telegram.*` / `ui.notification` events arriving via
  the seam's existing POST /push (server.py:503-508) — proves the
  layout with canned traffic. v1 (gated): the daemon feeds the seam
  (POST /push or new GET /telegram/chats|messages) using VISION-8 §5's
  exact JSON shapes.
- **View**: addons\numbat\telegram_view.gd — three panes (list /
  timeline / info); the kind tag is text + colour, never colour-only
  (BIBLE 17).
- **BIBLE laws**: 9 · 12 (react to real Numbat events; Godot is not the
  source of truth) · 17.
- **Tests**: telegram_smoke.gd on canned push events (v0) — the same
  payload shapes as the future gateway contract, so v1 swaps the
  source, not the view.
- **GATE**: telegram smoke 2x green; v0 renders a canned HUMAN COMMAND
  end-to-end via /push.
- **Owner gates**: daemon hosting + credentials (§5.1).

## 4. Milestones (each with a gate)

M0 — overview_smoke.gd: close the missing-test gap, mirroring
chronicle_smoke.gd's structure incl. the read-only source scan.
GATE: smoke green headless 2x; chronicle_smoke + verify_suite
unaffected.

M1 — Approvals screen (§3.1).
GATE: approvals smoke 2x green + gate_stub end-to-end green.

M2 — Nodes v1, local telemetry + fixture (§3.2).
GATE: nodes smoke + curl on the fixture.

M3 — Fleet endpoint + table (§3.3), after the agent field lands.
GATE: fleet smoke on the fixture.

M4 — Work Queue (§3.4), after job records exist.
GATE: queue smoke on the fixture.

M5 — Telegram v0 renderer (§3.5). The gated TDLib v1 is a separate
build, not a milestone here.
GATE: telegram smoke; canned HUMAN COMMAND renders via /push.

## 5. Owner gates

1. **Telegram** — TDLib daemon hosting (VISION-8 §8 canon: the Pi 5
   owns the always-on gateway; the Pi is currently OFFLINE) and
   credential entry (bot token via the trusted service / secret store,
   never in the Godot project — VISION-8 §6).
2. **/nodes remote telemetry** — whether the seam may hold SSH access
   to Lappy/Ryan/Pi (secret handling on Rog). v1 deliberately ships
   without it.
3. **The agent-identity schema change** in the ledger writers —
   cross-project (jev-unix / decision-harness lanes); Fleet stays
   blocked until the owner routes it.
4. **Missions/job model ownership** before Work Queue — Part II's
   biggest leap; its record schema needs its own spec.
5. Optional: allow a dependency (psutil) in the seam for telemetry —
   the seam is stdlib-only by construction today.

## 6. Acceptance criteria (testable done)

- overview_smoke.gd exists and passes headless 2x — the 31/31 gap is
  closed by a standing artefact, not a commit message.
- Approvals: a pending card renders tier/p/command/digest; a click
  relays POST /approval with the pending id; the card flips only on the
  confirming event; a stale id surfaces the 409 as an error, never as
  success.
- Every screen opens from the dock's toggle row, is mutually exclusive
  with the others, and shows `MODE: LIVE` in cyan — none copies
  CHRONICLE's amber (or NAV's PROJECTION per SPEC-34 §3.2).
- Screens with no data render their honest empty state (`no ledger
  yet`, `unreachable`, `no runtime attached`) instead of zeros that
  look like facts.
- All new smokes are headless and carry source-scan laws: only
  Approvals may POST, and only /approval.
- verify_suite + every *_smoke green twice; chronicle_smoke stays
  25/25; no GUI driving anywhere in verification.

## 7. Risks + open questions

- The biggest risk is scope creep into infrastructure that belongs to
  other specs: Fleet's schema (§5.3), Queue's missions (§5.4),
  Telegram's daemon (§5.1). Each screen spec points at its
  prerequisite instead of absorbing it.
- Nodes v2 (SSH/GPU telemetry) crosses machine and secret boundaries —
  keep v1 local-only; the GPU law (`sudo nvidia-smi`, never plain)
  applies to any Lappy probe.
- Overview's left column is labelled NODES but shows demo-scene nodes —
  a copy fix; flagged, not fixed (boundary law).
- verify_suite.gd is a weak gate (one scene check); the per-view smokes
  are the real coverage — M0 plus the per-screen smokes are what make
  "suite green 2x" meaningful.
- Open question: should the dock's toggle row become a proper left
  navigation rail once five screens exist (BIBLE §2's shell/
  NavigationRail)? Judgement call deferred to the M1 build — seven
  toggles in one row will not fit.
