# gpt-bridge

Ask a web LLM one prompt, get the answer — ChatGPT, Claude, or DeepSeek — via
your own logged-in accounts. Lets Claude Code (or you) use other models as a
second brain. No API keys, no passwords stored.

## Sites

| `--site` | URL | Extractor anchor |
|---|---|---|
| `gpt` (default) | chatgpt.com | text anchors (`ChatGPT said:` … footer) |
| `claude` | claude.ai | `data-testid="assistant-message"` (announcer subtracted) |
| `deepseek` | chat.deepseek.com | `div.ds-markdown--block` |

## Log in once per site (--login / --login-all / --status)

One manual login per site; the session lives in the profile and every later
ask reuses it.

    qa\gpt-bridge\ask.cmd --site claude --login
    qa\gpt-bridge\ask.cmd --site deepseek --login
    qa\gpt-bridge\ask.cmd --site gpt --login

A real Chrome window opens on that site's dedicated profile
(`chrome-profile-<site>/`, gitignored). **Site-first**: the window checks
whether the site session is already live before touching anything else — if
it is, you get `ALREADY LOGGED IN` within seconds, the session is
re-snapshotted to `cookie-backups/`, and the window closes. Google is never
involved in that path. (`--timeout` sets the login wait, default 300 s.)
Claude note: first-ever login lands on an onboarding "what's your name"
page; finish it and the window closes.

### Google priming is opt-in

    qa\gpt-bridge\ask.cmd --site gpt --login --google    # or NUMBAT_LOGIN_GOOGLE=1

Priming runs only when the site is actually logged out AND you opted in: one
goto to accounts.google.com in the same profile, so the site's "Continue
with Google" becomes a one-click re-login that outlives site logouts
(Google sessions last months). It used to run uninvited on every login —
the tab flapping over to Google before the site check read as a possessed
window — so it is now strictly opt-in and never precedes the site check.

### --login-all and --status

    qa\gpt-bridge\ask.cmd --login-all
    qa\gpt-bridge\ask.cmd --status

- `--login-all` runs the three sites SEQUENTIALLY (gpt → claude → deepseek,
  the house dispatch law), each in a FRESH process — sync-Playwright loop
  state cannot survive two launch/shutdown cycles in one interpreter (hit
  live as "Playwright Sync API inside the asyncio loop" on site 2). The
  outer timeout per site is `2*wait + 300`, deliberately larger than the
  child's real budget (Google priming + site login + overhead) so a slow
  human is never yanked mid-login; if the child does time out, its corpse
  ask-lock is swept so the next attempt isn't blocked. Every site is
  attempted even when an earlier one fails; exit 1 only if any site ended
  not logged in.
- `--status` also runs one fresh process per site (`--status-one` workers,
  output inherited so lines print live). A check that never got through —
  e.g. an unattended Cloudflare challenge — reports
  `<site>: UNKNOWN (check failed — run --login to verify)` and NEVER
  "logged out": a failed launch says nothing about the session. Both
  commands are reports, not gates — exit 0 regardless of session state.

### Auto-heal mid-ask

An ask that finds its session dead tries to fix itself before bothering the
owner: close the window gracefully, discard that run's (suspect) cookie
snapshot, restore the newest known-good backup, relaunch, re-check — all
inside the site's ask lock. Only if restore fails does a fresh window open
with a LOW beep fall (660/520 — the Cloudflare signal is a high rise,
880/1100, so the two can't be confused) and wait up to `NUMBAT_LOGIN_WAIT`
seconds (default 180, floor 30) for the owner to log in in the
already-open window. A fresh human login is re-snapshotted immediately.

## Ask from a terminal

    qa\gpt-bridge\ask.cmd "your question"                # gpt
    qa\gpt-bridge\ask.cmd --site claude "your question"
    qa\gpt-bridge\ask.cmd --site deepseek --timeout 600 "long question"

A Chrome window pops up for ~30s to a few minutes, then the answer prints.

## Ask from Claude Code

Registered as a user-scope MCP server `gpt-bridge` — any Claude Code session
gets `ask_chatgpt(prompt, timeout_s)`, `ask_claude(...)`, `ask_deepseek(...)`.
Long answers may hit the MCP tool timeout; if cut off, start Claude Code with
`MCP_TOOL_TIMEOUT=600000`, or run `ask.cmd` via Bash (max 10 min per call).

## Typed decisions (systemOne wrapper)

`system_one.py` turns any of the three sites into a systemOne-style typed
decision model (same contract as the d1 `/v1/systemone` endpoint): a STATE
plus `questions` `{id: {instructions, type, criteria}}` in, per-question
probability distributions out. MCP tools:

- `decide(site, state, questions, timeout_s)` — one site decides. Answer
  shapes: noul → `p_yes` + probabilities; choice → `answer` (top option);
  score → `score` (1-based weighted mean of the level positions) + `legend`.
- `decide_all(state, questions, timeout_s)` — all three sites in parallel,
  returns per-site answers + `agreement` verdicts (`unanimous` / `split` /
  `unknown`). A failing site is isolated as an error entry, never fatal.

Probabilities are the model's **self-reported** judgement, not d1's
forward-pass calibration. Core three types only (noul/choice/score).
Malformed replies fail loudly; a schema-aware lenient scan recovers the
common web-LLM failure of dropped JSON braces.

## HTTP API (systemOne over HTTP)

    qa\gpt-bridge\.venv\Scripts\python.exe api_server.py [--port 8127] [--host 0.0.0.0]

- `POST /v1/systemone` — body `{"model": "gpt"|"claude"|"deepseek"|"all",
  "state", "questions", "timeout_s"}` (a `web-` model prefix is accepted and
  normalized). Single site → `{"model": "web-gpt", "site", "answers"}`;
  `"all"` fans the three sites out in parallel → `{"model": "web-all",
  "sites", "agreement"}`. Same shapes as the MCP decide/decide_all tools.
- `GET /health` — `{"ok": true, "impl": "gpt-bridge-systemone"}`.
- Errors are always JSON: 400 bad request, 502 decision failure (includes
  the raw reply snippet), 500 unexpected.
- Defaults to port 8127 (`GPT_BRIDGE_API_PORT` / `--port`), binds all
  interfaces (`--host 127.0.0.1` to restrict).

## The Numbat side (advisory d1 passes)

The local decision model (d1-2B via `/v1/systemone`, endpoint
`NUMBAT_SYSTEMONE`, default `http://127.0.0.1:8081/v1/systemone`) scans
bridge traffic. The law everywhere: **the model informs, the gate
determines** — every pass is advisory and fail-open; nothing ever blocks or
rewrites an ask.

### Pre/post scans — `numbat_pipeline.py`

`NumbatPipeline.pre_process` scans a PROMPT before it goes out (prompt
injection, harm request, complexity) and `post_process` scans the REPLY
after it comes back (tool use, harm, relevance, quality). Long texts are
chunked (~1500 chars, clean line boundaries) and each chunk gets its own
forward pass; results aggregate worst-case per metric plus per-chunk
findings. Everything fails open: an unreachable organ yields
`{"unavailable": true}` for that pass (after 3 retries with backoff) and
processing continues. `NumbatPipeline.flags(...)` turns worst-case numbers
into human-readable gate flags (≥ 0.5 on the noul alarms, relevance < 0.3
→ "low relevance"). `run_pipeline(...)` is the one-call shape: pre-scan →
conversion (when PRE cleared the ask) → ask → post-scan, returning
`{answer, pre, conversion?, post, flags}`.

Payload-contract note: `_ask_organ` posts `{model, state, questions}` with
questions TOP-LEVEL per the endpoint contract. An earlier version
double-wrapped them inside `state`, which only injected test posters
masked — the real endpoint never saw any questions. The contract fix is
load-bearing.

### The d1 conversion pass — `convert.py`

Owner canon: "d1 is the converter." Once PRE clears an ask, ONE forward
pass asks d1 to pick the pipeline tool that should handle it and fill that
tool's arg slots. d1 only ever picks from CLOSED ENUMS and never emits
prose: the tool enum is the pipeline's real runtime surface — ask_site /
ask_all / chunk_scan / reject / escalate / spawn — and every arg slot is a
named enum too (site: gpt|claude|deepseek, urgency: routine|urgent, worker:
site_ask|chunk_scan|tool_use_detect, parallel: yes/no). Anything free-form
a tool needs (the prompt text, paths, timeouts) is supplied by the RUNTIME
from the ask — d1 names the slot, the runtime owns the value and the spawn
mapping. Answers under the 0.5 confidence floor or outside an enum leave
tool None with a flag — never guessed; d1 unreachable →
`{"unavailable": true}` + flag. `NUMBAT_CONVERT=0` disables the pass (the
`conversion` key then never appears in `run_pipeline` output).

### The tool-use wrapper — `tool_use_wrapper.py`

THE CONTRACT: a web-LLM reply is DATA until the gate says otherwise.
`ask_with_detection(prompt, site_name=...)` pairs every ask with a d1 scan
(`gpt_bridge.detect_tool_use`: tool-use yes/no + kind + risk in one forward
pass; `NUMBAT_TOOL_DETECT=0` disables; fail-open like everything else),
and `verdict(detection)` returns clean / flagged / unknown against the
default policy (`p_tool_use < 0.5` AND `kind == "none"`). The wrapper never
executes or strips content itself — the consumer decides. CLI:
`python tool_use_wrapper.py --site gpt "prompt"` (add `--json` for the full
answer + detection + verdict payload).

## Behaviour & limits

- Every ask starts a **fresh chat**; conversations pile up in each site's
  history (delete there as desired).
- Asks are serialized **per site** by file locks; the engine allows different
  sites concurrently — but the **sequential-dispatch law (owner, 2026-12-14)**
  says interactive consults run **ONE SITE AT A TIME, always**. Parallel site
  asks stack Chrome windows the owner can't see (challenges time out unseen),
  and live-fire on 2026-12-15 killed the MCP server outright. The `decide_all`
  three-way fanout predates the law and stacks windows by design — prefer
  three sequential `decide` calls.
- Cloudflare challenges pop occasionally on any site — click the checkbox in
  the window and the ask proceeds; a double high beep (880→1100) fires the
  moment a challenge is detected so the click can't be missed. The wait is
  `NUMBAT_CF_WAIT` seconds (default 90, floor 90). Sessions persist across
  asks when windows close cleanly (they always do unless something
  force-kills them — never taskkill a bridge Chrome, cookies won't flush).
- **Resident mode** (`NUMBAT_RESIDENT=1`, off by default): keep each site's
  Chrome OPEN after asks/logins — Playwright merely disconnects. The warm
  window keeps cf_clearance alive, so challenges are solved once per
  clearance window instead of once per cold start, and the next ask reuses
  the window via the profile's `.debug-port` file (it forwards the URL only
  when no site tab exists — a resident window never grows a tab per ask).
  This is the one fix the Cloudflare research blessed for a bridge that
  drives the owner's own real browser; scraper-grade evasion was named and
  rejected — we don't disguise automation, we keep a human-warm session.
- **How it beats Cloudflare**: a debugger attached before page load makes the
  challenge loop forever. So each ask starts a *plain* Chrome (zero automation
  flags) with the URL on its command line, waits until the tab is
  challenge-free (lightweight `/json` listing — no instrumentation), then
  attaches over CDP and drives the already-cleared tab. Fresh chats are SPA
  clicks, never a navigation.
- Answers come from stable per-site anchors, not fragile classes; a UI
  redesign fails loudly with a page snippet instead of guessing.
- Each site runs its own `.venv`-driven Playwright 1.66: the shared system
  Playwright 1.48 silently drops its CDP websocket mid-answer on 2026 Chrome.
- Automating web UIs is against provider ToS; single prompts from your own
  accounts are low-risk but not zero-risk.

### Known-honest limits

- A `--status` check can sit behind an unattended Cloudflare challenge and
  never reach the page — that reports UNKNOWN, never "logged out" (see
  `--status` above).
- Site-side cross-chat memory (e.g. ChatGPT memory) can't be detected from
  here. Fresh chats are fresh by construction, not purity — the EGM reports
  carry a fixed DISCLOSURE line instead of faking it.

## Cookie safety workflow (never lose a login)

The bridge never deletes cookies as maintenance, "cleanup", or to be safe.
The flow is **backup → verify → restore → human only as last resort**:

1. **Snapshot** — session-critical files (cookies, Local Storage, prefs,
   sessions) are copied to `cookie-backups/<site>/<timestamp>/` right before
   every ask and right after every verified login (5 newest kept per site).
2. **Problem detected** — if an ask finds the session dead, the snapshot
   taken for that run is discarded as suspect and the newest known-good
   snapshot is **restored** over the profile; the window relaunches and the
   ask continues. Most expired sessions self-heal here with no human.
3. **Last resort** — only if restore failed (or didn't bring the session
   back) does a fresh window open for a manual `--login`, and that fresh
   login is instantly re-snapshotted.
4. **Never taskkill a bridge Chrome** — a hard kill corrupts the LevelDB
   cookie store; closing is always CDP `Browser.close` (graceful flush).

The one deletion in the whole flow is problem-time: discarding a suspect
snapshot. `cookie-backups/` is gitignored — it holds cookies too.

## If the MCP server dies ("Connection closed")

Killing an in-flight ask (e.g. TaskStop on a backgrounded tool call) tears
the whole stdio server down with it. Symptom: every `ask_*` call then fails
with `-32000 Connection closed`. Runbook:

    /mcp    →  reconnect gpt-bridge

On boot the server sweeps any orphaned bridge Chrome left by the killed ask
(graceful CDP close — cookies flush, logins survive), then serves normally.
CLI asks (`ask.cmd` / `gpt_bridge.py`) never touch the server and are
unaffected by any of this.

## Files

- `gpt_bridge.py` — core + CLI (`--site`, `--login`, `--login-all`,
  `--status`, `--google`, `--timeout`)
- `system_one.py` — systemOne typed-decision wrapper (noul/choice/score)
- `api_server.py` — HTTP surface for the deciders (`POST /v1/systemone`)
- `mcp_server.py` — stdio MCP server (three `ask_*` + `decide` + `decide_all`)
- `tool_use_wrapper.py` — pair an ask with the d1 tool-use scan + verdict
- `numbat_pipeline.py` — advisory PRE/POST decision scans over bridge traffic
- `convert.py` — the d1 conversion pass (closed-enum tool routing)
- `egm.py` — the elephant-goldfish review organ (section below)
- `ask.cmd` — terminal launcher
- `probe_site.py` — maintenance: dump a site's chat DOM after a redesign
  (`probe_site.py claude "Say OK"`) to re-derive selectors
- `_close_orphans.py` — maintenance: gracefully close any orphaned bridge
  Chrome (CDP Browser.close, cookies flushed — never taskkill);
  `close_orphans()` also runs at every MCP server boot
- `cookie-backups/` — rolling per-site session snapshots, gitignored (the
  restore source when a login breaks — see Cookie safety workflow)
- `egm_reports/` — one written report per EGM stage invocation
- `gpt-bridge.dxt` — packaged DXT build (v1.1.0) for Claude Desktop
- `test_*.py` — pytest suites, all pure/injected (tests never open a real
  browser): `test_gpt_bridge.py` (core helpers, login-once flow, resident
  mode), `test_system_one.py` (decision wrapper), `test_api_server.py`
  (HTTP API — ephemeral port, fake backend), `test_convert.py`,
  `test_numbat_pipeline.py`, `test_tool_use_wrapper.py`, `test_egm.py`.
  Run them all with `python -m pytest -q`.
- `chrome-profile-*/` — per-site saved sessions (gitignored; deleting one =
  log in again)

## Elephant-Goldfish review (EGM pattern)

`egm.py` implements Google's EGM pattern — *"Design with an elephant.
Review with a goldfish"* (https://github.com/google/elephant-goldfish-model)
— as a staged design-review organ over the bridge:

- **Elephant** (persistent-context side): `build_brief` assembles one compact
  brief — the design doc first, then each referenced file under a clear
  header, hard-truncated to 24k chars with a `[truncated]` marker. A missing
  doc fails loud (FileNotFoundError); a missing context file is skipped with
  a note in the brief.
- **Goldfish** (fresh-reviewer side): every site ask is a **fresh chat by
  construction** (new chat per ask, zero history), so reviewers see only the
  stage instructions + the brief — never each other's output. Sites run
  sequentially, in the order given.
- **Human gate**: one stage per invocation — `zoom_out` (assumptions/blind
  spots) → `correctness` (claims vs referenced material) → `completeness`
  (unstated requirements, unanswered questions) — and a stage NEVER
  auto-runs the next one. The report ends with a `HUMAN GATE` footer; the
  owner/harness decides, and earlier findings move forward only via
  `run_stage(prior_findings=...)` — the one and only cross-stage state,
  passed explicitly under a labeled header, never implicit memory.
- **Disclosure law**: fresh chats are not purity — site-side cross-chat
  memory (e.g. ChatGPT memory) is not detectable from here, so every report
  carries a fixed DISCLOSURE line instead of faking it (EGM's
  halt-rather-than-fake-it law).

Fail-open in the organ: a site erroring is recorded in the report and the
remaining sites still run; ALL sites failing marks the stage unavailable,
the report is still written, and the exit stays 0. Exit 1 only on bad usage
or a missing doc.

    python egm.py --doc PLAN.md --context src/organ.py --stage zoom_out
    python egm.py --doc PLAN.md --stage correctness --sites gpt,claude --timeout 600

Each invocation writes `egm_reports/YYYY-MM-DD_<stage>_report.md` (header,
per-site findings verbatim, per-site errors, the DISCLOSURE, the HUMAN GATE
footer) and prints a compact findings summary. Upstream also ships a Claude
Code plugin (`claude plugin marketplace add google/elephant-goldfish-model`)
if the owner ever wants the host-side workflow. Tests: `test_egm.py` — pure,
injected fakes, no browser, no network.

## What's next

- **Resident-browser mode just landed** (`NUMBAT_RESIDENT=1`, off by
  default — see Behaviour & limits): cf_clearance stays warm, so no
  cold-start challenges. This was the one accepted idea from the Cloudflare
  research; scraper-grade evasion was named and rejected.
- The rest of the Numbat board lives in the spec canon at
  `..\jev-unix\SPECS\INDEX.md` (fleet, agent-server protocol, telegramd,
  control deck, and the rest).
- The long-range canon is `..\jev-unix\VISION.md` — the OS built from typed
  decisions, for which this bridge is the web-decider organ.
