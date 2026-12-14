"""One-shot: gracefully close every orphaned bridge Chrome (CDP Browser.close,
clean cookie flush). Attaches post-load only — safe for Cloudflare."""
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = os.path.dirname(os.path.abspath(__file__))
PROFILES = ["chrome-profile", "chrome-profile-claude", "chrome-profile-deepseek"]


def port_alive(port):
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/json/version" % port, timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def close_orphans(echo=None):
    """Gracefully close every orphaned bridge Chrome. Returns nothing.

    echo: where progress lines go (defaults to print). Long-lived servers
    (mcp_server.py) MUST pass a stderr writer — their stdout is the MCP
    protocol channel and any stray print corrupts the stream."""
    report = echo if echo is not None else print
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    try:
        for prof in PROFILES:
            pf = os.path.join(ROOT, prof, ".debug-port")
            if not os.path.exists(pf):
                report(prof, ": no port file")
                continue
            with open(pf) as f:
                try:
                    port = int(f.read().strip() or 0)
                except ValueError:
                    report(prof, ": unreadable port file")
                    continue
            if not port_alive(port):
                report(prof, ": port %d dead (no orphan)" % port)
                continue
            try:
                browser = pw.chromium.connect_over_cdp(
                    "http://127.0.0.1:%d" % port)
                ctx = browser.contexts[0] if browser.contexts else None
                if ctx and ctx.pages:
                    ctx.new_cdp_session(ctx.pages[0]).send(
                        "Browser.close", timeout=8000)
                browser.close()
                report(prof, ": Browser.close sent on port %d" % port)
            except Exception as e:
                report(prof, ": graceful close failed:", type(e).__name__, e)
    finally:
        pw.stop()


def main():
    close_orphans()


if __name__ == "__main__":
    main()
