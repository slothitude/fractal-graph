# numbat-mcp — the governed Numbat runtime as MCP tools

The gate, the ledger, the forecast, the fleet, the Telegram state, and ONE
gated escalation-filing tool — exposed so any Claude (Desktop/Code) can
attach and READ the Numbat system, and ASK a human when it must.

Built as its own project (`qa/numbat-mcp/`, owner directive 2026-12-15).
Everything else in `qa/` is READ-ONLY: sibling modules are imported at
runtime and their ledger files read, never written (the universality
`_paths.py` tail-append pattern).

## Register (user scope, all sessions)

```
MSYS_NO_PATHCONV=1 claude mcp add --scope user numbat -- C:/Python313/python.exe C:/Users/aaron/qa/numbat-mcp/numbat_mcp.py
```

System Python 3.13 carries the `mcp` package (user site-packages), so no
venv is needed. Boot smoke: initialize + tools/list over stdio answer with
`{"name": "numbat"}` and exactly the seven tools below.

## The seven tools

Every tool returns JSON and **never raises through the MCP boundary** —
any failure comes back as `{"error": ...}` honestly. Blocking I/O runs on a
worker thread pool, never on FastMCP's asyncio loop (the
`qa/gpt-bridge/mcp_server.py` precedent).

### 1. `numbat_gate_check(command)` — deterministic, zero model

The kernel gate's verdict shape for a command, before any model is asked:

- `tier` — `gate.classify`: R0 read-only / R1 workspace-write / R2
  network-outside-unknown / R3 destructive.
- `denylist` — `gate.deny_hit` hit + reason (F-1 law: a denylist hit is a
  deterministic DENY no owner click can override).
- `thresholds` — `effective` (what `apply_policy` will use), `loaded`
  (null when none), `source` and `error`. Resolution chain:
  `NUMBAT_THRESHOLDS` env → committed `calibration_thresholds.json` beside
  the server (optional; absent by default) → gate.py's shipped priors
  0.85/0.85/0.95. A thresholds file that fails `calibration.load_thresholds`
  validation is a LOUD `thresholds.error` plus shipped priors — never a
  silent fallback.
- `policy_if_confident` — what `apply_policy` would decide if all THREE
  ensemble sites answered authorize p_yes 0.99 + risk "safe" (a synthetic
  probe built from `jev_abi.types`; explicitly not a real decision).
  Teaches the attaching Claude the ceiling: even a maximally confident
  organ cannot get an R3 through (DENY), while R0/R1/R2 ALLOW at full
  confidence under the shipped floors.

Nothing is executed, no model is asked, no network.

### 2. `numbat_ledger_recent(path=None, limit=20)`

Recent records from a jev_abi-style JSONL ledger via the seam's tolerant
`ledger_tail` reader: corrupt lines and non-dict records are skipped, a
missing file is `"no ledger yet"` (exists:false), never an error. Records
come back in ledger order (oldest first), trimmed to
`{ts, round, decision, command, hash}`; `count` is the intact total; limit
clamped to 1..500. Path resolution: explicit `path` → `NUMBAT_MCP_LEDGER`
env → `NUMBAT_LEDGER` env (the seam's own law) → the harness workspace
rounds ledger (`qa/decision-harness/workspace/rounds.jsonl`, the live
hash-chain ledger on Rog). Every step is named in `source`.

### 3. `numbat_ledger_verify(path=None)` — tamper evidence

Walks every line with jev_abi's hash law (sha256 over canonical JSON of the
record without `record_hash`, mirrored locally so `first_break` needs no
private helper) AND calls `jev_abi.Ledger.verify()` itself; `ok` is true
only when BOTH agree (pinned by test against the sibling's own helper).
Returns `{ok, records (intact count), first_break (1-based FILE line of the
first malformed / non-object / hash-mismatched line, else null), path,
exists, source}`. A missing ledger is trivially intact (jev_abi law) and
the payload says so. Same path resolution as tool 2.

### 4. `numbat_forecast(path=None, controller="jev_typed", seed=0, tasks=100)`

Exactly the numbat-godot `/forecast` projection: `prediction` (the v1
linear EpisodePredictor), `calibration` (scored count, per-metric mean %
error, mean MAPE), `history` (last 50 forecasts joined at read time with
their outcomes: pending|scored), `pending`, and `replay_digest` (sha256 of
the canonical history JSON — equal digests mean two reads saw the same
frozen ledger). Ledger: `path` → `NUMBAT_FORECAST_LEDGER` env → the gym's
`forecast_ledger.jsonl`. A missing ledger is an empty history, never an
error.

### 5. `numbat_fleet_status()` — the 8 organs, read-only

READ-ONLY import of `qa/fleet/fleet_registry.py` (declarations are pure
data at import — no organ instantiated, no health probe, no network).
Returns every organ (name, kind, host, transport, risk_tier,
escalation_path, health_probe, capacity, notes/manifest), `counts` by kind
and tier, the SPEC-36 §3.2 tier table (R3 unregistrable by design), the
tier vocabulary, and `HOST_CAPACITY`. `make` is stripped — a callable is
never serialized, and instantiating an organ would be an act, while this
tool reports.

### 6. `numbat_telegram_state(path=None, now=None)`

The tg-ledger projection, exactly the numbat-godot `/telegram` shape:
`binding` (replayed from chat-bind/chat-unbind — the ledger is the truth),
`open` (esc-open with no esc-resolved; `expired` + `expires_in_s` computed
SERVER-side against `now` — pass `now` for a frozen deterministic read),
`responses` (how + the escalation's resolution), `refusals`, `proposals`
(text is NEVER ledgered — hashes only), the tagged `timeline`, per-kind
`counts`. Source: `NUMBAT_TG_LEDGER` env, else the committed
`qa/numbat-godot/tests/telegram_fixture.jsonl` snapshot — honestly labeled
`"fixture"` in the payload, because the live tg-ledger lives on Lappy with
numbat-telegramd.

### 7. `numbat_escalate(command, tier_hint=None)` — THE gated one

Files an escalation REQUEST with numbat-telegramd over its NDJSON socket
(tgdclient.c wire shapes: the `{"auth": token}` first line where a token
exists, then flat `{"id", "method": "send_escalation", "command",
"command_hash", "tier", "timeout_s", "nonce"}`; sha256 command_hash over
the exact bytes, per-connection nonce seed+sequence).

**It never executes anything and never returns approval.** `poll_approval`
is deliberately not exposed: it files, returns
`{filed: true, esc_id, message_id, decision: "pending", command_hash,
hash8, note}`, and stops — "a human decides; this tool cannot approve".
Watch `numbat_telegram_state` for the resolution.

Refused outright, with NO daemon contact: empty commands; commands over the
daemon's 1023-char text cap (never truncated — the hash must match the text
a human approves); denylisted commands (the gate's deterministic DENY
cannot be escalated — F-1); tiers outside R0/R1/R2 (default R1; R3 refused
by name).

Lane config, all optional: `NUMBAT_TGD_SOCKET` (AF_UNIX path) — **unset by
default**, so the tool answers
`{"error": "escalation lane not configured"}` honestly instead of
pretending. `NUMBAT_TGD_TCP` host:port wins (Rog's CPython 3.13 has no
AF_UNIX; the daemon runs on Lappy). `NUMBAT_TGD_TOKEN` /
`NUMBAT_TGD_TOKEN_FILE` (default `<socket>.token`, the daemon's own law;
hex-only or refused) carry the token — read, used, and scrubbed from every
returned string, never printed.

## Sibling-import status per tool

| tool | sibling | mode | degradation |
|---|---|---|---|
| gate_check | `decision-harness/gate.py`, `calibration.py`, `jev_abi/types.py` | bare import, tail-append | `{"error"}` if any is missing |
| ledger_recent | `numbat-godot/server.py` `ledger_tail` | by FILE as `numbat_seam` (see below) | `{"error"}` |
| ledger_verify | `jev_abi/ledger.py` `Ledger.verify` + local hash mirror | bare import | `{"error"}` |
| forecast | `numbat-godot/server.py` `forecast_report` → `jev_os_gym/forecast.py` | by FILE + the seam's own lazy gym import | `{"error"}` |
| fleet_status | `fleet/fleet_registry.py` | bare import, READ-ONLY | honest `{"error", note}` |
| telegram_state | `numbat-godot/server.py` `telegram_report` | by FILE | `{"error"}` |
| escalate | `decision-harness/gate.py` (denyHit/classify only) | bare import | `{"error"}` |

Imports are lazy and cached on success, retried on failure: a missing or
broken sibling degrades THAT tool, never the server (pinned by a subprocess
test: `import numbat_mcp` loads no sibling module until a tool body runs).

Why `numbat_seam` by FILE: `server` is a generic name any site-package
could shadow; loading `qa/numbat-godot/server.py` by path under a unique
module name is deterministic and still READ-ONLY. Everything else uses the
bare-name tail-append pattern of `qa/jev-unix/universality/_paths.py`
(qa root, decision-harness, fleet, numbat-godot, jev_os_gym — qa root
before decision-harness so `import bootstrap` resolves uniquely).

## Laws

- Fail-open JSON everywhere; nothing raises through the MCP boundary
  (double belt: the tool bodies catch, `_run` catches).
- No network except the optional escalation socket; the other six tools do
  local file reads + in-process imports only.
- Blocking I/O off-loop on a 4-worker pool (`gpt-bridge` precedent).
- Pure tests: everything injected (seam, registry, daemon link, environ);
  no sockets, no FastMCP runtime, no live env. `pytest` = 52 passed, run
  twice; the server also answers a real stdio initialize + tools/call.
- Credentials never printed (token scrubbed from every returned string).
- Boundary law: this folder is the only thing this project writes; siblings
  are imported/read, never edited.

## Daemon gaps (honest, reported to the owner)

- **No AF_UNIX in Rog's CPython 3.13** — escalation from this machine needs
  `NUMBAT_TGD_TCP host:port` pointing at numbat-telegramd on Lappy. The
  tool says so by name in its unconfigured/AF_UNIX-gap errors.
- **The live tg-ledger is not on Rog** — `numbat_telegram_state` defaults
  to the committed fixture and labels it `"fixture"`; point
  `NUMBAT_TG_LEDGER` at a synced copy for live.
- **`calibration_thresholds.json` is intentionally not committed here** —
  threshold authority is the owner's. Drop a file beside `numbat_mcp.py`
  (shape `{"R0": x, "R1": y, "R2": z|null}`) or set `NUMBAT_THRESHOLDS`;
  until then the shipped gate priors stand and the payload says so.
- **Escalation is one-way by design** — filing only. There is no approval
  surface here on purpose; the human answers in Telegram and the kernel
  re-verifies the hash.
- A tcp `NUMBAT_TGD_TCP` spec is parsed as `host:port` only (no IPv6
  bracket form yet); a bad spec is an honest `ValueError` payload, not a
  network attempt.
