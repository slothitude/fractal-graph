# RUNBOOK — verified live-d1 run + telegramd M7 live fire

Composite of the three judges' procedural consults (gpt / claude /
deepseek, 2026-12-15, 26 KB raw in ~/consult_two_decisions_*.txt).
Unanimous verdicts: "quiet window" is NOT an approach (luck is not
verification) — temporary exclusive residency is the plan. Live fire is
a go behind the gates below. States are three and never merged:
OFFLINE_VERIFIED ≠ LIVE_TESTED ≠ PRODUCTION_ACCEPTED.

## PART 1 — verified live-d1 run (owner's llama-swap hand, ~45 min total)

0. OWNER PRE-FLIGHT (5 min, owner hands only):
   - back up the llama-swap config (config.yaml.bak.<timestamp>) and
     record its sha256
   - record nvidia-smi (free VRAM, processes) + the currently-loaded list
   - quiesce every OTHER client that can request models through
     llama-swap (cron jobs, agents, web UIs) — evictions come from
     REQUESTS; removing requesters beats any TTL setting
   - edit config: the 2B model gets ttl: 0 (never auto-unload) and an
     exclusive/persistent group so no other model can displace it;
     CHECK that a globalTTL cannot override the per-model ttl: 0
     (deepseek's trap), reload, and verify the TTL in the API/log output
1. MY SIDE (already built): organ_status blocks on every decision,
   organ_census in the episode summary, fallback counters, run aborts
   loudly on any eviction; runner refuses to write partial episodes as
   evidence.
2. SMOKE (5 min): warm-up request → VRAM flat → idle 2 min → still
   resident → 5-10 gym decisions with organ identity + fallback=0 rows.
3. THE RUN (~30 min): a watcher polls the endpoint + VRAM every 10 s
   into a sidecar log; abort on ANY eviction/reload sign (latency spike,
   VRAM dip, watcher gap, fallback>0). Mid-run checks at 10/20 min are
   read-only. No other GPU work on the box.
4. RESTORE: owner restores the backup, reloads, sha256 must equal the
   baseline; normal swap behavior verified back.
5. VERDICT: COMPLETE only if uninterrupted, correct model identity
   throughout, every decision attributed, zero unexplained fallbacks,
   ledger chain verified. Otherwise ABORTED — never partially counted.
   Budget 2 attempts, then stop and reassess (claude's rule).

## PART 2 — telegramd M7 live fire (owner at the keyboard, ~15 min)

Pre-flight (mine, before you sit down): re-run the 360 offline checks on
the exact binary; TDLib DB directory backed up; log-secret redaction
verified; the test escalation is a HARMLESS command (never R3).

1. START daemon → TDLib auth must reach Ready (~expect a login code on
   first auth — have the phone/app at hand; Telegram rate-limits login
   attempts, so no retry spam)
2. OWNER BINDS the chat via console → verify it's your private chat,
   binding lands in the ledger
3. NEGATIVE CHECK FIRST (all three judges demand this before any real
   approve): wrong hash8 → denied; unbound chat → denied — both ledgered
4. ONE harmless escalation → verify the message's hash8 matches the
   ledger BEFORE approving (claude's trap: callback payloads truncate
   and text normalization mangles typed phrases — our approval binds to
   the daemon-held esc_id/hash8, never chat text)
5. APPROVE once (tap or typed phrase) → executes exactly once
6. REPLAY test → same tap again → rejected, ledgered
7. MEASURE both latencies: trigger→arrival, tap→ledger (deepseek's add;
   the number that cannot be measured offline)
8. TEARDOWN: keep or revoke the binding DELIBERATELY; record which
   (BotFather /revoke if exposure is ever suspected)

ABORT on: auth not Ready in ~10 min, unexpected chat ID, negative check
accepted, double execution, hash mismatch accepted, secrets in logs.
Rollback: stop daemon, console-unbind, restore TDLib DB backup; pending
escalations resolve as DENY, never hang. The ledger is never repaired by
rewriting history.

## Acceptance gates (gpt's governance, adopted)

- live-d1: OFFLINE_VERIFIED already · LIVE_TESTED = PART 1 complete ·
  PRODUCTION_ACCEPTED = not claimed today
- telegramd: OFFLINE_VERIFIED already · LIVE_TESTED = PART 2 complete
- single verified runs are single verified runs — the rule-of-three
  caution applies to these the same as to calibration
