# SPEC-34: JEV-NAV — time-replay + forecasts on the Control Deck

*Spec only — nothing built here. Grounded in live reads of
qa\numbat-godot and qa\jev-unix\jev_os_gym, 2026-12-15. Canon inputs:
VISION-2-NAV.md (the JEV-NAV organ), VISION.md §11 (time and
prediction), VISION-8-CONTROL-DECK.md Part II, numbat-godot\BIBLE.md.*

## 1. Goal

forecast.py landed (forecast ledger + episode predictor + MAPE) and
CHRONICLE already replays the ledger inside Godot — but the two never
meet. SPEC-34 specs the JOIN: a NAV screen in the Control Deck that
scrubs the recorded ledger (fact) and overlays the next-episode forecast
with MAPE confidence bands (prediction), under the honesty law —
prediction vs fact must be unmissable. It also specs the data contract
(the server.py endpoint that serves forecasts) and the replay
determinism requirement: same ledger → same replay, byte-stable.

## 2. Current state (verified)

Run 2026-12-15, all headless, no window opened:

- `godot --headless --path . --script res://verify_suite.gd` in
  qa\numbat-godot → **SUITE PASS, exit 0** (scene instantiates, 7
  nodes). Headless-safe by construction: `extends SceneTree`
  (verify_suite.gd:1-4), quits in `_initialize`.
- `godot --headless ... --script res://chronicle_smoke.gd` →
  **CHRONICLE PASS, exit 0** — 25/25 checks incl. the replay-law source
  scan (chronicle_smoke.gd:91-98).
- `python -m pytest test_forecast.py` in qa\jev-unix\jev_os_gym →
  **9 passed**.

What exists TODAY:

| Piece | File | Shape |
|---|---|---|
| Seam | qa\numbat-godot\server.py | GET /health /events /state /weaning /chronicle /ledger-events; POST /objective /approval /propose /apply /push (server.py:399-510). Loopback 127.0.0.1:8123, stdlib only. |
| Replay feed | server.py `chronicle_report` (229-271) | reads the ledger via jev_abi `Ledger.iter_records` (251), stable ts sort (253-254), optional `window_s`, caps the last 500 (260), `span {t0,t1,count}`, plus the `chronicle_state_at` reconstruction (285-312). |
| Replay view | qa\numbat-godot\addons\numbat\chronicle_view.gd | amber REPLAY header (79-84), scrubber 0..1 onto the span (96-105), 5-before/5-after event window (307-316), STATE AT t panel (336-362). Read-only by law. |
| Forecast organ | qa\jev-unix\jev_os_gym\forecast.py | `ForecastLedger` append-only JSONL, two record kinds forecast/outcome, pairing at read time (105-200); `score_forecast` MAPE relative to the PREDICTION with a zero guard (71-102); `EpisodePredictor.predict(controller, seed, workload_hint)` → 4 metrics (213-226); BASELINE / WORKLOAD_SIZE=100 (32-46). |
| Gym facts | qa\jev-unix\jev_os_gym\jev_os_gym.py | `episode_summary` carries exactly those 4 metric keys (472-484); `run_episode` at 489 returns (result, ledger). |
| Ledger reader | qa\jev_abi\ledger.py | `record_hash` = sha256 over canonical JSON sans hash (13-25); `iter_records` skips corrupt lines (43-54). |

What is MISSING: no /forecast endpoint; no NAV view; no standing
forecast ledger file (test_forecast.py uses tmp_path — the deck has
nothing to show yet); and /chronicle re-reads the file on every poll
(server.py:251), so a growing ledger moves a replay under the scrubber —
no determinism guarantee or digest anywhere. Reported, not fixed
(boundary law): chronicle_view.gd:351 sorts round keys with
`int(a) < int(b)` — a non-numeric round id errors and reorders;
`output_tail` is served (server.py:281) but no view renders it.

## 3. Design

### 3.1 Data contract — GET /forecast (server.py, to add)

Same import pattern as the seam's other cross-project feeds (weaning
loader server.py:164-173, jev ledger loader 217-226): sys.path-insert
`C:/Users/aaron/qa/jev-unix/jev_os_gym`, `import forecast`, cache once.
Never 500s.

    GET /forecast?path=<forecast_ledger>&controller=<name>&seed=<n>&tasks=<n>

- `path` defaults to env `NUMBAT_FORECAST_LEDGER`, else
  `C:/Users/aaron/qa/jev-unix/jev_os_gym/forecast_ledger.jsonl`
  (missing file → `exists:false`, empty history — not an error).
- `controller` defaults `jev_typed`; `seed` 0; `tasks` 100
  (WORKLOAD_SIZE).
- Response:

        {
          "path": ..., "exists": true,
          "prediction": {"controller": ..., "seed": ..., "tasks": ...,
                         "metrics": {"makespan": .., "deadline_misses": ..,
                                     "p95_interactive_turnaround": ..,
                                     "completed": ..},
                         "basis": "v1 linear baseline scaling, seed-blind",
                         "kind": "forecast"},
          "calibration": {"count": n,
                          "per_metric": {metric: mean_pct_error},
                          "mean_mape": pct|null},   # ForecastLedger.score()
          "history": [ {"forecast_id": .., "created_ts": ..,
                        "controller": .., "seed": .., "confidence": ..,
                        "prediction": {...},
                        "status": "pending"|"scored",
                        "outcome": {...}|null,
                        "error": {...}|null} ],     # ledger order, last 50
          "pending": n,
          "replay_digest": "<sha256 of the canonical history JSON>"
        }

- Import/report failure → `{"error": "..."}` exactly like /weaning
  (server.py:202-212). History cap `FORECAST_TAIL_MAX = 50`.
- Band derivation is the VIEW's job: band = pred ± per_metric MAPE %.
  The error convention is relative to the prediction (forecast.py:75-77),
  so the band is symmetric by construction; `count == 0` → no band, the
  view renders UNCALIBRATED.

### 3.2 The honesty law (prediction vs fact, unmissable)

- Every predicted number renders with the literal word FORECAST (or
  PREDICTED) beside it, in muted blue `#648DB7` — the deck's existing
  "shadow/predicted" colour (chronicle_view.gd:394-395 already maps
  `shadow` → COL_INFO blue) — above a dashed rule. Recorded fact keeps
  the normal palette. Never colour-only (BIBLE.md 17): the word is
  always present.
- Header: `NAV | MODE: PROJECTION (forecast ≠ fact)`. PROJECTION is a
  fourth visual state — amber REPLAY stays CHRONICLE's alone and cyan
  LIVE stays the live views' (BIBLE.md 15: modes stay unmistakable).
  Judgement call flagged in §5.
- MAPE bands read `≈40 ±12% (n=7)`; with n=0 the view prints
  UNCALIBRATED and no band — a deliberately crude v1 model
  (forecast.py:16-18) must never look more confident than its ledger
  says.
- Scrubbing past t1 (beyond the ledger): STATE AT t never renders a
  future as fact. The panel becomes `BEYOND THE LEDGER — no facts past
  this point` and only the forecast panel shows. The slider gains a
  blue FORECAST zone drawn from t1 to t1 + a display-only horizon
  (≈20% of span) so recorded and projected are separable at a glance.

### 3.3 The NAV view (addons/numbat/nav_view.gd, to add)

- Layout: PROJECTION header · span label · timeline slider (recorded
  zone + blue forecast zone) · event window (same 5-before/5-after rule
  as CHRONICLE) · STATE AT t panel · FORECAST panel (predicted metrics
  with bands, one calibration sentence, last-5 history lines with
  per-forecast MAPE).
- Data: GET /chronicle for the scrub — the same payload doors
  chronicle_view.gd already exposes (apply_chronicle_payload /
  apply_reconstruct, chronicle_view.gd:225-258) — and GET /forecast on
  a 30s poll (the SPAN_POLL cadence, chronicle_view.gd:17). Polling
  stops while hidden (BIBLE.md 16; overview_view.gd:289-291 pattern).
- Dock: a NAV toggle button beside CHRONICLE/OVERVIEW
  (numbat_dock.gd:147-163), same mutual-exclusion pattern
  (numbat_dock.gd:384-410).
- Read-only: GET only. nav_smoke.gd carries the same source-scan law as
  chronicle_smoke.gd:91-98 (banned: METHOD_POST, /approval, /propose,
  /objective, /apply, /push).

### 3.4 Replay determinism (same ledger → same replay, byte-stable)

- Law: with a FROZEN ledger file and identical params, /chronicle and
  /forecast return byte-identical JSON, and the view renders
  byte-identical text.
- Mechanics: no wall-clock in responses (true today); stable ts sort
  (Python's sort is stable — equal-ts records keep file order,
  server.py:253-254); fixed rounding (`round(x, 6)`, server.py:277);
  fixed caps. The only nondeterminism left is a file that grows between
  polls — hence the frozen-file law, stated in the README and enforced
  by test, plus `replay_digest` so any two replays compare in one
  string.
- Byte-stability is scoped to one engine: `round()` + `json.dumps` is
  stable within a CPython version; cross-version byte equality is not
  promised.

## 4. Milestones (each with a gate)

M0 — seam GET /forecast + `tests/forecast_fixture.jsonl` + pytest
coverage of `forecast_report()` (missing file, corrupt lines, pending
vs scored, the cap, digest stability).
GATE: pytest green incl. the existing 9; curl on the fixture returns
the §3.1 shape exactly; NUMBAT_FORECAST_LEDGER pointing nowhere →
`exists:false`.

M1 — nav_view.gd skeleton + NAV dock button + nav_smoke.gd (headless,
no server; feeds canned payloads through the doors).
GATE: nav smoke green (header, doors, read-only source scan);
verify_suite 2x green (the 2x law).

M2 — forecast overlay + honesty law.
GATE: smoke asserts every predicted number renders with a
FORECAST/PREDICTED word, UNCALIBRATED appears at n=0, and STATE AT t
never renders past t1.

M3 — determinism.
GATE: pytest — two `chronicle_report` calls on the frozen fixture →
identical `json.dumps` bytes and equal replay_digest; nav smoke — the
same payload applied twice → identical `get_parsed_text()`.

M4 — real data (jev-unix lane): a runner wraps `run_episode`
(jev_os_gym.py:489) — `add_forecast` before the episode,
`record_outcome` with the episode_summary subset after.
GATE: one gym episode with NUMBAT_FORECAST_LEDGER set → /forecast
`calibration.count >= 1` and the NAV panel renders scored MAPE from
real numbers.

## 5. Owner gates

None expected. Flagged judgement calls (proceed on the stated defaults;
the owner can overrule any):

1. PROJECTION as a fourth mode colour/word (muted blue, distinct from
   LIVE-cyan and CHRONICLE-amber).
2. Symmetric MAPE band (pred ± mape%) — follows from the error
   convention being relative to the prediction (forecast.py:75-77).
3. Forecast defaults: controller jev_typed, tasks 100, seed 0.
4. The slider extends past t1 into a visible forecast zone (vs keeping
   the slider strictly factual and the forecast in a separate panel).

## 6. Acceptance criteria (testable done)

- GET /forecast returns the §3.1 shape and never 500s — missing file,
  corrupt lines and import failure each have a test.
- The NAV screen opens from the dock, is mutually exclusive with
  CHRONICLE/OVERVIEW, and its header is not amber and says PROJECTION.
- Every predicted number on screen carries a FORECAST/PREDICTED word
  (smoke-asserted); UNCALIBRATED shows at count=0.
- STATE AT t never renders beyond t1; the beyond-ledger message shows
  instead.
- Determinism: two GETs on a frozen ledger → equal replay_digest and
  byte-equal bodies; the same payload rendered twice → identical text.
- nav_smoke + chronicle_smoke + verify_suite all green headless, run
  twice; test_forecast's 9 stay green.
- One real gym forecast+outcome pair visible on the NAV panel with
  MAPE (M4).

## 7. Risks + open questions

- The v1 predictor is seed-blind and crude by design (forecast.py:16-18)
  — the view must never hide that: the basis string, UNCALIBRATED and n
  are part of the honesty law, not decoration.
- MAPE from tiny n swings wildly; bands at n<3 might better render as
  "n too small" — deferred to the M2 build.
- Determinism vs live ledgers: the frozen-file law is usage discipline,
  not enforcement — replay_digest detects drift but cannot prevent it.
  A `?pin=<ts>` replay-snapshot parameter is the possible v2.
- chronicle_view.gd:351's `int()` sort on non-numeric round ids — NAV
  reuses the /chronicle payload and inherits the quirk; reported, not
  fixed here.
- `output_tail` is served but unrendered (server.py:281); NAV's event
  window could show it — left out to keep parity with CHRONICLE.
- Cross-engine byte-stability is out of scope (§3.4).
