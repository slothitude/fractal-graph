"""Tests for gpt_bridge pure helpers — no browser, no network."""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpt_bridge as gb


def test_strip_removes_thinking_preamble():
    raw = "Thought for 12 s\n\nThe answer is 4.\n"
    assert gb.strip_answer(raw) == "The answer is 4."


def test_strip_removes_reasoning_variant():
    assert gb.strip_answer("Reasoned for 8 seconds\nAnswer here.") == "Answer here."


def test_strip_removes_action_labels():
    raw = "Hello world\nCopy\nGood response\nBad response\nRead aloud"
    assert gb.strip_answer(raw) == "Hello world"


def test_strip_keeps_normal_text_and_blank_lines():
    raw = "Line one\n\nLine two"
    assert gb.strip_answer(raw) == "Line one\n\nLine two"


def test_strip_collapses_runaway_blanks():
    raw = "A\n\n\n\n\nB"
    assert gb.strip_answer(raw) == "A\n\nB"


def test_strip_empty_and_whitespace():
    assert gb.strip_answer("") == ""
    assert gb.strip_answer("   \n  ") == ""


def test_strip_drops_glyph_only_lines():
    raw = "Answer\n\nTail"
    assert gb.strip_answer(raw) == "Answer\n\nTail"


def test_text_stable():
    assert gb.text_stable("abc", "abc") is True
    assert gb.text_stable("abc", "abd") is False


def test_text_stable_empty_is_never_done():
    assert gb.text_stable("", "") is False


def test_lock_serializes(tmp_path):
    lock = tmp_path / "l"
    with gb._ask_lock(lock):
        with pytest.raises(gb.BridgeError):
            with gb._ask_lock(lock, timeout=0.5):
                pass


def test_lock_releases(tmp_path):
    lock = tmp_path / "l"
    with gb._ask_lock(lock):
        pass
    with gb._ask_lock(lock):  # must acquire again cleanly
        pass


def test_lock_stale_is_cleared(tmp_path):
    lock = tmp_path / "l"
    lock.mkdir()
    old = time.time() - 3600
    os.utime(lock, (old, old))
    with gb._ask_lock(lock, stale_after=60):  # stale dir swept, acquired
        pass


def test_mcp_ask_runs_off_the_event_loop(monkeypatch):
    """Playwright's sync API refuses to run inside FastMCP's asyncio loop —
    _ask must offload the bridge call to a worker thread with no loop."""
    import asyncio

    import mcp_server

    def fake_ask(prompt, timeout=300, site_name="gpt"):
        try:
            asyncio.get_running_loop()
            return "ON LOOP"
        except RuntimeError:
            return "OFF LOOP"

    monkeypatch.setattr(mcp_server.gpt_bridge, "ask", fake_ask)

    async def call_tool():  # runs in the loop thread, like FastMCP does
        return mcp_server._ask("gpt", "hi", 10)

    assert asyncio.run(call_tool()) == "OFF LOOP"
