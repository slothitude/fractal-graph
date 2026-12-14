# Numbat Godot — the harness inside the editor

Numbat OS integration for Godot 4.x. The **human organ lives where scene edits
happen**: an editor dock that renders the decision ledger and relays approvals.
The dock is **dumb by law** — it renders, it never gates, and it never mutates
the scene live.

Behind the dock's toggle row sit **five live screens**, mutually exclusive
(one deck, one screen at a time): **OVERVIEW** (present, cyan LIVE) ·
**CHRONICLE** (past, amber REPLAY) · **NAV** (future, blue PROJECTION) ·
**APPROVALS** (authority, cyan LIVE) · **NODES** (machines, cyan LIVE).
BIBLE.md governs every one of them; the
per-screen smokes are their gates (see *The real gates* below).

```
        +---------------------------------------------------------------+
        |                     Godot editor (Rog)                        |
        |                                                               |
        |  +---------------------+      +-----------------------------+ |
        |  | demo/demo.tscn      |      | addons/numbat (plugin)      | |
        |  |  Demo               |      |  NumbatDock (Control)       | |
        |  |   +-- Directional   |      |   objective LineEdit+Send   | |
        |  |   +-- Camera3D      |      |   decision feed (tail 20)   | |
        |  |   +-- World         |<-----|   approve/deny (hash-bound) | |
        |  |        +-- Ground   | only |   world state (tree digest) | |
        |  |        +-- Cube     | on   |   weaning gauge (30s poll)  | |
        |  +---------------------+ reload +-------------+---------------+ |
        |         ^ applied only after               | HTTPRequest     |
        |         | suite green x2                   | poll 1s / 2s    |
        +---------+-----------------------------------+---------------+
                  |                                   v
     +------------+-------------+         +---------------------------+
     | godot --headless         |         | server.py (PYTHON-OWNED)  |
     |   batch_edit.gd   x2     |         | 127.0.0.1:8123            |
     |   verify_suite.gd x2     |         |  GET /events?since=<n>    |
     |   (SUITE PASS, exit 0)   |         |  GET /state               |
     +------------^-------------+         |  GET /weaning             |
                  |                       |  POST /objective          |
                  |                       |  POST /approval           |
                  | NUMBAT_EDIT json      |  POST /propose | /apply   |
     +------------+-------------+         |  POST /push (internal)    |
     | gate_stub.py (this task) |<------->|  queue: last 200 events   |
     | canned verdict + edit    |  HTTP   |  demo feed thread seeds   |
     |  {"p":0.92,"tier":"R1"}  |         |  the ledger w/o harness   |
     +--------------------------+         +---------------------------+
                    ^                                ^
                    |  (later task: real organs)     |
                    +-- decision organs (d1) --------+
```

## The seam

A **loopback HTTP bus owned by the Python side** (`server.py`, stdlib only,
`ThreadingHTTPServer` on `127.0.0.1:8123`). The GDScript plugin is a thin
client: `HTTPRequest` nodes poll `GET /events?since=<id>` **every 1s**
(cadence drops to 2s after a failed poll — the reconnect law, restated for
HTTP) and poll `GET /state` every 5s. A third `HTTPRequest` polls
`GET /weaning` every 30s for the weaning gauge. Actions are POSTs. JSON
everywhere, event ids for correlation, queue bounded to the last 200 events.
`GET /chronicle` (see below) serves the time-replay view on the same bus.

Messages OUT (dock -> server):
- `POST /objective` `{"type":"objective","goal":"..."}` (Send objective button)
- `POST /approval`  `{"type":"approval","id":<pending id>,"approved":true|false}`

Messages IN (server -> dock, via `/events`):
- `{"type":"decision","round":n,"decision":...,"command":...,"p":...}` — ledger tail (last 20 rendered)
- `{"type":"approval_request","id":n,"command":...,"tier":...,"p":...}` — arms approve/deny (buttons enabled only while pending; the send is bound to that id)
- `{"type":"state","tree":...}` / `{"type":"applied","digest":...}` — world state panel / reload hint

### The endpoint inventory (the whole seam, today)

`server.py` is **stdlib-only** (`http.server` + `json` — no third-party
dependency anywhere) and its read side **never 500s**: a missing or corrupt
ledger is an honest empty payload, an unusable module is `{"error": ...}`.

- **GET**: `/events?since=<n>` · `/state` · `/weaning` ·
  `/ledger-events?path=&limit=` ·
  `/chronicle?path=&window_s=&at_t=` ·
  `/forecast?path=&controller=&seed=&tasks=` ·
  `/nodes?fixture=<path>` · `/health`
- **POST**: `/objective` · `/approval` · `/propose` · `/apply` ·
  `/push` (internal)

`/chronicle` and `/forecast` both carry a **`replay_digest`** (sha256 of the
canonical payload): a FROZEN ledger with identical params returns
byte-identical JSON, and a ledger that grows between polls moves the digest —
the drift detector behind the frozen-ledger law (NAV section below).

### The protocol-flavored proxy (numbat-protocol)

`numbat-protocol/godot_seam.py` now serves the SAME seam contract as a
**proxy client of AgentServer** — never a bypass: protocol traffic
underneath, and `/chronicle` + `/ledger-events` are still served by this
repo's own renderers, imported read-only. It listens on **8124**
(`NUMBAT_SEAM_PORT` overrides). Port **8123 stays this repo's `server.py`
until the owner retires it** — never bind-war the two.

## The weaning gauge

The dock's third panel (below world state) tracks **how far the harness makes
its decisions locally** instead of escalating them to the ensemble/human.

- **Endpoint**: `GET /weaning` — `server.py` loads the harness ledger records
  from `NUMBAT_LEDGER` (default
  `C:/Users/aaron/qa/decision-harness/workspace/rounds.jsonl`; a missing file
  is an **empty ledger**, not an error), inserts the decision-harness dir into
  `sys.path`, imports the harness `weaning` module, and returns
  `wean_report(records, bucket_s=3600)` as JSON:
  `{"overall":{rounds, local, escalated, errors, local_pct, escalation_rate},
  "series":[{t0, rounds, local, ...} per hour], "verdict":"weaned|partial|attached"}`.
  An unusable weaning module (import error) or a failing report comes back as
  `{"error":"..."}` — the endpoint never crashes the seam.
- **Render**: the dock polls it every 30s and shows
  `local 75% | escalated 17% | rounds 24` plus the verdict, colored
  **WEANED** green (local_pct >= 0.70 and n >= 20), **PARTIAL** yellow,
  **ATTACHED** red (local_pct < 0.30 or no decisions), then the last 5 hourly
  buckets as a compact sparkline, e.g. `b1 40% b2 55% b3 70% b4 85% b5 92%`.
  Percentages come from `local_pct` / `escalation_rate` (fractions 0..1);
  `--` means none in that bucket.
- **Fixture for manual checks**: `tests/weaning_fixture.jsonl` — run
  `NUMBAT_LEDGER=tests/weaning_fixture.jsonl python server.py` and curl
  `127.0.0.1:8123/weaning`.

## CHRONICLE — the time-replay view (always REPLAY, read-only)

The dock's **CHRONICLE** button opens `addons/numbat/chronicle_view.gd`, a
child Control that covers the dock: the deck's TIME environment seed
(BIBLE.md sections 9E and 15 — "select an event and reconstruct the
interface as it existed at that point"). It reads the harness ledger through
the seam and lets you scrub time.

- **The replay law**: CHRONICLE is **always REPLAY and strictly read-only**.
  It only ever GETs — no POST, no approval, no propose, no scene mutation,
  ever. `chronicle_smoke.gd` checks this in the view's source (no POST path
  may appear in it). Replay shows reconstructed *historical* state; nothing
  it displays can act on the scene.
- **The three-modes rule** (BIBLE.md 15): **LIVE** (current state — the dock
  panels above) · **REPLAY** (reconstructed historical state — this view,
  amber header, always marked `MODE: REPLAY (read-only)`) · **SIMULATION**
  (hypothetical state, isolated, never sends live commands — not built yet).
  The three modes must stay visually unmistakable; CHRONICLE owns the amber
  REPLAY look and no other view may copy it.
- **Endpoint**: `GET /chronicle?path=<ledger>&window_s=<sec>&at_t=<epoch>`
  — reads the JSONL ledger via jev_abi's `Ledger.iter_records` (corrupt
  lines and non-dict records are skipped), and returns
  `{"events": [{ts, round, decision, command, output_tail}...]`
  (ts-ascending, capped to the last 500), `"span": {t0, t1, count}`,
  `"reconstructed_at_t"` — the fleet's last-known state at `at_t`
  (defaults to the newest event): counts by decision up to that moment plus
  the last command per round — and `"replay_digest"` (sha256 of the
  canonical events JSON, SPEC-34 §3.4). `window_s` trims the *feed* to a
  trailing window; the reconstruction always sees everything recorded up to
  `at_t`. A **missing file is an empty replay, not an error**:
  `{"events": [], "span": null, "reconstructed_at_t": null,
  "replay_digest": ...}` — the endpoint never 500s.
- **View**: an amber `CHRONICLE | MODE: REPLAY (read-only)` header, the
  ledger name + span, an HSlider scrubber (0..1 mapped onto the event span),
  a time label (`t=<epoch> (+Δs) event i/n`), the events around the scrub
  (**5 before / 5 after**, the current one marked `>>>`, decisions colored
  allow=green / deny·refused·error=red / escalate=amber / shadow=blue, and
  decision-less round markers dim), and a **STATE AT t** panel rendered from
  `reconstructed_at_t`. The ledger is re-polled every 30s; the scrub position
  survives re-polls.
- **Fixtures / checks**:
  `NUMBAT_LEDGER=tests/chronicle_fixture.jsonl python server.py` then curl
  `127.0.0.1:8123/chronicle` (the fixture carries 5 records plus deliberate
  corrupt lines to prove reader tolerance), and
  `godot --headless --path . --script res://chronicle_smoke.gd` for the
  view (no server needed).

## OVERVIEW — screen A, "the screen you leave open" (always LIVE, read-only)

The dock's **OVERVIEW** button opens `addons/numbat/overview_view.gd`, a child
Control that covers the dock: the deck's first VISION-8 screen (VISION-8
section 3A / BIBLE.md section 9A — the system at a glance). Where CHRONICLE
replays the past, OVERVIEW watches the present. It is read-only: it only
ever GETs — no POST, no approval, no propose, no scene mutation, ever.

- **The live law**: OVERVIEW's header is cyan and says `MODE: LIVE`. The
  amber REPLAY look belongs to CHRONICLE alone (BIBLE.md section 15 — the
  modes stay visually unmistakable); no other view may copy it. The view
  never POSTs, so nothing it shows can act on the scene.
- **Layout** (BIBLE.md palette/typography — bg `#090D12`, panels `#151F29`,
  cyan = live/activity, grey = inactive):
  - **Header** — `NUMBAT OS — OVERVIEW` + `MODE: LIVE` + the seam's live
    status (cyan `seam: online · 127.0.0.1:8123`, red when the seam drops).
  - **Left: NODES** — from `GET /state`'s `node_list`: name, type and
    transform origin per node, indented by depth, under the scene digest.
    v1 is a plain table (click-to-inspect is a later screen).
  - **Centre: ACTIVITY** — big-number stat tiles (one per event type seen on
    `/events` since the view opened, plus an `events seen` total): cyan
    `decision`, amber `approval_request`, green `approval`/`applied`, blue
    `objective`, grey anything else. Tiles keep their grid position once
    created (a stable stat wall, not a jumping one).
  - **Right: RECENT LEDGER** — `GET /ledger-events?limit=20` rendered newest
    first: `R<n> <DECISION> <command> #<record_hash[:12]>`, colored
    allow=green / deny·refused·error=red / escalate=amber / shadow=blue;
    decision-less finish rounds render as dim `round marker`s. Missing
    ledger → **no ledger yet**.
  - **Bottom: EVENT STREAM** — the last 10 events, newest first, one line
    each (`HH:MM:SS TYPE detail`), the deck's always-on ticker.
- **Endpoint**: `GET /ledger-events?path=<ledger>&limit=<n>` — reads the
  harness ledger JSONL tail via the decision-harness record format
  (`ts`, `round`, `decision`, `command`, `record_hash` → 12-char `hash`
  prefix). Tolerant by law: corrupt lines and non-dict records are skipped;
  the file defaults to `NUMBAT_LEDGER` (same env as `/weaning`), records
  come back in ledger order (`limit` clamped to 1..500), and a **missing
  file is `"note": "no ledger yet"`, not an error** — the endpoint never 500s.
  `GET /state` also now carries `node_list` (name, type, position, depth per
  node, positions parsed from each header's `Transform3D` origin) alongside
  the unchanged `tree`/`digest` the dock already renders.
- **Polling**: `/events` every 1s (2s after a drop — the reconnect law),
  `/state` every 5s, `/ledger-events` every 5s. Polling stops while the view
  is hidden and fires immediately when it is shown (BIBLE.md 16).
- **Checks**: `NUMBAT_LEDGER=tests/chronicle_fixture.jsonl python server.py`
  then curl `127.0.0.1:8123/ledger-events` (the fixture's deliberate corrupt
  lines prove reader tolerance); point `NUMBAT_LEDGER` at a nonexistent path
  and curl again for the `no ledger yet` shape. OVERVIEW, CHRONICLE, NAV and
  APPROVALS are mutually exclusive covers — one deck, one screen at a time.

## NAV — replay + forecast (SPEC-34, always PROJECTION, read-only)

The dock's **NAV** button opens `addons/numbat/nav_view.gd`, the JEV-NAV join:
CHRONICLE's scrub doors (the view *extends* `chronicle_view.gd` — same
5-before/5-after window, same STATE AT t reconstruction) overlaid with the
gym's next-episode forecast.

- **The honesty law** (SPEC-34 §3.2): every predicted number renders with the
  literal word **FORECAST** beside it in muted blue `#648DB7`, above a dashed
  rule; recorded fact keeps the normal palette; never colour-only. MAPE bands
  read `≈40 ±12% (n=7)`; at calibration `n=0` the view prints **UNCALIBRATED**
  and draws no band; below n=3 it adds a visible `too small` word (a crude v1
  model must never look more confident than its ledger says). Scrubbing past
  `t1` refuses: the STATE AT t panel becomes `BEYOND THE LEDGER — no facts
  past this point` and only the FORECAST panel speaks. The scrubber extends
  20% past `t1` into a blue **FORECAST zone** (display-only horizon, drawn by
  the zone bar — BIBLE 13).
- **The projection law**: NAV owns `MODE: PROJECTION` in muted blue — a fourth
  visual state. Amber REPLAY stays CHRONICLE's alone, cyan LIVE stays the live
  views'. Read-only: it only ever GETs (`nav_smoke.gd` source-scans for POST
  paths, same as `chronicle_smoke.gd`).
- **Endpoint**: `GET /forecast?path=<forecast_ledger>&controller=<name>&seed=<n>&tasks=<n>`
  — imports the gym's `forecast` module (sys.path insert, cached once, same
  pattern as `/weaning`). `path` defaults to env `NUMBAT_FORECAST_LEDGER`,
  else `C:/Users/aaron/qa/jev-unix/jev_os_gym/forecast_ledger.jsonl`;
  `controller` defaults `jev_typed`, `seed` 0, `tasks` 100. Returns
  `{path, exists, prediction{controller, seed, tasks, metrics, basis, kind},
  calibration{count, per_metric, mean_mape}, history[...ledger order, last 50,
  each joined at read time with its outcome: status pending|scored, outcome,
  error], pending, replay_digest}`. A **missing file is `exists:false` with
  empty history — not an error**; corrupt lines are skipped; import/report
  failure comes back as `{"error": ...}` exactly like `/weaning` — the
  endpoint never 500s.
- **Replay determinism — the frozen-ledger law** (SPEC-34 §3.4): with a
  FROZEN ledger file and identical params, `/chronicle` and `/forecast`
  return byte-identical JSON and equal `replay_digest` (sha256 of the
  canonical events / history JSON respectively). A ledger that grows between
  polls moves a replay under the scrubber — the digest detects the drift;
  only freezing prevents it. (Byte-stability is scoped to one CPython
  engine.) M3's gate: pytest proves two `chronicle_report` calls on the
  frozen fixture are byte-identical with equal digests, and `nav_smoke.gd`
  proves the same payload applied twice renders byte-identical
  `get_parsed_text()`. The STATE AT t panel sorts round ids by a total order
  (numeric ids by value, then everything else lexicographically) so the
  render is byte-stable for arbitrary id strings — this closes the
  chronicle_view.gd round-sort defect SPEC-34 §2 reported, under the M3
  determinism gate.
- **Checks**: `python -m pytest` (numbat-godot's pytest suite:
  `tests/test_forecast_endpoint.py` — missing file, corrupt lines, pending
  vs scored, the cap, the exact shape, digest stability, import failure —
  and `tests/test_chronicle_determinism.py` — the M3 gate: byte-identical
  replays, digest = sha256 of canonical events, a growing ledger changes
  the digest, `window_s` changes it while `at_t` does not);
  `NUMBAT_FORECAST_LEDGER=tests/forecast_fixture.jsonl python server.py` then
  curl `127.0.0.1:8123/forecast`; and
  `godot --headless --path . --script res://nav_smoke.gd` (no server needed).

## APPROVALS — screen E, the authority centre (SPEC-35 §3.1, always LIVE)

The dock's **APPROVALS** button opens `addons/numbat/approvals_view.gd`:
every proposed action with who / what / risk / decision / evidence — a
PENDING card per open `approval_request` (full command in monospace with its
`md5[:8]` digest, tier, p, round) and a DECIDED list the cards move into
when the confirming approval event arrives. Superseded requests render as
grey STALE with the reason (the server would refuse them 409).

- **The authority law** (BIBLE.md 9D): the APPROVE / DENY buttons only
  **relay** — they send `POST /approval {id, approved}` for the id the
  server's `pending` map arms — and the card flips to APPROVED / DENIED
  **only when the server's approval event lands on `/events`**. A 200 is
  reported as "accepted", never "approved"; a 409 (stale id) surfaces as an
  error; buttons disable with nothing pending, mirroring the dock.
- **The one-post law**: this is the deck's ONLY screen allowed to POST, and
  only `/approval`. `approvals_smoke.gd` source-scans it: no other seam path
  anywhere, exactly one transport call, always `/approval`.
- **The live law**: cyan `MODE: LIVE` header — never amber REPLAY, never
  blue PROJECTION. Polls `/events` every 1s and stops while hidden
  (BIBLE.md 16); every badge is word + colour, never colour alone
  (BIBLE.md 17); commands are escaped, so a command containing bbcode
  renders as literal text.
- **Data**: `GET /events?since=` (the `approval_request` and `approval`
  events + the `pending` map) and `POST /approval` — both exist on the seam
  today; the view adds no endpoint.
- **Checks**: `godot --headless --path . --script res://approvals_smoke.gd`
  (no server: canned pending / approved / denied / stale-id payloads through
  the payload doors; the transport cannot fire headless, so the relay is
  verified at contract level — payload shape, wiring, guards, response
  doors). The live end-to-end stays `gate_stub.py`'s job (propose → approve
  → apply). The dock's toggle row now holds five mutually exclusive covers
  (CHRONICLE / OVERVIEW / NAV / APPROVALS / NODES); a navigation rail is SPEC-35
  §7's deferred call for when there are seven.

## NODES — screen G, the machine inventory (SPEC-35 §3.2, always LIVE)

The dock's **NODES** button opens `addons/numbat/nodes_view.gd`: every Numbat
MACHINE — CPU/RAM · GPU + VRAM · model servers · runtimes · network · health —
one card per machine (BIBLE.md 9F), utilisation as text + **drawn meters**
(BIBLE.md 13: `Meter` draws its fill with `draw_rect`, no artwork imports;
75%+ amber, 90%+ red, else cyan — always with the number beside it, never
colour-only). v1 is Rog-local: remote telemetry is owner-gated (SPEC-35 §5.2).

- **The honesty laws**: live is live and declared is declared, and they never
  blur — measured numbers sit on meters and text that name themselves;
  declarations are always cited `declared (SPEC-36)` (the view never mistakes
  a registry entry for a measurement); unreachable hosts are grey (BIBLE.md 5:
  grey = inactive) with the word `UNREACHABLE`, the reason, and **no meters at
  all** — a drawn bar with no data would look like a fact; the GPU line says
  `not probed` rather than 0% (v1 honestly cannot see VRAM).
- **Endpoint**: `GET /nodes?fixture=<path>` — stdlib-only, never 500s.
  `local` carries THIS machine's live telemetry — CPU count + load
  (Windows: `GetSystemTimes` deltas; the first poll answers `null` with
  `sampling — % busy needs two polls` instead of a made-up 0%), RAM via
  ctypes `GlobalMemoryStatusEx`, disk free via `shutil.disk_usage` — merged
  with the fixture's DECLARED capacity + organs for the local host. `hosts`
  carries every other fixture host as `unreachable` with its reason.
  `fixture` reports `{path, exists, note}` and `source` names the provenance.
  The inventory comes from **`tests/nodes_fixture.json`**, which PROJECTS
  SPEC-36 §3.1's registry seeds and §3.4's capacity table — the declared
  source of truth for what each host runs; `/nodes` never re-declares it
  (env `NUMBAT_NODES_FIXTURE` or `?fixture=` override the path). A missing or
  corrupt fixture degrades the declarations honestly while the live row keeps
  flowing; a fixture naming a `local_host` that does not match the machine the
  seam runs on has its declarations withheld (no borrowed identity). GPU/SSH
  probes are **v2, owner-gated** (SPEC-35 §5.2); psutil stays out (§5.5).
- **Polling**: `/nodes` every 5s; stops while hidden (BIBLE.md 16). Cards are
  pooled — a re-poll updates them in place, it never rebuilds the tree.
- **Checks**: `godot --headless --path . --script res://nodes_smoke.gd` (no
  server: the smoke reads `tests/nodes_fixture.json`, shapes the exact /nodes
  payload, and feeds the door — plus ONE live sanity read against system
  truth with loose bounds: `OS.get_processor_count()` and physical RAM), and
  `python -m pytest tests/test_nodes_endpoint.py` (shape, live-row loose
  bounds, fixture paths, missing/corrupt fixture, hostname guard, raising
  telemetry, declared-part stability). Or live: `python server.py` then curl
  `127.0.0.1:8123/nodes`.

## The laws the screens obey

- **BIBLE.md governs** — every screen's palette, typography, layout and mode
  discipline cites BIBLE.md (bg `#090D12`, panels `#151F29`, cyan = live /
  activity, grey = inactive).
- **The honesty laws**: a mode is word + colour, never colour alone
  (BIBLE.md 17). Amber `MODE: REPLAY` is CHRONICLE's alone, cyan
  `MODE: LIVE` belongs to the live views, muted blue `MODE: PROJECTION` is
  NAV's — the modes stay visually unmistakable. Every predicted number
  carries the literal word **FORECAST**, and calibration admits
  `UNCALIBRATED` / `too small` rather than looking more confident than the
  ledger supports.
- **The viewport-image law** (owner): UI imagery comes from the Godot
  viewport, never from screenshots.
- **The no-GUI-driving law** (owner): the deck is driven by code and
  headless scripts only — never Windows GUI input; captures are passive.
- **Dumb by law**: the deck renders and relays; it never gates and never
  mutates the scene live.

## The only path into the scene

A decision never touches the open scene through the socket. The only path a
gated edit has into the project is:

1. `POST /propose` -> server emits an `approval_request` (dock buttons light up)
2. approval (`POST /approval`, id-bound) — the human clicks, or the stub approves
3. `godot --headless --script batch_edit.gd` with `NUMBAT_EDIT=<file>` — **run twice**
4. `godot --headless --script verify_suite.gd` -> `SUITE PASS` — **run twice**
5. only on green: `POST /apply` — the editor-side human reloads `demo/demo.tscn`
6. decision events land on the ledger

`batch_edit.gd` supports exactly two ops and refuses everything else:

```json
{"op":"add_node","parent":"World","name":"GateBox","type":"Node3D","position":[1.5,0.5,-2.0]}
{"op":"set_position","node":"World/Cube","position":[0.0,2.0,0.0]}
```

`add_node` allows `"MeshInstance3D"` or `"Node3D"` and is idempotent
(existing same-name node is skipped) so the 2x run stays green.
Exits 0 on success, 1 on failure.

## How to run

1. **Editor + dock**: open `project.godot` in Godot 4.x. The Numbat plugin is
   enabled in the project, so the Numbat dock appears in the right dock.
2. **Seam**: `python server.py` (add `--no-feed` to silence the demo heartbeat).
3. **Demo gate**: `python gate_stub.py --goal "add a marker box in the world"`
   — watch the dock: objective line, approval_request with pending buttons,
   then the ALLOW decision and the new digest in the world state panel.
   The dock's world state updates from `GET /state`, which parses
   `demo/demo.tscn` (sha256 digest + node tree) — it changes after every
   applied edit.

## The real gates

The gates are `verify_suite.gd`, a per-view smoke for each screen, and the
pytest suite — everything green is the bar, run x2 before any claim:

```
godot --headless --path . --import
godot --headless --path . --script res://verify_suite.gd     # SUITE PASS, exit 0 (x2: the 2x law)
godot --headless --path . --script res://overview_smoke.gd   # 31 checks
godot --headless --path . --script res://chronicle_smoke.gd  # 31 checks
godot --headless --path . --script res://nav_smoke.gd        # 49 checks
godot --headless --path . --script res://approvals_smoke.gd  # 49 checks
godot --headless --path . --script res://nodes_smoke.gd      # 54 checks
python -m pytest                                             # 30 tests
```

Verified green 2026-12-15 (SPEC-35 M2): suite PASS exit 0, 31 / 31 / 49 / 49 /
54 view checks, 30 pytest, all x2, all zero stderr; live curl on /nodes
(default fixture, second-poll load sample, missing-fixture fail-open).
`gate_stub.py` end-to-end (propose → approve → apply) ran SEAM GREEN at the
APPROVALS milestone.

## Status of organs

- decision organs: **stub** (`gate_stub.py` canned verdict `p=0.92, tier=R1, ALLOW`)
- attention organ: **stub** (auto-approve in stub mode)
- editor organ: real (the dock), but gating is deliberately absent from it

## What's next

- **SPEC-35 — the remaining screens**: Agent Fleet → Work Queue → Telegram,
  in data-readiness order (Nodes shipped at M2). Owner gates: TDLib daemon
  hosting + credentials (Telegram), the agent-identity field landing
  cross-project (Fleet), missions/job-model ownership (Work Queue), SSH
  secrets (Nodes v2 telemetry).
- **SPEC-34 M4 — real gym data**: a runner wraps the gym's `run_episode` so
  a real forecast+outcome pair lands in the forecast ledger and NAV renders
  it with an honest MAPE band.
- The live board — what's left on the Numbat deck and everywhere else — is
  [`../jev-unix/SPECS/INDEX.md`](../jev-unix/SPECS/INDEX.md).
