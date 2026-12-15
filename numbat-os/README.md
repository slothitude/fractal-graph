# Numbat OS — the kernel in C

The Numbat OS kernel in C: the same decision contract as the Python kernel
(`../decision-harness`), ported to a second implementation language to prove
the mechanism — deny-by-default, typed decisions, calibrated authority, an
immutable ledger — is implementation-independent, not tied to Python.

Beside it now lives **numbat-telegramd** (SPEC-37): one always-on daemon that
owns the single TDLib client for life, so kernels escalate over a permissioned
local socket instead of each opening their own Telegram session.

## The kernel modules

| File | What it does |
|---|---|
| `gate.c` | denylist (deterministic zero-model DENY — no owner click in the loop), shape check (one command, no `; && \|\| \|` `` ` `` `$()` chaining), R0-R3 classifier, policy (allow floor 0.85, deny at p ≤ 0.20, R2 never allowed by a single organ) |
| `sha256.c` + `ledger.c` | one JSON line per round in `rounds.jsonl`; each line carries the sha256 of its own content with `record_hash` empty — tamper-evident append-only. The daemon writes `tg-ledger.jsonl` with the same two files, so both ledgers obey one self-hash law |
| `d1decider.c` | the typed decider: POSTs noul/choice/score questions to `/v1/systemone` over libcurl and parses the typed answers back |
| `runner.c` | fork + `/bin/sh -c` in its own process group, non-blocking output drain, group-kill on timeout. **POSIX-only by construction** — the kernel has no Windows execution path |
| `proposer.c` | one shell command per round via the gpt-bridge; never executes it, never approves itself; tolerant of fences, strict on the contract shape |
| `telegram.c` | TDLib `tdjson` escalation organ, kernel-direct (fresh client per ask) — APPROVE/DENY buttons, silence = DENY (see `TELEGRAM.md`) |
| `tgdclient.c` | the kernel's thin client to numbat-telegramd (M5, in flight): connect/auth, `send_escalation` + `poll_approval`. Trust law: the transport is never trusted — it approves only when the daemon says `approved` AND the daemon's `command_hash` equals the kernel's own recomputed sha256 of its own command; every other answer (denied, expired, pending, mismatch, EOF) is DENY |
| `main.c` | the round loop: propose → shape → denylist → classify → decide → policy → execute → ledger |

## numbat-telegramd (SPEC-37 M0-M3)

One always-on process owning ONE TDLib client; kernels speak newline-delimited
JSON over a permissioned local socket. No Bot API fallback anywhere in the
binary, ever.

| File | What it does |
|---|---|
| `tg_ops.h` + `tg_ops_dl.c` | the injectable tdjson seam — the five official entry points behind one table; dlopen is one filler of it (`NUMBAT_TDJSON` env first, then platform defaults), the same loader law `telegram.c` uses |
| `tgsock.c` | portable AF_UNIX + TCP shim: `SO_PEERCRED` auth on Linux, token-file auth on Windows and `--tcp` (Windows AF_UNIX has no peer credentials); single-threaded `select()` loop keeps TDLib's single-receiver constraint by construction |
| `tgproto.c` | pure JSON, no state: TDLib request builders (auth handshake, escalation message + inline keyboard, callback ack, outcome/digest), update parsers (taps, owner text, edits, receipts), the socket NDJSON contract, and the `approve <hash8>` phrase parser |
| `tgdaemon.c` | the §3.5 startup order, ledger replay with self-hash re-verification, the escalation state machine, injected clock for deterministic tests |
| `fake_tdjson.c` | scripted offline tdjson double — full bot auth stream, auto-receipts, queued taps/owner text/edits in wire shapes; the whole daemon runs with no tdjson and no network (the `numbat_stub` precedent) |
| `main_telegramd.c` | console acts + env-first credentials |

The laws it enforces:

- **The ledger is the truth, memory is a cache.** Authority state lives in
  `tg-ledger.jsonl` (state dir), hash-chained with the kernel's own
  `ledger.c`, replayed and re-verified at startup. Record kinds: `chat-bind` /
  `chat-unbind`, `esc-open` (hash8 + tier + nonce + expiry), `esc-response`
  (tap-approve / tap-deny / typed-confirm / silence-expiry / rejected-<reason>),
  `refused`, plus the M4-M6 legs landing now (`esc-resolved`, `notify-sent`,
  `digest-sent`, `proposal-in`).
- **Tiers decide the interaction.** R0/R1 get one row of ✅ APPROVE / ❌ DENY
  buttons. R2 gets a **DENY-ONLY keyboard** — a tap can never approve R2; the
  owner types `approve <hash8>` (the 8-hex prefix of the command's sha256).
  Silence = DENY (300 s default). Rejections are table-green: wrong tapper,
  wrong chat, expired, double-tap, edited, forwarded, hash mismatch; R3 never
  reaches a dialog at all.
- **bind_chat is a console act.** `--bind-chat CHAT_ID --owner USER_ID` writes
  the chat-bind record and exits — never a socket call, never a Telegram
  message. A chat must not be able to authorize itself by DMing the bot.
- **Startup fails loud.** Exit 2 (tdjson/transport unusable) · 3 (credentials
  missing — named, never printed) · 4 (ledger not writable/replayable — a
  chain that cannot be re-verified must not serve approvals) · 5 (socket bind
  / token file failed). Each refusal prints its reason and the exact shopping
  list.
- **Credentials never touch the repo.** `NUMBAT_TG_API_ID` /
  `NUMBAT_TG_API_HASH` / `NUMBAT_TG_TOKEN` / `NUMBAT_TG_CHAT_ID` are read
  env-first; an optional `~/.env` fills gaps and NEVER overrides real env.
  Values are never printed, never ledgered.

### Run

```sh
./numbat-telegramd                                   # serve <state-dir>/telegramd.sock (state dir default tg-daemon-state)
./numbat-telegramd --bind-chat CHAT_ID --owner USER_ID   # console act: ledger record + exit
./numbat-telegramd --tcp 127.0.0.1:PORT              # kernels on other hosts
./numbat-telegramd --require-token                   # force token auth even where peer creds exist
```

And the kernel side (M5, landed — `tgdclient.c` in the tree, `--telegramd`):

```sh
./numbat --goal "..." --telegramd /path/to/telegramd.sock
```

## Build — the honest matrix

Linux (Lappy gcc — the build that is green):

```sh
gcc -O2 -Wall -o numbat *.c -lcurl -ljson-c -ldl
gcc -O2 -Wall -DNUMBAT_STUB_DECIDER -o numbat_stub *.c -lcurl -ljson-c -ldl
gcc -O2 -Wall -o numbat-telegramd tg_ops_dl.c tgsock.c tgproto.c tgdaemon.c \
    main_telegramd.c sha256.c ledger.c -ljson-c -ldl
./selftest.sh
```

The stub builds swap the decider/proposer (kernel) and tdjson (daemon) for
fixed offline doubles, so the full loop and the full daemon run with no
network and no model.

Windows — real now, with its limits stated plainly:

```sh
bash build_windows.sh        # or: build_windows.cmd from cmd.exe / double-click
```

- **The daemon leg builds and grades on Rog** (MinGW-Builds gcc 15.2.0,
  verified 2026-12-15): `numbat-telegramd`, `telegramd_stub`, and the offline
  suites all build against the **pinned vendored json-c**
  (`vendor/build_jsonc.sh` — json-c 0.19, tag `json-c-0.19-20260627`,
  sha256 `37ad02...4e26de`, static `libjson-c.a`, binaries gitignored). The
  SPEC-38 M5 C-client leg (`test_c_vectors.c` + the vendored oracle copy at
  `fixtures/c-vectors.jsonl`) builds and grades here too — loopback sockets
  via `tgsock.c`, so it needs no libcurl.
- **The kernel is POSIX-only.** `runner.c` forks and runs `/bin/sh -c`; there
  is no Windows runner, so a `numbat.exe` link line would not link. Reported,
  not fixed (boundary law — a separate future decision). `d1decider.c` and
  `main.c` additionally need libcurl (absent from the MinGW toolchain), and
  `main.c` uses the POSIX two-arg `mkdir(2)`.
- **The exit-2/exit-3 spawn gates SKIP on Windows** (they need POSIX process
  spawning); every other check runs for real. This one honest gap is why the
  Windows counts sit below Lappy's.
- The two port fixes that made this leg real: `accept_new` now ACCEPTS
  Windows AF_UNIX clients into the token law (it used to refuse them —
  "no peer credentials" — locking every Windows client out; `tgdaemon.c`),
  and the test harness speaks that law (`{"auth":token}` once per
  connection, like the kernel's own `tgdclient.c` does).

## Testing

Both legs always rebuild first (a stale binary never grades itself).

**Linux** (`./selftest.sh`, Lappy gcc — the graded build): **360 PASS,
0 FAIL** — 46 kernel (sha256 FIPS vectors, denylist/shape/classify/policy,
ledger self-hash) + 44 telegram organ payload builders + 234 daemon checks
(startup gates, auth, binding, tiers, replays, sockets, fake tdjson, ledger
legs) + 36 kernel-client checks, including the POSIX-only spawn gates. The
SPEC-38 M5 c-vectors leg below adds **15 more** (14 binary checks + 1
oracle-drift cmp) — graded green on Rog's MinGW; the Lappy re-grade is the
same sources and is pending a Lappy pass.

**Windows** (`bash build_windows.sh`, Rog MinGW — the same tree, 2026-12-15):
**344 PASS, 0 FAIL** + the real-tdjson smoke — 46 + 44 + 230 (daemon; the
spawn gates SKIP honestly) + 9 kernel-client law checks (spawn gates SKIP
honestly) + **15 c-vectors checks** (14 in `test_c_vectors` + 1 fixture-vs-
oracle cmp), and `tdjson_smoke` loads the vendored `tdjson.dll` for real
("loaded: all five tdjson entry points resolved", TDLib **1.8.71**).

Everything runs offline: fake tdjson + real local sockets + injected clock;
no test touches the network and nothing executes outside a temp sandbox. The
live Telegram path is owner-gated — M0-M6 need no credentials at all, and the
organ suite prints `SKIP: tdjson not present` and asserts fail-closed when the
library is absent.

## SPEC-38 M5 — the C client leg (the Python-sealed c-vectors oracle)

The M5 gate: "C client round-trips a Python-sealed envelope and verifies the
signature in C (byte-identical canonical JSON)". `test_c_vectors.c` is that
proof, offline, per key family (task key + authority token):

| File | What it does |
|---|---|
| `test_c_vectors.c` | re-serializes each pinned envelope minus its signature into the canonical bytes (`test_c_vectors.c`'s own serializer: sorted keys, compact separators, non-ASCII raw, CPython shortest-repr floats) and requires **byte equality** with the vector's `canonical_json`; recomputes `envelope_hash = sha256(bytes)` and `signature = sha256(bytes ‖ key_bytes)` with the kernel's own `sha256.c`; flips one body byte (hash AND signature must break) and re-signs with the other family's key (must not verify); then round-trips the sealed envelope over loopback `POST /v1/messages HTTP/1.1` to a stub receiver that re-parses the WIRE bytes, rebuilds the canonical bytes from those alone, re-verifies hash + signature, and answers `202 {"ok":true,...}` per SPEC-38 §3.2 |
| `fixtures/c-vectors.jsonl` | a byte-identical copy of `../numbat-protocol/c-vectors.jsonl` — **the Python-sealed oracle and single source of truth; C never regenerates it**. Both suite scripts `cmp` the copy against the oracle when that tree is beside this one and FAIL on drift, so the fixture cannot rot silently; with the oracle tree absent the suite says so in a NOTE and still grades the staged fixture; with the fixture absent the suite prints an honest SKIP and the leg does NOT run |

Where it runs: the wire leg rides the kernel's own `tgsock.c` shim (loopback
TCP, ephemeral port, one process — the request fits the socket buffers, so a
`select()` loop plays the receiver) because the MinGW toolchain ships no
libcurl; on Linux the same `selftest.sh` line builds it against the distro
json-c. The signature scheme replicated is `protocol.py`'s exactly: a plain
keyed sha256 (`sha256(canonical body bytes ‖ key utf-8 bytes)`, hex lower —
NOT HMAC), key = the raw bytes of the family key, hex-encoded in the vector
file, never on the wire.

## M7 — live fire (owner)

**You run this; the scripts only prepare and print.** Nothing in the repo
ever sends to Telegram on its own, and no credential is ever printed.

```sh
./livefire.sh            # gated walkthrough — every step asks y/N, N aborts clean
./livefire.sh --dry-run  # print the whole walkthrough, run + prompt nothing
./livefire.cmd           # same from cmd.exe (Git Bash does the real work)
```

The sequence (the script prints each command at its step; you run it):

1. **tdjson seam** — `tdjson_smoke` loads the real vendored library,
   credential-free. Windows: `vendor/tdjson/tdjson.dll` (staged, TDLib
   1.8.71). Lappy: stage `libtdjson.so` there first (TELEGRAM.md §1).
2. **credentials exist** — `NUMBAT_TG_TOKEN` / `NUMBAT_TG_API_ID` /
   `NUMBAT_TG_API_HASH` in `~/.env` (or real env); presence checked, values
   never read or shown. `NUMBAT_TG_CHAT_ID` is needed for step 4.
3. **start the daemon** — `./numbat-telegramd` (on the POSIX host — the
   kernel is AF_UNIX-only and POSIX-only, so daemon + kernel live on ONE
   host, Lappy). Success: `serving tg-daemon-state/telegramd.sock ... bound
   chat 0`. Failure: loud exit 2/3/4/5 + shopping list, fail-closed.
4. **console bind** — `./numbat-telegramd --bind-chat <CHAT_ID> --owner
   <USER_ID>` (daemon NOT running; it is a ledger act + exit). Success:
   `chat <CHAT_ID> bound to owner <USER_ID>` + a `chat-bind` record.
5. **the real tap trigger** — with the daemon running:
   `./numbat --goal "escalate: M7 live fire" --rounds 6 --workspace ws-m7
   --telegramd tg-daemon-state/telegramd.sock`. The `escalate:` goal marker
   drives round 1 into an R2 escalation — the bot messages your chat with
   the command, a DENY-only keyboard, and the typed-phrase instruction.
6. **your act** — R2 approves ONLY by typing the phrase the message shows
   (`approve <hash8>`); a tap can never approve R2. R0/R1 (future runs) are
   ✅/❌ taps. Silence 300 s = DENY. Nothing else approves: wrong tapper,
   wrong chat, expired, double-tap, edited, forwarded, wrong hash8 — every
   rejection is ledgered `esc-response rejected-<reason>`.

**Success** (the chain, in order): `esc-open` → `esc-response`
(typed-confirm) → `esc-resolved` → `notify-sent` → the kernel prints
`escalate-allowed`, runs the approved command (`curl --version`), finishes
green; every leg carries `esc_id` + `command_hash` in `rounds.jsonl` and
`tg-ledger.jsonl`.

**Failure**: the kernel prints `escalate-denied` (+ reason) or
`escalate-refused`; the daemon ledgers the rejection leg; daemon death
mid-poll = EOF = DENY; nothing runs through the owner lane. Stop = Ctrl-C
the daemon; re-attempt = re-run step 5 (a resolved esc_id never re-opens).

Everything runs offline: fake tdjson + real local sockets + injected clock;
no test touches the network and nothing executes outside a temp sandbox. The
live Telegram path is owner-gated — M0-M6 need no credentials at all, and the
organ suite prints `SKIP: tdjson not present` and asserts fail-closed when the
library is absent.

## Live-fire status

- The d1 lane has live evidence: a 6-round drive on Lappy — 1 allow, 3
  escalate-allowed, 1 chaining refusal caught by the shape gate, finish
  verified at p 1.00 — with the d1 decider on Rog answering typed questions
  over the LAN.
- tdjson is staged for the daemon: `vendor/tdjson/` — tdjson.dll plus its
  libssl/libcrypto/libz deps, the ForNeVeR/tdlib.native 1.8.71 prebuilt,
  digest-verified at stage time. `vendor/` is gitignored; binary blobs never
  enter the tree. `tdjson_smoke.c` proves the dlopen seam against the real
  library with zero credentials and no Telegram session.
- The bot exists (sloth_numbatbot); its token/api_id/api_hash live only in the
  owner's env, never in the repo (`TELEGRAM.md` §5).
- **M7 is partial (2026-12-15):** the bind and a live round trip have
  happened — the Lappy daemon ledger carries `chat-bind` and real
  escalation legs (`esc-open` → `esc-response` → `esc-resolved` →
  `notify-sent`) plus the chat lane (`proposal-in` / `digest-sent`);
  the negative pair is parked by the owner. The daemon and the chat
  brain run now in tmux — see "Live on Lappy" below.

## What's next

- **M4-M6 (in flight):** every §3.4 leg a hash-chained ledger record plus the
  outcome reply leg (M4); the kernel's `--telegramd <socket>` thin client
  (M5); `send_digest` + `receive_proposal`, per-chat anti-flood and
  burn-once nonces (M6).
- **M7 — owner live-fire gate:** real tdjson, real credentials, one real
  escalation tapped end to end.
- **The wire peers:** SPEC-38's `numbat-protocol` agent server
  (`../numbat-protocol/README.md`) is the other half of the fleet; the C
  kernel proposer becomes an M5 agent there once it speaks the envelope —
  canonical JSON + sha256, which this tree already links.
- Spec board: `../jev-unix/SPECS/SPEC-37-telegramd.md` (index:
  `../jev-unix/SPECS/INDEX.md`).

## tg_interactive.py — the chat brain (two-way Telegram, beside SPEC-37)

The owner directive: the sloth_numbatbot chat becomes TWO-WAY — the owner
types a message, Numbat answers in the chat. `tg_interactive.py` is the
loop that does it, running on Lappy beside `numbat-telegramd` (Python 3,
stdlib only, no new dependencies):

```sh
python3 tg_interactive.py          # Ctrl-C stops; every refusal is logged, never fatal
```

**The truth from the C code** (`tgdaemon.c` M6): the proposal queue
RETAINS THE RAW TEXT — `struct tg_proposal.text[1024]` — and
`receive_proposal` echoes `{proposal_id, chat_id, text, text_hash, ts}`
(the honest empty is `proposal_id 0 + timeout:true`; a second waiter is
refused — single consumer). Only the HASH reaches the ledger
(`proposal-in` carries `proposal_id` / `chat_id` / `text_hash`, never the
text). So the brain answers real free text; **there is no daemon gap**.

The loop, one proposal at a time:

1. `receive_proposal` — blocking-with-timeout (25 s + transport slack,
   the `tgdclient.c` slack law).
2. **The guard** — the proposal's `chat_id` must be the bound chat
   (`NUMBAT_TG_CHAT_ID`, else pinned from the first `send_digest`
   response, which echoes the chat the daemon actually delivered to).
   The daemon already refuses unbound text (`unbound-chat-text`, refused
   AND ledgered); this is the module's own belt-and-braces on top.
3. **The brain** — ONE chat completion to llama-swap's generative
   resident (`http://192.168.0.33:8180/v1/chat/completions`, model
   `NUMBAT_CHAT_MODEL` default `qwen4`, terse system prompt). Inference
   consumption only — llama-swap config and the GPU queue are never
   touched.
4. `send_digest` — the answer (capped at 2000 chars, under the daemon's
   `req->text[2048]` so the owner reads exactly the text the daemon
   hashes) lands in the chat; the ledger binds it as `digest-sent` +
   `text_hash`. The owner's typed messages are the test path: their own
   messages to themselves, through their own daemon.

**The fallback (dormant)**: if a proposal ever arrives with no usable
text — today's daemon never does this, but a future one might — the bot
answers a read-only STATE digest built from `tg-ledger.jsonl` (record
counts, last escalation, last act, refusals) and logs `DAEMON GAP`
loudly for a C-side follow-up. The ledger is read, never written.

The laws it keeps:

- **No Bot API fallback** — the daemon is the only road to Telegram.
- **Two methods, nothing else** — `receive_proposal` + `send_digest`
  only; `bind_chat` stays console-only and the escalation lane stays the
  kernel's.
- **Credentials never printed** — the token is validated hex-only before
  it is sent (`tgdclient.c`'s refuse-garbage law) and never logged.
- **Errors fail open** — brain outage, refused digest, rate limit, EOF:
  logged, loop continues; EOF reconnects with backoff; a bad token is
  loud at startup.

| Env | Meaning (env-first, the `main_telegramd.c` law) |
|---|---|
| `NUMBAT_TGD_SOCKET` | AF_UNIX path (default `<numbat-os>/tg-daemon-state/telegramd.sock`) |
| `NUMBAT_TGD_TCP` | `host:port` (wins over AF_UNIX) |
| `NUMBAT_TGD_TOKEN` / `NUMBAT_TGD_TOKEN_FILE` | explicit token, or the daemon's `<socket>.token` |
| `NUMBAT_CHAT_MODEL` | brain model (default `qwen4`) |
| `NUMBAT_CHAT_URL` | brain endpoint (default llama-swap `:8180/v1/chat/completions`) |
| `NUMBAT_TG_CHAT_ID` | the bound chat, for the send guard |
| `NUMBAT_CHAT_LEDGER` | ledger path for the fallback state digest |

### Live on Lappy — the deployed reality (2026-12-15)

The chat brain is not a plan: it runs now, on Lappy, in two tmux sessions.

- **tmux `m7`** — `numbat-telegramd` against the REAL tdjson
  (`NUMBAT_TDJSON=.../libtdjson.so`), state dir `/tmp/m7/tdlib-db`,
  socket `/tmp/m7/tgd.sock`; credentials come from `~/.env` and are
  never printed.
- **tmux `tgchat`** — `tg_interactive.py`, env-driven:

  ```sh
  NUMBAT_TGD_SOCKET=/tmp/m7/tgd.sock \
  NUMBAT_CHAT_MODEL=minicpm5 \
  NUMBAT_TG_CHAT_ID=<bound chat> \
  python3 tg_interactive.py
  ```

  (the live brain is `minicpm5` — the RAM-resident model; `qwen4`
  stays the file default)

The live `tg-ledger.jsonl` proves both lanes: `chat-bind`, the chat
round trip (`proposal-in` / `digest-sent`), and the escalation legs
(`esc-open` → `esc-response` → `esc-resolved` → `notify-sent`).

Two laws the live drive taught:

- **The queue carries the text** (`tgdaemon.c`): proposals RETAIN the
  raw text (`struct tg_proposal.text[1024]`); `receive_proposal` echoes
  it; only the hash reaches the ledger. The brain answers real free
  text — no daemon gap on the happy path.
- **The timeout law: 300 s.** `BRAIN_TIMEOUT_S = 300` — a llama-swap
  model reload under churn takes 15 s to ~4.6 min, and the old 90 s
  default killed a live brain mid-reload ("brain down for proposal 2
  (TimeoutError)", 2026-12-15). 300 s is the reload window, not a guess.

Known daemon gaps (noted for C-side follow-up; none fatal):

1. **No peek/requeue** — `receive_proposal` consumes; a proposal pulled
   but never answered cannot be put back.
2. **1023-char truncation** — proposals cap at `TG_PROPOSAL_TEXT`
   (1023); longer owner messages lose their tail.
3. **Single-chat v1** — one bound chat is served; no multi-chat routing.
4. **No state lane** — the brain cannot ask the daemon for state; the
   fallback digest reads `tg-ledger.jsonl` read-only instead.
5. **Single consumer** — a second `receive_proposal` waiter is refused;
   one brain owns the queue.

Tests: `test_tg_interactive.py` — **21 PASS, 0 FAIL**, PURE (a scripted
fake socket, the `fake_tdjson` precedent, plus an injected brain
function): proposal → brain → digest end to end, honest empty poll,
brain down → logged + loop continues, answer cap, refused digest,
fallback state digest + gap log, wrong-chat guard, chat pinning, EOF
reconnect, hex-token refusal, credentials-never-in-logs, config law. No
test touches a live socket or live HTTP.

Root index: [`../README.md`](../README.md).
