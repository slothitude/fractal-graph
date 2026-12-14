"""Tests for gpt_bridge pure helpers — no browser, no network."""
import io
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


# --- Google priming: signed-in detection over fake pages (no browser) ---

class _FakeLoc:
    def __init__(self, count=0, text=""):
        self._count = count
        self._text = text

    def count(self):
        return self._count

    def inner_text(self, timeout=0):
        return self._text


class _FakePage:
    """Just enough page for selector/body probes and goto recording."""

    def __init__(self, url="", counts=None, body=""):
        self.url = url
        self._counts = counts or {}
        self._body = body
        self.gotos = []

    def locator(self, sel):
        if sel == "body":
            return _FakeLoc(1, self._body)
        return _FakeLoc(self._counts.get(sel, 0))

    def goto(self, url, **kw):
        self.gotos.append(url)


def _fake_clock(monkeypatch, step=1.0):
    """Replace time.time/sleep with a deterministic advancing clock."""
    clock = {"t": 1000.0}

    def now():
        clock["t"] += step
        return clock["t"]

    monkeypatch.setattr(gb.time, "time", now)
    monkeypatch.setattr(gb.time, "sleep", lambda s: None)
    return clock


def test_email_in_text_detects_address():
    assert gb._email_in_text("Welcome\naaron.example@gmail.com") is True
    assert gb._email_in_text("x@y.io") is True


def test_email_in_text_rejects_plain_text():
    assert gb._email_in_text("Sign in to continue to your account") is False
    assert gb._email_in_text("") is False
    assert gb._email_in_text(None) is False


def test_google_signed_in_off_google_is_none():
    assert gb._google_signed_in(_FakePage(url="https://chatgpt.com/")) is None


def test_google_signed_in_login_form_is_false():
    page = _FakePage(url="https://accounts.google.com/ServiceLogin",
                     counts={"input[type=\"email\"]": 1})
    assert gb._google_signed_in(page) is False


def test_google_signed_in_form_beats_avatar():
    page = _FakePage(url="https://accounts.google.com/ServiceLogin",
                     counts={"input[type=\"password\"]": 1,
                             "a[aria-label*=\"Google Account\"]": 1})
    assert gb._google_signed_in(page) is False


def test_google_signed_in_avatar_is_true():
    page = _FakePage(url="https://accounts.google.com/",
                     counts={"a[aria-label*=\"Google Account\"]": 1})
    assert gb._google_signed_in(page) is True


def test_google_signed_in_email_body_is_true():
    page = _FakePage(url="https://accounts.google.com/",
                     body="Welcome, Aaron\naaron.example@gmail.com")
    assert gb._google_signed_in(page) is True


def test_google_signed_in_signin_url_is_false():
    page = _FakePage(url="https://accounts.google.com/v3/signin/identifier")
    assert gb._google_signed_in(page) is False


def test_google_signed_in_unsure_is_none():
    page = _FakePage(url="https://accounts.google.com/", body="Loading…")
    assert gb._google_signed_in(page) is None


def test_google_prime_waits_then_succeeds(monkeypatch, capsys):
    page = _FakePage(url="https://accounts.google.com/")
    state = {"n": 0}

    def flips_on_second(p):
        state["n"] += 1
        return state["n"] >= 2

    monkeypatch.setattr(gb, "_google_signed_in", flips_on_second)
    _fake_clock(monkeypatch)
    assert gb._google_prime(page, wait_seconds=300) is True
    assert page.gotos == [gb.GOOGLE_ACCOUNTS_URL]
    assert "signed in" in capsys.readouterr().out


def test_google_prime_times_out(monkeypatch, capsys):
    page = _FakePage(url="https://accounts.google.com/ServiceLogin")
    monkeypatch.setattr(gb, "_google_signed_in", lambda p: False)
    _fake_clock(monkeypatch)
    assert gb._google_prime(page, wait_seconds=30) is False
    assert "continuing to the site login anyway" in capsys.readouterr().out


def _login_world(monkeypatch, tmp_path, events, logged_in=True):
    """Shared fixture: a fake site, launch, logged_in check, shutdown."""
    site = {
        "name": "gpt", "url": "https://example.test/", "marker": "example.test",
        "profile": str(tmp_path / "profile"), "lock": str(tmp_path / "lock"),
        "composer": ["c"], "login_btns": [], "new_chat": [], "send": ["s"],
        "stop": [], "extractor": "gpt",
    }
    page = _FakePage(url=site["url"])
    monkeypatch.setattr(gb, "SITES", {"gpt": site})
    monkeypatch.setattr(gb, "_launch_browser", lambda s: (None, None, None, page))
    monkeypatch.setattr(gb, "_google_prime",
                        lambda p, wait_seconds=300: events.append("prime") or True)
    monkeypatch.setattr(gb, "backup_cookies",
                        lambda name: events.append("backup"))

    def check(s, p, wait=45):
        events.append("check:%d" % wait)
        return logged_in

    monkeypatch.setattr(gb, "_logged_in", check)
    monkeypatch.setattr(gb, "_shutdown",
                        lambda pw, b, pr, keep_alive=False: events.append("shutdown"))
    return page, site


def test_login_site_first_skips_google_when_logged_in(monkeypatch, tmp_path):
    """SITE-FIRST law: an already-live session means Google is never touched
    — no goto flap, window closes in seconds (the uninvited priming goto
    read as 'the window is doing stupid things' live)."""
    events = []
    page, site = _login_world(monkeypatch, tmp_path, events, logged_in=True)
    assert gb.login("gpt", google=True) is True  # even with google opted in
    assert page.gotos == []  # no navigations at all
    assert events == ["check:15", "backup", "shutdown"]


def test_login_no_google_priming_by_default(monkeypatch, tmp_path):
    """Priming is opt-in: default login never goes near accounts.google.com."""
    events = []
    page, site = _login_world(monkeypatch, tmp_path, events, logged_in=False)
    assert gb.login("gpt") is False  # times out with nobody at the glass
    assert page.gotos == []
    assert events == ["check:15", "check:300", "shutdown"]


def test_login_primes_google_only_when_opted_in_and_logged_out(
        monkeypatch, tmp_path):
    events = []
    page, site = _login_world(monkeypatch, tmp_path, events, logged_in=False)
    assert gb.login("gpt", google=True) is False
    assert page.gotos == [site["url"]]  # one goto back to the site after Google
    assert events == ["check:15", "prime", "check:300", "shutdown"]


# --- NUMBAT_LOGIN_WAIT parsing/clamping ---

def test_login_wait_default_when_unset(monkeypatch):
    monkeypatch.delenv("NUMBAT_LOGIN_WAIT", raising=False)
    assert gb._login_wait_seconds() == 180


def test_login_wait_env_override(monkeypatch):
    monkeypatch.setenv("NUMBAT_LOGIN_WAIT", "75")
    assert gb._login_wait_seconds() == 75


def test_login_wait_clamps_to_min_30(monkeypatch):
    for bad in ("0", "10", "-5"):
        monkeypatch.setenv("NUMBAT_LOGIN_WAIT", bad)
        assert gb._login_wait_seconds() == 30


def test_login_wait_garbage_falls_back(monkeypatch):
    monkeypatch.setenv("NUMBAT_LOGIN_WAIT", "soon")
    assert gb._login_wait_seconds() == 180


# --- the auto-heal relogin wait ---

def test_await_relogin_flips_after_k_calls(monkeypatch, capsys):
    calls = {"n": 0}
    beeps = []

    def flips_on_third(site, page):
        calls["n"] += 1
        return calls["n"] >= 3

    monkeypatch.setattr(gb, "_logged_in_now", flips_on_third)
    monkeypatch.setattr(gb, "_beep_session_expired", lambda: beeps.append(1))
    _fake_clock(monkeypatch)
    assert gb._await_relogin({"name": "claude"}, page=None, max_wait=180) is True
    assert calls["n"] == 3
    assert beeps == [1]  # exactly one beep pattern, not one per poll
    err = capsys.readouterr().err
    assert "SESSION EXPIRED for claude" in err
    assert "waiting up to 180s" in err


def test_await_relogin_never_flips_is_false(monkeypatch, capsys):
    monkeypatch.setattr(gb, "_logged_in_now", lambda site, page: False)
    monkeypatch.setattr(gb, "_beep_session_expired", lambda: None)
    _fake_clock(monkeypatch)
    assert gb._await_relogin({"name": "gpt"}, page=None, max_wait=60) is False
    assert "SESSION EXPIRED for gpt" in capsys.readouterr().err


def test_logged_in_polls_until_now_flips(monkeypatch):
    calls = {"n": 0}

    def flips_on_second(site, page):
        calls["n"] += 1
        return calls["n"] >= 2

    monkeypatch.setattr(gb, "_logged_in_now", flips_on_second)
    _fake_clock(monkeypatch)
    assert gb._logged_in({}, page=None, wait=30) is True
    assert calls["n"] == 2


def test_logged_in_times_out(monkeypatch):
    monkeypatch.setattr(gb, "_logged_in_now", lambda site, page: False)
    _fake_clock(monkeypatch)
    assert gb._logged_in({}, page=None, wait=45) is False


def _patch_ask_world(monkeypatch, tmp_path, events, relogin_result):
    site = {
        "name": "gpt", "url": "https://example.test/", "marker": "example.test",
        "profile": str(tmp_path / "profile"), "lock": str(tmp_path / "lock"),
        "composer": ["c"], "login_btns": [], "new_chat": [], "send": ["s"],
        "stop": [], "extractor": "fake",
    }
    monkeypatch.setattr(gb, "SITES", {"gpt": site})
    monkeypatch.setattr(gb, "EXTRACTORS", {"fake": lambda page: "FINAL ANSWER"})
    monkeypatch.setattr(gb, "backup_cookies",
                        lambda name: events.append("backup") or None)
    monkeypatch.setattr(gb, "restore_cookies",
                        lambda name: events.append("restore") or False)
    monkeypatch.setattr(gb, "discard_backup",
                        lambda d: events.append("discard"))
    monkeypatch.setattr(gb, "_launch_browser",
                        lambda s: events.append("launch") or (None, None, None, None))
    monkeypatch.setattr(gb, "_new_chat",
                        lambda s, p: events.append("new_chat"))
    monkeypatch.setattr(gb, "_past_cloudflare",
                        lambda p, max_wait=None: events.append("cf"))
    monkeypatch.setattr(gb, "_logged_in", lambda s, p, wait=45: False)
    monkeypatch.setattr(gb, "_await_relogin",
                        lambda s, p: events.append("relogin") or relogin_result)
    monkeypatch.setattr(gb, "_type_prompt",
                        lambda s, p, prompt: events.append("type:%s" % prompt))
    monkeypatch.setattr(gb, "_submit",
                        lambda s, p, deadline_s=15: events.append("submit"))
    monkeypatch.setattr(gb, "_shutdown",
                        lambda pw, b, pr, keep_alive=False: events.append("shutdown"))
    monkeypatch.setattr(gb.time, "sleep", lambda s: None)


def test_ask_continues_after_relogin(monkeypatch, tmp_path):
    """RETRY PROCESS (NUMBAT_RELOGIN_RETRY=1): cookies were restored by the
    first process; the human-heal probes the CURRENT window — the single
    playwright start stays single."""
    events = []
    _patch_ask_world(monkeypatch, tmp_path, events, relogin_result=True)
    monkeypatch.setenv("NUMBAT_RELOGIN_RETRY", "1")
    assert gb.ask("hello?", site_name="gpt") == "FINAL ANSWER"
    # RETRY world: launch -> heal-probe in the CURRENT window -> continue.
    # No shutdown/discard/restore/relaunch here — that was the FIRST
    # process's job (its exit 3 sent us here with cookies already restored)
    assert events == ["backup", "launch", "new_chat", "cf",
                      "relogin", "backup", "new_chat",
                      "type:hello?", "submit", "shutdown"]
    assert "restore" not in events and events.count("launch") == 1


def test_ask_raises_when_relogin_fails(monkeypatch, tmp_path):
    events = []
    _patch_ask_world(monkeypatch, tmp_path, events, relogin_result=False)
    monkeypatch.setenv("NUMBAT_RELOGIN_RETRY", "1")
    with pytest.raises(gb.BridgeError) as e:
        gb.ask("hello?", site_name="gpt")
    assert "session not logged in" in str(e.value)
    assert "--login" in str(e.value)
    assert not [x for x in events if x.startswith("type:")]  # never typed
    assert events[-1] == "shutdown"
    # retry world: the heal-probe runs in the current window; no
    # shutdown/discard/restore sequence belongs to this process
    assert events.count("launch") == 1 and "restore" not in events


# --- --login-all: sequential, attempts every site ---

class _FakeRun:
    """subprocess.CompletedProcess stand-in for login_all's per-site calls."""
    def __init__(self, returncode, stderr="", stdout=""):
        self.returncode = returncode
        self.stderr = stderr
        self.stdout = stdout


def test_login_all_sequential_and_attempts_all(monkeypatch, capsys):
    """Each site runs in a FRESH process (the single-shot Playwright law —
    in-process login_all hit 'Sync API inside the asyncio loop' on site 2
    live); order preserved; every site attempted even after a failure."""
    order = []
    codes = {"gpt": 0, "claude": 3, "deepseek": 0}

    def fake_run(cmd, **kwargs):
        order.append(cmd[cmd.index("--site") + 1])
        assert "--login" in cmd
        return _FakeRun(codes[order[-1]])

    monkeypatch.setattr(gb.subprocess, "run", fake_run)
    assert gb.login_all() is False
    assert order == ["gpt", "claude", "deepseek"]
    out = capsys.readouterr().out
    assert "[login-all] gpt: LOGGED IN" in out
    assert "[login-all] claude: login failed" in out
    assert "[login-all] deepseek: LOGGED IN" in out


def test_login_all_survives_crash(monkeypatch, capsys):
    def boom(cmd, **kwargs):
        if cmd[cmd.index("--site") + 1] == "claude":
            raise gb.BridgeError("chrome exploded")
        return _FakeRun(0)

    monkeypatch.setattr(gb.subprocess, "run", boom)
    assert gb.login_all() is False
    assert "[login-all] deepseek: LOGGED IN" in capsys.readouterr().out


def test_login_all_true_when_all_ok(monkeypatch):
    monkeypatch.setattr(gb.subprocess, "run", lambda cmd, **kw: _FakeRun(0))
    assert gb.login_all() is True


# --- --status: one line per site, exit 0 always ---

def test_status_one_reports_session(monkeypatch, capsys):
    """status_one: one site, one line, graceful shutdown, exit 0 either way."""
    shuts = []
    monkeypatch.setattr(gb, "_logged_in", lambda site, page, wait=45: True)
    monkeypatch.setattr(gb, "_shutdown", lambda pw, b, pr, keep_alive=False: shuts.append(1))
    assert gb.status_one("gpt") == 0
    assert capsys.readouterr().out.strip() == "gpt: LOGGED IN"
    assert shuts == [1]


def test_status_runs_each_site_in_fresh_process(monkeypatch, capsys):
    """status(): every site checked in a FRESH process — one process doing
    all three hit the sync-Playwright single-shot wall and reported BOGUS
    logged-out lines for live sessions (seen live)."""
    order = []
    codes = {"gpt": 0, "claude": 4, "deepseek": 0}

    def fake_run(cmd, **kwargs):
        name = cmd[cmd.index("--site") + 1]
        order.append(name)
        assert "--status-one" in cmd
        return _FakeRun(codes[name])

    monkeypatch.setattr(gb.subprocess, "run", fake_run)
    assert gb.status() == 0  # a report, not a gate: exit 0 even on failure
    assert order == ["gpt", "claude", "deepseek"]
    assert True  # worker lines land on the real console (inherited stdout)


def test_status_launch_failure_still_reports(monkeypatch, capsys):
    """A launch that never got through (e.g. unattended Cloudflare) says
    UNKNOWN — it knows nothing about the session, so it must never say
    'logged out' (live: --login had just verified the session live)."""
    def boom(site):
        raise gb.BridgeError("no chrome")

    shuts = []
    monkeypatch.setattr(gb, "_launch_browser", boom)
    monkeypatch.setattr(gb, "_shutdown", lambda pw, b, pr, keep_alive=False: shuts.append(1))
    assert gb.status_one("gpt") == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["gpt: UNKNOWN (check failed — run --login to verify)"]
    assert shuts == [1]  # graceful shutdown attempted


# --- CLI wiring for the new modes ---

def test_main_login_all_wiring(monkeypatch):
    seen = {}

    def fake_login_all(wait_seconds=300, google=False):
        seen["google"] = google
        return True

    monkeypatch.setattr(gb, "login_all", fake_login_all)
    monkeypatch.delenv("NUMBAT_LOGIN_GOOGLE", raising=False)
    assert gb.main(["--login-all"]) == 0
    assert seen["google"] is False  # default: no Google priming
    assert gb.main(["--login-all", "--google"]) == 0
    assert seen["google"] is True  # the flag opts in


def test_main_google_env_opt_in(monkeypatch):
    seen = {}

    def fake_login_all(wait_seconds=300, google=False):
        seen["google"] = google
        return True

    monkeypatch.setattr(gb, "login_all", fake_login_all)
    monkeypatch.delenv("NUMBAT_LOGIN_GOOGLE", raising=False)
    assert gb.main(["--login-all"]) == 0
    assert seen["google"] is False
    monkeypatch.setenv("NUMBAT_LOGIN_GOOGLE", "1")
    assert gb.main(["--login-all"]) == 0
    assert seen["google"] is True  # the env var opts in


def test_main_status_wiring(monkeypatch):
    called = []
    monkeypatch.setattr(gb, "status", lambda: called.append(1) or 0)
    assert gb.main(["--status"]) == 0
    assert called == [1]


# --- cookie safety workflow: backup / discard / restore (pure, no browser) ---

@pytest.fixture
def cookie_site(monkeypatch, tmp_path):
    """SITES['gpt'] with a fake profile holding one session file, and
    COOKIE_BACKUP_ROOT pointed inside tmp_path."""
    profile = tmp_path / "profile"
    net = profile / "Default" / "Network"
    net.mkdir(parents=True)
    (net / "Cookies").write_bytes(b"cookie-v1")
    site = {"name": "gpt", "profile": str(profile)}
    monkeypatch.setattr(gb, "SITES", {"gpt": site})
    monkeypatch.setattr(gb, "COOKIE_BACKUP_ROOT", str(tmp_path / "backups"))
    return site, profile


def _fake_stamp(monkeypatch):
    """Distinct ascending timestamps so each backup lands in its own dir."""
    seq = iter(range(1000))

    def stamp(_fmt):
        return "20261215-%04d" % next(seq)

    monkeypatch.setattr(gb.time, "strftime", stamp)


def test_backup_and_restore_roundtrip(cookie_site):
    _site, profile = cookie_site
    dest = gb.backup_cookies("gpt")
    assert dest and os.path.isdir(dest)
    cookie = profile / "Default" / "Network" / "Cookies"
    cookie.write_bytes(b"corrupted")          # the session dies
    assert gb.restore_cookies("gpt") is True  # problem path brings it back
    assert cookie.read_bytes() == b"cookie-v1"


def test_restore_false_when_no_backups(cookie_site):
    assert gb.restore_cookies("gpt") is False


def test_backup_prunes_old_snapshots(cookie_site, monkeypatch):
    _fake_stamp(monkeypatch)
    for _ in range(gb.COOKIE_BACKUPS_KEPT + 2):
        gb.backup_cookies("gpt")
    dirs = gb._cookie_backup_dirs("gpt")
    assert len(dirs) == gb.COOKIE_BACKUPS_KEPT  # shelf stays small


def test_discard_backup_drops_only_suspect_snapshot(cookie_site):
    _site, profile = cookie_site
    gb.backup_cookies("gpt")                    # older known-good
    newest = gb.backup_cookies("gpt")           # this run's snapshot
    gb.discard_backup(newest)                   # session found dead
    dirs = gb._cookie_backup_dirs("gpt")
    assert newest not in dirs and len(dirs) == 1  # known-good survives
    cookie = profile / "Default" / "Network" / "Cookies"
    assert cookie.read_bytes() == b"cookie-v1"    # live profile untouched


def test_recover_session_signals_relaunch_never_relaunches(monkeypatch, tmp_path):
    """Dead session: graceful shutdown, discard suspect snapshot, restore,
    then raise _RelaunchNeeded — the relaunch belongs to a FRESH process.
    The old in-process relaunch was the third habitat of the asyncio crash
    (a second sync_playwright().start() after pw.stop())."""
    events = []
    site = {"name": "gpt", "profile": str(tmp_path / "p")}
    monkeypatch.setattr(gb, "SITES", {"gpt": site})
    monkeypatch.setattr(gb, "_shutdown",
                        lambda *a, **k: events.append("shutdown"))
    monkeypatch.setattr(gb, "discard_backup",
                        lambda d: events.append("discard:%s" % d))
    monkeypatch.setattr(gb, "restore_cookies",
                        lambda n: events.append("restore") or True)
    monkeypatch.setattr(gb, "_launch_browser",
                        lambda s: events.append("MUST-NOT-LAUNCH"))
    with pytest.raises(gb._RelaunchNeeded):
        gb._recover_session(site, "gpt", None, None, None, "snap-x")
    assert events == ["shutdown", "discard:snap-x", "restore"]
    assert "MUST-NOT-LAUNCH" not in events


def test_ask_subprocess_retries_once_on_relaunch(monkeypatch):
    """Exit 3 = cookies restored, relaunch in a fresh process: the consult
    path retries ONCE; the retry's failure propagates (no loops)."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return _FakeRun(gb.RELAUNCH_EXIT_CODE, stderr="restored")
        return _FakeRun(0, stdout="the answer")

    monkeypatch.setattr(gb.subprocess, "run", fake_run)
    assert gb.ask_subprocess("q", site_name="gpt") == "the answer"
    assert len(calls) == 2


def test_ask_subprocess_no_retry_loop(monkeypatch):
    def fake_run(cmd, **kwargs):
        return _FakeRun(gb.RELAUNCH_EXIT_CODE, stderr="restored")

    monkeypatch.setattr(gb.subprocess, "run", fake_run)
    with pytest.raises(gb.BridgeError):
        gb.ask_subprocess("q", site_name="gpt")


def test_recover_session_loud_when_no_backup(monkeypatch, tmp_path):
    events = []
    site = {"name": "gpt", "profile": str(tmp_path / "p")}
    monkeypatch.setattr(gb, "SITES", {"gpt": site})
    monkeypatch.setattr(gb, "_shutdown", lambda *a, **k: events.append("shutdown"))
    monkeypatch.setattr(gb, "discard_backup", lambda d: events.append("discard"))
    monkeypatch.setattr(gb, "restore_cookies", lambda n: False)
    with pytest.raises(gb.BridgeError) as e:
        gb._recover_session(site, "gpt", None, None, None, None)
    assert "--login" in str(e.value)
    assert events == ["shutdown", "discard"]  # never launched, never checked


def test_recover_session_relraises_for_fresh_process(monkeypatch, tmp_path):
    """Restore succeeded but the human-relogin window ALSO belongs to a
    fresh process — _RelaunchNeeded carries it; nothing launches here."""
    site = {"name": "gpt", "profile": str(tmp_path / "p")}
    monkeypatch.setattr(gb, "SITES", {"gpt": site})
    shuts = []
    monkeypatch.setattr(gb, "_shutdown", lambda *a, **k: shuts.append(1))
    monkeypatch.setattr(gb, "discard_backup", lambda d: None)
    monkeypatch.setattr(gb, "restore_cookies", lambda n: True)
    monkeypatch.setattr(gb, "_launch_browser",
                        lambda s: shuts.append("MUST-NOT-LAUNCH"))
    with pytest.raises(gb._RelaunchNeeded):
        gb._recover_session(site, "gpt", None, None, None, "s")
    assert shuts == [1]  # the dead window closed once; nothing else launched


def test_login_snapshots_after_verified_login(monkeypatch, tmp_path):
    events = []
    site = {
        "name": "gpt", "url": "https://example.test/", "marker": "example.test",
        "profile": str(tmp_path / "profile"), "lock": str(tmp_path / "lock"),
        "composer": ["c"], "login_btns": [], "new_chat": [], "send": ["s"],
        "stop": [], "extractor": "gpt",
    }
    page = _FakePage(url=site["url"])
    monkeypatch.setattr(gb, "SITES", {"gpt": site})
    monkeypatch.setattr(gb, "_launch_browser", lambda s: (None, None, None, page))
    monkeypatch.setattr(gb, "_google_prime", lambda p, wait_seconds=300: True)
    monkeypatch.setattr(gb, "_logged_in", lambda s, p, wait=45: True)
    monkeypatch.setattr(gb, "_shutdown", lambda pw, b, pr, keep_alive=False: None)
    monkeypatch.setattr(gb, "backup_cookies",
                        lambda name: events.append("backup"))
    assert gb.login("gpt") is True
    assert events == ["backup"]  # ALREADY-LOGGED-IN path snapshots too


# --- resident mode: warm windows, no cold starts -------------------------

def test_resident_flag_from_env(monkeypatch):
    monkeypatch.setenv("NUMBAT_RESIDENT", "1")
    assert gb._resident() is True
    monkeypatch.setenv("NUMBAT_RESIDENT", "")
    assert gb._resident() is False
    monkeypatch.delenv("NUMBAT_RESIDENT", raising=False)
    assert gb._resident() is False


class _FakeBrowser:
    def __init__(self):
        self.closed = []


class _FakePW:
    def __init__(self):
        self.stopped = []

    def stop(self):
        self.stopped.append(1)


class _FakeCDP:
    def __init__(self, browser):
        self.browser = browser

    def send(self, method, timeout=0):
        self.browser.closed.append(method)


def test_shutdown_keep_alive_disconnects_only(monkeypatch):
    """RESIDENT law: keep_alive never closes the browser — no Browser.close,
    no browser.close, no proc kill; Playwright merely disconnects."""
    browser = _FakeBrowser()
    pw = _FakePW()
    monkeypatch.setattr(gb, "_kill_chrome_tree", lambda proc: browser.closed.append("killed"))
    gb._shutdown(pw, browser, proc=None, keep_alive=True)
    assert browser.closed == []  # nothing touched the browser
    assert pw.stopped == [1]  # only disconnected


def test_shutdown_default_closes_via_cdp(monkeypatch):
    browser = _FakeBrowser()
    pw = _FakePW()

    class _Ctx:
        pages = [_FakePage()]

    class _B:
        contexts = [_Ctx()]

    fake_browser = _B()
    sent = []
    monkeypatch.setattr(fake_browser.__class__, "close",
                        lambda self: sent.append("browser-close"), raising=False)
    gb._shutdown(pw, fake_browser, proc=None)
    assert sent == ["browser-close"]


def test_site_tab_open_true_when_marker_page_present(monkeypatch):
    monkeypatch.setattr(gb.urllib.request, "urlopen",
                        lambda url, timeout=2: io.BytesIO(
                            b'[{"type":"page","url":"https://claude.ai/new"}]'))
    assert gb._site_tab_open(9222, "claude.ai") is True


def test_site_tab_open_false_otherwise(monkeypatch):
    monkeypatch.setattr(gb.urllib.request, "urlopen",
                        lambda url, timeout=2: io.BytesIO(
                            b'[{"type":"page","url":"https://other.example/"}]'))
    assert gb._site_tab_open(9222, "claude.ai") is False

    def boom(url, timeout=2):
        raise OSError("dead")

    monkeypatch.setattr(gb.urllib.request, "urlopen", boom)
    assert gb._site_tab_open(9222, "claude.ai") is False  # fail-closed: Popen


def test_open_one_leaves_window_warm(monkeypatch, tmp_path, capsys):
    site = {
        "name": "gpt", "url": "https://example.test/", "marker": "example.test",
        "profile": str(tmp_path / "profile"), "lock": str(tmp_path / "lock"),
        "composer": ["c"], "login_btns": [], "new_chat": [], "send": ["s"],
        "stop": [], "extractor": "gpt",
    }
    monkeypatch.setattr(gb, "SITES", {"gpt": site})
    shutdowns = []
    monkeypatch.setattr(gb, "_launch_browser", lambda s: (None, None, None, None))
    monkeypatch.setattr(gb, "_shutdown",
                        lambda pw, b, pr, keep_alive=False:
                        shutdowns.append(keep_alive))
    assert gb.open_one("gpt") == 0
    assert shutdowns == [True]  # window stays resident


def test_open_all_fresh_process_per_site(monkeypatch, capsys):
    order = []
    codes = {"gpt": 0, "claude": 0, "deepseek": 2}

    def fake_run(cmd, **kwargs):
        order.append(cmd[cmd.index("--site") + 1])
        assert "--open-one" in cmd
        return _FakeRun(codes[order[-1]])

    monkeypatch.setattr(gb.subprocess, "run", fake_run)
    assert gb.open_all() == 1  # one site failed -> exit 1
    assert order == ["gpt", "claude", "deepseek"]
    assert "[open] deepseek: failed" in capsys.readouterr().out


def test_ask_first_process_hands_off_to_relaunch(monkeypatch, tmp_path):
    """FIRST PROCESS, session dead: cookie restore runs, then
    _RelaunchNeeded propagates (exit 3 via main) — NO second launch ever
    happens in this interpreter (the asyncio-crash law)."""
    events = []
    _patch_ask_world(monkeypatch, tmp_path, events, relogin_result=True)
    monkeypatch.delenv("NUMBAT_RELOGIN_RETRY", raising=False)
    monkeypatch.setattr(gb, "restore_cookies",
                        lambda name: events.append("restore") or True)
    with pytest.raises(gb._RelaunchNeeded):
        gb.ask("hello?", site_name="gpt")
    assert events.count("launch") == 1  # ONE launch, one start, done
    # shutdown x2: recover closes the dead window; ask's finally is the
    # safety net on already-dead handles — both correct, idempotent
    assert events.count("shutdown") == 2
    assert events.index("discard") < events.index("restore") < len(events)
