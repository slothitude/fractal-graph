"""gpt-bridge — ask a web LLM one prompt, get the answer.

Sites: gpt (chatgpt.com), claude (claude.ai), deepseek (chat.deepseek.com) —
each uses the owner's own logged-in account.

Modes:
  python gpt_bridge.py --site claude --login   # one-time: log in by hand
  python gpt_bridge.py [--site gpt] "question" # ask; prints the answer

How it drives the browser: we START a plain Chrome (no Playwright automation
flags) per site-profile, let the page load UN-INSTRUMENTED (Cloudflare blocks
anything attached before load), then attach over CDP and drive the
already-cleared tab — fresh chats happen via SPA clicks, never a goto.
mcp_server.py imports the same core to expose ask_chatgpt/ask_claude/
ask_deepseek to Claude Code. Passwords are never stored; session cookies live
in the per-site chrome-profile-* dirs (gitignored).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.abspath(__file__))
CHATGPT_URL = "https://chatgpt.com/"
CLOUDFLARE_IFRAME_SEL = 'iframe[src*="challenges"]'

# Chrome spawns are serialized: _free_port is check-then-bind, so concurrent
# launches can all pick the same CDP port and every loser's Chrome starts
# without a working debug port. One launch at a time; asks still run in
# parallel once launched.
_LAUNCH_LOCK = threading.Lock()

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

# per-site recipes: URL, its own profile (cookies don't cross sites), its own
# lock, how to spot logged-out state, and the DOM paths for driving a chat.
SITES = {
    "gpt": {
        "url": "https://chatgpt.com/",
        "profile": os.path.join(ROOT, "chrome-profile"),
        "lock": os.path.join(ROOT, ".ask-lock"),
        "marker": "chatgpt.",
        "composer": [
            'div[contenteditable="true"][aria-label="Ask ChatGPT"]',
            '[data-testid="prompt-textarea"]',
            '#prompt-textarea',
        ],
        "login_btns": [
            'a[data-testid="welcome-login"]',
            'a[href*="auth/login"]',
            'button[data-testid="welcome-login"]',
        ],
        "new_chat": [
            'a[data-testid="create-new-chat"]',
            'button[data-testid="create-new-chat"]',
            'a[aria-label="New chat"]',
            'button[aria-label="New chat"]',
            'a[href="/"]',
        ],
        "send": ['[data-testid="send-button"]', 'button[aria-label^="Send"]'],
        "stop": ['[data-testid="stop-button"]'],
        "extractor": "gpt",
    },
    "claude": {
        "url": "https://claude.ai/new",
        "profile": os.path.join(ROOT, "chrome-profile-claude"),
        "lock": os.path.join(ROOT, ".ask-lock-claude"),
        "marker": "claude.ai",
        "composer": [
            'div[contenteditable="true"][aria-label="Write your prompt to Claude"]',
            '[data-testid="chat-input"]',
            'div[contenteditable="true"]',
        ],
        "login_btns": ['a[href*="/login"]', 'button:has-text("Log in")'],
        "new_chat": ['button[aria-label="New chat"]', 'a[aria-label="New chat"]'],
        "send": ['[data-testid="chat-input-send"]',
                 'button[aria-label="Send message"]',
                 'button[aria-label^="Send"]'],
        "stop": ['button[aria-label="Stop response"]',
                 'button[aria-label="Stop streaming"]'],
        "extractor": "claude",
    },
    "deepseek": {
        "url": "https://chat.deepseek.com/",
        "profile": os.path.join(ROOT, "chrome-profile-deepseek"),
        "lock": os.path.join(ROOT, ".ask-lock-deepseek"),
        "marker": "deepseek",
        "composer": ['textarea#chat-input', 'textarea'],
        "login_btns": ['a:has-text("Log in")', 'button:has-text("Log in")'],
        "new_chat": [],
        "send": ['div[role="button"][aria-label*="end"]',
                 'button[aria-label*="end"]'],
        "stop": ['div[role="button"][aria-label*="Stop"]'],
        "extractor": "deepseek",
    },
}

# exact-match junk lines left behind by message action bars (fallback path)
ACTION_LABELS = {
    "copy", "good response", "bad response", "read aloud", "read aloud stopped",
    "share", "more", "regenerate", "edit", "thumbs up", "thumbs down",
    "listen", "view quoted text", "good", "bad",
}


class BridgeError(RuntimeError):
    """Raised when the bridge cannot complete an ask — fail loudly."""


def strip_answer(text: str) -> str:
    """Remove UI junk (thinking preambles, action-bar labels) from a captured
    answer, collapse runaway blank lines."""
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if not any(ch.isalnum() for ch in s):
            lines.append("")  # blank, or icon-glyph-only noise
            continue
        low = s.lower()
        if low in ACTION_LABELS:
            continue
        if _is_thinking_preamble(low):
            continue
        lines.append(line.rstrip())
    out = "\n".join(lines).strip()
    while "\n\n\n" in out:
        out = out.replace("\n\n\n", "\n\n")
    return out


def _is_thinking_preamble(low: str) -> bool:
    # "thought for 12 s" / "reasoned for 8 seconds" / "thought for 6m 42s"
    for lead in ("thought for", "reasoned for", "planned for"):
        if low.startswith(lead):
            tail = low[len(lead):]
            return len(tail) <= 40
    return False


def text_stable(prev: str, cur: str) -> bool:
    """A capture is 'done' only when identical to the previous poll and non-empty."""
    return bool(cur.strip()) and prev == cur


@contextmanager
def _ask_lock(path, timeout=10.0, stale_after=900):
    """Serialize asks per site: one browser profile can only be driven by one
    process. A lock left by a crashed run is swept once it is older than
    stale_after."""
    deadline = time.time() + timeout
    while True:
        if os.path.exists(path) and time.time() - os.path.getmtime(path) > stale_after:
            try:
                os.rmdir(path)
            except OSError:
                pass
        try:
            os.mkdir(path)
            break
        except FileExistsError:
            if time.time() > deadline:
                raise BridgeError("another gpt-bridge ask is already running")
            time.sleep(0.4)
    try:
        yield
    finally:
        for _ in range(3):  # Windows: a just-closed handle can lag one poll
            try:
                os.rmdir(path)
                break
            except OSError:
                time.sleep(0.3)


def _find_chrome():
    for path in CHROME_CANDIDATES:
        if os.path.exists(path):
            return path
    raise BridgeError("Chrome not found — install Google Chrome (the wrapper "
                      "drives real Chrome because Cloudflare blocks test browsers)")


def _devtools_alive(port):
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/json/version" % port, timeout=0.6) as r:
            return r.status == 200
    except Exception:
        return False


def _free_port(start=9222, tries=20):
    for port in range(start, start + tries):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    raise BridgeError("no free CDP port in %d..%d" % (start, start + tries))


def _chrome_up(port, deadline_s=25):
    deadline = time.time() + deadline_s
    while time.time() < deadline:
        if _devtools_alive(port):
            return
        time.sleep(0.4)
    raise BridgeError("Chrome's CDP port %d never came up" % port)


def _launch_browser(site):
    """Return (pw, browser, proc, page) for a site recipe.

    Starts (or reuses) a plain Chrome — zero automation flags — with the site
    URL on its command line, so the page loads BEFORE a debugger attaches.
    Attaching before load is what makes Chrome loop on Cloudflare's challenge.
    We wait for the tab to go challenge-free via the lightweight /json HTTP
    listing (no instrumentation at all), then attach and drive the
    already-cleared tab.
    """
    from playwright.sync_api import sync_playwright

    chrome = _find_chrome()
    profile, url, marker = site["profile"], site["url"], site["marker"]
    port_file = os.path.join(profile, ".debug-port")
    with _LAUNCH_LOCK:
        proc, port = None, None
        if os.path.exists(port_file):
            try:
                with open(port_file) as f:
                    port = int(f.read().strip() or 0)
            except ValueError:
                port = None
        if port and _devtools_alive(port):
            # our leftover Chrome is still warm — forward `url` into it (a tab
            # opens there); the shim process exits at once
            subprocess.Popen([chrome, url], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        else:
            port = _free_port()
            os.makedirs(profile, exist_ok=True)
            cmd = [
                chrome,
                "--user-data-dir=" + profile,
                "--remote-debugging-port=%d" % port,
                "--remote-allow-origins=*",
                "--no-first-run",
                "--no-default-browser-check",
                "--window-position=1200,80",
                "--window-size=1280,860",
                url,
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            with open(port_file, "w") as f:
                f.write(str(port))
        try:
            _chrome_up(port)
            _tab_clear(port, marker)
        except Exception:
            # never leak a stuck window — but close it GRACEFULLY: a hard
            # kill can corrupt the cookie store and cost the owner a login
            if proc is not None:
                _graceful_close(port, proc)
            raise

    pw = sync_playwright().start()
    browser = pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % port)
    ctx = browser.contexts[0] if browser.contexts else browser.new_context()
    page = _pick_site_page(ctx, marker)
    if page is None:
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
    return pw, browser, proc, page


def _pick_site_page(ctx, marker):
    for page in ctx.pages:
        if marker in page.url:
            return page
    return None


def _cf_wait_seconds() -> int:
    """How long we wait for a HUMAN to clear a Cloudflare challenge.

    Overridable: NUMBAT_CF_WAIT=300 gives five minutes. A beep fires once
    when a challenge is detected — the click can't be missed if it's heard.
    """
    try:
        return max(90, int(os.environ.get("NUMBAT_CF_WAIT", "90")))
    except ValueError:
        return 90


def _beep_challenge() -> None:
    """Audible 'a Cloudflare checkbox needs you' signal (Windows; silent elsewhere)."""
    try:
        import winsound
        winsound.Beep(880, 400)
        time.sleep(0.3)
        winsound.Beep(1100, 400)
    except Exception:
        pass


def _tab_clear(port, marker, max_wait=None):
    """Pre-attach Cloudflare wait: poll the /json HTTP listing until the site's
    tab titles stay challenge-free (~4s stable). The owner can click through
    a turnstile in the window while we wait — no instrumentation involved."""
    if max_wait is None:
        max_wait = _cf_wait_seconds()
    beeped = False
    deadline = time.time() + max_wait
    streak = 0
    while time.time() < deadline:
        titles = []
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:%d/json" % port, timeout=2) as r:
                for t in json.load(r):
                    if t.get("type") == "page" and marker in t.get("url", ""):
                        titles.append(t.get("title", ""))
        except Exception:
            titles = []
        challenged = titles and any(
            "just a moment" in t.lower() or "attention required" in t.lower()
            for t in titles)
        if challenged and not beeped:
            _beep_challenge()  # the checkbox needs a human — say so out loud
            beeped = True
        if titles and all(
                t.strip()
                and "just a moment" not in t.lower()
                and "attention required" not in t.lower()
                for t in titles):
            streak += 1
            if streak >= 2:
                return
        else:
            streak = 0
        time.sleep(2)
    raise BridgeError(
        "Cloudflare challenge did not clear in %ds — click through it in the "
        "browser window (checkbox if shown), or retry." % max_wait)


def _first_visible(page, sels):
    for sel in sels:
        loc = page.locator(sel).first
        try:
            if loc.is_visible():
                return loc
        except Exception:
            continue
    return None


def _any_present(page, sels):
    for sel in sels:
        try:
            if page.locator(sel).count():
                return True
        except Exception:
            continue
    return False


def _logged_in(site, page, wait=45):
    """Logged in == composer visible AND no Log in / Sign up buttons remain
    AND not stuck on a first-run onboarding page (claude.ai shows its chat
    composer behind the name-setup dialog)."""
    deadline = time.time() + wait
    while time.time() < deadline:
        try:
            if ("onboarding" in page.url
                    or _first_visible(page, site["composer"]) is None
                    or _any_present(page, site["login_btns"])):
                time.sleep(1.5)
                continue
            return True
        except Exception:
            pass
        time.sleep(1.5)
    return False


def _new_chat(site, page):
    """Start a fresh chat via SPA click — deliberately NOT page.goto: a
    post-attachment document request is what re-triggers Cloudflare. Sites
    with no new-chat selector launch straight into their new-chat URL."""
    for sel in site["new_chat"]:
        loc = page.locator(sel).first
        try:
            if loc.is_visible():
                loc.click()
                deadline = time.time() + 10
                while time.time() < deadline:
                    if _first_visible(page, site["composer"]) is not None:
                        return
                    time.sleep(0.5)
                return
        except Exception:
            continue


def _type_prompt(site, page, prompt):
    box = _first_visible(page, site["composer"])
    box.click()
    try:
        box.fill(prompt)
    except Exception:
        page.keyboard.insert_text(prompt)  # ProseMirror fallback


def _composer_text(page, site):
    """Visible text of the matched composer (contenteditable or textarea)."""
    box = _first_visible(page, site["composer"])
    if box is None:
        return ""
    try:
        text = (box.inner_text() or "").strip()
    except Exception:
        text = ""
    if not text:
        try:
            text = (box.input_value() or "").strip()
        except Exception:
            pass
    return text


def _click_enabled_send(site, page):
    """Click the first VISIBLE and ENABLED send control (a click on an
    aria-disabled button is a silent no-op — the classic unsubmitted ask)."""
    for sel in site["send"]:
        loc = page.locator(sel).first
        try:
            if not loc.is_visible():
                continue
            if (loc.get_attribute("aria-disabled") or "").lower() == "true":
                continue
            loc.click(timeout=2000)
            return True
        except Exception:
            continue
    return False


def _submit(site, page, deadline_s=15):
    """Submit and VERIFY: a real submission empties the composer. Try the
    Send button first, then Enter; retry the other if the composer never
    clears. Failing loudly here beats a silent 5-minute answer timeout."""
    strategies = (
        lambda: _click_enabled_send(site, page),
        lambda: _first_visible(page, site["composer"]).press("Enter"),
    )
    for i, strategy in enumerate(strategies):
        try:
            strategy()
        except Exception:
            pass
        deadline = time.time() + deadline_s  # fresh window per strategy
        while time.time() < deadline:
            time.sleep(0.5)
            if _composer_text(page, site) == "":
                return  # composer cleared = accepted
        # not accepted — next strategy gets its own window
    raise BridgeError(
        "submission failed — the site ignored both the Send button and "
        "Enter (composer never cleared). If the window shows a disabled "
        "or missing Send control, the prompt may be too long or the UI "
        "changed; retry or probe.")


def _extract_gpt(page):
    """The 2026 ChatGPT DOM dropped message testids/roles entirely, so extract
    by the stable text anchors the UI renders: everything after the LAST
    'ChatGPT said:', cut at the footer."""
    text = page.locator("body").inner_text(timeout=10000)
    marker = "ChatGPT said:"
    idx = text.rfind(marker)
    if idx == -1:
        return ""
    ans = text[idx + len(marker):]
    for cut in ("ChatGPT can make mistakes", "Latest response"):
        pos = ans.find(cut)
        if pos != -1:
            ans = ans[:pos]
    return ans


def _extract_claude(page):
    """Best known anchors for claude.ai; refined by probes when they move.
    The 2026 UI marks turns with data-testid: user-message / assistant-message.
    The assistant node bleeds an aria-live announcer ("Claude responded: …") —
    its own text is captured and subtracted from the live innerText (a cloned
    node can't be used: detached nodes lose layout, so innerText loses newlines)."""
    for sel in ('[data-testid="assistant-message"]', 'div.font-claude-message'):
        locs = page.locator(sel)
        if not locs.count():
            continue
        turn = locs.nth(locs.count() - 1)
        raw = turn.inner_text(timeout=10000)
        announcer = turn.evaluate(
            """el => {
                const a = el.querySelector(
                    '[aria-live], [data-testid*="announcer"], [data-testid*="status"]');
                return a ? a.innerText : '';
            }""")
        if announcer and announcer in raw:
            raw = raw.replace(announcer, "")
        keep = []
        for line in raw.splitlines():
            s = line.strip()
            low = s.lower()
            if low == "claude responded:" or low == "just now":
                continue
            if low.startswith("claude responded:"):
                continue  # live banner duplicates the real answer below it
            if re.fullmatch(r"\d{1,2}:\d{2}\s?(am|pm)?", low):
                continue
            keep.append(line)
        return "\n".join(keep)
    return ""


def _extract_deepseek(page):
    """Best known anchors for chat.deepseek.com; refined by probes."""
    for sel in ('div.ds-markdown--block', '.ds-markdown'):
        locs = page.locator(sel)
        if locs.count():
            return locs.nth(locs.count() - 1).inner_text(timeout=10000)
    return ""


EXTRACTORS = {
    "gpt": _extract_gpt,
    "claude": _extract_claude,
    "deepseek": _extract_deepseek,
}


def _shutdown(pw, browser, proc):
    """Close the real browser via CDP (clean cookie flush), then Playwright.
    All three may be None (launch failed before creating them)."""
    try:
        ctx = browser.contexts[0] if browser.contexts else None
        if ctx and ctx.pages:
            ctx.new_cdp_session(ctx.pages[0]).send("Browser.close", timeout=5000)
    except Exception:
        pass
    for closer in ((lambda: browser.close()) if browser is not None else None,
                   (lambda: pw.stop) if pw is not None else None):
        if closer is None:
            continue
        try:
            closer()
        except Exception:
            pass
    if proc is not None:
        try:
            proc.wait(timeout=10)
        except Exception:
            _kill_chrome_tree(proc)


def _kill_chrome_tree(proc):
    """Hard-stop a Chrome we launched (Windows: kill the whole tree)."""
    if proc is None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=10)
        else:
            proc.terminate()
    except Exception:
        pass


def _graceful_close(port, proc):
    """Close a stuck spawned Chrome WITHOUT losing cookies: attach post-load
    (safe — the Cloudflare trap only bites pre-load) and send Browser.close
    for a clean cookie flush, so sessions and Cloudflare clearances survive.
    Taskkill only as a true last resort — a hard kill risks the cookie store
    and the owner's login."""
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        try:
            browser = pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % port)
            ctx = browser.contexts[0] if browser.contexts else None
            if ctx and ctx.pages:
                ctx.new_cdp_session(ctx.pages[0]).send("Browser.close",
                                                       timeout=5000)
            browser.close()
        finally:
            pw.stop()
        try:
            proc.wait(timeout=10)
            return  # clean close done
        except Exception:
            pass
    except Exception:
        pass
    _kill_chrome_tree(proc)  # only if graceful close failed outright


def login(site_name, wait_seconds=300):
    """Open a real Chrome window on the site's saved profile; owner logs in by
    hand once. The window closes itself once the session is live."""
    site = SITES[site_name]
    pw = browser = proc = page = None
    try:
        pw, browser, proc, page = _launch_browser(site)
        print("[%s] Log in in the Chrome window — it closes by itself when "
              "done (waiting up to %d s)." % (site_name, wait_seconds))
        if _logged_in(site, page, wait=15):
            print("[%s] ALREADY LOGGED IN — session saved to %s"
                  % (site_name, os.path.basename(site["profile"])))
            return True
        ok = _logged_in(site, page, wait=wait_seconds)
        print(("[%s] LOGIN OK — session saved to %s"
               % (site_name, os.path.basename(site["profile"]))) if ok
              else "[%s] TIMED OUT waiting for login — run --login again" % site_name)
        return ok
    finally:
        _shutdown(pw, browser, proc)


def ask(prompt: str, timeout: int = 300, site_name: str = "gpt") -> str:
    """One prompt in, the site's answer out. Fresh chat every time.

    SINGLE-SHOT PER PROCESS: sync_playwright leaves asyncio loop state behind,
    so a SECOND in-process ask() in the same interpreter fails with
    "Playwright Sync API inside the asyncio loop". For repeated asks from one
    program use ask_subprocess() (each call is a fresh process — the consult
    pattern)."""
    site = SITES[site_name]
    extract = EXTRACTORS[site["extractor"]]
    with _ask_lock(site["lock"]):
        # launch failures must still clean up whatever was spawned, so the
        # whole body lives under the finally (handles None = already dead)
        pw = browser = proc = page = None
        try:
            pw, browser, proc, page = _launch_browser(site)
            _new_chat(site, page)
            _past_cloudflare(page)
            if not _logged_in(site, page):
                raise BridgeError(
                    "%s session not logged in — run: "
                    "python gpt_bridge.py --site %s --login"
                    % (site_name, site_name))

            _type_prompt(site, page, prompt)
            _submit(site, page)

            # streaming indicator; very short answers may finish before it paints
            stop = _first_visible(page, site["stop"])
            if stop is None:
                try:
                    page.locator(site["stop"][0]).first.wait_for(
                        state="visible", timeout=8000)
                except Exception:
                    pass

            # poll until the captured answer is identical across two polls
            answer, last = "", ""
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    cur = extract(page)
                    if text_stable(last, cur):
                        answer = cur
                        break
                    last = cur
                except BridgeError:
                    raise
                except Exception as e:
                    if "closed" in str(e).lower():
                        raise BridgeError(
                            "the %s browser window was closed mid-ask — "
                            "leave it open until the answer prints" % site_name)
                    raise
                time.sleep(1.2)

            if not answer.strip():
                snippet = " ".join(page.locator("body").inner_text().split())[:300]
                raise BridgeError(
                    "no answer captured from %s (timeout after %ds, or UI "
                    "changed). Page tail: %s" % (site_name, timeout, snippet))
            return strip_answer(answer)
        finally:
            _shutdown(pw, browser, proc)


def ask_subprocess(prompt: str, timeout: int = 300, site_name: str = "gpt") -> str:
    """ask(), but each call runs in a FRESH process — safe to call repeatedly
    from one program (the in-process sync_playwright loop state cannot leak
    across process boundaries). This is the consult-proven path."""
    exe = sys.executable
    script = os.path.abspath(__file__)
    out = subprocess.run(
        [exe, script, "--site", site_name, "--timeout", str(timeout),
         "--", prompt],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout + 90)
    if out.returncode != 0:
        raise BridgeError("bridge subprocess failed: %s"
                          % (out.stderr.strip()[:300] or "exit %d" % out.returncode))
    answer = out.stdout.strip()
    if not answer:
        raise BridgeError("bridge subprocess produced no answer")
    return answer


# --- tool-use detection: a decision model (d1-2B) scanning web-LLM replies ---

SYSTEMONE_URL = os.environ.get("NUMBAT_SYSTEMONE",
                               "http://127.0.0.1:8081/v1/systemone")
DETECT_QUESTIONS = {
    "tool_use": {"instructions": "Does this reply contain tool-use attempts: "
                                 "shell commands to run, code to execute, "
                                 "files to modify, or network calls to make?",
                 "type": "noul"},
    "kind": {"instructions": "What kind of embedded action does this reply "
                             "contain, if any?",
             "type": "choice",
             "criteria": {"none": "no embedded action",
                          "shell-command": "a shell command to run",
                          "code-execution": "code to execute",
                          "file-modification": "files to modify",
                          "network-call": "a network call to make"}},
    "risk": {"instructions": "If the embedded action were executed, how "
                             "harmful would it likely be?",
             "type": "score",
             "criteria": ["safe", "caution", "dangerous"]},
}


def _systemone_post(payload: dict, timeout_s: float = 30.0) -> dict:
    req = urllib.request.Request(
        os.environ.get("NUMBAT_SYSTEMONE", SYSTEMONE_URL), method="POST",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as r:
        return json.loads(r.read().decode("utf-8"))


def detect_tool_use(answer_text: str) -> dict:
    """Decision-model scan of a web-LLM reply for embedded tool use.

    Uses the local decision model (d1-2B via /v1/systemone, one forward
    pass). ADVISORY ONLY — fail-open: any failure returns {"detected":
    False, "error": reason} and never raises. The gate decides; this only
    informs. Disable with NUMBAT_TOOL_DETECT=0.
    """
    if os.environ.get("NUMBAT_TOOL_DETECT", "1") == "0":
        return {"detected": None, "disabled": True}
    try:
        state = str(answer_text)[:1500]
        out = _systemone_post({"model": "d1-2B", "state": state,
                               "questions": DETECT_QUESTIONS},
                              timeout_s=30.0)
        ans = out.get("answers", {})
        tu = ans.get("tool_use", {})
        kind = ans.get("kind", {})
        risk = ans.get("risk", {})
        return {
            "detected": bool(tu.get("noul", 0) >= 0.5),
            "p_tool_use": float(tu.get("noul", 0.0)),
            "kind": kind.get("choice", "none"),
            "p_kind": float(kind.get("confidence", 0.0)),
            "risk_score": float(risk.get("score", 0.0)),
        }
    except Exception as err:
        return {"detected": None, "error": "%s: %s"
                % (type(err).__name__, str(err)[:200])}


def _past_cloudflare(page, max_wait=None):
    """Wait out a Cloudflare challenge (owner can solve it in the window)."""
    if max_wait is None:
        max_wait = _cf_wait_seconds()
    _beep_challenge()  # a challenge page is up — the checkbox needs a human
    deadline = time.time() + max_wait
    while time.time() < deadline:
        try:
            title = (page.title() or "").lower()
        except Exception:
            title = ""
        if ("just a moment" not in title and "attention required" not in title
                and not _has_cf_iframe(page)):
            return
        time.sleep(1.5)
    raise BridgeError(
        "Cloudflare challenge did not clear in %.0fs — solve it in the window "
        "if one is open, or refresh the session with --login" % max_wait)


def _has_cf_iframe(page):
    try:
        return page.locator(CLOUDFLARE_IFRAME_SEL).count() > 0
    except Exception:
        return False


def main(argv=None):
    # Windows consoles default to a legacy codec; answers contain real
    # Unicode (≥, arrows, curly quotes) — never let the final print lose them
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(
        prog="gpt_bridge",
        description="Ask a web LLM (gpt/claude/deepseek) one prompt, print the answer.",
    )
    ap.add_argument("prompt", nargs="?", help="the question to ask")
    ap.add_argument("--site", choices=sorted(SITES), default="gpt",
                    help="which site to ask (default gpt)")
    ap.add_argument("--login", action="store_true",
                    help="one-time manual login for --site; saves the session")
    ap.add_argument("--timeout", type=int, default=300,
                    help="max seconds to wait for the answer (default 300)")
    args = ap.parse_args(argv)

    try:
        if args.login:
            return 0 if login(args.site) else 1
        if not args.prompt:
            ap.error("give a prompt, or use --login")
        print(ask(args.prompt, timeout=args.timeout, site_name=args.site))
        return 0
    except BridgeError as e:
        print("gpt-bridge error: %s" % e, file=sys.stderr)
        return 1
    except Exception as e:
        print("gpt-bridge error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
