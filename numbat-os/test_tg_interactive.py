"""test_tg_interactive.py — PURE tests for the Numbat chat brain.

No live socket, no live HTTP, no daemon, no model: the socket is a
scripted fake (the fake_tdjson precedent) and the brain is an injected
function. The loop logic is what is under test:

  proposal -> brain -> digest
  brain down -> logged + loop continues (no digest)
  honest empty poll -> no digest
  fallback (no text in the proposal) -> state digest + loud gap log
  guards: expected chat, refused digest, EOF reconnect, hex-token law,
  credentials never printed.
"""

import json

import pytest

import tg_interactive as ti


# ------------------------------------------------------------------ fakes


class FakeSock:
    """A scripted daemon end: queued answer lines, recorded requests."""

    def __init__(self, lines=()):
        self._out = [(ln + "\n").encode("utf-8") for ln in lines]
        self.sent = []          # decoded request lines (no trailing \n)
        self.timeouts = []
        self.closed = False

    def settimeout(self, t):
        self.timeouts.append(t)

    def sendall(self, data):
        for line in data.decode("utf-8").split("\n"):
            if line:
                self.sent.append(line)

    def recv(self, n):
        if not self._out:
            return b""  # EOF — the daemon link is gone
        return self._out.pop(0)

    def close(self):
        self.closed = True

    # helpers for assertions

    def requests(self):
        return [json.loads(ln) for ln in self.sent]

    def methods(self):
        return [r.get("method") for r in self.requests()]


AUTH_OK = json.dumps({"ok": True, "auth": "ok",
                      "daemon": "numbat-telegramd"})


def make_client(script, token="a" * 32):
    """A client over a scripted fake socket; AUTH_OK is prepended so
    connect() consumes it, leaving `script` for the calls under test."""
    made = []

    def factory(socket_path, tcp):
        sock = FakeSock([AUTH_OK] + list(script))
        made.append(sock)
        return sock

    cli = ti.TgDaemonClient(socket_path="/tmp/td.sock", token=token,
                            socket_factory=factory,
                            log=lambda m: None)
    cli.connect()
    return cli, made


class FakeBrain:
    """The injected brain: canned answers, or a raised failure."""

    def __init__(self, answer="short answer", fail=None):
        self.calls = []
        self.answer = answer
        self.fail = fail

    def __call__(self, url, payload, timeout_s):
        self.calls.append({"url": url, "payload": payload,
                           "timeout_s": timeout_s})
        if self.fail is not None:
            raise self.fail
        return {"choices": [{"message": {"content": self.answer}}]}


class FakeLed:
    """Log sink that doubles as a credential-leak detector."""

    def __init__(self):
        self.lines = []

    def __call__(self, msg):
        self.lines.append(msg)


DIGEST_OK_TEMPLATE = {
    "ok": True, "message_id": 77, "chat_id": 6001,
    "text_hash": "c" * 64,
}


def digest_ok(**over):
    resp = dict(DIGEST_OK_TEMPLATE)
    resp.update(over)
    return json.dumps(resp)


PROPOSAL = json.dumps({
    "id": 2, "ok": True, "proposal_id": 1, "chat_id": 6001,
    "text": "what is the GPU queue depth?", "text_hash": "b" * 64,
    "ts": 1700000000,
})
EMPTY_POLL = json.dumps({"id": 2, "ok": True, "proposal_id": 0,
                         "timeout": True})


# ------------------------------------------------------------- auth laws


def test_auth_sends_token_first_and_checks_ok():
    made = []

    def factory(socket_path, tcp):
        sock = FakeSock([AUTH_OK])
        made.append(sock)
        return sock

    cli = ti.TgDaemonClient(socket_path="/tmp/td.sock", token="a" * 32,
                            socket_factory=factory, log=lambda m: None)
    cli.connect()
    assert made[0].sent == [json.dumps({"id": 1, "auth": "a" * 32},
                                       separators=(",", ":"))]
    assert cli.sock is not None


def test_non_hex_token_file_is_refused_before_any_send(tmp_path):
    tok = tmp_path / "td.sock.token"
    tok.write_text("not-hex-garbage\n")
    made = []

    def factory(socket_path, tcp):  # must never be reached
        made.append(FakeSock([AUTH_OK]))
        return made[-1]

    cli = ti.TgDaemonClient(socket_path="/tmp/td.sock",
                            token_file=str(tok),
                            socket_factory=factory, log=lambda m: None)
    with pytest.raises(ti.TokenError):
        cli.connect()
    assert made == []  # nothing was ever sent into the auth lane


def test_auth_bad_raises_auth_error():
    def factory(socket_path, tcp):
        return FakeSock([json.dumps({"ok": False,
                                     "error": "auth required"})])

    cli = ti.TgDaemonClient(socket_path="/tmp/td.sock", token="a" * 32,
                            socket_factory=factory, log=lambda m: None)
    with pytest.raises(ti.AuthError):
        cli.connect()


# --------------------------------------------------------- receive lane


def test_receive_proposal_request_shape_and_parse():
    cli, made = make_client([PROPOSAL])
    prop = cli.receive_proposal(timeout_s=25)
    req = made[0].requests()[-1]
    assert req["method"] == "receive_proposal"
    assert req["timeout_s"] == 25
    assert prop["proposal_id"] == 1
    assert prop["text"] == "what is the GPU queue depth?"
    # the client gives the daemon's blocking window its transport slack
    assert max(made[0].timeouts) > 25


def test_empty_poll_is_an_honest_none():
    cli, made = make_client([EMPTY_POLL])
    assert cli.receive_proposal(timeout_s=5) is None


def test_single_consumer_refusal_raises_daemon_refused():
    cli, _ = make_client([json.dumps({
        "id": 3, "ok": False,
        "error": "receive_proposal already waiting (single consumer)"})])
    with pytest.raises(ti.DaemonRefused):
        cli.receive_proposal(timeout_s=5)


# ------------------------------------------------------- the digest lane


def test_send_digest_wire_shape():
    cli, made = make_client([digest_ok()])
    resp = cli.send_digest("hello owner")
    req = made[0].requests()[-1]
    assert req["method"] == "send_digest"
    assert req["text"] == "hello owner"
    assert resp["ok"] is True and resp["message_id"] == 77


# ------------------------------------------------------------ the brain


def test_ask_brain_payload_and_answer():
    brain = FakeBrain(answer="  3 jobs queued.  ")
    out = ti.ask_brain("queue?", url="http://x/v1/chat/completions",
                       model="qwen4", post=brain)
    assert out == "3 jobs queued."
    call = brain.calls[0]
    assert call["url"] == "http://x/v1/chat/completions"
    msgs = call["payload"]["messages"]
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"] == ti.SYSTEM_PROMPT
    assert msgs[1] == {"role": "user", "content": "queue?"}
    assert call["payload"]["model"] == "qwen4"


# ------------------------------------------------------- the whole loop


def build_bot(script, brain=None, expected_chat=None, log=None):
    cli, made = make_client(script)
    brain = brain or FakeBrain()
    led = log or FakeLed()
    bot = ti.InteractiveBot(cli, model="qwen4",
                            brain_url="http://x/v1/chat/completions",
                            ledger_path="/tmp/tg-ledger.jsonl",
                            expected_chat=expected_chat,
                            post=brain, sleep=lambda s: None, log=led)
    return bot, cli, made, brain, led


def test_proposal_to_brain_to_digest_end_to_end():
    bot, cli, made, brain, led = build_bot([PROPOSAL, digest_ok(),
                                            EMPTY_POLL])
    bot.run(cycles=2)
    reqs = made[0].requests()
    assert [r.get("method") for r in reqs] == [
        None, "receive_proposal", "send_digest", "receive_proposal"]
    assert reqs[2]["text"] == "short answer"


def test_brain_down_is_logged_and_loop_continues():
    flaky = FakeBrain(fail=OSError("connection refused"))
    good = FakeBrain(answer="back up")
    brains = [flaky, good]

    def post(url, payload, timeout_s):
        return brains.pop(0)(url, payload, timeout_s)

    bot, cli, made, _, led = build_bot([
        PROPOSAL,                     # cycle 1: brain down
        PROPOSAL, digest_ok(),        # cycle 2: brain answers
        EMPTY_POLL,
    ])
    bot._post = post
    bot.run(cycles=2)
    assert any("brain down" in ln for ln in led.lines)
    sent = [r for r in made[0].requests() if r.get("method") == "send_digest"]
    assert len(sent) == 1            # only the second proposal got an answer
    assert sent[0]["text"] == "back up"


def test_answer_is_capped_under_the_daemon_text_limit():
    brain = FakeBrain(answer="x" * 5000)
    bot, cli, made, _, led = build_bot([PROPOSAL, digest_ok(), EMPTY_POLL],
                                       brain=brain)
    bot.run(cycles=1)
    req = [r for r in made[0].requests()
           if r.get("method") == "send_digest"][0]
    assert len(req["text"]) == ti.ANSWER_CAP
    assert len(req["text"]) < 2048   # fits req->text[2048] daemon-side


def test_digest_refusal_is_logged_and_loop_continues():
    bot, cli, made, _, led = build_bot([
        PROPOSAL,
        json.dumps({"ok": False,
                    "error": "rate limited (per-chat anti-flood window)"}),
        PROPOSAL, digest_ok(),        # the next proposal still flows
        EMPTY_POLL,
    ])
    bot.run(cycles=2)
    assert any("rate limited" in ln for ln in led.lines)
    sent = [r for r in made[0].requests() if r.get("method") == "send_digest"]
    assert len(sent) == 2


# ------------------------------------------------------------- fallback


def test_fallback_state_digest_when_proposal_has_no_text(tmp_path,
                                                         monkeypatch):
    ledger = tmp_path / "tg-ledger.jsonl"
    ledger.write_text("\n".join([
        json.dumps({"kind": "chat-bind", "ts": 1, "chat_id": 6001,
                    "owner_user_id": 42}),
        json.dumps({"kind": "esc-open", "ts": 2, "esc_id": 4, "tier": "R2",
                    "hash8": "abcd1234"}),
        json.dumps({"kind": "esc-response", "ts": 3, "esc_id": 4,
                    "how": "typed-confirm"}),
        json.dumps({"kind": "proposal-in", "ts": 4, "proposal_id": 9,
                    "chat_id": 6001}),
        json.dumps({"kind": "refused", "ts": 5, "reason":
                    "unbound-chat-text"}),
    ]) + "\n")
    bot, cli, made, brain, led = build_bot(
        [json.dumps({"id": 2, "ok": True, "proposal_id": 5, "chat_id": 6001,
                     "text_hash": "b" * 64, "ts": 6}),  # NO text field
         digest_ok(), EMPTY_POLL])
    bot.ledger_path = str(ledger)
    bot.run(cycles=1)
    assert brain.calls == []         # the brain was never consulted
    assert any("DAEMON GAP" in ln for ln in led.lines)
    req = [r for r in made[0].requests()
           if r.get("method") == "send_digest"][0]
    assert "Numbat state" in req["text"]
    assert "esc #4" in req["text"]
    assert "unbound-chat-text x1" in req["text"]
    # the ledger file was read, never written
    assert len(ledger.read_text().splitlines()) == 5


def test_build_state_digest_pure_counts_and_lasts():
    lines = [
        json.dumps({"kind": "esc-open", "esc_id": 1, "tier": "R1",
                    "hash8": "11111111"}),
        json.dumps({"kind": "esc-open", "esc_id": 2, "tier": "R2",
                    "hash8": "22222222"}),
        json.dumps({"kind": "esc-response", "esc_id": 2, "how": "tap-deny"}),
        json.dumps({"kind": "digest-sent", "message_id": 5, "chat_id": 7}),
        json.dumps({"kind": "refused", "reason": "rate-limited"}),
        json.dumps({"kind": "refused", "reason": "rate-limited"}),
        "not json at all",
    ]
    out = ti.build_state_digest(lines)
    assert "esc-open x2" in out
    assert "refused x2" in out
    assert "esc #2 tier R2 hash8 22222222" in out
    assert "tap-deny" in out
    assert "rate-limited x2" in out


def test_state_digest_missing_ledger_answers_honestly(tmp_path):
    out = ti.state_digest_from_file(str(tmp_path / "absent.jsonl"))
    assert "ledger unreadable" in out


# --------------------------------------------------------------- guards


def test_proposal_from_wrong_chat_is_never_sent():
    bot, cli, made, brain, led = build_bot(
        [json.dumps({"id": 2, "ok": True, "proposal_id": 1, "chat_id": 999,
                     "text": "injected text", "text_hash": "b" * 64,
                     "ts": 1}),
         EMPTY_POLL],
        expected_chat=6001)
    bot.run(cycles=1)
    assert brain.calls == []
    sent = [r for r in made[0].requests() if r.get("method") == "send_digest"]
    assert sent == []
    assert any("never sent" in ln for ln in led.lines)


def test_bound_chat_is_pinned_from_the_first_digest_response():
    # no expected_chat up front: the daemon's bind law stands, and the
    # first successful digest pins the chat it actually delivered to
    bot, cli, made, brain, led = build_bot([
        PROPOSAL, digest_ok(chat_id=6001),
        json.dumps({"id": 4, "ok": True, "proposal_id": 2, "chat_id": 999,
                    "text": "stranger danger", "text_hash": "b" * 64,
                    "ts": 2}),
        EMPTY_POLL,
    ])
    bot.run(cycles=2)
    assert bot.expected_chat == 6001
    sent = [r for r in made[0].requests() if r.get("method") == "send_digest"]
    assert len(sent) == 1            # the stranger's proposal got nothing
    assert any("pinned" in ln for ln in led.lines)


def test_eof_reconnects_and_keeps_serving():
    brains = [FakeBrain(answer="first"), FakeBrain(answer="second")]

    def post(url, payload, timeout_s):
        return brains.pop(0)(url, payload, timeout_s)

    # socket 1 serves one proposal then EOFs mid-digest; socket 2 is the
    # fresh link the loop must reconnect onto (auth first, the daemon law)
    first = FakeSock([AUTH_OK, PROPOSAL])
    second = FakeSock([AUTH_OK, PROPOSAL, digest_ok(), EMPTY_POLL])
    pool = iter([first, second])

    cli = ti.TgDaemonClient(socket_path="/tmp/td.sock", token="a" * 32,
                            socket_factory=lambda p, t: next(pool),
                            log=lambda m: None)
    led = FakeLed()
    bot = ti.InteractiveBot(cli, model="qwen4",
                            brain_url="http://x/v1/chat/completions",
                            ledger_path=None, expected_chat=None,
                            post=post, sleep=lambda s: None, log=led)
    # cycle 1 answers... dies on the EOF; cycle 2 detects + reconnects;
    # cycle 3 serves the next proposal over the fresh link
    bot.run(cycles=3)
    assert first.closed              # the dead link was dropped
    sent = [r for r in second.requests()
            if r.get("method") == "send_digest"]
    assert sent and sent[0]["text"] == "second"
    assert brains == []              # both brains consulted (one per cycle)
    assert any("reconnecting" in ln for ln in led.lines)


def test_credentials_never_reach_the_log():
    token = "deadbeef" * 4
    led = FakeLed()
    bot, cli, made, brain, _ = build_bot(
        [PROPOSAL, digest_ok(), EMPTY_POLL], log=led)
    bot.run(cycles=1)
    blob = "\n".join(led.lines)
    assert token not in blob
    assert "deadbeef" not in blob


def test_resolve_config_env_first(tmp_path, monkeypatch):
    monkeypatch.setenv("NUMBAT_TGD_TCP", "127.0.0.1:9100")
    monkeypatch.setenv("NUMBAT_CHAT_MODEL", "minicpm5")
    monkeypatch.setenv("NUMBAT_TG_CHAT_ID", "6001")
    monkeypatch.setenv("NUMBAT_TGD_TOKEN", "abc123")
    cfg = ti.resolve_config(base_dir=str(tmp_path))
    assert cfg["tcp"] == ("127.0.0.1", 9100)
    assert cfg["model"] == "minicpm5"
    assert cfg["expected_chat"] == 6001
    assert cfg["token"] == "abc123"
    assert cfg["tcp"] is not None and cfg["socket_path"].endswith(
        "telegramd.sock")
    assert cfg["token_file"] == cfg["socket_path"] + ".token"
    assert cfg["ledger_path"].endswith("tg-ledger.jsonl")


def test_resolve_config_defaults(tmp_path, monkeypatch):
    for name in ("NUMBAT_TGD_TCP", "NUMBAT_CHAT_MODEL", "NUMBAT_TG_CHAT_ID",
                 "NUMBAT_TGD_TOKEN", "NUMBAT_TGD_SOCKET",
                 "NUMBAT_CHAT_URL"):
        monkeypatch.delenv(name, raising=False)
    cfg = ti.resolve_config(base_dir=str(tmp_path))
    assert cfg["tcp"] is None
    assert cfg["model"] == ti.DEFAULT_MODEL == "qwen4"
    assert cfg["brain_url"] == ti.DEFAULT_BRAIN_URL
    assert cfg["socket_path"].endswith(
        str(__import__("pathlib").Path("tg-daemon-state") / "telegramd.sock"))
    assert cfg["expected_chat"] is None
