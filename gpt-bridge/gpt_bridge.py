"""gpt-bridge — ask a web LLM one prompt, get the answer.

Sites: gpt (chatgpt.com), claude (claude.ai), deepseek (chat.deepseek.com) —
each uses the owner's own logged-in account.

Modes:
  python gpt_bridge.py --site claude --login   # one-time: log in by hand
  python gpt_bridge.py --login-all             # one-time login, all 3 sites
  python gpt_bridge.py --status                # which sites are logged in?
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
import shutil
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

# Google priming: --login first signs a Google account into the site's own
# profile, so the site's "Continue with Google" becomes a one-click re-login
# that outlives site logouts (Google sessions last months).
GOOGLE_ACCOUNTS_URL = "https://accounts.google.com/"
GOOGLE_IN_SELS = [
    'a[aria-label*="Google Account"]',   # avatar chip (label carries the email)
    'a[href*="myaccount.google.com"]',
]
GOOGLE_OUT_SELS = [
    'input[type="email"]',               # the accounts.google.com login form
    'input[type="password"]',
    'h1:has-text("Sign in")',
]
_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")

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
        "name": "gpt",
        "port_base": 9222,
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
        "name": "claude",
        "port_base": 9322,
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
        "name": "deepseek",
        "port_base": 9422,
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

# the house sequential-dispatch order for --login-all / --status
SITE_ORDER = ("gpt", "claude", "deepseek")

# --- cookie safety workflow (owner law 12-15) ---------------------------------
# NEVER delete cookies as routine maintenance or "to be safe". The flow is:
# snapshot the session right before an ask/login; if a session is ever found
# dead, RESTORE the newest known-good snapshot and retry — only when restore
# also fails does the owner get asked to log in by hand (and that fresh login
# is instantly re-snapshotted). The ONE problem-time deletion in this file is
# discard_backup(): when a session turns up dead, the snapshot taken for that
# run is suspect (it may have captured the broken state), so it is thrown away
# and the older, known-good snapshot is restored instead. Backups are cookies
# too — the dir is gitignored like the profiles.
COOKIE_BACKUP_ROOT = os.path.join(ROOT, "cookie-backups")
COOKIE_BACKUPS_KEPT = 5
_SESSION_RELPATHS = (
    os.path.join("Default", "Network"),
    os.path.join("Default", "Local Storage"),
    os.path.join("Default", "Preferences"),
    os.path.join("Default", "Sessions"),
    os.path.join("Default", "Cookies"),  # legacy Chrome layout
)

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


def _site_tab_open(port, marker):
    """True when a page whose URL contains `marker` already exists in the
    Chrome on `port` (lightweight /json listing — no instrumentation)."""
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/json" % port, timeout=2) as r:
            return any(t.get("type") == "page"
                       and marker in t.get("url", "") for t in json.load(r))
    except Exception:
        return False


def _port_is_foreign(port, marker):
    """True when the Chrome on `port` is some OTHER site's bridge browser —
    a stale .debug-port file can point at a port now owned by a different
    profile's Chrome (seen live: claude's stale 9222 attached to gpt's
    Chrome; the claude.ai URL Popen'd into the owner's default window and
    the bridge queried the wrong browser for 300s). Identity check: a tab
    carrying a DIFFERENT site's marker proves the port is not ours."""
    others = [s["marker"] for s in SITES.values() if s["marker"] != marker]
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/json" % port, timeout=2) as r:
            for t in json.load(r):
                if t.get("type") != "page":
                    continue
                tab_url = t.get("url", "")
                if marker in tab_url:
                    return False  # our own site's tab: definitely ours
                if any(m in tab_url for m in others):
                    return True  # a foreign site's tab: definitely NOT ours
        return False  # no identity evidence either way — give it the benefit
    except Exception:
        return False


def _resident() -> bool:
    """NUMBAT_RESIDENT=1 keeps each site's Chrome OPEN after asks/logins
    (Playwright merely disconnects). A warm session keeps cf_clearance alive,
    so Cloudflare challenges are solved once per clearance window instead of
    once per cold start — the one fix the CF research blessed for a bridge
    that drives the owner's own real browser (scraper-grade evasion named
    and rejected: we do not disguise automation, we keep a human-warm
    session)."""
    return os.environ.get("NUMBAT_RESIDENT", "") == "1"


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
        if port and _devtools_alive(port) and _port_is_foreign(port, marker):
            # the port file is stale: that port now belongs to a DIFFERENT
            # site's Chrome. Ignore it and launch fresh (the foreign window
            # is not ours to touch or close).
            port = None
        if port and _devtools_alive(port):
            # our leftover Chrome is still warm. Forward `url` into it ONLY
            # when no site tab exists — a resident window would otherwise
            # grow a new tab per ask
            if not _site_tab_open(port, marker):
                subprocess.Popen([chrome, url], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        else:
            # per-site port bases (gpt 92xx, claude 93xx, deepseek 94xx):
            # even a stale file from another site can't land on our range,
            # and the foreign-tab identity check catches the rest
            port = _free_port(start=site.get("port_base", 9222))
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


def _login_wait_seconds() -> int:
    """How long ask() waits for the owner to re-log-in an expired session in
    the already-open window. Overridable: NUMBAT_LOGIN_WAIT=300 gives five
    minutes; anything under 30 clamps up to 30."""
    try:
        return max(30, int(os.environ.get("NUMBAT_LOGIN_WAIT", "180")))
    except ValueError:
        return 180


def _beep_session_expired() -> None:
    """Audible 'session expired, log in NOW' signal — a LOW FALL (660/520),
    deliberately unlike the Cloudflare beep's high rise (880/1100)."""
    try:
        import winsound
        winsound.Beep(660, 400)
        time.sleep(0.3)
        winsound.Beep(520, 400)
    except Exception:
        pass


def _tab_clear(port, marker, max_wait=None):
    """Pre-attach wait: poll the /json HTTP listing until the site's tab
    titles stay challenge-free (~4s stable). The owner can click through a
    turnstile in the window while we wait — no instrumentation involved.
    An EMPTY title counts as clear (claude.ai's SPA can sit on an untitled
    document while perfectly usable — requiring non-empty titles made the
    wait spin out on a healthy page and the error blame Cloudflare)."""
    if max_wait is None:
        max_wait = _cf_wait_seconds()
    beeped = False
    deadline = time.time() + max_wait
    streak = 0
    last_titles = []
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
        last_titles = titles
        challenged = any(
            "just a moment" in t.lower() or "attention required" in t.lower()
            for t in titles)
        if challenged and not beeped:
            _beep_challenge()  # the checkbox needs a human — say so out loud
            beeped = True
        if titles and not challenged:
            streak += 1
            if streak >= 2:
                return
        else:
            streak = 0
        time.sleep(2)
    raise BridgeError(
        "the %s tab never looked ready in %ds (last titles seen: %s) — "
        "if a Cloudflare checkbox is showing, click it; if the page looks "
        "fine, this is a title-detection miss, retry once"
        % (marker, max_wait, last_titles or ["<no site tab listed>"]))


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


def _logged_in_now(site, page):
    """One instantaneous logged-in probe — the atom _logged_in and the
    relogin wait loop both poll. True == session live right now."""
    try:
        if ("onboarding" in page.url
                or _first_visible(page, site["composer"]) is None
                or _any_present(page, site["login_btns"])):
            return False
        return True
    except Exception:
        return False


def _logged_in(site, page, wait=45):
    """Logged in == composer visible AND no Log in / Sign up buttons remain
    AND not stuck on a first-run onboarding page (claude.ai shows its chat
    composer behind the name-setup dialog)."""
    deadline = time.time() + wait
    while time.time() < deadline:
        if _logged_in_now(site, page):
            return True
        time.sleep(1.5)
    return False


def _email_in_text(text):
    """accounts.google.com paints the signed-in account's email all over its
    landing page — an email-like token in the body is a solid signed-in mark."""
    return bool(_EMAIL_RE.search(text or ""))


def _google_signed_in(page):
    """Tri-state probe of a tab sitting on accounts.google.com: True = an
    account is signed in, False = the login form is up, None = can't tell
    (still loading, or the tab is elsewhere)."""
    try:
        url = (page.url or "").lower()
    except Exception:
        url = ""
    if "accounts.google.com" not in url:
        return None
    if _any_present(page, GOOGLE_OUT_SELS):
        return False
    if _any_present(page, GOOGLE_IN_SELS):
        return True
    try:
        body = page.locator("body").inner_text(timeout=2000) or ""
    except Exception:
        body = ""
    if _email_in_text(body):
        return True
    if "servicelogin" in url or "/signin" in url:
        return False
    return None


def _google_prime(page, wait_seconds=300):
    """Sign a Google account into THIS site's bridge profile before the site
    login: drive the tab to accounts.google.com and wait for a signed-in
    state, so the site's 'Continue with Google' is a one-click re-login that
    outlives site logouts. Best-effort — False just means the site login
    proceeds without the Google shortcut."""
    print("[google] making sure a Google account is signed in (waiting up to "
          "%d s) — sign in in the Chrome window if it asks." % wait_seconds)
    try:
        page.goto(GOOGLE_ACCOUNTS_URL, wait_until="domcontentloaded",
                  timeout=60000)
    except Exception:
        pass  # already there, or slow — the poll below is the authority
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if _google_signed_in(page) is True:
            print("[google] signed in — 'Continue with Google' is now one click.")
            return True
        time.sleep(1.5)
    print("[google] still not signed in after %d s — continuing to the site "
          "login anyway." % wait_seconds)
    return False


def _await_relogin(site, page, max_wait=None):
    """Session expired mid-ask: beep the low-fall pattern, tell the owner to
    log in in the ALREADY-OPEN window, and keep probing until the session is
    live again or the budget runs out. Runs inside the _ask_lock critical
    section — no new launch. True == session live, continue the ask."""
    if max_wait is None:
        max_wait = _login_wait_seconds()
    _beep_session_expired()
    print("SESSION EXPIRED for %s — log in in the open Chrome window; "
          "waiting up to %ds" % (site.get("name", "site"), max_wait),
          file=sys.stderr)
    deadline = time.time() + max_wait
    while time.time() < deadline:
        if _logged_in_now(site, page):
            return True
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


def _shutdown(pw, browser, proc, keep_alive=False):
    """Close the real browser via CDP (clean cookie flush), then Playwright.
    All three may be None (launch failed before creating them).
    keep_alive (NUMBAT_RESIDENT): leave Chrome RUNNING — Playwright only
    disconnects. The warm window keeps cf_clearance alive and the next ask
    reuses it via the profile's .debug-port file (zero cold starts)."""
    if keep_alive:
        if pw is not None:
            try:
                pw.stop()  # disconnect only — the browser stays warm
            except Exception:
                pass
        return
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


def _session_source_dirs(profile):
    """(src_path, rel_path) for every session-critical location that exists
    under a profile dir. The cookies themselves are LevelDB under
    Default/Network; the rest makes a restore complete (storage, prefs,
    session restore)."""
    for rel in _SESSION_RELPATHS:
        path = os.path.join(profile, rel)
        if os.path.exists(path):
            yield path, rel


def backup_cookies(site_name):
    """Snapshot session-critical files to cookie-backups/<site>/<timestamp>/.

    Taken right before an ask or right after a VERIFIED login, so the newest
    snapshot tracks a session that was just seen alive. Best effort per item:
    a file still being flushed by a warm Chrome is skipped, not fatal — a
    usable snapshot beats a crashed ask. Returns the backup dir, or None when
    there was nothing session-shaped to copy."""
    site = SITES[site_name]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(COOKIE_BACKUP_ROOT, site_name, stamp)
    n = 1
    while os.path.isdir(dest):  # same-second asks must never share a snapshot
        dest = os.path.join(COOKIE_BACKUP_ROOT, site_name, "%s-%d" % (stamp, n))
        n += 1
    copied_any = False
    for src, rel in _session_source_dirs(site["profile"]):
        try:
            shutil.copytree(src, os.path.join(dest, rel), dirs_exist_ok=True)
            copied_any = True
        except Exception:
            continue  # busy/torn item: keep whatever else we could take
    if copied_any:
        _prune_cookie_backups(site_name)
        return dest
    return None


def _cookie_backup_dirs(site_name):
    root = os.path.join(COOKIE_BACKUP_ROOT, site_name)
    if not os.path.isdir(root):
        return []
    return sorted(os.path.join(root, d) for d in os.listdir(root)
                  if os.path.isdir(os.path.join(root, d)))


def _prune_cookie_backups(site_name):
    """Keep the newest COOKIE_BACKUPS_KEPT snapshots; delete older BACKUPS.
    This prunes the backup shelf — it never touches the live profile."""
    dirs = _cookie_backup_dirs(site_name)
    for old in dirs[:-COOKIE_BACKUPS_KEPT]:
        shutil.rmtree(old, ignore_errors=True)


def discard_backup(backup_dir):
    """Problem-time deletion, the only one in this file: the snapshot taken
    during a run that just found its session dead is suspect, so THAT backup
    dir is thrown away and restore falls back to the older, known-good one.
    Deletes a backup — never the live profile."""
    if backup_dir and os.path.isdir(backup_dir):
        shutil.rmtree(backup_dir, ignore_errors=True)


def restore_cookies(site_name):
    """Copy the newest snapshot over the live profile.

    ONLY called when a problem was detected (session found dead) — never as
    routine maintenance. True == a restore happened; False == no backup
    existed (caller falls through to the human re-login path)."""
    backups = _cookie_backup_dirs(site_name)
    if not backups:
        return False
    site = SITES[site_name]
    newest = backups[-1]
    for src, rel in _session_source_dirs(newest):
        shutil.copytree(src, os.path.join(site["profile"], rel),
                        dirs_exist_ok=True)
    return True


class _RelaunchNeeded(Exception):
    """Internal: the session died and known-good cookies were restored — the
    RELAUNCH must happen in a FRESH process. A second sync_playwright().start()
    in one interpreter raises 'Sync API inside the asyncio loop' (the
    single-shot law; _recover_session hit it live three ways: login_all,
    status, and now the ask-time recover path). ask_subprocess retries once
    on exit code 3; the direct CLI path asks the owner to rerun."""


RELAUNCH_EXIT_CODE = 3


def _recover_session(site, site_name, pw, browser, proc, suspect_backup):
    """The ask-time problem path: session found dead.

    Close the window gracefully (flushes whatever Chrome still holds), throw
    away this run's suspect snapshot, restore the newest known-good one —
    then signal for a FRESH-PROCESS relaunch. This function NEVER launches:
    a second sync_playwright().start() in one interpreter is the asyncio
    crash (seen live on this exact path)."""
    _shutdown(pw, browser, proc)
    discard_backup(suspect_backup)
    if not restore_cookies(site_name):
        raise BridgeError(
            "%s session dead and no known-good cookie backup — run: "
            "python gpt_bridge.py --site %s --login" % (site_name, site_name))
    raise _RelaunchNeeded(site_name)


def login(site_name, wait_seconds=300, google=False):
    """Open a real Chrome window on the site's saved profile; owner logs in by
    hand once. SITE-FIRST: if the site session is already live, Google is
    never touched and the window closes within seconds. Google priming (one
    goto to accounts.google.com so 'Continue with Google' becomes a one-click
    re-login later) happens ONLY when opted in (--google /
    NUMBAT_LOGIN_GOOGLE=1) AND the site is actually logged out — never as an
    uninvited tab-flapping preamble (that read as 'the window is doing
    stupid things' live). The site's _logged_in check stays the final
    authority; the window closes itself once the session is live."""
    site = SITES[site_name]
    pw = browser = proc = page = None
    try:
        pw, browser, proc, page = _launch_browser(site)
        print("[%s] Log in in the Chrome window — it closes by itself when "
              "done (waiting up to %d s)." % (site_name, wait_seconds))
        if _logged_in(site, page, wait=15):
            backup_cookies(site_name)  # verified live → this is the known-good
            print("[%s] ALREADY LOGGED IN — session saved to %s"
                  % (site_name, os.path.basename(site["profile"])))
            return True
        if google:
            _google_prime(page, wait_seconds=wait_seconds)
            try:
                page.goto(site["url"], wait_until="domcontentloaded",
                          timeout=60000)
            except Exception:
                pass  # already there, or slow — the _logged_in poll decides
        ok = _logged_in(site, page, wait=wait_seconds)
        if ok:
            backup_cookies(site_name)  # fresh human login → new known-good
        print(("[%s] LOGIN OK — session saved to %s"
               % (site_name, os.path.basename(site["profile"]))) if ok
              else "[%s] TIMED OUT waiting for login — run --login again" % site_name)
        return ok
    finally:
        _shutdown(pw, browser, proc, keep_alive=_resident())


def login_all(wait_seconds=300, google=False):
    """--login for every site, strictly one after another (house
    sequential-dispatch law), each in a FRESH process: the sync-Playwright
    loop state cannot survive two launch/shutdown cycles in one interpreter
    (the single-shot law ask() already obeys — login_all hit it live as
    'Playwright Sync API inside the asyncio loop' on site 2). Every site is
    attempted even when an earlier one fails; True only if all three end
    logged in."""
    ok_all = True
    exe, script = sys.executable, os.path.abspath(__file__)
    google_flag = ["--google"] if google else []
    for name in SITE_ORDER:
        # the child's own budget is google priming (wait_seconds) + site
        # login (wait_seconds) + overhead — the outer kill must EXCEED it or
        # we yank the window out from under a mid-login owner (seen live:
        # TimeoutExpired at 420s while the child still had budget left)
        outer_timeout = wait_seconds * 2 + 300
        try:
            out = subprocess.run(
                [exe, script, "--site", name, "--login",
                 "--timeout", str(wait_seconds)] + google_flag,
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=outer_timeout)
            ok = out.returncode == 0
            if not ok and out.stderr.strip():
                print("[login-all] %s: ERROR %s"
                      % (name, out.stderr.strip()[:200]), file=sys.stderr)
        except subprocess.TimeoutExpired:
            # the child is dead, so its ask-lock is definitionally stale —
            # sweep it or the next attempt is blocked for stale_after; the
            # orphaned Chrome self-heals (next launch reuses the profile's
            # .debug-port window)
            try:
                os.rmdir(SITES[name]["lock"])
            except OSError:
                pass
            print("[login-all] %s: ERROR timeout after %ds "
                  "(its window may still be open — close it by hand if so)"
                  % (name, outer_timeout), file=sys.stderr)
            ok = False
        except Exception as e:  # a crashed login must not kill the rest
            print("[login-all] %s: ERROR %s: %s" % (name, type(e).__name__, e),
                  file=sys.stderr)
            ok = False
        print("[login-all] %s: %s"
              % (name, "LOGGED IN" if ok else "login failed"))
        ok_all = ok_all and ok
    return ok_all


def status_one(site_name):
    """One site: launch, one _logged_in check (15 s), one line, close
    gracefully. A report — returns 0 regardless of the session state."""
    site = SITES[site_name]
    pw = browser = proc = page = None
    ok = False
    launch_error = None
    try:
        pw, browser, proc, page = _launch_browser(site)
        ok = _logged_in(site, page, wait=15)
    except Exception as e:
        launch_error = e
    finally:
        _shutdown(pw, browser, proc, keep_alive=_resident())
    if launch_error is not None:
        # a launch that never got through (e.g. an unattended Cloudflare
        # challenge) tells us NOTHING about the session — do not call it
        # "logged out" (seen live: --login had just verified the session)
        print("gpt-bridge status: %s check failed: %s" % (site_name,
                                                          launch_error),
              file=sys.stderr)
        print("%s: UNKNOWN (check failed — run --login to verify)"
              % site_name)
    else:
        print("%s: %s" % (site_name,
                          "LOGGED IN" if ok else "logged out (run --login)"))
    return 0


def status():
    """Every site, strictly in order, each in a FRESH process — one process
    launching three browsers hits the sync-Playwright single-shot wall on
    site 2 and reports BOGUS logged-out lines for live sessions (seen live).
    A report, not a gate — always returns 0."""
    exe, script = sys.executable, os.path.abspath(__file__)
    for name in SITE_ORDER:
        try:
            # stdout/stderr inherited: the worker's one line lands on the
            # console live (a captured worker prints nothing — seen live)
            subprocess.run([exe, script, "--site", name, "--status-one"],
                           timeout=420)
        except Exception as e:
            print("gpt-bridge status: %s check failed: %s: %s"
                  % (name, type(e).__name__, e), file=sys.stderr)
    return 0


def open_one(site_name):
    """Bring one site's Chrome window up WARM and resident — no login flow,
    no driving, nothing closed. The owner solves any challenge once; asks
    afterwards reuse the warm session (resident law)."""
    site = SITES[site_name]
    pw = browser = proc = page = None
    try:
        pw, browser, proc, page = _launch_browser(site)
        print("[%s] window is up and stays resident (NUMBAT_RESIDENT law)"
              % site_name)
        return 0
    except Exception as e:
        print("gpt-bridge open: %s failed: %s" % (site_name, e),
              file=sys.stderr)
        return 1
    finally:
        _shutdown(pw, browser, proc, keep_alive=True)


def open_all():
    """Every site's window up warm, strictly in order, each in a FRESH
    process (the single-shot law). A report-style helper: exit 0 if every
    window came up."""
    ok_all = True
    exe, script = sys.executable, os.path.abspath(__file__)
    for name in SITE_ORDER:
        try:
            out = subprocess.run([exe, script, "--site", name, "--open-one"],
                                 capture_output=True, text=True,
                                 encoding="utf-8", errors="replace",
                                 timeout=180)
            ok = out.returncode == 0
            if not ok and out.stderr.strip():
                print("[open] %s: ERROR %s" % (name, out.stderr.strip()[:200]),
                      file=sys.stderr)
        except Exception as e:
            print("[open] %s: ERROR %s: %s" % (name, type(e).__name__, e),
                  file=sys.stderr)
            ok = False
        print("[open] %s: %s" % (name, "WARM" if ok else "failed"))
        ok_all = ok_all and ok
    return 0 if ok_all else 1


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
        snapshot = None
        try:
            # cookie safety workflow (owner law): snapshot BEFORE the ask — if
            # the session turns out dead, this run's snapshot is discarded as
            # suspect and the last known-good one is restored instead.
            snapshot = backup_cookies(site_name)
            pw, browser, proc, page = _launch_browser(site)
            _new_chat(site, page)
            _past_cloudflare(page)
            if not _logged_in(site, page):
                if os.environ.get("NUMBAT_RELOGIN_RETRY") == "1":
                    # RETRY PROCESS (fresh start, restored cookies): this is
                    # the human-heal last resort — probe the CURRENT window,
                    # never launch again (single start per process)
                    if not _await_relogin(site, page):
                        raise BridgeError(
                            "%s session not logged in (cookie restore tried "
                            "and failed) — run: "
                            "python gpt_bridge.py --site %s --login"
                            % (site_name, site_name))
                    backup_cookies(site_name)  # fresh login → new known-good
                    _new_chat(site, page)  # healed landing is rarely fresh
                else:
                    # FIRST PROCESS: restore BEFORE bothering the owner —
                    # close gracefully, discard this run's suspect snapshot,
                    # restore the last known-good cookies, then exit 3 so
                    # ask_subprocess relaunches in a FRESH process (the
                    # in-process relaunch is the asyncio crash — never again)
                    _recover_session(site, site_name, pw, browser,
                                     proc, snapshot)  # always raises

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
            _shutdown(pw, browser, proc, keep_alive=_resident())


def ask_subprocess(prompt: str, timeout: int = 300, site_name: str = "gpt") -> str:
    """ask(), but each call runs in a FRESH process — safe to call repeatedly
    from one program (the in-process sync_playwright loop state cannot leak
    across process boundaries). This is the consult-proven path.
    Exit code 3 (relaunch-needed: the session died, known-good cookies were
    restored) is retried ONCE — the fresh process does the relaunch."""
    exe = sys.executable
    script = os.path.abspath(__file__)
    out = subprocess.run(
        [exe, script, "--site", site_name, "--timeout", str(timeout),
         "--", prompt],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout + 90)
    if out.returncode == RELAUNCH_EXIT_CODE:
        env = dict(os.environ)
        env["NUMBAT_RELOGIN_RETRY"] = "1"
        out = subprocess.run(
            [exe, script, "--site", site_name, "--timeout", str(timeout),
             "--", prompt],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout + 90 + 180, env=env)  # retry may wait for a human
        if out.returncode != 0:
            raise BridgeError("bridge subprocess failed (retry): %s"
                              % (out.stderr.strip()[:300]
                                 or "exit %d" % out.returncode))
        answer = out.stdout.strip()
        if not answer:
            raise BridgeError("bridge subprocess produced no answer")
        return answer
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
    ap.add_argument("--login-all", action="store_true",
                    help="one-time manual login for every site, in sequence")
    ap.add_argument("--status", action="store_true",
                    help="report which sites have live sessions, then exit")
    ap.add_argument("--status-one", action="store_true",
                    help="internal: status for exactly --site (fresh-process "
                         "worker for --status)")
    ap.add_argument("--timeout", type=int, default=300,
                    help="max seconds to wait for the answer (default 300)")
    ap.add_argument("--google", action="store_true",
                    help="also prime a Google session into the site profile "
                         "(only when logged out); default off — or set "
                         "NUMBAT_LOGIN_GOOGLE=1")
    ap.add_argument("--open", action="store_true",
                    help="bring every site's Chrome window up WARM and "
                         "resident (no login, no driving) — challenges get "
                         "solved once, asks reuse the warm session")
    ap.add_argument("--open-one", action="store_true",
                    help="internal: open exactly --site's window resident")
    args = ap.parse_args(argv)

    google = args.google or os.environ.get("NUMBAT_LOGIN_GOOGLE", "") == "1"
    try:
        if args.open_one:
            return open_one(args.site)
        if args.open:
            return open_all()
        if args.login_all:
            return 0 if login_all(google=google) else 1
        if args.login:
            return 0 if login(args.site, wait_seconds=args.timeout,
                              google=google) else 1
        if args.status_one:
            return status_one(args.site)
        if args.status:
            return status()
        if not args.prompt:
            ap.error("give a prompt, or use --login/--login-all/--status")
        print(ask(args.prompt, timeout=args.timeout, site_name=args.site))
        return 0
    except _RelaunchNeeded as e:
        # cookies restored; the relaunch belongs to a FRESH process. The
        # consult/mcp path retries automatically; a direct rerun is safe.
        print("gpt-bridge: session restored from backup — rerunning in a "
              "fresh process (%s)" % e, file=sys.stderr)
        return RELAUNCH_EXIT_CODE
    except BridgeError as e:
        print("gpt-bridge error: %s" % e, file=sys.stderr)
        return 1
    except Exception as e:
        print("gpt-bridge error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
