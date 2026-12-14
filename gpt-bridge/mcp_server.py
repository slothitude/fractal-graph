"""MCP stdio server: exposes ask_chatgpt / ask_claude / ask_deepseek to Claude Code.

Register (user scope, all sessions):
  MSYS_NO_PATHCONV=1 claude mcp add --scope user gpt-bridge -- C:/Users/aaron/qa/gpt-bridge/.venv/Scripts/python.exe C:/Users/aaron/qa/gpt-bridge/mcp_server.py

Notes:
  - Long answers can outlive the default MCP tool timeout. If answers get cut
    off, start Claude Code with MCP_TOOL_TIMEOUT=600000.
  - Each site needs its one-time manual login:
      python gpt_bridge.py --site gpt --login      (and --site claude / deepseek)
"""
import concurrent.futures
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpt_bridge
import system_one
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("gpt-bridge")

# Playwright's sync API refuses to run inside FastMCP's asyncio loop, so every
# ask is offloaded to a plain worker thread (same no-loop world as the CLI).
# Three workers = the three sites can fan out concurrently; per-site locks
# still serialize same-site asks.
_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=3,
                                                  thread_name_prefix="ask")

_TOOL_DOC = (
    "Ask %s anything — one prompt in, its full answer out.\n\n"
    "Drives the owner's logged-in %s session in a real Chrome window (the "
    "window will appear on screen for the duration). Takes ~30s to a few "
    "minutes for long answers. Use for a second opinion, a different model's "
    "take, or anything you want that provider to answer directly."
)


def _run(fn, *args, timeout_s):
    # The call itself times out at timeout_s; the +240s net above it covers
    # Chrome launch + Cloudflare wait + login check that run before polling.
    future = _EXECUTOR.submit(fn, *args)
    try:
        return future.result(timeout=timeout_s + 240)
    except TimeoutError:
        raise RuntimeError(
            "%s call exceeded its %ds budget — it keeps running in the "
            "background and its Chrome window closes when it finishes"
            % (getattr(fn, "__name__", "gpt-bridge"), timeout_s + 240))


def _ask(site, prompt, timeout_s):
    # ask_subprocess: the MCP server process serves MANY calls over its life —
    # in-process sync_playwright loop state breaks the second call
    return _run(gpt_bridge.ask_subprocess, prompt, timeout_s, site,
                timeout_s=timeout_s)


def _decide(site, state, questions, timeout_s):
    return json.dumps(system_one.decide(site, state, questions, timeout_s))


def _decide_all(state, questions, timeout_s):
    return json.dumps(system_one.decide_all(state, questions, timeout_s))


@mcp.tool()
def ask_chatgpt(prompt: str, timeout_s: int = 300) -> str:
    """Ask ChatGPT anything — one prompt in, its full answer out.

    Drives the owner's logged-in chatgpt.com session in a real Chrome window
    (the window will appear on screen for the duration). Takes ~30s to a few
    minutes for long answers. Use for a second opinion, a different model's
    take, or anything you want ChatGPT to answer directly.
    """
    return _ask("gpt", prompt, timeout_s)


@mcp.tool()
def ask_claude(prompt: str, timeout_s: int = 300) -> str:
    """Ask Claude (claude.ai) anything — one prompt in, its full answer out.

    Drives the owner's logged-in claude.ai session in a real Chrome window
    (the window will appear on screen for the duration). Takes ~30s to a few
    minutes for long answers. Use for a second opinion or a second model's
    take on a problem.
    """
    return _ask("claude", prompt, timeout_s)


@mcp.tool()
def ask_deepseek(prompt: str, timeout_s: int = 300) -> str:
    """Ask DeepSeek anything — one prompt in, its full answer out.

    Drives the owner's logged-in chat.deepseek.com session in a real Chrome
    window (the window will appear on screen for the duration). Takes ~30s to
    a few minutes for long answers. Use for a second opinion or a second
    model's take on a problem.
    """
    return _ask("deepseek", prompt, timeout_s)


@mcp.tool()
def decide(site: str, state: str, questions: dict, timeout_s: int = 300) -> str:
    """Ask ONE web LLM systemOne-style typed decision questions (d1 shape).

    site: "gpt" | "claude" | "deepseek". questions: {id: {instructions, type,
    criteria}} where type is "noul" (yes/no), "choice" (criteria = named
    options), or "score" (criteria = 2-10 ordered levels). Returns JSON:
    {"site", "answers": {id: {type, p_yes|answer|score, probabilities,
    confidence, legend?}}}. Probabilities are the model's SELF-REPORTED
    judgement, not d1 forward-pass calibration. Malformed replies fail loudly.
    Runs in a real Chrome window like the ask_* tools (~30s+).
    """
    return _run(_decide, site, state, questions, timeout_s, timeout_s=timeout_s)


@mcp.tool()
def decide_all(state: str, questions: dict, timeout_s: int = 300) -> str:
    """Fan the SAME typed decision questions to ALL THREE web LLMs in parallel.

    Same questions contract as decide (noul/choice/score). All three sites run
    concurrently (no extra wall time vs one). Returns JSON: {"sites": {site:
    answers-or-error}, "agreement": {id: {verdict: unanimous|split|unknown,
    picks: {site: top-pick}}}}. A failing site is isolated, not fatal. The
    three-way verdict is the ensemble value — trust unanimous, investigate
    split. Probabilities are self-reported, not d1-calibrated.
    """
    return _run(_decide_all, state, questions, timeout_s, timeout_s=timeout_s)


def _sweep_orphans_at_boot():
    """A violently-killed ask (TaskStop on an in-flight tool call tears down
    this whole stdio server) can leave a bridge Chrome orphaned. Every server
    start — including the /mcp reconnect after such a kill — closes strays
    GRACEFULLY (CDP Browser.close, cookies flushed, logins survive) so
    windows never pile up unseen. Cleanup never blocks boot."""
    try:
        import _close_orphans
        _close_orphans.close_orphans(
            echo=lambda *a: print(*a, file=sys.stderr))
    except Exception as e:
        print("[gpt-bridge] orphan sweep skipped: %s: %s"
              % (type(e).__name__, e), file=sys.stderr)


if __name__ == "__main__":
    _sweep_orphans_at_boot()
    mcp.run()
