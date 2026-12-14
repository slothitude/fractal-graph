# TDLib Design — the Telegram organ, three-way consult synthesis

*ChatGPT + Claude + DeepSeek convergent design, 2026-12-14. Build spec for
`numbat-telegramd` and the Telegram organ's authority contract.*

## The verdict (all three agree)

**Telegram is the authority organ's transport, never an organ itself.**
It carries human intent IN and evidence OUT — and never holds decision
power. The chat may ORIGINATE proposals; it may never ADJUDICATE them.

## (a) The line

An owner-typed objective is just another proposer input — it goes through
the same gate and risk tiers. The owner approving their own typed command
is fine (they're the authority) but ONLY via the hash-bound approval path.
Direct "restart X" in chat is acceptable only as a request into the
watchdog's pre-registered restart ops — never raw shell. Anything
destructive stays button-plus-hash with no shortcut commands. "Yes but
change the name first" = deny the original, parse the modified command
into a NEW proposal, re-run the gate, fresh hash + fresh buttons. The LLM
organ never produces an approval — only a candidate.

## (b) Bot account, never user account

A user session is a full-power credential (reads all chats, sends as the
owner; the TDLib session database is a juicy secret on disk). A bot has a
narrow blast radius, a revocable token, and a clean owner-chat-id
allowlist. Bots still receive free text — nothing is lost. Treat free text
as a new proposal, not an edit to a pending one.

## (c) Message flows

| Flow | Initiator | Contains | Never contains |
|---|---|---|---|
| Escalation-with-buttons | the gate | exact command, tier, organ verdicts, short hash, expiry | secrets, env, full file contents (truncate = refuse to send, not abbreviate) |
| Fleet digest | watchdog (scheduled) | up/down, heals, pending escalations, ledger head hash | raw logs, secret-revealing paths |
| Anomaly alert | watchdog / ledger verifier | what broke, what was auto-done, what needs a human | data-bearing stack traces, unregistered auto-actions |
| Decision-of-the-day | system | typed decision, distribution, one-line rationale | underlying raw input |
| Objective submission | owner | echoed back with an ID at lowest trust | auto-execution |
| Ledger query | owner (read-only) | bounded summaries: entry id, type, hash prefix, verdict | payloads |

## (d) Security

**Never over Telegram**: secrets/tokens · raw observations (filesystem,
network captures) · ledger payloads or full exports · model weights/
prompts · private-data-bearing content. Bot chats are NOT end-to-end
encrypted — Telegram's servers see everything. Send hashes and summaries,
not content.

**Approval integrity** (Claude + DeepSeek convergent):
- callback_data carries ONLY a server-side lookup key, never the payload
- the pending record binds chat_id + message_id + owner_user_id +
  command_hash server-side
- the handler verifies: tapper == owner · not expired · single-use ·
  the stored hash still equals a RECOMPUTED hash of the command at
  execution time (never trusted from chat)
- hash prefix shown in the message so the human sees the binding
- every approval/denial/expiry ledgered
- R3: a typed confirm word containing the hash prefix (a misclick or
  compromised client can't approve alone)

## (e) Architecture: separate always-on daemon

TDLib instances are per-process; td_receive must not be called
concurrently within an instance; the session database is a stateful
encrypted store. **A single `numbat-telegramd` daemon owns auth, polling
and reconnects**, exposing a permissioned local socket (Unix-domain,
peer-credential checked) with a narrow typed API: `send_escalation` ·
`poll_approval` · `send_digest` · `receive_proposal`.

Both kernels become thin clients ("socket absent = no Telegram" makes the
C kernel's fail-soft trivial). The daemon is UNTRUSTED TRANSPORT: it never
sees decision logic, and the kernel re-verifies every approval against
the ledger. The watchdog supervises the daemon too.

## Already shipped vs the deltas

**Shipped** (telegram_organ.py / numbat-os telegram.c): bot + inline
buttons · silence-deny · fail-closed · hash-bound approval intent ·
terminal fallback.

**Deltas for numbat-telegramd v1**: the daemon split (socket API) ·
server-side pending-approval records (chat/message/owner/hash binding) ·
R3 typed-confirm second factor · edited/forwarded message rejection ·
rate limiting + nonces · the flows table above.

## Source consults

/tmp/c8_claude.txt (Claude, 712w) · /tmp/c8_ds.txt (DeepSeek, 578w) ·
ChatGPT's Godot-implementation answer (c4_gpt, architecture §) — all
2026-12-14.
