# numbat-protocol v0.1 — the typed agent-server protocol

The wire contract for Numbat OS agent-to-agent and agent-to-server
communication (VISION-7 §5, build stage 3): seven typed task classes plus
authority-gated control classes, carried in a hashed, signed envelope.
Schemas are independent of any transport — Telegram, queues, files, or a
future node's socket all carry the same bytes.

Pure Python stdlib (`dataclasses`, `json`, `hashlib`, `time`, `uuid`,
`secrets`). No dependencies. Everything is canonical JSON + sha256, so a
C kernel speaks it as easily as Python.

```
cd C:/Users/aaron/qa && C:/Python313/python.exe -m pytest numbat-protocol -q
# 38 passed
```

## The seven task classes

| Type | Payload (required keys) | Caps / rules |
| --- | --- | --- |
| `task.offer` | `objective: str` · `required_capabilities: [str]` · `deadline: str \| None` | objective ≤2000 chars; deadline is ISO-8601 or null |
| `task.accept` | `task_id: str` · `lease_id: str` · `expiry: str` | acceptance binds the lease |
| `task.progress` | `task_id: str` · `lease_id: str` · `progress: str` | progress ≤300 chars |
| `task.delegate` | `task_id: str` · `to_agent: str` · `objective: str` · `budget: {max_steps, max_tokens}` · `required_output: [str]` | `max_steps` 1..50 · `max_tokens` 1..100000 · unknown budget sub-keys rejected |
| `task.proposal` | `task_id: str` · `lease_id: str` · `proposal: dict` · `output_digest: sha256-hex` | proposal is free-form JSON; digest is 64 hex chars |
| `task.review` | `task_id: str` · `reviewing_agent: str` · `proposal_digest: sha256-hex` · `verdict: "pass"\|"fail"` · `findings: str` | findings ≤1000 chars |
| `task.outcome` | `task_id: str` · `outcome: "success"\|"failure"\|"partial"` · `output_digest: sha256-hex` · `notes: str` | notes ≤500 chars |

Fail loud: `make_message` raises `ProtocolError` on unknown type, missing
required key, **unknown payload key** (no smuggled fields — a changed
command needs a new decision, not a new field), bad enum, cap overflow,
or a non-JSON-serializable payload. Nothing is silently repaired.

## Control classes and the authority-token rule

| Type | Payload |
| --- | --- |
| `agent.pause` · `agent.resume` · `agent.quarantine` · `agent.revoke` · `task.cancel` | `target: str` · `reason: str ≤300` |

**Agents can communicate independently, but cannot grant themselves
authority.** Control messages are a separate type family and a separate
constructor: `make_control(type, actor_id, target, reason, authority_token)`.
The authority organ's token is a **required non-empty parameter** — without
it there is no control message, so an agent literally cannot fabricate a
pause/quarantine/revoke/cancel. The token is also the signing key, so a
receiver verifies a control envelope with the authority key and a forged
control message fails `verify()`. The token itself never travels on the
wire (asserted in the tests). `make_message` refuses control types and
`make_control` refuses task types — the two families cannot be cross-built.
`task.cancel` additionally links `envelope.task_id` to the target task;
control envelopes are issued with `node_id="authority"`.

This is the protocol-level echo of VISION-7 §6: the model recommends, the
kernel decides — accumulated success never becomes permission.

## The envelope

`MessageEnvelope` — one dataclass, `ENVELOPE_VERSION = 1`:

| Field | Meaning |
| --- | --- |
| `message_id` | uuid4 hex, assigned at make-time |
| `type` | one task class or one control class |
| `version` | protocol version (1) |
| `timestamp` | unix seconds |
| `actor_id` / `node_id` | who sent it, from where |
| `task_id` | the task this message belongs to (None for an offer) |
| `correlation_id` | trace root — shared by a whole task's message chain |
| `causation_id` | the direct parent's `message_id` |
| `payload` | the typed payload above (validated) |
| `previous_hash` | caller-chained link to the prior envelope's hash |
| `signature` | set only by `sign()` |

**Integrity:** `envelope_hash(env)` = `sha256` hex over the canonical JSON
of every field **except `signature`**. Any change to any field — payload,
chain link, an id — changes the hash.

**Authenticity:** `sign(env, key)` sets `signature = sha256(canonical
body bytes + key)`; `verify(env, key)` recomputes and compares
(`secrets.compare_digest`). An unsigned envelope never verifies; a
tampered envelope fails verification under the right key. v0.1 uses the
contract's keyed digest; swapping in HMAC-SHA256 later changes only these
two functions, not the shape.

**Causation:** pass the parent `MessageEnvelope` as `causation_id` and the
child inherits `correlation_id` and cites the parent's `message_id` — a
whole delegation chain shares one trace. Pass a bare message_id string to
cite a cause without joining its trace.

## Idempotency and leases (VISION-7 §12: delivered ≠ completed)

Every payload (task **and** control) carries `idempotency_key`. `make_message`
auto-fills it with a uuid4 hex when absent; a caller redelivering a message
re-sends the same key and the receiver deduplicates. Explicit keys must be
strings. The key is part of the payload, hence part of the hash and the
signature — a replay with a changed key is a different message.

`Lease(lease_id, task_id, agent_id, expires, idempotency_key)` with
`lease_valid(lease, now)` — true only while `now < expires`. An expired
lease never revives; the task returns to the scheduler (`task.offer` again,
same idempotency discipline).

## The agent server (SPEC-38 M0-M3)

`agent_server.py` — one process that speaks the typed envelope vocabulary
over HTTP. It validates, verifies, dedups, routes, leases, records; it
never executes work and never calls a model. Stateless-core law: ALL
durable state lives in the hash-bound jev_abi ledger (`NUMBAT_AGENT_LEDGER`,
default `workspace/agent-ledger.jsonl` beside the file, gitignored) —
memory holds only caches (inbox queues, the live lease table, the dedup
index, the pause/quarantine set, the delivery cursor), each rebuilt by
boot replay at construction.

```
cd C:/Users/aaron/qa && C:/Python313/python.exe numbat-protocol/agent_server.py
```

It **refuses to start** (exit 2) without `NUMBAT_TASK_KEY` and
`NUMBAT_AUTHORITY_TOKEN` — keys are minted by the OWNER out-of-band, never
on the wire, never accepted from a client. Default bind `127.0.0.1:8140`
(`--host` / `--port`, env `NUMBAT_AGENT_HOST` / `NUMBAT_AGENT_PORT`;
`--ledger`, `--agents`).

**Intake order:** shape → payload → family verify → dedup → actor-state →
ledger → route. A bad or missing signature is a 401 **plus** a
`server.refusal` ledger record; a control envelope without a valid
authority signature is never dispatched. Closed error enums on the wire
(`bad-json`, `bad-envelope`, `bad-signature`, `control-no-authority`,
`actor-blocked`, `unknown-task`, `lease-conflict`, `inbox-overflow`, …) —
no free prose.

**Dedup lives IN the ledger**, keyed `(actor, type, idempotency_key)`: a
redelivered envelope returns the **original `message_id`** (HTTP 200,
`duplicate: true`; new mail is 202, `duplicate: false`) and dispatches
exactly once — and because the index is rebuilt from the ledger, the
guarantee survives a restart.

**Leases** have ISO-expiry windows (cap 1800 s), `task.progress` renews,
and the sweeper runs at every intake and drain. An expired lease never
revives: **retry-elsewhere** re-offers the ORIGINAL objective verbatim with
the same `correlation_id` and a FRESH idempotency key — cap 3 re-offers per
`correlation_id`, then the task closes with a ledgered `task-failed`.

**HTTP surface:**

| Endpoint | What |
| --- | --- |
| `POST /v1/messages` | submit a sealed envelope (202 accepted / 200 duplicate / a closed error) |
| `GET /v1/inbox?agent=A[&since=N][&wait_s=S]` | long-poll, clamped at 20 s |
| `GET /v1/task/<id>` | task history, derived from the ledger (404 `unknown-task`) |
| `GET /v1/leases[?agent=A]` | live lease table |
| `/health` | impl + counters |

**Routing — the manifest registry.** `NUMBAT_AGENTS` (or `--agents`) names
a static manifest: `{"agents": [{"agent_id", "capabilities",
"max_concurrent_tasks", "max_lease_s"}]}` — closed shape, fail-loud parse,
reload-on-mtime (a NEW manifest takes effect at the next drain, never a
mutation). A `task.offer` routes to a manifest agent whose capabilities
COVER the required set and that has in-flight room (default cap 2, per
fleet canon); no cover → the task answers `queued: true` and is retried at
every inbox drain and manifest reload. A full inbox →
`refusal(inbox-overflow)` + suspend-until-drained, and the OLDEST unacked
offer returns to the pool. Without a manifest the loopback default stands
(first known eligible agent).

**Boot replay.** At construction the ledger alone rebuilds
dedup/pause/quarantine and the task table; unfinished tasks re-offer with
fresh keys, and past cap-3 they close with a ledgered task-failed at boot.
The M2 kill-test drives this over real HTTP: kill the server mid-task,
restart it, the replayed `task.accept` comes back **200 duplicate — no
double execution**; exactly one causation-chained re-offer; the task
completes; and a fresh process reads `/v1/task` byte-equal.

Policy numbers (SPEC-38 §5.3, owner-tunable, never magic): inbox 200,
per-agent in-flight 2, lease 1800 s, delegation depth 2, re-offer cap 3,
long-poll 20 s.

## The godot seam proxy (SPEC-38 M3)

`godot_seam.py` serves the numbat-godot dock's seam contract —
`POST /propose`, `POST /approval`, `GET /events?since=`, `/health`,
`/chronicle`, `/ledger-events` — on its own loopback port **8124** (the old
seam keeps **8123** until the owner retires it; never bind-war it;
`NUMBAT_SEAM_PORT` overrides). Underneath, the flow is protocol traffic:
the dock's propose becomes a `task.offer` to a manifest agent covering the
`numbat.propose` capability, the agent's `task.proposal` is the substance,
and the owner's approval becomes `task.review` + `task.outcome` — every
call through `AgentServer.submit`. **The proxy is a client of the server,
never a bypass.** `/chronicle` and `/ledger-events` are served by the
dock's OWN renderers, imported read-only from `numbat-godot/server.py`
with the ledger path defaulted to the agent-server ledger, so the dock's
read-only views render protocol traffic unchanged. The proxy mints no task
content (objective = the dock's command verbatim) and its projection
records are server-side apparatus with a closed decision enum — the 12-type
wire vocabulary is untouched.

```
cd C:/Users/aaron/qa && C:/Python313/python.exe numbat-protocol/godot_seam.py
```

(same required env keys as the server; the dock points at this port when
the owner cuts over)

## The fleet watchdog consumer (SPEC-38 M4)

`watchdog_consumer.py` — `WatchdogProtocolClient`, the watchdog's mouth and
ears on the wire, a CLIENT like the seam proxy: everything goes through
`AgentServer.submit`, never a bypass. A `fleet_snapshot` probe row
(`{"name", "up", "detail"}`) escalates through `escalate(row)`: a HEALTHY
row escalates nothing; an unhealthy one becomes a `task.offer` to a healing
agent covering `fleet.heal`, **the probe state as objective** (verbatim,
capped) — and because the watchdog is the offer's originator, the healing
agent's `task.accept`/`task.progress`/`task.proposal`/`task.review`/
`task.outcome` land on the WATCHDOG INBOX (`outcomes()`, long-poll with
cursor discipline) instead of a poll return. With the authority token held
(it already carries stricter-than-gate authority by design), `quarantine()`
and `cancel()` are available — `make_control` stamps `node_id="authority"`;
without the token they raise before anything is built.

**The vocabulary law (the M4 gate):** the client opens no ledger file,
writes no records, mints no decision words — the watchdog's own ledger
stays the watchdog's own (`DECISIONS` = healed / escalate-skipped /
verify-failed / healthy, read-only-asserted against `../fleet/watchdog.py`
in the tests), the agent-server ledger carries only protocol traffic, and
a watchdog-side ledger file is byte-unchanged by the whole flow.

BOUNDARY: the one-line wiring INSIDE `../fleet/watchdog.py` (an escalation
arm calling this client) is an edit to `qa/fleet/`, which is READ-ONLY for
numbat-protocol — reported, not done. This module is the ready-made client
for that arm.

## Speaking it from a C kernel (or any future node)

There is exactly one cross-language rule: **byte-identical canonical JSON**.
The canonical form used by `envelope_hash`/`sign`/`verify` is:

- keys sorted (by Unicode code point), recursively;
- separators `,` and `:` — no whitespace;
- UTF-8 bytes, non-ASCII characters **not** escaped (`ensure_ascii=False`);
- `null` for None.

Then: `envelope_hash = sha256(utf8(canonical(envelope_minus_signature)))`,
`signature = sha256(utf8(canonical(envelope_minus_signature)) || key)`,
hex lowercase. That is a SHA-256 and a sorted-key serializer — the numbat-c
kernel already has both (`sha256.h`, json-c). A receiving kernel that can
produce the same canonical bytes for the same message can verify any
Python-sealed envelope, and vice versa. Schema validation is the same
table: required keys, caps, enums, unknown-key rejection — fail loud.

**M5 status — the Python-sealed oracle is landed; the C client is not.**
`c_vectors.py` emits `c-vectors.jsonl` (committed, deterministic): two
pinned envelopes, one per key family — a `task.offer` under the test task
key and an `agent.quarantine` under the test authority token — each with
its exact canonical body bytes, `envelope_hash` and `signature`, plus the
test key hex. The two canonical-JSON tripwires are baked in on purpose: a
NON-ASCII objective (kept raw, no `\uXXXX` escapes) and a FRACTIONAL unix
timestamp (`1765000000.5`, shortest-repr digits). A C client recovers
`canonical_json` with any conformant JSON parser, hashes, compares, then
verifies the signature over `canonical || key_bytes` — the whole
implementation-independence proof in one file, and the tests pin the file
byte-identical to the generator (any float-repr or unicode-escaping drift
fails loud). The C leg itself — the libcurl client in `../numbat-os` that
POSTs these bytes and the `selftest.sh` checks — is an edit to
`numbat-os/`, READ-ONLY for this project (boundary law): reported, not
done.

## The ledger bridge

`ledger_bridge.records_from_messages(envelopes)` converts `task.accept` and
`task.outcome` envelopes into flat dicts with the jev_abi ledger families —
`round` (arrival ordinal in the batch), task fields (`task_id`, `lease_id`,
`expiry`), decision fields (`decision_id` = the envelope's message_id,
actor, node, correlation/causation, `outcome`, `output_digest`), plus
`envelope_hash` so every record traces back to its sealed envelope. Other
classes are skipped (transport and work-in-progress chatter). **jev_abi's
`Ledger` stays the authority store**: the bridge only shapes records;
`Ledger.append` stamps `ts` and `record_hash`.

The server side adds `intake_records(envelopes, task_ids)` — one intake
record per delivered envelope, the substrate dedup and boot replay rebuild
from — and `refusal_record(reason, ...)` for the `server.refusal` family.
`records_from_messages` is byte-identical to v0.1 (existing tests
unmodified).

## Files

| File | Contents |
| --- | --- |
| `protocol.py` | types table, `FieldSpec` validation, `MessageEnvelope`, `envelope_hash`/`sign`/`verify`, `make_message`/`make_control`, `Lease`/`lease_valid` |
| `agent_server.py` | `AgentServer` — intake, ledger-backed dedup, leases + sweeper + retry-elsewhere, manifest registry + capability routing, overflow requeue, boot replay, the HTTP surface |
| `godot_seam.py` | the dock's seam contract served as a proxy client of the agent server (M3) |
| `watchdog_consumer.py` | `WatchdogProtocolClient` — probe rows in as `task.offer` traffic, outcomes out via the watchdog inbox, token-gated quarantine/cancel (M4) |
| `c_vectors.py` + `c-vectors.jsonl` | the Python-sealed envelope vectors (deterministic, committed) a C kernel verifies byte-identically — the M5 Python half |
| `ledger_bridge.py` | `records_from_messages`, `intake_records`, `refusal_record` — envelopes to jev_abi Ledger record shape |
| `test_protocol.py` | 14 offline tests (integrity, signatures, authority gate, caps, leases, idempotency, bridge shape) |
| `test_agent_server.py` | 6: 4 interop (round-trip survives the wire, signature-reject fails loud, idempotent replay dispatches once, lease expiry never revives) + 2 over-the-wire (two agents drive offer→accept→progress→proposal→review→outcome on real HTTP; replay + auth over the wire) |
| `test_scheduler_recovery.py` | 8: manifest registry + capability match + reload, manifest shape fails loud, in-flight cap, per-agent lease cap, overflow requeue + suspend, boot replay from ledger alone, boot cap-3 close, and the M2 kill-test (real kill/restart mid-task) |
| `test_seam_proxy.py` | 2: the M3 gate (the dock's own renderers render the agent-server ledger) + seam contract shapes |
| `test_watchdog_consumer.py` | 4: the M4 gate (dead probe → offer, outcome → watchdog inbox, vocabulary unchanged + its own ledger byte-unchanged), probe-row fail-loud + objective verbatim, each escalation a new task, authority verbs token-gated then applied |
| `test_c_vectors.py` | 4: determinism + the committed golden file byte-identical, canonical tripwires (unicode raw, float exact, recoverable from the envelope alone), hash/signature recompute + tamper/wrong-key rejection, sealed bytes intake clean on a fresh server (dedup + auth family split) |

**38 tests, all green** — offline: real loopback HTTP only, fake clocks,
temp ledgers, no model, no network (graded 2026-12-15,
`C:/Python313/python.exe -m pytest numbat-protocol -q` → 38 passed).

## What's next

- **M5 C leg — the C kernel proposer as an agent:** `../numbat-os` speaks
  the envelope over libcurl, verifying the committed `c-vectors.jsonl`
  byte-identically (canonical JSON + sha256, which it already links), with
  `selftest.sh` staying green. That is an edit to `numbat-os/` — outside
  this project's boundary, an owner action.
- **Watchdog wiring:** an escalation arm inside `../fleet/watchdog.py`
  calling `WatchdogProtocolClient` — likewise outside this boundary.
- Spec board: `../jev-unix/SPECS/SPEC-38-agent-server-protocol.md` (index:
  `../jev-unix/SPECS/INDEX.md`).
