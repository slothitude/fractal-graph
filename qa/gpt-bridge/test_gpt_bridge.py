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


class _Box:
    """Fake composer/send locator: press() records, inner_text reads state."""
    def __init__(self, state):
        self.state = state  # dict: {"text": str}
        self.pressed = False

    def press(self, _key):
        self.pressed = True

    def inner_text(self):
        return self.state["text"]

    def input_value(self):
        return self.state["text"]


def _patch_submit_world(monkeypatch, click_result, box):
    monkeypatch.setattr(gb, "_first_visible", lambda page, sels: box)
    monkeypatch.setattr(gb, "_click_enabled_send",
                        lambda site, page: click_result)
    monkeypatch.setattr(gb, "_composer_text",
                        lambda page, site: box.state["text"])
    return box


def test_submit_ok_when_send_clears_composer(monkeypatch):
    box = _Box({"text": "prompt"})
    site = {"composer": ["c"], "send": ["s"]}

    def click_accepts(site, page):  # a real click empties the composer
        box.state["text"] = ""
        return True

    monkeypatch.setattr(gb, "_first_visible", lambda page, sels: box)
    monkeypatch.setattr(gb, "_click_enabled_send", click_accepts)
    monkeypatch.setattr(gb, "_composer_text",
                        lambda page, site: box.state["text"])
    monkeypatch.setattr(gb.time, "sleep", lambda s: None)
    gb._submit(site, page=None, deadline_s=0.05)  # must not raise
    assert box.state["text"] == ""


def test_submit_falls_back_to_enter(monkeypatch):
    box = _Box({"text": "prompt"})
    site = {"composer": ["c"], "send": ["s"]}

    def click_never_works(site, page):
        return False  # disabled button: click is a silent no-op

    def enter_clears(page, site):
        return box.state["text"]  # Enter works: text gone once pressed

    monkeypatch.setattr(gb, "_first_visible", lambda page, sels: box)
    monkeypatch.setattr(gb, "_click_enabled_send", click_never_works)

    def composer_text(page, site):
        return "" if box.pressed else box.state["text"]

    monkeypatch.setattr(gb, "_composer_text", composer_text)
    monkeypatch.setattr(gb.time, "sleep", lambda s: None)
    gb._submit(site, page=None, deadline_s=0.05)
    assert box.pressed is True


def test_submit_fails_loudly_when_nothing_clears(monkeypatch):
    box = _Box({"text": "stuck"})
    _patch_submit_world(monkeypatch, False, box)
    site = {"composer": ["c"], "send": ["s"]}
    monkeypatch.setattr(gb.time, "sleep", lambda s: None)
    with pytest.raises(gb.BridgeError) as e:
        gb._submit(site, page=None, deadline_s=0.01)
    assert "submission failed" in str(e.value)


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

    def fake_subproc(prompt, timeout=300, site_name="gpt"):
        try:
            asyncio.get_running_loop()
            return "ON LOOP"
        except RuntimeError:
            return "OFF LOOP"

    monkeypatch.setattr(mcp_server.gpt_bridge, "ask_subprocess", fake_subproc)

    async def call_tool():  # runs in the loop thread, like FastMCP does
        return mcp_server._ask("gpt", "hi", 10)

    assert asyncio.run(call_tool()) == "OFF LOOP"


def test_cli_passthrough_after_double_dash(monkeypatch):
    """ask_subprocess shells out to the CLI with the prompt after `--` —
    argparse must pass even a dash-leading prompt through verbatim."""
    import gpt_bridge as gb_mod
    calls = []

    def fake_ask(prompt, timeout=300, site_name="gpt"):
        calls.append({"prompt": prompt, "timeout": timeout, "site": site_name})
        return "ok"

    monkeypatch.setattr(gb_mod, "ask", fake_ask)
    rc = gb_mod.main(["--site", "gpt", "--timeout", "7", "--", "-dash-prompt"])
    assert rc == 0
    assert calls == [{"prompt": "-dash-prompt", "timeout": 7, "site": "gpt"}]
