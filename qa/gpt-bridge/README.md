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

## One-time setup per site

    qa\gpt-bridge\ask.cmd --site claude --login
    qa\gpt-bridge\ask.cmd --site deepseek --login
    qa\gpt-bridge\ask.cmd --site gpt --login

A real Chrome window opens on that site's dedicated profile (`chrome-profile-<site>/`,
gitignored). Log in by hand — the window closes itself once you're in. Claude
note: first-ever login lands on an onboarding "what's your name" page; finish
it and the window closes.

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
  score → `score` (1-based weighted median) + `legend`.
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

## Behaviour & limits

- Every ask starts a **fresh chat**; conversations pile up in each site's
  history (delete there as desired).
- Asks are serialized **per site** by file locks; different sites can run
  concurrently (decide_all fans out all three at once — Chrome spawns are
  serialized to avoid CDP-port collisions, asks run in parallel).
- Cloudflare challenges pop occasionally on any site — click the checkbox in
  the window within ~90s and the ask proceeds; sessions persist across asks
  when windows close cleanly (they always do unless something force-kills
  them — never taskkill a bridge Chrome, cookies won't flush).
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

## Files

- `gpt_bridge.py` — core + CLI (`--site`, `--login`, `--timeout`)
- `system_one.py` — systemOne typed-decision wrapper (noul/choice/score)
- `api_server.py` — HTTP surface for the deciders (`POST /v1/systemone`)
- `mcp_server.py` — stdio MCP server (three `ask_*` + `decide` + `decide_all`)
- `ask.cmd` — terminal launcher
- `probe_site.py` — maintenance: dump a site's chat DOM after a redesign
  (`probe_site.py claude "Say OK"`) to re-derive selectors
- `_close_orphans.py` — maintenance: gracefully close any orphaned bridge
  Chrome (CDP Browser.close, cookies flushed — never taskkill)
- `test_gpt_bridge.py` — pytest for the pure helpers (`python -m pytest -q`)
- `test_system_one.py` — pytest for the decision wrapper (pure)
- `test_api_server.py` — pytest for the HTTP API (ephemeral port, fake
  backend — tests must never open a real browser)
- `chrome-profile-*/` — per-site saved sessions (gitignored; deleting one =
  log in again)
