# SPEC-37: numbat-telegramd daemon
*Spec only — nothing built. Grounded in a live read of qa\numbat-os, qa\fleet, qa\decision-harness,
2026-12-15. Canon: TDLIB-DESIGN.md (consult-validated 2026-12-14) and VISION-7-DISTRIBUTED.md §4 +
§14 Stage 1.*

## 1. Goal
One always-on C daemon — `numbat-telegramd` — owns the single TDLib client and offers a permissioned
local socket, so the numbat-os kernel speaks to Telegram WITHOUT embedding tdjson or re-doing a bot
handshake per ask (today's telegram.c cost). Authority law carried unchanged: a chat, an escalation
and an approval are only real if a hash-chained LEDGER RECORD says so — never ambient state, never
chat text as proof. R0/R1 escalations stay inline-button taps (the telegram_organ precedent); the
heaviest tier that legally reaches a human needs a TYPED confirm phrase; missing tdjson or
credentials = loud refusal to start, never a silent Bot API fallback.

## 2. Current state (verified)
The C kernel at `C:/Users/aaron/qa/numbat-os/`, read today. Contracts: tiers R0-R3 (numbat.h:23),
thresholds 0.85 / 0.95 / deny ≤ 0.20 (numbat.h:14-26). Laws: the denylist is a deterministic
zero-model DENY, "no dialog, no owner click" (gate.c:122-124); R2 is NEVER allowed by a single organ
(gate.c:130-131). Plumbing: ledger.c writes one self-hashed JSON line per record (ledger.c:13-61, 8
KB cap at ledger.c:23); runner.c is fork + `/bin/sh -c` per command (runner.c:84-93, POSIX-only);
proposer.c popens the gpt-bridge Python script per ask (proposer.c:141-168) with
`-DNUMBAT_STUB_DECIDER` as offline stub (proposer.c:171-194); d1decider.c is the kernel as THIN
CLIENT to an always-on `/v1/systemone` service (d1decider.c:166-239).

- `telegram.c` / `telegram.h` — today's DIRECT-tdjson organ: dlopens tdjson (`NUMBAT_TDJSON`,
  telegram.c:307-356), then creates and destroys a FRESH client PER ASK with a full bot handshake
  (telegram.c:481-490); APPROVE/DENY buttons (telegram.c:202-257); silence = DENY
  (telegram.c:559-560); fail-closed everywhere
  (telegram.c:381-387). `main.c` — the round loop; an unavailable organ prints a loud note and falls
  back to the terminal `run? [y/N]` prompt (main.c:382-392); ledger = `<workspace>/rounds.jsonl`
  (main.c:201-202); escalations ledgered `escalate-allowed` / `escalate-denied` (main.c:394-399).
- Tests: `selftest.sh` builds three binaries — `selftest.c` 46 offline checks, `test_telegram.c` 45
  (pure builders + honest `SKIP: tdjson not present` with a fail-closed assert when absent,
  test_telegram.c:251-279), stub-loop assertions (selftest.sh:32-48). No suite for a daemon or socket.

TDLib is NOT installed on this machine (no tdjson.dll / libtdjson.so found; live path owner-gated,
TELEGRAM.md §1 + §6); api_id / api_hash / bot token do not exist yet (my.telegram.org + BotFather
are owner actions). Working precedent — `C:/Users/aaron/qa/fleet/telegram_organ.py` (LIVE Bot API
side door): inline ✅/❌ keyboard (telegram_organ.py:89-91), fail-closed everywhere, injectable
`poster` (:70), `~/.env` without overriding real env. Contract precedent —
`C:/Users/aaron/qa/decision-harness/gate.py`: denylisted patterns never reach a dialog
(gate.py:168-175). Canon — `C:/Users/aaron/qa/jev-unix/TDLIB-DESIGN.md`: Telegram is transport,
never an organ; the chat may ORIGINATE proposals, never ADJUDICATE (§a, §c); bot account, never
user (§b); callback_data carries only a server-side lookup key; pending records bind chat_id +
message_id + owner_user_id + command_hash server-side; typed confirm second factor;
edited/forwarded rejection; rate limiting + nonces; ONE daemon owning auth/polling/reconnect over
a permissioned local socket (§d, §e).

## 3. Design
### 3.1 Process shape — one daemon, local socket, ledger as the binding plane
CHOSEN: one `numbat-telegramd` process owning ONE TDLib client for life; kernels speak
newline-delimited JSON (NDJSON) over a local socket; the ledger is the binding/audit plane.
Rejections, argued from the kernel's own shapes: runner.c's per-ask child means a fresh client +
full bot handshake per ask (TELEGRAM.md §4) — Telegram is a long-lived session, not a one-shot job;
proposer.c's per-ask popen into Python is the same anti-pattern; stdin/stdout inherits both faults
and ties the daemon's life to one kernel's. d1decider.c is the winning shape — kernel = thin
client, service = always-on, boundary = JSON (d1decider.c:166-239) — the consult's choice
(TDLIB-DESIGN §e: td_receive must not be called concurrently; the session db is stateful). A
shared ledger file was rejected as the COMMAND boundary (cannot wake a blocked poller, no
liveness signal, partial-write readers) — the ledger stays the BINDING/audit plane: both sides
append hash-chained records, and the kernel re-verifies approvals against the ledger.

Socket: AF_UNIX stream by default (`--socket PATH`); `--tcp 127.0.0.1:PORT` for kernels on other
hosts. Peer auth: Linux SO_PEERCRED uid must equal the daemon's uid; Windows AF_UNIX has no peer
credentials, so a 32-hex token file (0600) lands beside the socket and the FIRST line of every
connection must be `{"auth":"<token>"}` — token required on `--tcp` everywhere. Framing: one JSON
object per newline, `id` for correlation (no Content-Length plumbing).

Typed API (the §e list): `bind_chat` is CONSOLE-ONLY (`numbat-telegramd --bind-chat <chat_id>
--owner <user_id>`) — never a socket call, never a Telegram message: a chat must not authorize
itself by DMing the bot. `send_escalation {command_hash, command, tier, verdicts, timeout_s}`
creates the pending record and returns `{esc_id, message_id, hash8, expires_at}`. `poll_approval
{esc_id, timeout_s}` blocks up to timeout, returns `{decision: approved|denied|expired, how,
command_hash, ledger_head}` — single-consumer; a second poller of the same esc_id is refused.
`send_digest` serves the watchdog; `receive_proposal {timeout_s}` is the owner free-text queue
(lowest trust, never auto-executed). The daemon is a SINGLE-THREADED event loop (socket reads +
p_recv, serialized) — TDLib's single-receiver constraint holds by construction.

### 3.2 The binding record law — server-side, hash-bound, never ambient
The daemon keeps NO authority state in memory only: at startup it REPLAYS its ledger to reconstruct
bound chats and live pending escalations; memory is a cache, the ledger is the truth. It links the
kernel's own `sha256.c` + `ledger.c` (dependency-free) — same self-hashed-line law, no new crypto.
Record kinds (one hash-chained line each; hashes only, payloads out): `chat-bind {chat_id,
owner_user_id, bound_at, bound_by}` / `chat-unbind` — the ONLY way a chat becomes serviceable;
`esc-open {esc_id, chat_id, owner_user_id, message_id, command_hash, tier, nonce, expires_at}`;
`esc-response {esc_id, how: tap-approve|tap-deny|typed-confirm|silence-expiry|rejected-<reason>,
nonce_used}` — one per inbound act INCLUDING rejections (wrong tapper, edited message, expired,
duplicate); `esc-resolved {esc_id, decision, hash_match}`; `notify-sent` — the reply leg;
`proposal-in {proposal_id, chat_id, text_hash}` — free text is never ledgered (bot chats are not
E2E encrypted, §d), only its hash; `digest-sent`.

Command text appears ONLY in the escalation message and the kernel's own rounds.jsonl (main.c:93);
the daemon's ledger carries `command_hash` + `hash8` (first 8 hex, shown to the human). Restart law:
a pending escalation survives a restart (replayed from `esc-open` + expires_at) and duplicate
updates for a resolved esc_id are ignored — VISION-7 §14.1's acceptance: restarting TDLib must not
duplicate a command execution.

### 3.3 Approval tiers — and the R-naming resolved
The kernel's R3 = denylisted = deterministic DENY with NO dialog ever (gate.c:122-124,
gate.py:168-175), so "R3 typed-confirm" (TDLIB-DESIGN §d) cannot mean the kernel's R3: nothing
denylisted reaches a button, a phrase, or a human. The second factor lands on R2 — the heaviest
tier that legally reaches the owner (a single organ may never ALLOW it, gate.c:130-131).

- R0/R1 escalation → inline ✅ APPROVE / ❌ DENY buttons; the tap decides; silence = DENY at expiry
  (telegram_organ.py:89-91 precedent, TDLib instead of Bot API).
- R2 escalation → ❌ DENY stays a button, but ✅ requires a TYPED phrase in chat: `approve <hash8>`,
  hash8 displayed in the message. A misclick or compromised client cannot approve alone; typing
  proves a human read the binding. Typed text counts only from a fresh, UNEDITED, unforwarded
  message (the recorded delta).
- Every approval is verified server-side against the pending record: bound `owner_user_id`, bound
  `chat_id`, before `expires_at` (default 300 s, telegram.h:18), nonce single-use, esc_id
  unresolved. Anything else → `esc-response rejected-<reason>`, still DENY.
- The kernel NEVER trusts the transport: `poll_approval` returns decision + `command_hash`; the
  kernel recomputes sha256 over ITS OWN command (main.c:110-116) and requires equality before
  recording `escalate-allowed`. Mismatch → `escalate-denied` + a rejected esc-response —
  TDLIB-DESIGN's "RECOMPUTED hash at execution time", kernel-side.

### 3.4 Message → decision → reply: every leg ledgered
One round trip, five legs, two ledgers, one hash-chain law: (1) `esc-open` — the ask leaves for
Telegram; (2) `esc-response` — tap / typed confirm / deny / expiry / rejection; (3) `esc-resolved` —
the verdict handed to the kernel via poll_approval (response carries the daemon's ledger head hash);
(4) `notify-sent` — the REPLY leg, the outcome message (approved / denied / expired = denied) sent
back to the chat; (5) the kernel's rounds.jsonl line (main.c:394-399, unchanged shape) gains
`esc_id` + `command_hash`, cross-referencing the two chains. Daemon ledger = `tg-ledger.jsonl` under
`--state-dir`, written with the kernel's ledger_append. V1 cross-verification = head-hash comparison
on poll; full chain re-verification is a stretch goal (§7).

### 3.5 Degraded mode — refuse loudly; the KERNEL falls back, not the daemon
Startup order, each step a loud refusal with an exit code: (1) tdjson loadable (NUMBAT_TDJSON, then
platform defaults — the telegram.c:307-356 loader reused) → else exit 2 with the NEED shopping list
(telegram.c:88-94 wording, updated); (2) credentials present (§3.6) → else exit 3, naming the
missing ones (telegram.c:358-376 pattern); (3) ledger writable + replayable → else exit 4 — a chain
that cannot be re-verified must not serve approvals; (4) socket bind + token file → else exit 5.

NO Bot API fallback inside the daemon: a second transport doubles the auth surface and makes "which
transport carried this approval" ambiguous in the audit chain — the chain must name exactly one
transport. The Bot API side door already exists as a separate lane (qa/fleet/telegram_organ.py),
never a silent substitution. The KERNEL degrades
exactly as today: with `--telegramd <socket>` and the socket absent/refused, main.c's
unavailable-organ path applies unchanged (loud note + terminal prompt, main.c:382-392, fail closed);
daemon death mid-poll = EOF = `escalate-denied` — never a hang, never an assume-yes. The old
`--telegram` direct path stays untouched as the zero-daemon mode.

### 3.6 Credentials
`NUMBAT_TG_API_ID` + `NUMBAT_TG_API_HASH` (my.telegram.org), `NUMBAT_TG_TOKEN` (BotFather),
`NUMBAT_TG_CHAT_ID` (owner chat for the console binding); read ONCE at startup. Env first; optional
`~/.env` load that NEVER overrides real env (telegram_organ.py:29-40 pattern). Never in-repo, never
in any ledger, never printed — TELEGRAM.md §5 verbatim. The TDLib session database
(`tdlib-daemon/` under `--state-dir`, 0700) is a juicy on-disk secret: the "keep it out of any
committed tree" rule (TELEGRAM.md §4). Parameters stay minimal and bot-shaped — no message
database, no secret chats (telegram.c:179-200) — but database_directory moves to the state dir and
the client is created once, not per ask.

## 4. Milestones (each runnable alone, each with a gate)
**M0 — daemon skeleton + the test seam.** The five tdjson entry points sit behind an injectable ops
table (`struct tg_ops {create,send,receive,execute,destroy}`); dlopen is one FILLER of it — the
NUMBAT_STUB_DECIDER seam (d1decider.c:241-275); a `fake_tdjson.c` test double scripts update
streams. GATE: offline `test_telegramd` green — the fake
drives a full scripted auth to authorizationStateReady; a stubbed loader proves exits 2 / 3 with
the shopping list printed; the numbat-os suite stays green.

**M1 — socket API + framing + the binding law.** NDJSON parse/encode as pure functions; bind_chat
console act; startup replay; unbound-chat refusal. GATE: socketpair-based offline tests — token
required on Windows/--tcp, bad token refused, unknown method refused, bind → restart → replay keeps
the chat bound, unbind respected, duplicate bind idempotent.

**M2 — escalation flow, R0/R1 taps.** send_escalation → buttons → tap/deny/silence; pending records
with expiry, single-use nonce, tapper+chat check, edited/forwarded rejection, duplicate-ignore,
single-consumer poll. GATE: fake_tdjson scripted tests for every outcome — approve, deny,
silence-expiry, wrong-tapper, wrong-chat, expired, double-tap, edited, forwarded, second poller
refused.

**M3 — R2 typed-confirm.** Phrase `approve <hash8>` matched against the pending record's hash8; only
fresh unedited unforwarded messages. GATE: correct hash8 approves; wrong/stale/foreign-chat phrase
rejects; a TAP on an R2 escalation NEVER approves (deny-only button); all offline.

**M4 — ledger legs + reply leg + restart law.** All record kinds wired; notify-sent outcome message;
restart mid-escalation replay. GATE: kill/restart the daemon between esc-open and the tap — replay
reconstructs the pending record, the late tap still resolves, NO second escalation message for the
same esc_id (test-named); a one-byte ledger mutation is detected at replay.

**M5 — kernel integration `--telegramd <socket>`.** Thin client in main.c beside the existing organ
choice; hash re-verification before escalate-allowed; esc_id + command_hash in rounds.jsonl legs.
GATE: numbat_stub (selftest.sh:21-23 precedent) against an in-repo FAKE daemon over a real temp-dir
socket — escalate-allowed only on scripted approve + hash match; mismatch → escalate-denied;
selftest.sh stays green.

**M6 — digest + receive_proposal + rate limiting** (the remaining deltas). Watchdog send_digest;
owner free text queued as proposal-in at lowest trust (echoed with an ID, never executed); per-chat
rate limits + nonces. GATE: a free-text "restart X" produces a queued proposal and NEVER executes;
rate-limit refusal ledgered; digest never carries secrets.

**M7 — live fire (owner-gated).** Real tdjson, real credentials, one real escalation tapped
end-to-end. GATE: both ledgers show the complete leg set for that escalation; TELEGRAM.md + README
updated with the daemon runbook (build, socket, state dir, exit codes).

## 5. Owner gates
1. **tdjson build/install** — tdjson.dll (+ DLL deps on PATH) or libtdjson.so / .so.1;
   `NUMBAT_TDJSON` override (TELEGRAM.md §1). Not present on this machine today (§2).
2. **api_id / api_hash** — my.telegram.org → API development tools.
3. **Bot token: reuse vs new bot** — DECISION NEEDED. Recommendation: a NEW dedicated bot — the
   existing token already drives a live organ (fleet watchdog escalation), and one bot = one active
   session/poller, so sharing flaps sessions. Reuse allowed if the owner prefers one bot; the
   daemon must then be the ONLY TDLib session on it.
4. **First chat binding** — the console `--bind-chat` act with the owner's chat_id + user_id (no
   chat can bind itself, §3.1).
5. **Live-fire authorization** — M7 pages the owner for real; run only on an explicit nod.

## 6. Acceptance criteria (testable done)
- Daemon refuses to start with tdjson absent (exit 2 + shopping list) and credentials absent
  (exit 3); no path in the binary speaks the Bot API (no api.telegram.org string in the tree).
- A bound chat gets escalations; an unbound chat is refused and ledgered; a restart preserves
  bindings — memory is cache, ledger is truth.
- R0/R1: tap resolves, silence resolves DENY at expiry, every resolution burns a single-use nonce
  (a replayed tap is rejected-<reason>, still DENY).
- R2: NEVER approvable by a button tap — only by a fresh unedited typed `approve <hash8>` from the
  bound owner in the bound chat (test-named law).
- The kernel records `escalate-allowed` ONLY when the poll's command_hash equals the recomputed
  hash of its own command; mismatch records `escalate-denied`.
- One round trip produces the five legs (§3.4) across both ledgers, cross-referenced by esc_id; a
  restart mid-escalation duplicates no message and no execution.
- The whole suite runs offline (fake_tdjson injected, no network, no tdjson); the numbat-os suite
  (46 + 45 checks + stub loop) stays green; the live path stays owner-gated with an honest SKIP.
- `--telegram` (direct) and `--telegramd` (daemon) both fail closed; daemon-absent prints the loud
  note and takes the terminal prompt.

## 7. Risks + open questions
- tdjson on Windows: no guaranteed prebuilt; the owner may need to build TDLib (TELEGRAM.md §1's
  DLL-deps warning). M0-M6 need nothing (fake); only M7 is blocked on it.
- Windows kernel gap (observed, NOT fixed): runner.c is fork-based (runner.c:84-93), so the KERNEL
  is POSIX-only despite README's MinGW build line (README.md:23) — that line would not link
  runner.c. telegramd needs no fork and is portable; M5 kernel tests are Linux-first. Reported,
  not fixed — boundary law.
- Two ledgers, one truth: tg-ledger.jsonl and rounds.jsonl are separate chains cross-referenced by
  esc_id; v1 verifies only the head hash on poll. Open: should the kernel re-verify the daemon's
  whole chain (it already links sha256.c)? Default: no — revisit at M4.
- Naming: TDLIB-DESIGN §d says "R3 typed confirm"; this spec maps the second factor onto R2 because
  the kernel's R3 never reaches a dialog (gate.c:122-124). If the owner wants literal "R3", it is
  a vocabulary ruling, not a code path.
- Single-chat v1 (one owner chat, one owner_user_id); multi-chat is just more chat-bind records.
  receive_proposal has no kernel entry point yet (main.c has no inbound proposal path) — M6 queues
  it; round-loop wiring is a later spec. Auth flapping if the same bot token is used elsewhere —
  the dedicated-bot recommendation (§5.3) covers it. Ledger size: 8 KB cap (ledger.c:23); daemon
  records are hashes + ids, well under it.
