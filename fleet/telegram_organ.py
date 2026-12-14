"""telegram_organ.py — the Numbat OS human organ over Telegram (Bot API).

When the fleet watchdog can't decide (organ uncertain, 0.70-0.90 band), the
decision goes to the OWNER'S POCKET: a Telegram message with the exact
command, the organ's verdicts, and inline ✅ APPROVE / ❌ DENY buttons.
Silence denies (fail-closed), like every escalation path.

Transport: the Telegram BOT API over plain HTTPS — stdlib only, no
telethon/tdlib dependency, and the bot token needs NO api_id/api_hash.
Secrets NEVER commit: token + chat come from env (NUMBAT_TG_TOKEN /
NUMBAT_TG_CHAT) or a ~/.env line (TELEGRAM_BOT_TOKEN= / TELEGRAM_CHAT_ID=),
loaded without overriding real env vars (the minion-c pattern).

This module is OPTIONAL: watchdog runs fine with escalation="none"
(auto-deny) or "dialog" (Windows MessageBox) when Telegram isn't wanted.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

_HM = os.path.expanduser("~/.env")
_API = "https://api.telegram.org/bot"


def _env_from_file(path: str = _HM) -> None:
    """Load KEY=VALUE lines into os.environ WITHOUT overriding real env."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))
    except OSError:
        pass


def resolve_config() -> tuple[str, int]:
    _env_from_file()
    token = os.environ.get("NUMBAT_TG_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or ""
    chat = os.environ.get("NUMBAT_TG_CHAT") or os.environ.get("TELEGRAM_CHAT_ID") or ""
    if not token or not chat:
        raise RuntimeError(
            "telegram organ needs NUMBAT_TG_TOKEN + NUMBAT_TG_CHAT (or "
            "TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID in ~/.env)")
    return token, int(chat)


def _api(token: str, method: str, payload: dict | None = None,
         timeout_s: float = 30.0) -> dict:
    """One Bot API call: POST JSON, return the parsed result field."""
    url = "%s%s/%s" % (_API, token, method)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, method="POST", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as r:
        out = json.loads(r.read().decode("utf-8"))
    if not out.get("ok"):
        raise RuntimeError("telegram %s failed: %s" % (method, out))
    return out.get("result", out)


def telegram_ask(command: str, verdicts: dict, timeout_s: float = 600,
                 token: str = "", chat_id: int = 0,
                 poster=None) -> bool:
    """Send an approval request to the owner's Telegram; wait for the tap.

    Returns True iff the owner taps APPROVE within timeout_s. Silence,
    Deny, ANY transport failure, or a missing/failed organ config returns
    False — fail closed, always. poster injectable for offline tests.
    """
    try:
        if not token or not chat_id:
            token, chat_id = resolve_config()
    except RuntimeError as e:
        print("[telegram] not configured: %s" % e, file=sys.stderr)
        return False

    text = ("🐛 NUMBAT OS — decision needs you\n\n"
            "command:\n%s\n\nverdicts: %s\n\n✅ = run · ❌ = deny · "
            "silence denies at %ds." % (command,
                                        json.dumps(verdicts, default=str)[:400],
                                        int(timeout_s)))
    keyboard = {"inline_keyboard": [[
        {"text": "✅ APPROVE", "callback_data": "approve"},
        {"text": "❌ DENY", "callback_data": "deny"}]]}

    def call(method: str, payload: dict | None, t: float = 30.0) -> dict:
        if poster is not None:
            return poster(method, payload)
        return _api(token, method, payload, timeout_s=t) if False else \
            _raw_call(token, method, payload, timeout_s=t)

    try:
        sent = call("sendMessage",
                    {"chat_id": chat_id, "text": text,
                     "reply_markup": keyboard}, 30.0)
        message_id = sent.get("message_id")
        deadline = time.time() + timeout_s
        offset = 0
        while time.time() < deadline:
            updates = call("getUpdates",
                           {"timeout": 1, "offset": offset,
                            "allowed_updates": ["callback_query"]}, 5.0)
            for upd in updates:
                offset = max(offset, upd.get("update_id", 0) + 1)
                cq = upd.get("callback_query") or {}
                if cq.get("message", {}).get("message_id") != message_id:
                    continue  # buttons from some other message: ignore
                data = cq.get("data")
                try:
                    call("answerCallbackQuery",
                         {"callback_query_id": cq.get("id")}, 5.0)
                except Exception:
                    pass
                if data == "approve":
                    try:
                        call("editMessageText",
                             {"chat_id": chat_id, "message_id": message_id,
                              "text": text + "\n\n✅ APPROVED"}, 10.0)
                    except Exception:
                        pass
                    return True
                if data == "deny":
                    try:
                        call("editMessageText",
                             {"chat_id": chat_id, "message_id": message_id,
                              "text": text + "\n\n❌ DENIED"}, 10.0)
                    except Exception:
                        pass
                    return False
            time.sleep(0.5)
    except Exception as err:
        print("[telegram] escalation failed closed: %s" % err,
              file=sys.stderr)
    return False  # silence, error, or explicit deny — always fail closed


def _raw_call(token: str, method: str, payload: dict | None, timeout_s: float):
    """The real Bot API POST (separated so tests can monkeypatch call())."""
    url = "%s%s/%s" % (_API, token, method)
    data = json.dumps(payload).encode("utf-8") if payload is not None else b""
    req = urllib.request.Request(url, method="POST", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as r:
        return json.loads(r.read().decode("utf-8"))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("command", nargs="?", default="test command")
    ap.add_argument("--timeout", type=float, default=300)
    args = ap.parse_args()
    ok = telegram_ask(args.command, {"test": True},
                      timeout_s=args.timeout)
    print("APPROVED" if ok else "DENIED/timed out")
    sys.exit(0 if ok else 1)
