"""Throwaway: inventory a site's chat DOM — composers, sends, testids, answers.

Usage: .venv/Scripts/python.exe probe_site.py gpt|claude|deepseek [prompt]
Assumes the site's profile is already logged in.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gpt_bridge as gb


def main():
    site_name = sys.argv[1] if len(sys.argv) > 1 else "claude"
    prompt = sys.argv[2] if len(sys.argv) > 2 else "Say OK"
    site = gb.SITES[site_name]

    pw, browser, proc, page = gb._launch_browser(site)
    try:
        gb._new_chat(site, page)
        gb._past_cloudflare(page)
        print("logged_in:", gb._logged_in(site, page, wait=20))
        box = gb._first_visible(page, site["composer"])
        print("composer matched:", box is not None)
        if box is None:
            return
        box.click()
        try:
            box.fill(prompt)
        except Exception:
            page.keyboard.insert_text(prompt)
        gb._submit(site, page)
        print("submitted; waiting 25s for a short answer...")
        page.wait_for_timeout(25000)

        print("URL:", page.url)
        print("TITLE:", page.title())
        ids = page.evaluate("""() => {
            const s = new Set();
            document.querySelectorAll('[data-testid]').forEach(
                e => s.add(e.getAttribute('data-testid')));
            return [...s];
        }""")
        print("TESTIDS:", ids)
        print("aria-labels:", page.evaluate("""() => {
            const s = new Set();
            document.querySelectorAll('[aria-label]').forEach(
                e => s.add(e.getAttribute('aria-label')));
            return [...s].slice(0, 40);
        }"""))
        print("extractor('%s') ->" % site["extractor"],
              repr(gb.EXTRACTORS[site["extractor"]](page))[:300])
        body = page.locator("body").inner_text(timeout=10000)
        print("BODY TAIL:", " | ".join(body.split())[-500:])
    finally:
        gb._shutdown(pw, browser, proc)


if __name__ == "__main__":
    main()
