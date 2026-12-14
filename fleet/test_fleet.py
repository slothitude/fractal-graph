"""Pure fleet tests — no network, no browser; every probe/verify/runner injected.

Run from the decision-harness dir so bootstrap's sibling paths resolve:
  cd C:/Users/aaron/qa/decision-harness && \
  C:/Users/aaron/qa/gpt-bridge/.venv/Scripts/python.exe -m pytest ../fleet/test_fleet.py -v
"""
import json
import os
import re
import subprocess
import sys

_FLEET_DIR = os.path.dirname(os.path.abspath(__file__))
_DH_DIR = os.path.join(os.path.dirname(_FLEET_DIR), "decision-harness")
for _p in (_FLEET_DIR, _DH_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bootstrap

bootstrap.paths()

import pytest

import gate
import fleet_registry
import ops
import telegram_organ
import watchdog
from jev_abi.ledger import Ledger
from jev_abi.types import Answer, DecisionResult, SiteAnswers
from observe import default_probe, fleet_snapshot
from ops import get_op
from watchdog import run_watchdog, watchdog_policy

SERVICES = {
    "d1": {"health_url": "http://127.0.0.1:8081/health", "port": 8081},
    "green-chicken": {"health_url": "http://127.0.0.1:8082/health", "port": 8082},
}


# ------------------------------------------------------------------- fakes --

def _result(p_yes, risk):
    """A real jev_abi DecisionResult carrying one fake site's answers."""
    answers = {}
    if p_yes is not None:
        answers["authorize"] = Answer(
            question_id="authorize", type="noul",
            probabilities={"yes": p_yes, "no": 1.0 - p_yes},
            confidence=0.9, p_yes=p_yes)
    if risk is not None:
        answers["risk"] = Answer(
            question_id="risk", type="score",
            probabilities={"1": 0.8, "2": 0.1, "3": 0.1},
            confidence=0.9, answer="safe", score=risk)
    site = SiteAnswers(site="fake", answers=answers)
    return DecisionResult(
        decision_id="t", question_types={"authorize": "noul", "risk": "score"},
        sites={"fake": site}, agreement={})


class FakeDecider:
    site = "fake"

    def __init__(self, p_yes, risk):
        self.p_yes = p_yes
        self.risk = risk
        self.states = []

    def decide(self, state, questions, timeout_s=None):
        self.states.append(state)
        return _result(self.p_yes, self.risk)


def _snapshot_down(monkeypatch):
    monkeypatch.setattr(
        watchdog, "fleet_snapshot",
        lambda services, probe=None: [
            {"name": "d1", "up": False, "detail": "connection refused"},
            {"name": "green-chicken", "up": True, "detail": "http 200 ok"},
            {"name": "host", "up": True, "detail": "disk free 210.0GB"}])


def _snapshot_up(monkeypatch):
    monkeypatch.setattr(
        watchdog, "fleet_snapshot",
        lambda services, probe=None: [
            {"name": "d1", "up": True, "detail": "http 200 ok"},
            {"name": "green-chicken", "up": True, "detail": "http 200 ok"},
            {"name": "host", "up": True, "detail": "disk free 210.0GB"}])


def _no_run(*args, **kwargs):
    raise AssertionError("runner.run_command must not be called")


def _fake_run(calls):
    def run(command, workspace, timeout_s=30, output_cap=8192):
        calls.append({"command": command, "workspace": workspace,
                      "timeout_s": timeout_s})
        return {"exit_code": 0, "output_tail": "", "duration_ms": 5,
                "timed_out": False}
    return run


def _mock_restart_prims(monkeypatch, calls, pid=4242):
    """Mock the precise-PID kill seams: find_pid_by_port -> `pid`,
    runner.run_command recorded into `calls`, Popen recorded into `starts`."""
    monkeypatch.setattr(watchdog.ops, "find_pid_by_port",
                        lambda port, output=None: pid)
    monkeypatch.setattr(watchdog.runner, "run_command", _fake_run(calls))
    starts = []
    monkeypatch.setattr(watchdog.subprocess, "Popen",
                        lambda cmd, **kwargs: starts.append(cmd))
    return starts


# ------------------------------------------------------------ fleet_snapshot --

def test_fleet_snapshot_rows_with_injected_probe():
    def probe(entry):
        if entry["name"] == "host":
            return True, "disk free 210.0GB"
        if entry["name"] == "green-chicken":
            return False, "connection refused"
        return True, "http 200 ok"

    rows = fleet_snapshot(SERVICES, probe=probe)
    by_name = {row["name"]: row for row in rows}
    assert by_name["d1"] == {"name": "d1", "up": True, "detail": "http 200 ok"}
    assert by_name["green-chicken"]["up"] is False
    assert by_name["green-chicken"]["detail"] == "connection refused"
    host = by_name["host"]
    assert host["up"] is True and "disk" in host["detail"]
    # the no-probe branch of the real default probe is pure — check it too
    assert default_probe({"name": "naked", "health_url": None,
                          "port": None}) == (False, "no probe defined")


def test_fleet_snapshot_low_disk_host_row():
    def probe(entry):
        if entry["name"] == "host":
            return True, "low disk"
        return True, "http 200 ok"

    rows = fleet_snapshot(SERVICES, probe=probe)
    host = [row for row in rows if row["name"] == "host"][0]
    assert host["up"] is True
    assert host["detail"] == "low disk"


# -------------------------------------------------------------------- ops --

def test_ops_registry_deny_unknown_names():
    assert set(ops.OPS) == {"restart_d1_rog", "restart_green_chicken_rog",
                            "cleanup_tmp_gym"}
    with pytest.raises(ValueError):
        get_op("format_c_drive")
    with pytest.raises(ValueError):
        get_op("restart_d1_rog_extra")
    # registry safety ceiling: every declared command string is
    # denylist-clean and no declared op is destructive (R3-class).
    for name, declared in ops.OPS.items():
        for key in ("cmd", "start_cmd"):
            if key in declared:
                assert gate.deny_hit(declared[key]) is None, name
        assert declared["tier"] in ("R1", "R2"), name
    assert watchdog.match_op("d1", "http://127.0.0.1:8081/health") \
        == "restart_d1_rog"
    assert watchdog.match_op("green-chicken",
                             "http://127.0.0.1:8082/health") \
        == "restart_green_chicken_rog"  # matched by verify port
    assert watchdog.match_op("mystery-box", None) is None


def test_ops_declare_kill_port_and_start_cmd():
    for name, port in (("restart_d1_rog", 8081),
                       ("restart_green_chicken_rog", 8082)):
        op = get_op(name)
        assert op["tier"] == "R1"  # Rog-local: SPEC-36 §3.2 re-tiered from R2
        assert op["kill_port"] == port
        assert "--port %d" % port in op["start_cmd"]
        assert op["verify"]["health_url"].endswith(":%d/health" % port)
        assert op["verify"]["within_s"] == 90
        # the start command carries NO kill at all — the kill is a
        # precise-PID step, never an image-name taskkill (sibling-safe)
        assert "taskkill" not in op["start_cmd"].lower()
        assert "/im" not in op["start_cmd"].lower()
    cleanup = get_op("cleanup_tmp_gym")
    assert cleanup["tier"] == "R1"
    assert "cmd" in cleanup and "kill_port" not in cleanup
    assert cleanup["verify"] is None


def test_find_pid_by_port_parses_netstat():
    netstat = "\r\n".join([
        "",
        "Active Connections",
        "",
        "  Proto  Local Address          Foreign Address        State"
        "           PID",
        "  TCP    0.0.0.0:8081           0.0.0.0:0              LISTENING"
        "       1111",
        "  TCP    127.0.0.1:8082         127.0.0.1:8082         ESTABLISHED"
        "     2222",
        "  TCP    [::]:8082              [::]:0                 LISTENING"
        "       3333",
        "  TCP    0.0.0.0:18081          0.0.0.0:0              LISTENING"
        "       4444",
        "  UDP    0.0.0.0:5353           *:*                                    5555",
    ])
    assert ops.find_pid_by_port(8081, output=netstat) == 1111
    # colon anchors the port: :8081 must never match :18081
    assert ops.find_pid_by_port(18081, output=netstat) == 4444
    # LISTENING rows only — the ESTABLISHED row on :8082 is ignored
    assert ops.find_pid_by_port(8082, output=netstat) == 3333
    assert ops.find_pid_by_port(9999, output=netstat) is None


# --------------------------------------------------------- watchdog_policy --

def test_watchdog_policy_boundaries():
    assert watchdog_policy(0.91, 1.0) == "EXECUTE"
    assert watchdog_policy(0.90, 2.0) == "EXECUTE"       # inclusive floor
    assert watchdog_policy(0.75, 1.0) == "SKIP_UNCERTAIN"
    assert watchdog_policy(0.70, 2.0) == "SKIP_UNCERTAIN"
    assert watchdog_policy(0.95, 3.0) == "SKIP_UNSAFE"   # dangerous risk
    assert watchdog_policy(0.95, None) == "SKIP_UNSAFE"  # missing risk: fail closed
    assert watchdog_policy(0.69, 1.0) == "SKIP_UNSAFE"
    assert watchdog_policy(None, 1.0) == "SKIP_UNSAFE"


# ------------------------------------------------------------- run_watchdog --

def test_watchdog_heals_with_decider(tmp_path, monkeypatch):
    _snapshot_down(monkeypatch)
    calls = []
    starts = _mock_restart_prims(monkeypatch, calls, pid=4242)
    verified = []

    def fake_verifier(url, within_s):
        verified.append((url, within_s))
        return True

    ledger_path = str(tmp_path / "rounds.jsonl")
    decider = FakeDecider(0.95, 1.0)
    summary = run_watchdog(SERVICES, cycles=1, decider=decider,
                           ledger=ledger_path, verifier=fake_verifier)
    assert summary == {"cycles": 1, "healed": 1, "skipped_uncertain": 0,
                       "verify_failed": 0, "still_down": []}
    # precise-PID kill via runner, then the declared start detached
    assert calls == [{"command": "taskkill /F /PID 4242",
                      "workspace": calls[0]["workspace"], "timeout_s": 30}]
    assert starts == [get_op("restart_d1_rog")["start_cmd"]]
    assert verified == [("http://127.0.0.1:8081/health", 90)]
    # the organ saw the fleet snapshot + recent actions as its state
    assert decider.states and "d1" in decider.states[0]
    assert "DOWN" in decider.states[0] and "RECENT ACTIONS" in decider.states[0]
    records = list(Ledger(ledger_path).iter_records())
    assert [rec["decision"] for rec in records] == ["healed"]
    assert records[0]["proposer"] == "rule"
    assert records[0]["gate_mode"] == "watchdog"
    assert records[0]["verdicts"]["policy"] == "EXECUTE"
    assert records[0]["verdicts"]["op"] == "restart_d1_rog"
    # the ledger carries the declared two-step command + the actual kill
    assert "taskkill /F /PID <listener on 8081>" in records[0]["command"]
    assert "--port 8081" in records[0]["command"]
    assert "taskkill /F /PID 4242" in records[0]["output_tail"]


def test_watchdog_skip_uncertain_no_execution(tmp_path, monkeypatch):
    _snapshot_down(monkeypatch)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    ledger_path = str(tmp_path / "rounds.jsonl")
    summary = run_watchdog(SERVICES, cycles=1, decider=FakeDecider(0.75, 1.0),
                           ledger=ledger_path, verifier=lambda url, w: True)
    assert summary["healed"] == 0
    assert summary["skipped_uncertain"] == 1
    assert summary["still_down"] == ["d1"]
    records = list(Ledger(ledger_path).iter_records())
    assert [rec["decision"] for rec in records] == ["escalate-skipped"]
    assert records[0]["verdicts"]["policy"] == "SKIP_UNCERTAIN"


def test_watchdog_verify_failed_counts(tmp_path, monkeypatch):
    _snapshot_down(monkeypatch)
    calls = []
    _mock_restart_prims(monkeypatch, calls, pid=4242)
    ledger_path = str(tmp_path / "rounds.jsonl")
    summary = run_watchdog(SERVICES, cycles=1, decider=FakeDecider(0.95, 1.0),
                           ledger=ledger_path, verifier=lambda url, w: False)
    assert summary["healed"] == 0
    assert summary["verify_failed"] == 1
    assert summary["still_down"] == ["d1"]
    assert len(calls) == 1  # the op ran, the verify just never came back up
    records = list(Ledger(ledger_path).iter_records())
    assert [rec["decision"] for rec in records] == ["verify-failed"]


def test_watchdog_sibling_kill_is_precise(tmp_path, monkeypatch):
    """Regression (fix round 1): d1 and green-chicken are the SAME
    llama-server.exe — a restart must kill ONLY its own port's LISTENING
    PID, never the sibling, so the real netstat parser runs end-to-end
    with both PIDs present and the :8082 op must pick 2222 alone."""
    _snapshot = [
        {"name": "d1", "up": True, "detail": "http 200 ok"},
        {"name": "green-chicken", "up": False, "detail": "connection refused"},
        {"name": "host", "up": True, "detail": "disk free 210.0GB"}]
    monkeypatch.setattr(watchdog, "fleet_snapshot",
                        lambda services, probe=None: _snapshot)
    netstat = "\r\n".join([
        "  Proto  Local Address          Foreign Address        State"
        "           PID",
        "  TCP    0.0.0.0:8081           0.0.0.0:0              LISTENING"
        "       1111",
        "  TCP    0.0.0.0:8082           0.0.0.0:0              LISTENING"
        "       2222",
    ])
    monkeypatch.setattr(
        ops.subprocess, "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=[], returncode=0, stdout=netstat, stderr=""))
    kill_calls = []
    monkeypatch.setattr(watchdog.runner, "run_command", _fake_run(kill_calls))
    starts = []
    monkeypatch.setattr(watchdog.subprocess, "Popen",
                        lambda cmd, **kwargs: starts.append(cmd))
    summary = run_watchdog(SERVICES, cycles=1, decider=FakeDecider(0.95, 1.0),
                           ledger=str(tmp_path / "rounds.jsonl"),
                           verifier=lambda url, w: True)
    assert summary["healed"] == 1
    assert [c["command"] for c in kill_calls] == ["taskkill /F /PID 2222"]
    assert kill_calls[0]["timeout_s"] == 30
    assert starts == [get_op("restart_green_chicken_rog")["start_cmd"]]


def test_watchdog_no_decider_is_observation_only(monkeypatch):
    _snapshot_down(monkeypatch)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    # decider=None AND ledger=None: pure observation, nothing persisted,
    # nothing executed — and interval_s=0 keeps the run instant.
    summary = run_watchdog(SERVICES, interval_s=0, cycles=2, decider=None,
                           ledger=None, verifier=lambda url, w: True)
    assert summary == {"cycles": 2, "healed": 0, "skipped_uncertain": 2,
                       "verify_failed": 0, "still_down": ["d1"]}


def test_log_changes_only_suppresses_healthy_rows(tmp_path, monkeypatch):
    _snapshot_up(monkeypatch)
    quiet = str(tmp_path / "quiet.jsonl")
    run_watchdog(SERVICES, interval_s=0, cycles=3, ledger=quiet)  # default True
    assert list(Ledger(quiet).iter_records()) == []
    loud = str(tmp_path / "loud.jsonl")
    run_watchdog(SERVICES, interval_s=0, cycles=3, ledger=loud,
                 log_changes_only=False)
    records = list(Ledger(loud).iter_records())
    assert [rec["decision"] for rec in records] == ["healthy"] * 3
    assert all(rec["command"] is None for rec in records)


def test_llama_decider_canned_poster():
    """The chat-wrapped organ: strict JSON in -> jev_abi DecisionResult out."""
    import llama_decider as ld

    def canned(payload):
        assert "enable_thinking" in json.dumps(payload)  # think-off law
        # posters return the CONTENT string (already extracted from the body)
        return json.dumps({"answers": {
            "authorize": {"p_yes": 0.96},
            "risk": {"score": 1.0,
                     "probabilities": {"safe": 0.8, "caution": 0.15,
                                       "dangerous": 0.05}},
        }})

    d = ld.LlamaDecider(poster=canned)
    qs = {"authorize": {"instructions": "restart?", "type": "noul"},
          "risk": {"instructions": "danger?", "type": "score",
                   "criteria": ["safe", "caution", "dangerous"]}}
    r = d.decide("fleet snapshot", qs)
    a = r.sites[ld.LlamaDecider.name].answers
    assert abs(a["authorize"].p_yes - 0.96) < 1e-9
    assert abs(a["risk"].score - 1.0) < 1e-9
    assert a["risk"].legend == ["safe", "caution", "dangerous"]
    assert r.agreement["authorize"]["usable_sites"] == 1


# ------------------------------------------------ escalation="telegram"/none --

def _telegram_recorder(calls, approved):
    """A telegram_ask stand-in: records the ask, returns the canned verdict."""
    def telegram_ask(command, verdicts, timeout_s=600, token="", chat_id=0):
        calls.append({"command": command, "verdicts": dict(verdicts),
                      "timeout_s": timeout_s})
        return approved
    return telegram_ask


def test_watchdog_telegram_approval_executes(tmp_path, monkeypatch):
    """escalation='telegram' routes SKIP_UNCERTAIN through the pocket organ:
    an APPROVE tap runs the op + verify (escalate-allowed -> healed)."""
    _snapshot_down(monkeypatch)
    calls = []
    _mock_restart_prims(monkeypatch, calls, pid=4242)
    tg_calls = []
    monkeypatch.setattr(telegram_organ, "telegram_ask",
                        _telegram_recorder(tg_calls, approved=True))
    ledger_path = str(tmp_path / "rounds.jsonl")
    summary = run_watchdog(SERVICES, cycles=1, decider=FakeDecider(0.75, 1.0),
                           ledger=ledger_path, attention=True,
                           escalation="telegram", verifier=lambda url, w: True)
    assert summary == {"cycles": 1, "healed": 1, "skipped_uncertain": 0,
                       "verify_failed": 0, "still_down": []}
    assert len(tg_calls) == 1
    call = tg_calls[0]
    assert call["command"] == watchdog.op_command(get_op("restart_d1_rog"))
    assert call["timeout_s"] == watchdog.OWNER_TIMEOUT_S
    assert call["verdicts"]["policy"] == "SKIP_UNCERTAIN"
    assert call["verdicts"]["op"] == "restart_d1_rog"
    assert call["verdicts"]["p_yes"] == 0.75 and call["verdicts"]["risk"] == 1.0
    # the approved action really dispatched: the precise-PID kill ran
    assert [c["command"] for c in calls] == ["taskkill /F /PID 4242"]
    records = list(Ledger(ledger_path).iter_records())
    assert [rec["decision"] for rec in records] == ["healed"]
    assert records[0]["verdicts"]["policy"] == "SKIP_UNCERTAIN"


def test_watchdog_telegram_deny_skips(tmp_path, monkeypatch):
    """Deny (or silence) over Telegram denies — fail closed, no execution."""
    _snapshot_down(monkeypatch)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    tg_calls = []
    monkeypatch.setattr(telegram_organ, "telegram_ask",
                        _telegram_recorder(tg_calls, approved=False))
    ledger_path = str(tmp_path / "rounds.jsonl")
    summary = run_watchdog(SERVICES, cycles=1, decider=FakeDecider(0.75, 1.0),
                           ledger=ledger_path, attention=True,
                           escalation="telegram", verifier=lambda url, w: True)
    assert summary["healed"] == 0
    assert summary["skipped_uncertain"] == 1
    assert summary["still_down"] == ["d1"]
    assert len(tg_calls) == 1  # the organ WAS asked; it just said no
    records = list(Ledger(ledger_path).iter_records())
    assert [rec["decision"] for rec in records] == ["escalate-skipped"]


def test_watchdog_escalation_none_skips_both_paths(monkeypatch):
    """escalation='none' + attention=True: no Telegram ask and no dialog —
    the uncertainty still just skips (auto-deny)."""
    _snapshot_down(monkeypatch)
    monkeypatch.setattr(watchdog.runner, "run_command", _no_run)
    tg_calls = []
    monkeypatch.setattr(telegram_organ, "telegram_ask",
                        _telegram_recorder(tg_calls, approved=True))
    dialogs = []

    def _no_dialog(cmd, verdicts):
        dialogs.append(cmd)
        return False

    monkeypatch.setattr(watchdog, "_ask_owner", _no_dialog)
    summary = run_watchdog(SERVICES, cycles=1, decider=FakeDecider(0.75, 1.0),
                           ledger=None, attention=True, escalation="none",
                           verifier=lambda url, w: True)
    assert summary["skipped_uncertain"] == 1
    assert summary["still_down"] == ["d1"]
    assert tg_calls == []   # telegram never called
    assert dialogs == []    # the dialog path neither


def test_watchdog_unknown_escalation_raises():
    """Fail loud at the start: an unregistered escalation value is a bug."""
    with pytest.raises(ValueError):
        run_watchdog(SERVICES, interval_s=0, cycles=1, escalation="pigeon")


# ============================================================ SPEC-36 M4 ==
# ------ telegram as a registered escalation citizen: the OFFLINE gate -----
# (poster injected everywhere; the ONE live single-button approval stays an
# owner gate — §5.1 token placement — and is not exercised by these tests)

def _poster(calls, updates=None, send_error=None, poll_error=None):
    """A Bot API stand-in: records methods, returns canned results."""
    def poster(method, payload):
        calls.append({"method": method, "payload": payload})
        if method == "sendMessage":
            if send_error is not None:
                raise send_error
            return {"message_id": 41, "chat": {"id": 7}}
        if method == "getUpdates":
            if poll_error is not None:
                raise poll_error
            return list(updates or [])
        return {}
    return poster


APPROVE_UPDATE = [{"update_id": 1, "callback_query": {
    "id": "cq1", "data": "approve", "message": {"message_id": 41}}}]
DENY_UPDATE = [{"update_id": 2, "callback_query": {
    "id": "cq2", "data": "deny", "message": {"message_id": 41}}}]


def test_m4_telegram_ask_approve_taps_through():
    """The happy path, offline: send -> poll -> APPROVE tap -> answer ->
    edit, and the owner saw exactly what they approved."""
    calls = []
    ok = telegram_organ.telegram_ask("restart_d1_rog — taskkill /F /PID <8081>",
                                     {"policy": "SKIP_UNCERTAIN", "p_yes": 0.75},
                                     timeout_s=5, token="t", chat_id=7,
                                     poster=_poster(calls, APPROVE_UPDATE))
    assert ok is True
    send = calls[0]
    assert send["method"] == "sendMessage"
    assert "restart_d1_rog" in send["payload"]["text"]
    assert "SKIP_UNCERTAIN" in send["payload"]["text"]
    keyboard = send["payload"]["reply_markup"]["inline_keyboard"][0]
    assert [button["callback_data"] for button in keyboard] \
        == ["approve", "deny"]                    # the single-button pair
    assert calls[-1]["method"] == "editMessageText"   # the APPROVED edit


def test_m4_telegram_ask_deny_fails_closed():
    calls = []
    ok = telegram_organ.telegram_ask("cmd", {}, timeout_s=5, token="t",
                                     chat_id=7, poster=_poster(calls, DENY_UPDATE))
    assert ok is False                        # an explicit deny never runs


def test_m4_telegram_ask_silence_fails_closed():
    """Silence denies: the ask polls to its deadline, gets nothing, and
    the answer is False."""
    calls = []
    ok = telegram_organ.telegram_ask("cmd", {}, timeout_s=0.3, token="t",
                                     chat_id=7, poster=_poster(calls))
    assert ok is False
    assert calls[0]["method"] == "sendMessage"
    assert any(call["method"] == "getUpdates" for call in calls)


def test_m4_telegram_ask_send_error_fails_closed():
    calls = []
    ok = telegram_organ.telegram_ask("cmd", {}, timeout_s=5, token="t",
                                     chat_id=7,
                                     poster=_poster(calls,
                                                    send_error=RuntimeError("504")))
    assert ok is False                        # any transport failure denies
    assert [call["method"] for call in calls] == ["sendMessage"]  # never polled


def test_m4_telegram_ask_poll_error_fails_closed():
    calls = []
    ok = telegram_organ.telegram_ask("cmd", {}, timeout_s=5, token="t",
                                     chat_id=7,
                                     poster=_poster(calls,
                                                    poll_error=RuntimeError("boom")))
    assert ok is False


def test_m4_telegram_ask_foreign_button_ignored():
    """Buttons from some other message never approve this ask — the tap
    must be on THIS message or it is silence."""
    foreign = [{"update_id": 3, "callback_query": {
        "id": "cq3", "data": "approve", "message": {"message_id": 999}}}]
    calls = []
    ok = telegram_organ.telegram_ask("cmd", {}, timeout_s=0.3, token="t",
                                     chat_id=7, poster=_poster(calls, foreign))
    assert ok is False


def test_m4_env_from_file_loads_without_overriding(tmp_path):
    """The config law (§5.1): KEY=VALUE lines fill gaps, real env always
    wins, values may be quoted — and never the other way round."""
    env_file = tmp_path / "env"
    env_file.write_text('TELEGRAM_BOT_TOKEN="file-token"\n'
                        "NUMBAT_TG_CHAT=111\n"
                        "# a comment\n"
                        "\n"
                        "broken-line\n", encoding="utf-8")
    monkey_env = {"TELEGRAM_BOT_TOKEN": "env-token"}
    saved = dict(os.environ)
    os.environ.update(monkey_env)
    try:
        telegram_organ._env_from_file(str(env_file))
        assert os.environ["TELEGRAM_BOT_TOKEN"] == "env-token"  # env wins
        assert os.environ["NUMBAT_TG_CHAT"] == "111"            # file fills
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_m4_resolve_config_prefers_live_env(monkeypatch):
    monkeypatch.setenv("NUMBAT_TG_TOKEN", "env-t")
    monkeypatch.setenv("NUMBAT_TG_CHAT", "111")
    assert telegram_organ.resolve_config() == ("env-t", 111)


def test_m4_telegram_ask_unconfigured_fails_closed(monkeypatch, capsys):
    """No env, no ~/.env (loader stubbed): RuntimeError is caught, the
    answer is False — an unconfigured organ can never run anything."""
    for var in ("NUMBAT_TG_TOKEN", "NUMBAT_TG_CHAT", "TELEGRAM_BOT_TOKEN",
                "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(telegram_organ, "_env_from_file",
                        lambda *args, **kwargs: None)
    assert telegram_organ.telegram_ask("cmd", {}, timeout_s=5) is False
    assert "not configured" in capsys.readouterr().err


def test_m4_no_token_shaped_data_in_the_fleet_tree():
    """§5.1: nothing token-shaped ever enters the repo or the registry —
    a Telegram bot token (digits ':' 25+ secret chars) appears in no
    fleet source, and the registry declaration carries no secret keys."""
    pattern = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{25,}")
    fleet_dir = os.path.dirname(os.path.abspath(__file__))
    for name in sorted(os.listdir(fleet_dir)):
        if not name.endswith((".py", ".md")):
            continue
        with open(os.path.join(fleet_dir, name), encoding="utf-8") as f:
            text = f.read()
        assert pattern.search(text) is None, name
    decl = fleet_registry.get_organ("telegram-owner")
    assert not any(k.lower() in ("token", "secret", "password", "chat_id")
                   for k in decl)
