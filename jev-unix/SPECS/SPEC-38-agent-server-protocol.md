# SPEC-38: Agent Server Protocol (full)

## 1. Goal

Give `numbat-protocol` a SERVER. The vocabulary exists (12 typed envelopes, hashes, signatures, leases, idempotency
keys) but nothing speaks it over a wire. SPEC-38 defines that wire, the one process serving it, its auth, idempotency,
queueing, and the three real consumers it must serve. Laws carried through: closed enums on the wire, no free prose from
deciders, fail-loud on auth, the hash-bound ledger is the only source of truth.

## 2. Current state (verified)

- `C:/Users/aaron/qa/numbat-protocol/protocol.py` — the contract, pure stdlib. `ENVELOPE_VERSION = 1` (:22). Seven task
  classes (:24-32): `task.offer` · `task.accept` · `task.progress` · `task.delegate` · `task.proposal` · `task.review` ·
  `task.outcome`. Five control classes (:34-40): `agent.pause` · `agent.resume` · `agent.quarantine` · `agent.revoke` ·
  `task.cancel`. `MessageEnvelope` :206-219; canonical JSON :222-224 (sorted keys, compact, UTF-8, non-ASCII raw);
  `envelope_hash` :232-238 (sha256 over all fields except `signature`); `sign` :241-247 / `verify` :250-258 (keyed
  digest, `secrets.compare_digest`). `make_message` :268-312 (fail-loud validation, auto `idempotency_key` :292-293).
  `make_control` :315-347 — REQUIRES a non-empty `authority_token` (:327-330); the token IS the signing key and never
  travels; `task.cancel` links `envelope.task_id` (:342); controls carry `node_id="authority"`. `Lease` :352-358;
  `lease_valid` :361-363 (dead at/after `expires`, never revives).
- `ledger_bridge.py` — `records_from_messages` converts ONLY `task.accept`/`task.outcome` (:33) into jev_abi-shaped
  dicts with `idempotency_key` + `envelope_hash`; `jev_abi.Ledger.append` stamps `ts` + `record_hash`
  (`C:/Users/aaron/qa/jev_abi/ledger.py:32`).
- Tests: `test_protocol.py` — `pytest -q` → **14 passed in 0.03s**.
- Missing today: any server, socket, queue. No SPECS dir existed before this doc. The C side has the deps (`numbat-os`:
  `sha256.c` + json-c) but no protocol code yet.
- Wire precedents: `C:/Users/aaron/qa/gpt-bridge/api_server.py` (stdlib `ThreadingHTTPServer`, `POST /v1/systemone`
  :74-106, injectable handler :52) and `C:/Users/aaron/qa/numbat-godot/server.py` (loopback 127.0.0.1:8123 :50-52,
  cursor poll `GET /events?since=` :399-407, bounded deque 200 :52).

## 3. Design

### 3.1 The wire — HTTP/1.1 JSON (pick)

JSON over HTTP/1.1, stdlib `ThreadingHTTPServer`, loopback-first — exactly both live precedents. Request body IS the
envelope: flat, one envelope per request, no wrapper frame, so the bytes a client hashes are the bytes it posts; unknown
top-level keys are a 400 (payload unknown-key law lifted to the frame). Responses are small shaped dicts. Every wire
enum is one of the closed sets in `protocol.py:24-40`; the server adds no types; no free prose beyond the capped strings
the specs allow.

Why HTTP: zero dependencies (`numbat-protocol` is pure stdlib; both existing servers prove the pattern on this machine);
the C consumer already speaks this shape (`numbat-os/d1decider.c:1` POSTs typed JSON to `/v1/systemone` over libcurl);
request/response maps 1:1 onto an envelope so nothing needs streaming; long-poll covers delivery (the seam has run
cursor polling since day one); curl-debuggable and purely testable on 127.0.0.1.

The alternative — WebSocket: one connection per agent gives true push, removes poll latency, and serves VISION-7's
"hundreds of identities" cheaper, with heartbeats free. It costs a Python WS dependency (breaks the no-deps law), a WS
client stack in C (libwebsockets — bigger than curl), framing/keepalive/reconnect code on both sides, and a harder pure-test story. v0.1 needs delivery + ack, not streaming; if push latency ever becomes measured pain, envelope bytes do not
change (transport-independent by design, `protocol.py:5-7`) — only the server loop and client transport swap. Pick HTTP
now; WS is a future adapter.

### 3.2 Endpoints (one process; default 127.0.0.1:8140)

| Method/Path | In | Out |
|---|---|---|
| `GET /health` | — | `{"ok":true,"impl":"numbat-agent-server","version":1,"agents":n,"tasks_in_flight":n}` |
| `POST /v1/messages` | one `MessageEnvelope` (task or control) | `202 {"ok":true,"duplicate":false,"message_id","task_id","envelope_hash","queued":bool}`; replay → `200 {"ok":true,"duplicate":true,"message_id":<original>}` |
| `GET /v1/inbox` | `?agent=&since=<cursor>&wait_s<=20` long-poll | `{"events":[envelope...],"last":<cursor>}` |
| `GET /v1/task/<task_id>` | — | Result frame `{"task_id","state":"queued\|offered\|leased\|done\|failed\|cancelled","lease":{"lease_id","agent_id","expires","valid"}\|null,"history":[{"type","ts","envelope_hash"}...]}` — derived from ledger + live lease |
| `GET /v1/leases` | `?agent=` | `{"leases":[Lease...]}` — in-memory only, empty after restart |

Task and Control frames are both the flat `MessageEnvelope` — same shape, different verification path (`make_message` vs
`make_control` is a CLIENT-side split, mirroring the constructor split). The Lease frame is the ledgered `task.accept`
record plus liveness (`lease_valid(now)`); the Result frame is the `/v1/task` view. Errors: `400` malformed (any
`ProtocolError`), `401` bad/unsigned signature, `403` actor blocked, `404` unknown path/task, `409` unknown task_id /
lease conflict; bodies `{"ok":false,"error":"<closed enum>","detail":str}` with enums `bad-json` `bad-envelope`
`unknown-key` `bad-signature` `control-no-authority` `actor-blocked` `unknown-task` `lease-conflict` `inbox-overflow`.

### 3.3 The server — stateless core

One process; never executes work, never calls a model: it validates, verifies, dedups, routes, leases, records. ALL
durable state in the hash-bound ledger (`NUMBAT_AGENT_LEDGER`, default `qa/numbat-protocol/workspace/agent-ledger.jsonl`); in-memory ONLY: inbox queues, live lease table, dedup index, pause/quarantine set, delivery cursor —
each rebuildable by replaying the ledger at boot. Intake (POST /v1/messages), fail-loud at every step:

1. Parse + shape: keys exactly the envelope fields, `version == 1`, `type` in the closed enums.
2. Payload validation via the existing `PAYLOAD_SPECS`.
3. Family branch: task → `verify(env, task_key)`; control → `verify(env, authority_token)`. Failure = 401 + refusal
   ledger record; a control without a valid authority signature is NEVER dispatched.
4. Idempotency check (§3.5); duplicate → `200 duplicate`, nothing re-executed, nothing re-ledgered.
5. Actor state: paused/quarantined → 403 + refusal record.
6. Accept: append ONE intake ledger record — `records_from_messages` generalized to emit for EVERY task-class envelope
   (today it filters to accept/outcome at `ledger_bridge.py:33`; that filter widens — the only change to an existing
   file). Shape stays `ledger_bridge.py:37-53` (`event_type`, `decision_id = message_id`, `idempotency_key`,
   `envelope_hash`, `round`). Controls ledger here too (`target`, `envelope_hash`) so the quarantine set survives
   restart — the server is the authority organ's own apparatus, not a party (`ledger_bridge.py:9`).
7. Route (§3.6) and/or apply the control effect.

Boot replay: rebuild dedup index, control set, task table; tasks with an offer but no outcome/cancel record and no live
lease return to the pool and are re-offered (§3.6) with FRESH idempotency keys — a restart never re-executes a delivered
message and never strands a task.

### 3.4 Auth — authority-token signing

Two symmetric keys, both minted by the OWNER out-of-band, never on the wire, never accepted from a client.
`NUMBAT_TASK_KEY` signs/verifies task envelopes (shared fleet key at v0.1; agents still cannot self-grant — controls are
a separate family and constructor, `protocol.py:315`). `NUMBAT_AUTHORITY_TOKEN` is held by exactly two processes: the
authority organ (MINTS controls) and the server (VERIFIES, inside `verify()` only); no server endpoint constructs a
control envelope — the server can verify, never mint. Quarantining the server itself is an owner action at the process
level, by design.

Refusal semantics: unsigned → 401 `bad-signature`; control signed with anything but the authority token → 401 `control-no-authority`; both append a `server.refusal` ledger record (`reason` = closed enum, `envelope_hash` when parsed) —
refused traffic is visible forever, not silently dropped. Rotation: new env value + restart; the restart is a ledger
event and replay uses the current key only (old-key envelopes after rotation fail loud — rotation is a coordinated fleet
event, acceptable at v0.1 scale). Per-actor keys deferred (§7).

### 3.5 Idempotency end-to-end — the dedup lives in the ledger

Retried Task with the same id MUST NOT double-execute. Dedup key = `(actor_id, type, idempotency_key)`; the payload key
is part of the hash and signature, so a replay with a changed key is correctly a new message. The durable dedup record
IS the intake ledger record (§3.3 step 6): first arrival appends it; later same-key arrivals answer `200 duplicate` with
the ORIGINAL `message_id` and touch neither scheduler nor ledger. The in-memory `{(actor,type,key) → message_id}` index
is a cache rebuilt at boot — restart cannot double-execute because the ledger still holds the key. Concurrent same-key
POSTs serialize on one intake lock (thread-per-request server, the seam's `_lock` pattern); first wins. "Delivered ≠
completed" (VISION-7 §12): delivery dedup is the server's job; completion dedup stays with the lease (a leased task is
never re-offered).

### 3.6 Routing, queueing, backpressure

Agent registry = static manifest file (`NUMBAT_AGENTS`: `agent_id`, `capabilities[]`, `max_concurrent_tasks`,
`max_lease_s`), owned by the fleet manager per VISION-7's manifest canon; wire registration deferred (§7). Routing:
`task.offer` → a manifest agent covering `required_capabilities`, under cap, not blocked; none → stays queued
(`queued:true`), retried on every inbox drain and manifest reload. `task.accept/progress/proposal/review/outcome` → the
task ORIGINATOR's inbox (resolved from the ledger offer record for that task_id); `task.delegate` → the `to_agent` inbox
(depth cap, default 2); controls → applied server-side AND copied to the target's inbox. Backpressure, all loud:

- Per-agent in-flight cap (manifest, default 2 per fleet canon): a capped agent simply stops receiving new offers.
- Per-agent inbox bounded 200 (seam precedent). Overflow NEVER drops silently: the oldest unacked envelope returns to
  the pool, a `server.refusal` record `inbox-overflow` is appended, and the agent is suspended from new offers until it
  drains.
- Lease expiry: sweeper at every intake and drain; an expired lease is deleted (never revives, `protocol.py:361`), an
  expiry record is appended, the task returns to the pool.
- Lease acceptance: `task.accept` valid only if the task is open, agent under cap, `lease_id` unique among live leases,
  ISO expiry parses with `now < expiry <= now + max_lease_s` (default 1800 s). `task.progress` within a live lease
  RENEWS it (`expires = now + max_lease_s`) — no new wire type; absence of progress is the liveness signal, so no
  heartbeat frames exist in v0.1.
- Retry-elsewhere: on expiry/cancel/failure the scheduler re-offers the ORIGINAL objective verbatim — same
  `correlation_id` (trace continuity), NEW `idempotency_key` (genuinely a new message). Cap 3 re-offers per
  correlation_id; beyond it the task closes with a ledger `task-failed` record. The server invents no task content,
  ever.

### 3.7 Consumers it must serve (all real paths)

1. **numbat-godot seam** — `C:/Users/aaron/qa/numbat-godot/server.py`. The dock's `POST /propose` (:480) / `POST
   /approval` (:465) approval_request flow becomes `task.offer` → agent `task.proposal` → owner approval →
   `task.outcome`, proxied through the agent server. The agent server writes jev_abi-shaped records, so the dock's read-only views work unchanged: `/chronicle` already loads `jev_abi` `Ledger.iter_records` (:217-251) and `/ledger-events`
   the same shape (:317-362), both ledger-path-driven (:151-161). M3 cuts over; the dock (a dumb polling HTTP client)
   changes nothing.
2. **Fleet watchdog escalations** — `C:/Users/aaron/qa/fleet/watchdog.py`. Today it judges and heals locally
   (`watchdog_policy` :64-84: EXECUTE only p≥0.90 & risk≤2; SKIP_UNCERTAIN 0.70-0.90 → owner path; constants :47-60). M4
   lets it submit protocol traffic: an unhealthy organ becomes `task.offer` to a healing agent with the probe state as
   objective; `agent.quarantine`/`task.cancel` become available when it holds the authority token (it already carries
   stricter-than-gate authority by design); outcomes land on its inbox instead of poll-return. Its decision vocabulary
   (`DECISIONS` :60) stays in its own ledger; the agent-server ledger carries the task side.
3. **The C kernel proposer** — `C:/Users/aaron/qa/numbat-os/` (`proposer.c`/`proposer.h:8`, `d1decider.c`, `main.c`
   round loop). It already POSTs typed JSON to `/v1/systemone` over libcurl and holds `sha256.c` + json-c — the exact
   deps the protocol README says a C node needs. M5 makes it an agent: receive `task.offer`, run its propose → shape →
   denylist → decide → policy loop, emit `task.proposal` (`output_digest` = sha256 of the proposed command; never
   executes, never self-approves) and `task.outcome`. It verifies envelopes with its own sha256 per the canonical-JSON
   rule (numbat-protocol README, "Speaking it from a C kernel") — the implementation-independence proof NORTH-STAR
   demands, extended from the kernel contract to the wire.

### 3.8 Minimal interoperability test set (pure, offline)

Pure tests against an `AgentServer` core class with injectable `now` and an injected dispatch sink — no network (THE
TESTING LAW, `test_protocol.py:2`):

1. **Envelope round-trip**: `make_message` → `asdict` → JSON bytes → `json.loads` → reconstruct `MessageEnvelope` →
   `envelope_hash` identical and `verify(sign(...))` still true after the wire trip (the server accepts exactly what the
   client hashed).
2. **Signature reject**: task envelope under the wrong key → `bad-signature` + refusal record; control signed with a
   non-authority token → `control-no-authority`, never dispatched; unsigned control → same.
3. **Idempotent replay**: same `(actor, type, idempotency_key)` twice with a dispatch-counting sink → second is
   `duplicate:true` with the first `message_id`, dispatch count exactly 1, exactly one intake record.
4. **Lease expiry**: `task.accept` at T; clock past expiry → `lease_valid` false, lease gone from `/v1/leases`, task
   back in the pool, re-offer carries a NEW idempotency_key and the SAME correlation_id, and the expired lease can never
   re-validate.

## 4. Milestones (each with a verification gate)

- **M0 — core, no HTTP**: `qa/numbat-protocol/agent_server.py` — intake (§3.3), dedup (§3.5), leases (§3.6), refusal
  records; widened `ledger_bridge`. Gate: the 4 interop tests green + the existing 14 untouched; `pytest -q` fully
  offline.
- **M1 — HTTP surface**: endpoints table (§3.2), long-poll inbox, injectable handler. Gate: loopback test on an
  ephemeral port drives two fake agents through offer → accept → progress → proposal → review → outcome with zero shared
  state (VISION-7 stage 3 acceptance, live).
- **M2 — scheduler + recovery**: manifest registry, capability match, caps, overflow, sweeper, retry-elsewhere, boot
  replay. Gate: kill the server mid-task, restart, task re-offers exactly once (no duplicate execution, no stranded
  task) — assertable from the ledger alone.
- **M3 — godot seam cut-over**: seam `POST /propose` proxies through the agent server. Gate: dock `/chronicle` +
  `/ledger-events` render the agent-server ledger unchanged (same record shape), 2x green headless.
- **M4 — watchdog consumer**: escalations as protocol traffic. Gate: a scripted dead-organ probe produces a
  `task.offer`, a healing agent's outcome lands on the watchdog inbox, watchdog ledger vocabulary unchanged.
- **M5 — C kernel consumer**: `numbat-os` speaks the wire over libcurl. Gate: C client round-trips a Python-sealed
  envelope and verifies the signature in C (byte-identical canonical JSON); `selftest.sh` 46 checks still green.

## 5. Owner gates

None blocking. Three judgment calls flagged, all defaulted and reversible:

1. **Transport = HTTP** (§3.1) — the big one; WebSocket documented as the alternative with its costs. Objections are
   cheap to act on before M2, expensive after.
2. **Key model** (§3.4): shared `NUMBAT_TASK_KEY` + authority token via env; per-actor keys and no-restart rotation
   deferred — the owner may want per-actor keys before any non-loopback deployment.
3. **Policy numbers**: retry cap 3, `max_lease_s` 1800, inbox 200, in-flight 2, delegation depth 2 — proposed defaults
   from existing canon (fleet manifest limits, seam queue); owner-tunable in manifest/policy, never hard-coded.

## 6. Acceptance criteria (testable done)

1. `pytest -q` in `qa/numbat-protocol`: original 14 untouched PLUS the 4 interop tests, all offline.
2. Two fake agents complete a delegated task through the real HTTP server with no shared transcript/memory (VISION-7
   stage 3 acceptance).
3. A replayed `POST /v1/messages` (same actor/type/key) returns the original `message_id`, dispatch counted exactly once
   — across a restart too (M2).
4. A control envelope without a valid authority signature: 401, never dispatched, `server.refusal` record present.
5. An expired lease never revives; the task re-offers (fresh key, same correlation_id) at most 3 times, then closes with
   a ledger record.
6. Every accepted envelope and every refusal is recoverable from the ledger alone: a fresh process reading only the
   JSONL reproduces each task's history, agreeing with `GET /v1/task/<id>`.
7. Grep-able wire purity: the only type strings on the wire are the 12 from `protocol.py:24-40`; no uncapped strings
   beyond the existing `PAYLOAD_SPECS` caps.

## 7. Risks + open questions

- **Shared task key**: any agent can post any task envelope (offers, outcomes about others' tasks). Fine at v0.1
  loopback because authority stays gated by the control family; multi-node needs per-actor keys (open: key registry in
  the manifest vs a trust record in the ledger).
- **Single process = SPOF by design**; ledger replay makes restart safe, but no HA story — consistent with VISION-7
  stage 2-3 scope; multi-node federation is stage 5, out of scope here.
- **Cursor reset at boot**: clients must treat `since=0` as "resync from the ledger view", not "replay the inbox".
  Spec'd; every consumer must honor it.
- **Ledger growth**: intake records for every envelope grow faster than the accept/outcome-only filter. If it bites: an
  explicit, ledgered compaction archiving offer/progress chatter — the ledger never prunes silently (NUMBAT-ORGAN-SPEC
  law). Deferred to measurement.
- **Paused agent learns of its own pause on resume** (the inbox copy waits); fine for v0.1, a push channel is the
  eventual answer.
- **`deadline` is a free string** in `task.offer` (`protocol.py:83`) — the scheduler parses it; malformed deadline
  treated as no deadline rather than 400 (open: validate ISO-8601 in the spec table vs tolerate at intake).
- **The C side does not exist yet** — M5 is the only milestone in a second language; if canonical-JSON bytes ever
  diverge (float formatting, unicode), the M5 round-trip is the tripwire.
