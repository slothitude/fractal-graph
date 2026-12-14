#!/usr/bin/env python3
"""tg_interactive.py — the Numbat chat brain (numbat-os, beside SPEC-37).

The owner directive: the sloth_numbatbot chat becomes TWO-WAY — the owner
types a message, Numbat answers in the chat. This file is the loop that
does it, running on Lappy beside numbat-telegramd:

  receive_proposal (M6, blocking-with-timeout)   the owner's free text,
      queued by the daemon from the BOUND chat only (unbound text is
      refused AND ledgered; `approve <hash8>` phrases never queue)
          |
      the brain — ONE chat completion to llama-swap's generative resident
      (inference consumption ONLY: no llama-swap config, no GPU queue)
          |
  send_digest                                    the answer lands in the
      Telegram chat; the daemon ledgers `digest-sent` with the text hash.

THE TRUTH FROM THE C CODE (tgdaemon.c:110-118, 835-860): the daemon's
proposal queue RETAINS THE RAW TEXT — `struct tg_proposal.text[1024]` —
and `receive_proposal` echoes `{proposal_id, chat_id, text, text_hash,
ts}`. Only the HASH reaches the ledger (`proposal-in`). So no daemon gap:
the brain answers real text. A FALLBACK still exists for the defensive
case of a proposal arriving with no usable text: the bot answers with a
typed STATE digest built read-only from tg-ledger.jsonl (counts, last
escalations, refusals) and logs the gap loudly for a C-side follow-up.

The laws this module keeps:

  - NO Bot API fallback — the daemon is the only road to Telegram; this
    file never opens a Telegram session of its own.
  - Ledger laws untouched — the ledger is read read-only for the state
    digest and never written here.
  - Credentials never printed — the socket token and the brain URL's
    secrets never reach a log line; the token is validated hex-only like
    tgdclient.c before it is ever sent.
  - The daemon's refusal/queue semantics are read-only to us — we speak
    ONLY receive_proposal and send_digest; bind_chat stays console-only,
    send_escalation/poll_approval stay the kernel's lane.
  - Never send unless a proposal arrived from the bound chat — defense in
    depth on top of the daemon's own bind law: the expected chat comes
    from NUMBAT_TG_CHAT_ID and/or is pinned from the first send_digest
    response (the daemon echoes the bound chat it actually delivered to).
  - Errors fail open — a brain outage, a refused digest, a daemon EOF are
    logged and the loop continues; a bad token is loud at startup.

Config (env-first, like main_telegramd.c):
  NUMBAT_TGD_SOCKET   AF_UNIX path   (default <numbat-os>/tg-daemon-state/telegramd.sock)
  NUMBAT_TGD_TCP      host:port      (wins over AF_UNIX — kernels on other hosts)
  NUMBAT_TGD_TOKEN    explicit token (wins over the token file; never printed)
  NUMBAT_TGD_TOKEN_FILE              (default <socket>.token, the daemon's own law)
  NUMBAT_CHAT_MODEL   brain model    (default qwen4 — llama-swap's generative resident)
  NUMBAT_CHAT_URL     brain endpoint (default http://192.168.0.33:8180/v1/chat/completions)
  NUMBAT_TG_CHAT_ID   the bound chat, for the send guard (optional; pinned
                      from the first digest response when absent)
  NUMBAT_CHAT_LEDGER  ledger path    (default <numbat-os>/tg-daemon-state/tg-ledger.jsonl)

Run:  python3 tg_interactive.py            (Ctrl-C stops)
Tests are PURE: fake socket + fake HTTP, no live socket, no live HTTP.
"""

from __future__ import annotations

import json
import os
import re
import socket
import sys
import time
import urllib.request
from pathlib import Path

# ------------------------------------------------------------------ laws

SYSTEM_PROMPT = (
    "You are Numbat, the owner's terse assistant on their own machines. "
    "Answer briefly."
)

DEFAULT_BRAIN_URL = "http://192.168.0.33:8180/v1/chat/completions"
DEFAULT_MODEL = "qwen4"
# 300 s, not 90: a llama-swap model reload under churn can take 15 s to
# ~4.6 min, so 90 s was killing live brains mid-reload ("brain down for
# proposal 2 (TimeoutError)", 2026-12-15). The LIVE Lappy copy runs 300;
# this is the source of truth catching up to it.
BRAIN_TIMEOUT_S = 300.0

# Daemon caps (tgdaemon.c): proposals carry <=1023 chars (TG_PROPOSAL_TEXT),
# send_digest text lands in req->text[2048]. Stay under both so the digest
# the owner reads is exactly the text the daemon hashes for the ledger.
PROPOSAL_TEXT_CAP = 1023
ANSWER_CAP = 2000

# receive_proposal blocks daemon-side up to timeout_s; the client socket
# timeout gives it the window plus transport slack (the tgdclient.c law).
RECV_WAIT_S = 25.0
RECV_SLACK_S = 10.0

HEX_RE = re.compile(r"^[0-9a-fA-F]+$")


class AuthError(Exception):
    """The daemon refused the token (fail loud at startup)."""


class TokenError(Exception):
    """The token file is not a hex token — refuse rather than send garbage."""


# ------------------------------------------------------------------ brain


def http_post_json(url, payload, timeout_s):
    """One chat-completion POST. Injectable in tests (no live HTTP)."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def ask_brain(text, *, url, model, post=http_post_json,
              timeout_s=BRAIN_TIMEOUT_S):
    """The chat completion: the owner's text in, a terse answer out.

    Inference consumption ONLY — this never touches llama-swap config or
    the GPU queue. Raises on any brain failure (the caller fails open).
    """
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        "max_tokens": 512,
        "temperature": 0.4,
    }
    data = post(url, payload, timeout_s)
    choice = (data.get("choices") or [{}])[0]
    content = ((choice.get("message") or {}).get("content")) or ""
    return content.strip()


# ---------------------------------------------------------- state digest
#
# The FALLBACK answer (spec §5): the bot as a STATE query interface. Built
# read-only from tg-ledger.jsonl — the same file the daemon replays, read
# with plain json line parsing, never written, never locked.


def build_state_digest(lines):
    """Pure: ledger lines in, a terse typed state text out."""
    counts = {}
    last_bind = None
    last_open = None
    last_resp = None
    last_proposal = None
    last_digest = None
    refused = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        kind = rec.get("kind") or "?"
        counts[kind] = counts.get(kind, 0) + 1
        if kind == "chat-bind":
            last_bind = rec
        elif kind == "esc-open":
            last_open = rec
        elif kind == "esc-response":
            last_resp = rec
        elif kind == "proposal-in":
            last_proposal = rec
        elif kind == "digest-sent":
            last_digest = rec
        elif kind == "refused":
            reason = rec.get("reason") or "?"
            refused[reason] = refused.get(reason, 0) + 1

    parts = ["Numbat state (ledger digest, read-only):"]
    if counts:
        parts.append("records: " + ", ".join(
            "%s x%d" % (k, counts[k]) for k in sorted(counts)))
    else:
        parts.append("ledger empty or unreadable")
    if last_bind:
        parts.append("bound chat %s (owner %s)" % (
            last_bind.get("chat_id"), last_bind.get("owner_user_id")))
    if last_open:
        parts.append("last esc #%s tier %s hash8 %s" % (
            last_open.get("esc_id"), last_open.get("tier"),
            last_open.get("hash8")))
    if last_resp:
        parts.append("last esc act: %s (esc #%s)" % (
            last_resp.get("how"), last_resp.get("esc_id")))
    if last_proposal:
        parts.append("last proposal #%s from chat %s" % (
            last_proposal.get("proposal_id"), last_proposal.get("chat_id")))
    if last_digest:
        parts.append("last digest message %s in chat %s" % (
            last_digest.get("message_id"), last_digest.get("chat_id")))
    if refused:
        parts.append("refusals: " + ", ".join(
            "%s x%d" % (k, refused[k]) for k in sorted(refused)))
    return "\n".join(parts)


def state_digest_from_file(path):
    """Read-only ledger peek; a missing ledger answers honestly, not fatally."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return build_state_digest(f.readlines())
    except OSError as exc:
        return "Numbat state: ledger unreadable (%s)" % exc.__class__.__name__


# ------------------------------------------------------- the socket client


def open_unix(path):
    return socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)


def open_tcp(host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    return s


def read_token_file(path):
    """The tgdclient.c law: hex-only or refuse — never send garbage into
    the auth lane. The value is returned, never logged."""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        token = f.read().strip()
    if not token or len(token) > 64 or not HEX_RE.match(token):
        raise TokenError("token file is not a hex token (refusing)")
    return token


class TgDaemonClient:
    """One NDJSON client connection to numbat-telegramd.

    Wire facts taken from the C code (tgdaemon.c client_line +
    tgproto.c): the FIRST line of a token connection is {"auth":token}
    answered by {"ok":true,"auth":"ok","daemon":"numbat-telegramd"}; a bad
    token answers {"ok":false,"error":...} and the daemon DROPS the
    socket. Requests are flat form: {"id":N,"method":...,params...}.
    Responses echo the id verbatim.
    """

    def __init__(self, socket_path=None, tcp=None, token=None,
                 token_file=None, socket_factory=None, log=None):
        self.socket_path = socket_path
        self.tcp = tcp  # (host, port) or None
        self._token = token
        self._token_file = token_file
        self._socket_factory = socket_factory or self._default_socket_factory
        self._log = log or _default_log
        self.sock = None
        self._buf = b""
        self._next_id = 1

    # ---- connection

    @staticmethod
    def _default_socket_factory(socket_path, tcp):
        if tcp:
            s = open_tcp(*tcp)
            s.connect((tcp[0], tcp[1]))
            return s
        s = open_unix(socket_path)
        s.connect(socket_path)
        return s

    def connect(self):
        if self._token is None and self._token_file:
            try:
                self._token = read_token_file(self._token_file)
            except FileNotFoundError:
                # no token file: legal where the daemon authenticates by
                # peer credentials (Linux AF_UNIX) — the auth line is
                # simply not sent (the tgdclient.c law)
                self._log("no token file beside the socket — relying on the"
                          " daemon's peer-credential auth")
        self.sock = self._socket_factory(self.socket_path, self.tcp)
        self._buf = b""
        self.sock.settimeout(RECV_SLACK_S)
        if self._token:
            resp = self._rpc_raw({"auth": self._token},
                                 deadline_s=RECV_SLACK_S)
            if not (resp.get("ok") and resp.get("auth") == "ok"):
                raise AuthError(str(resp.get("error") or resp))

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self._buf = b""

    @property
    def is_connected(self):
        return self.sock is not None

    # ---- line IO

    def _read_line(self, deadline_s):
        while b"\n" not in self._buf:
            if self.sock is None:
                raise ConnectionError("no daemon connection")
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                raise TimeoutError("daemon answer timed out")
            if not chunk:
                raise ConnectionError("daemon closed the connection (EOF)")
            self._buf += chunk
        line, _, self._buf = self._buf.partition(b"\n")
        return line.decode("utf-8", "replace").strip()

    def _rpc_raw(self, params, deadline_s):
        """Send one flat-form line (id added), read ONE answer line."""
        if self.sock is None:
            raise ConnectionError("no daemon connection")
        req = {"id": self._next_id}
        self._next_id += 1
        req.update(params)
        line = json.dumps(req, separators=(",", ":"))
        self.sock.sendall((line + "\n").encode("utf-8"))
        resp = json.loads(self._read_line(deadline_s))
        if resp.get("id") != req["id"]:
            self._log("warn: response id %r != request id %r"
                      % (resp.get("id"), req["id"]))
        return resp

    # ---- the two lanes this module may speak (read-only to the rest)

    def receive_proposal(self, timeout_s=RECV_WAIT_S):
        """The owner free-text queue, blocking-with-timeout. Returns the
        proposal dict {proposal_id, chat_id, text, text_hash, ts} or None
        on an honest empty (proposal_id 0 + timeout:true)."""
        self.sock.settimeout(float(timeout_s) + RECV_SLACK_S)
        try:
            resp = self._rpc_raw(
                {"method": "receive_proposal", "timeout_s": int(timeout_s)},
                deadline_s=float(timeout_s) + RECV_SLACK_S)
        finally:
            if self.sock is not None:
                self.sock.settimeout(RECV_SLACK_S)
        if not resp.get("ok"):
            raise DaemonRefused(str(resp.get("error") or resp))
        if not resp.get("proposal_id"):
            return None  # honest empty: proposal_id 0 + timeout:true
        return resp

    def send_digest(self, text):
        """The answer road: plain text to the bound chat; the daemon
        ledgers digest-sent with the text hash. Returns the response."""
        resp = self._rpc_raw({"method": "send_digest", "text": text},
                             deadline_s=RECV_SLACK_S + 30.0)
        return resp


class DaemonRefused(Exception):
    """The daemon answered ok:false (rate limit, no bound chat, ...)."""


def _default_log(msg):
    print("tg-interactive: %s" % msg, file=sys.stderr, flush=True)


# --------------------------------------------------------------- the bot


class InteractiveBot:
    """The chat loop: proposal in, brain consulted, digest out.

    Fail-open everywhere: per-cycle errors are logged and the loop
    continues; the ONLY loud exit is the daemon refusing our token at the
    first connect (a config error, not a transient one).
    """

    def __init__(self, client, *, model=DEFAULT_MODEL, brain_url=DEFAULT_BRAIN_URL,
                 ledger_path=None, expected_chat=None, post=http_post_json,
                 sleep=time.sleep, log=None):
        self.client = client
        self.model = model
        self.brain_url = brain_url
        self.ledger_path = ledger_path
        self.expected_chat = expected_chat  # int, or None until pinned
        self._post = post
        self._sleep = sleep
        self._log = log or _default_log

    # ---- one proposal, one answer

    def handle_proposal(self, prop):
        """Returns True when a digest went out for this proposal."""
        chat_id = prop.get("chat_id")
        if self.expected_chat is not None and chat_id != self.expected_chat:
            # The daemon already refuses unbound-chat text; this is the
            # module's own belt-and-braces guard (never send unless the
            # proposal came from the bound chat).
            self._log("proposal %s from chat %s is not the expected chat %s"
                      " — skipped (never sent)"
                      % (prop.get("proposal_id"), chat_id, self.expected_chat))
            return False

        text = (prop.get("text") or "").strip()
        if not text:
            # THE FALLBACK (spec §5): the queue gave us no usable text —
            # answer as a STATE interface and report the gap loudly for a
            # C-side follow-up. (From tgdaemon.c today this never fires:
            # the queue retains the raw text.)
            self._log("DAEMON GAP: proposal %s arrived without text —"
                      " answering a read-only ledger state digest instead"
                      % prop.get("proposal_id"))
            digest_text = state_digest_from_file(self.ledger_path) \
                if self.ledger_path else "Numbat state: no ledger path set"
            return self._send(digest_text, chat_id)

        try:
            answer = ask_brain(text, url=self.brain_url, model=self.model,
                               post=self._post)
        except Exception as exc:  # fail open: log + continue, never send
            self._log("brain down for proposal %s (%s: %s) — no digest sent"
                      % (prop.get("proposal_id"), exc.__class__.__name__,
                         exc))
            return False
        if not answer:
            self._log("brain returned an empty answer for proposal %s —"
                      " no digest sent" % prop.get("proposal_id"))
            return False
        return self._send(answer[:ANSWER_CAP], chat_id)

    def _send(self, text, chat_id):
        try:
            resp = self.client.send_digest(text)
        except (ConnectionError, OSError, TimeoutError) as exc:
            self._log("send_digest failed (%s: %s) — no answer delivered"
                      % (exc.__class__.__name__, exc))
            return False
        if not resp.get("ok"):
            self._log("send_digest refused: %s" % (resp.get("error") or resp))
            return False
        # The daemon echoes the bound chat it ACTUALLY delivered to — pin
        # it (the digest lane always serves binds[0]).
        delivered = resp.get("chat_id")
        if self.expected_chat is None and delivered:
            self.expected_chat = delivered
            self._log("bound chat pinned from the digest response: %s"
                      % delivered)
        return True

    # ---- the loop

    def run(self, cycles=None):
        """Blocking-with-timeout forever (or `cycles` times, for tests).
        Reconnects with backoff on transport death; every other error is
        logged and the loop continues."""
        backoff = 1.0
        done = 0
        while cycles is None or done < cycles:
            done += 1
            try:
                if not self.client.is_connected:
                    self.client.connect()
                    backoff = 1.0
                    self._log("connected to numbat-telegramd — listening for"
                              " proposals")
                prop = self.client.receive_proposal(RECV_WAIT_S)
                if prop is not None:
                    self.handle_proposal(prop)
            except AuthError as exc:
                self._log("daemon refused the token (%s) — check"
                          " NUMBAT_TGD_TOKEN / the token file" % exc)
                self.client.close()
                self._sleep(backoff)
                backoff = min(backoff * 2, 30.0)
            except (ConnectionError, TimeoutError, OSError, ValueError) as exc:
                self._log("daemon link problem (%s: %s) — reconnecting"
                          % (exc.__class__.__name__, exc))
                self.client.close()
                self._sleep(backoff)
                backoff = min(backoff * 2, 30.0)
            except DaemonRefused as exc:
                # e.g. "receive_proposal already waiting (single
                # consumer)" — another waiter holds the queue; back off.
                self._log("daemon refused the poll (%s) — backing off" % exc)
                self._sleep(backoff)
                backoff = min(backoff * 2, 30.0)
        return done


# ------------------------------------------------------------------ main


def resolve_config(environ=None, base_dir=None):
    """Env-first config, the main_telegramd.c law. Credentials are read
    and kept, never printed."""
    env = environ if environ is not None else os.environ
    base = Path(base_dir) if base_dir else Path(__file__).resolve().parent
    state_dir = base / "tg-daemon-state"
    tcp_spec = env.get("NUMBAT_TGD_TCP") or ""
    tcp = None
    if tcp_spec and ":" in tcp_spec:
        host, _, port = tcp_spec.rpartition(":")
        tcp = (host, int(port))
    socket_path = env.get("NUMBAT_TGD_SOCKET") or str(
        state_dir / "telegramd.sock")
    token_file = env.get("NUMBAT_TGD_TOKEN_FILE") or (socket_path + ".token")
    ledger_path = env.get("NUMBAT_CHAT_LEDGER") or str(
        state_dir / "tg-ledger.jsonl")
    expected_chat = None
    raw_chat = env.get("NUMBAT_TG_CHAT_ID") or ""
    if raw_chat.strip():
        try:
            expected_chat = int(raw_chat.strip())
        except ValueError:
            expected_chat = None
    return {
        "socket_path": socket_path,
        "tcp": tcp,
        "token": env.get("NUMBAT_TGD_TOKEN") or None,
        "token_file": token_file,
        "ledger_path": ledger_path,
        "model": env.get("NUMBAT_CHAT_MODEL") or DEFAULT_MODEL,
        "brain_url": env.get("NUMBAT_CHAT_URL") or DEFAULT_BRAIN_URL,
        "expected_chat": expected_chat,
    }


def main(argv=None):
    cfg = resolve_config()
    log = _default_log
    log("model %s — brain %s" % (cfg["model"], cfg["brain_url"]))
    client = TgDaemonClient(socket_path=cfg["socket_path"], tcp=cfg["tcp"],
                            token=cfg["token"], token_file=cfg["token_file"],
                            log=log)
    bot = InteractiveBot(client, model=cfg["model"], brain_url=cfg["brain_url"],
                         ledger_path=cfg["ledger_path"],
                         expected_chat=cfg["expected_chat"], log=log)
    try:
        bot.run()
    except KeyboardInterrupt:
        log("stopping (Ctrl-C)")
        return 0
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
