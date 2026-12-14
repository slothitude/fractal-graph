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
cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest numbat-protocol/test_protocol.py -v -p no:cacheprovider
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

## Files

| File | Contents |
| --- | --- |
| `protocol.py` | types table, `FieldSpec` validation, `MessageEnvelope`, `envelope_hash`/`sign`/`verify`, `make_message`/`make_control`, `Lease`/`lease_valid` |
| `ledger_bridge.py` | `records_from_messages` — envelopes to jev_abi Ledger record shape |
| `test_protocol.py` | 14 offline tests (integrity, signatures, authority gate, caps, leases, idempotency, bridge shape) |
