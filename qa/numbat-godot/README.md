# Numbat Godot — the harness inside the editor

Numbat OS integration for Godot 4.x. The **human organ lives where scene edits
happen**: an editor dock that renders the decision ledger and relays approvals.
The dock is **dumb by law** — it renders, it never gates, and it never mutates
the scene live.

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
  and `"reconstructed_at_t"` — the fleet's last-known state at `at_t`
  (defaults to the newest event): counts by decision up to that moment plus
  the last command per round. `window_s` trims the *feed* to a trailing
  window; the reconstruction always sees everything recorded up to `at_t`.
  A **missing file is an empty replay, not an error**:
  `{"events": [], "span": null, "reconstructed_at_t": null}` — the endpoint
  never 500s.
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

## The gate law (no headless-green, no scene mutation)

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

Headless checks by hand:

```
godot --headless --path . --import
godot --headless --path . --script res://verify_suite.gd   # x2: the 2x law
```

## Status of organs

- decision organs: **stub** (`gate_stub.py` canned verdict `p=0.92, tier=R1, ALLOW`)
- attention organ: **stub** (auto-approve in stub mode)
- editor organ: real (the dock), but gating is deliberately absent from it
