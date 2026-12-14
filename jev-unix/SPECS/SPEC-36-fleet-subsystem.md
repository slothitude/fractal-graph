# SPEC-36: numbat-fleet subsystem

*Spec only — nothing built here. Grounded in a live read of qa\fleet,
2026-12-15. Canon inputs: VISION.md and VISION-7-DISTRIBUTED.md.*

## 1. Goal

qa\fleet is a bag of working organs — observe, ops, watchdog, two
deciders, telegram, minion — each individually tested and one proven
live, but nothing declares them as ONE system. SPEC-36 specs the
subsystem that makes them one thing: a fleet registry (every organ
declared once: name, kind, transport, health probe, escalation path), the
observe -> decide -> act loop formalized under a deny-by-default risk
tier vocabulary, capacity awareness per VISION-7, and the subsystem's own
hash-bound ledger. The watchdog becomes the first resident citizen of
that loop, not the whole system. Unification first, growth later.

## 2. Current state (verified)

Run 2026-12-15: `C:/Python313/python.exe -m pytest -q` in
C:/Users/aaron/qa/fleet = **28 passed in 0.14s** (17 in test_fleet.py +
11 in test_minion_organ.py). All offline: every seam is injectable
(probe, decider, verifier, netstat text, telegram poster, minion runner).
Note: README.md:59 still says "Tests — 17/17" — stale count, reported
here, not fixed (boundary law: this spec only writes one file).

What exists TODAY, per organ:

| Role | File | What it is |
|---|---|---|
| Sensor | qa\fleet\observe.py | `fleet_snapshot` (observe.py:93) — pure-read rows: HTTP health GET with TCP fallback (observe.py:40-66), plus a host row reading C: free disk (<5GB = "low disk", observe.py:33-34). Nothing writes, kills, or restarts. |
| Action registry | qa\fleet\ops.py | `OPS` allowlist of exactly 3 ops (ops.py:35-63): restart_d1_rog (tier R2, kill the :8081 LISTENING PID + relaunch d1-2B detached, verify /health within 90s), restart_green_chicken_rog (R2, :8082), cleanup_tmp_gym (R1, rmtree Temp/gym_typed*, no verify — clean exit decides). `get_op` refuses unknown names (ops.py:98-107); `find_pid_by_port` parses netstat -ano LISTENING rows with the colon anchor (ops.py:68-95). |
| Loop | qa\fleet\watchdog.py | `run_watchdog` (watchdog.py:247-404): observe -> match_op -> decide -> `watchdog_policy` -> `_execute_op` -> verify -> ledger. Policy (watchdog.py:64-79): EXECUTE at p_yes >= 0.90 AND risk <= 2; 0.70-0.90 = SKIP_UNCERTAIN -> owner path; else SKIP_UNSAFE; None fails closed. Escalations dialog|telegram|none (watchdog.py:56). Kills are PRECISE-PID (netstat -> taskkill /F /PID, watchdog.py:204-244), never /IM — d1 and green-chicken are the same llama-server.exe. Ledger is optional-by-default: None tolerated (watchdog.py:284-285). |
| Decider (llama) | qa\fleet\llama_decider.py | `LlamaDecider` (llama_decider.py:47-124): chat-wraps any OpenAI-compatible endpoint (default qwen35-4b on Lappy :8180, llama_decider.py:52-53) into a jev_abi DecisionResult; think OFF per owner law (llama_decider.py:91); tolerant JSON pull (llama_decider.py:32-44); single site by construction; poster injectable. |
| Decider (d1) | qa\decision-harness\drive_d1.py:29 | `RogTypedDecider` — d1-2B on Rog :8081/v1/systemone (drive_d1.py:22). Lives in the sibling package, not in fleet\ — nothing in fleet imports it yet. |
| Escalation | qa\fleet\telegram_organ.py | `telegram_ask` (telegram_organ.py:68-141): Telegram Bot API over stdlib HTTPS — sendMessage inline keyboard, getUpdates callback polling, editMessageText; token/chat from env or ~/.env without overriding real env (telegram_organ.py:29-51). Silence, deny, or ANY failure returns False — fail closed (telegram_organ.py:141). |
| Executor | qa\fleet\minion_organ.py | `MinionOrgan` (minion_organ.py:90-147): minion-c on Lappy over SSH, one task / one process / hard timeout, read-only capability grant (minion_organ.py:48), POSIX single-quote escaping (minion_organ.py:76-87); exit codes and stdout are OBSERVATIONS, `verified` stays False by construction (minion_organ.py:108-129); a registry-shaped manifest already exists via `register()` (minion_organ.py:131-147). |
| Ledger | qa\decision-harness\rounds.py | `RoundLedger` (rounds.py:30-62) over jev_abi's append-only hash-chained Ledger: every round gets ts + command_hash (sha256) and the chain does the rest. The watchdog already writes rows with gate_mode "watchdog" (watchdog.py:61, 304-397). |

Live evidence: d1 was killed by hand (PID 32476) and the watchdog healed
it back, verified on /health, qwen35 p_yes 0.95 — after the framing fix
(README.md:66-73): a bare "should we restart?" got a NO from the 4B organ;
the operational-context framing in `_questions` (watchdog.py:124-142) is
part of the gate's duty. That incident is the proven case for precise-PID
kills and organ-based escalation.

What is MISSING: no registry declaring the ORGANS (ops.py declares only
ACTIONS); two deciders with no common declaration; tier labels
inconsistent (local restarts R2, local cleanup R1); VISION-7 capacity
nowhere in code; the loop's ledger optional; no replay. Reported quirk:
telegram_organ.py:96-97 reads `return _api(...) if False else
_raw_call(...)` — the `_api` branch is dead code; behaviour is correct,
flag for cleanup next touch. Not fixed here.

## 3. Design

### 3.1 The fleet registry (fleet_registry.py)

One declaration per organ. The registry IS the allowlist, mirroring
ops.get_op's deny-by-default: `get_organ(name)` raises on anything not
declared; `register()` refuses a second declaration of the same name and
refuses ANY R3 entry outright.

    {
      "name": "observe-rog",                 # unique
      "kind": "sensor" | "decider" | "actuator" | "escalation" | "executor",
      "host": "rog" | "lappy" | "ryan" | "pi",
      "transport": "local-proc" | "http" | "ssh" | "bot-api",
      "health_probe": {"health_url": ..., "port": ...} | None,
      "risk_tier": "R0".."R3",
      "escalation_path": "telegram" | "dialog" | "none",  # actuators only
      "capacity": {...},                     # see 3.4
      "make": <callable -> organ instance>,  # injected; zero I/O at import
    }

Seeded from exactly what exists today, nothing invented: observe-rog
(sensor, R0); d1-rog and llama-lappy (deciders, R0 — deciding never
mutates); restart_d1_rog / restart_green_chicken_rog / cleanup_tmp_gym
(actuators); telegram-owner (escalation); minion-c-lappy (executor, R2).
minion_organ.register() (minion_organ.py:131-147) already carries
proves / requires / risk_note — the registry folds that shape in.

### 3.2 The loop, formalized (fleet_loop.py)

One cycle, seven steps — the same order the watchdog already runs:

1. OBSERVE — every sensor organ contributes snapshot rows.
2. PROPOSE — the deterministic "rule" proposer (which registered op
   matches a down row; match_op's port/name logic moves here unchanged,
   watchdog.py:91-104).
3. DECIDE — one decider organ answers the typed questions (noul authorize
   + score risk) over the UNTRUSTED-wrapped state (watchdog.py:145-157)
   with the operational-context framing rule intact (watchdog.py:124-142).
4. AUTHORIZE — watchdog_policy unchanged (watchdog.py:64-79), PLUS the
   tier rule below; the tier rule can only make things stricter.
5. ACT — the matched actuator organ executes (the kill_port + start_cmd
   precise-PID shape stays verbatim, watchdog.py:204-244).
6. VERIFY — the op's verify definition (health URL polled within deadline,
   or clean runner exit), verifier injectable.
7. RECORD — one ledger event per step that did anything.

The watchdog becomes the first resident citizen: run_watchdog is WRAPPED,
not rewritten — its escalation=telegram path (watchdog.py:348-350) is the
existing proof that escalation is just another organ.

Tier vocabulary (the deny-by-default vocabulary) and authority mapping:

| Tier | Meaning | Authority |
|---|---|---|
| R0 | observe — read-only | no approval needed, always runs |
| R1 | mutation on the declaring host (restart a local service, temp cleanup) | auto-runs only under the existing floors: p_yes >= 0.90 AND risk <= 2 |
| R2 | cross-machine effect (SSH to another host; anything reaching Lappy/Ryan/Pi) | NEVER auto-runs; requires owner approval through a registered escalation organ, else skip |
| R3 | destructive (delete/format/disk-wide) | not registrable — the registry refuses, like get_op refuses unknown names |

Migration note: ops.py:37 and ops.py:46 mark the Rog-local restarts R2
today, while cleanup_tmp_gym is R1 (ops.py:57). Under this vocabulary a
Rog-local restart is R1 — same class as the cleanup. Re-tier them to R1
and keep the organ's risk score as the second gate; the direction is
tightening (R2 in the new sense always needs the owner). No op today
crosses a machine boundary inside the loop, so nothing changes silently.

### 3.3 The subsystem's ledger

Reuse RoundLedger / jev_abi's hash-chained append-only Ledger — no new
chain format. Additions: gate_mode "fleet" for loop events beyond the
existing "watchdog" rows; event kinds: registry-change, probe, decision,
act, verify, escalate. The ledger becomes a REQUIRED parameter of
fleet_loop.run — unlike run_watchdog's tolerated None (watchdog.py:284) —
per VISION-7's failure table: "Ledger unavailable -> stop unaudited side
effects". `replay(path)` re-verifies the hash chain and rebuilds the
per-run summary counts (healed / skipped / verify-failed) from events.
Per VISION-7's distributed rule, journals stay per-host; no cross-machine
single chain in this spec.

### 3.4 Capacity awareness (from VISION-7)

A static capacity table in the registry, honest about today:

| Host | Capacity class | What fits there |
|---|---|---|
| Rog | CPU-only (Z1 Extreme, 8c/16t) | d1-2B + green-chicken as CPU llama-servers (-ngl 0, ops.py:41, ops.py:51), the watchdog, sensors |
| Lappy | GPU 6GB + 40GB RAM | llama-swap :8180 (qwen35-4b decider), minion-c; anything GPU goes through the gpu-manager queue law |
| Ryan | idle (16GB, 468GB NVMe) | spare worker; no organs declared today |
| Pi | OFFLINE | VISION-7 wants it as control node — deferred, not a SPEC-36 dependency |

The registry carries host + capacity on every declaration so the loop can
answer "what fits where". Capacity-aware PLACEMENT decisions (a choice
question over hosts) are NOT built in this spec — declarations only.

## 4. Milestones (each runnable alone, each with a gate)

M0 — fleet_registry.py + tests. Seed the seven declarations above as
pure data with injectable make(); zero I/O at import; no network.
GATE: offline tests — unknown-name refusal, duplicate-name refusal, R3
refusal, declaration-shape validation; the existing 28 tests still pass.

M1 — tier migration + tier-authority rule. Re-tier the three ops
(restarts -> R1), add the tier rule beside watchdog_policy.
GATE: tests proving an R2 action can never EXECUTE without an approved
escalation, an R3 can never register, an R1 still auto-heals under the
floors; one live d1 restart (the PID-32476 class case) on Rog: hand-kill
the :8081 listener, one cycle, healed and verified on /health.

M2 — fleet_loop.py with the watchdog as citizen one. Wrap run_watchdog;
loop steps 1-7 map onto existing code paths unchanged.
GATE: loop tests with fake sensor/decider/actuator organs reproduce
healed / skip / verify-failed exactly as run_watchdog does today; all 17
watchdog tests stay green; ledger=None now raises in the loop (tested).

M3 — fleet ledger + replay. Event kinds wired into the loop;
replay(path) verifies the chain and rebuilds summary counts.
GATE: verification passes on a recorded journal; replay reproduces the
same healed/skip/verify-failed counts the run returned; a one-byte
mutation is detected; all offline.

M4 — telegram as a registered escalation citizen + the capacity table.
telegram-owner and minion-c-lappy declarations completed with host and
capacity; config resolution stays in ~/.env (telegram_organ.py:43-51).
GATE: offline telegram tests (poster injected) prove fail-closed on
silence/deny/error; ONE live single-button approval with the owner
present (owner gate — one message, one tap).

M5 (optional, owner-gated) — a second host joins: one sensor or executor
organ on Lappy or Ryan over SSH, declared cross-machine.
GATE: injected-runner tests for the SSH shape; one live bounded minion
run (read-only grant) recorded in the ledger as R2 with owner approval.

## 5. Owner gates

1. Telegram bot token placement — stays in ~/.env
   (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID) exactly as
   telegram_organ.py:43-51 reads it today; nothing token-shaped ever
   enters the repo or the registry file. A NEW bot or chat is an owner action.
2. Cross-machine SSH keys — minion-c-lappy already relies on existing
   key auth to Lappy (minion_organ.py:40). Any NEW key for Ryan or Pi is
   an owner action; M5 needs one only if Ryan joins.
3. Turning the watchdog from on-demand into a resident scheduled loop on
   Rog (cron / Task Scheduler) — not in any milestone until the owner says.
4. Any future op that smells like R3 — refused by design; if one is ever
   wanted it is a new spec, not a registry edit.

## 6. Acceptance criteria (testable done)

- Every fleet organ is reachable only through the registry: get_organ on
  an unknown name raises; register of a duplicate name or an R3 raises.
- Tier rule: an R2 declaration can never produce EXECUTE without an
  approved escalation-organ True in the same cycle (property test over
  injected policies); an R3 never exists to test.
- fleet_loop.run with ledger=None raises; with a ledger, every action
  cycle appends exactly one act event and one verify event.
- replay(journal) after N cycles reproduces the same summary counts the
  run returned; mutating any byte of any record makes verification fail.
- The full suite runs offline: `python -m pytest -q` in qa\fleet passes
  with no network (organs injected), count >= 28.
- The live d1 heal stays reproducible: hand-kill the :8081 listener, one
  cycle with a real decider, d1 back on /health within the op's 90s,
  ledger shows decision -> act -> verify.
- Laws hold and are test-named: fail-closed telegram (silence/deny/error
  = no execution), bounded minion execution (one task, hard timeout,
  read-only grant), no raw GUI driving (escalation via the harness ask
  protocol or telegram buttons only; nothing moves a mouse), tests
  no-network.

## 7. Risks + open questions

- Stale README: README.md:59 says "Tests — 17/17"; reality is 28 (17+11).
  Reported, not fixed — a docs touch in M0 would fix it if the owner nods.
- telegram_organ.py:96-97: `return _api(...) if False else _raw_call(...)`
  — dead branch; correct behaviour, confusing shape; cleanup next touch.
- Ledger-history semantics: old rows record the restarts as tier "R2";
  after migration new rows say "R1". Replay must never re-interpret
  history — read each row's recorded tier string as-is; gate_mode already
  separates "watchdog" rows from gate.apply_policy rows, "fleet" joins them.
- Today the loop auto-executes R2-labelled restarts via RISK_CEILING=2
  (watchdog.py:49). Re-tiering to R1 keeps that behaviour, but the
  organ's risk SCORE remains the real brake, and the ensemble gate stays
  deliberately OUT of the single-organ loop (watchdog.py:3-9) — a stubborn
  organ rating a bad restart risk=1 is the known limit: policy, not
  ensemble, is the ceiling here.
- LlamaDecider is single-site by construction (llama_decider.py:48) while
  `_extract` takes min-p across sites (watchdog.py:107-121). Fine today;
  a multi-site fleet decider needs an agreement spec first (deferred).
- Windows-only action shapes (netstat / taskkill / `start "" /B`,
  ops.py:39-52) are non-portable; M5's cross-host ops need per-host
  adapters, not string reuse. Pi is offline, so VISION-7's
  Pi-as-control-node layout is not a SPEC-36 dependency; if the Pi
  returns the registry gains a host row and nothing else moves.
- Open question for the owner: should escalation organs themselves be
  observed (is the ask-for-help channel itself healthy)? The registry can
  carry a health_probe for telegram-owner, but probing it sends a real
  message. Undecided — default is no probe on escalation organs.
