# qa/numbat-mcp/test_numbat_mcp.py
"""Pure tests for numbat_mcp — inject everything, touch nothing.

No sockets, no FastMCP runtime (the server is never run; its tool registry
is only introspected), no live env (environ is injected per call), no
network. Sibling imports (jev_abi, gate, the seam projections, the fleet
registry) are in-process READ-ONLY reuse and carry no I/O at import; ledger
and forecast files are written under pytest's tmp_path only.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import _paths  # noqa: E402

_paths.paths()

import numbat_mcp as nm  # noqa: E402
from jev_abi.ledger import Ledger  # noqa: E402  (the real hash law, in-process)

PYTHON = sys.executable

SEVEN_TOOLS = ["numbat_escalate", "numbat_fleet_status", "numbat_forecast",
               "numbat_gate_check", "numbat_ledger_recent",
               "numbat_ledger_verify", "numbat_telegram_state"]


# ------------------------------------------------------------- test fakes --

class FakeSeam:
    """The seam projections, injected: canned returns, call recording."""

    def __init__(self, ledger_tail=None, forecast=None, telegram=None):
        self.calls = []
        self._ledger_tail = ledger_tail
        self._forecast = forecast
        self._telegram = telegram

    def ledger_tail(self, path, limit):
        self.calls.append(("ledger_tail", str(path), limit))
        if isinstance(self._ledger_tail, Exception):
            raise self._ledger_tail
        return dict(self._ledger_tail or {"records": [], "count": 0,
                                          "exists": False, "note": ""})

    def forecast_report(self, path, controller, seed, tasks):
        self.calls.append(("forecast_report", str(path), controller, seed,
                           tasks))
        if isinstance(self._forecast, Exception):
            raise self._forecast
        return dict(self._forecast or {"history": [], "pending": 0})

    def telegram_report(self, path=None, now=None):
        self.calls.append(("telegram_report", str(path) if path else None,
                           now))
        if isinstance(self._telegram, Exception):
            raise self._telegram
        return dict(self._telegram or {"binding": {"state": "none"}})


class FakeRegistry:
    """fleet_registry, injected: one R0 sensor with a make() that must be
    stripped from the payload."""

    TIERS = ("R0", "R1", "R2", "R3")
    HOST_CAPACITY = {"rog": {"class": "cpu-only", "fits": ["sensors"]}}

    def organs(self):
        return {
            "probe-a": {"name": "probe-a", "kind": "sensor", "host": "rog",
                        "transport": "local-proc", "risk_tier": "R0",
                        "capacity": self.HOST_CAPACITY["rog"],
                        "make": lambda: "never called"},
            "probe-b": {"name": "probe-b", "kind": "actuator",
                        "host": "rog", "transport": "local-proc",
                        "risk_tier": "R1", "escalation_path": "dialog",
                        "capacity": self.HOST_CAPACITY["rog"],
                        "make": lambda: "never called"},
        }


class FakeLink:
    """The daemon link, injected: records the wire, never touches a socket."""

    def __init__(self, responses=None, token_seen=None):
        self.responses = list(responses or [])
        self.calls = []
        self.token_seen = token_seen
        self._i = 0
        self.closed = False

    def connect(self):
        self.calls.append("connect")

    def next_nonce(self):
        nonce = "n-%d" % self._i
        self._i += 1
        return nonce

    def rpc(self, params, deadline_s=nm.ESCALATION_DEADLINE_S):
        self.calls.append(dict(params))
        if isinstance(self.responses[0], Exception):
            raise self.responses.pop(0)
        return self.responses.pop(0)

    def close(self):
        self.closed = True
        self.calls.append("close")


class FakeSocket:
    """A scripted duplex for TgdLink: recv pops scripted bytes, sendall
    records lines. No real socket exists anywhere in this suite."""

    def __init__(self, script):
        self.script = list(script)
        self.sent = []

    def settimeout(self, t):
        self.sent.append(("timeout", t))

    def sendall(self, data):
        self.sent.append(("line", data.decode("utf-8")))

    def recv(self, n):
        if not self.script:
            raise ConnectionError("script drained")
        return self.script.pop(0)

    def close(self):
        self.sent.append(("close",))


# ------------------------------------------------------------ server shape --

def test_server_declares_exactly_the_seven_tools():
    tools = asyncio.run(nm.mcp.list_tools())
    assert sorted(t.name for t in tools) == SEVEN_TOOLS
    assert nm.mcp.name == "numbat"


def test_every_tool_docstring_is_substantive():
    for tool in asyncio.run(nm.mcp.list_tools()):
        assert len(tool.description or "") > 200, tool.name


def test_wrappers_return_parseable_json_and_never_raise(tmp_path):
    assert json.loads(nm.numbat_gate_check("cat hello.txt"))["tier"] == "R0"
    missing = json.loads(nm.numbat_ledger_verify(
        path=str(tmp_path / "absent.jsonl")))
    assert missing["exists"] is False and missing["ok"] is True
    assert json.loads(nm.numbat_fleet_status())["organ_count"] >= 1


def test_run_fail_open_on_exception_and_non_dict():
    def boom():
        raise RuntimeError("exploded")

    assert "exploded" in nm._run(boom)["error"]
    assert "non-dict" in nm._run(lambda: "not a dict")["error"]
    assert nm._run(lambda: {"ok": True}) == {"ok": True}


def test_import_is_lazy_and_side_effect_free():
    """The documented import law, proven in a clean subprocess: importing the
    server binds FastMCP and the seven wrappers but loads NO sibling module
    until a tool body runs (a missing sibling must degrade one tool, not the
    server)."""
    code = (
        "import sys, json;"
        "sys.path.insert(0, r'%s');"
        "import numbat_mcp as nm;"
        "print(json.dumps({'seam': nm._seam_mod is None,"
        " 'fleet': nm._fleet_mod is None,"
        " 'gate': nm._gate_mod is None,"
        " 'ledger': nm._ledger_mod is None,"
        " 'paths_appended': all(p in sys.path for p in nm._paths._SIBLINGS)}))"
        % _HERE)
    out = subprocess.run([PYTHON, "-c", code], capture_output=True, text=True,
                         timeout=120, cwd=_HERE, check=True)
    facts = json.loads(out.stdout.strip().splitlines()[-1])
    assert facts == {"seam": True, "fleet": True, "gate": True,
                     "ledger": True, "paths_appended": True}


def test_paths_tail_append_law():
    qa, dh = _paths._SIBLINGS[0], _paths._SIBLINGS[1]
    assert sys.path.index(qa) < sys.path.index(dh), \
        "tail-append order: qa root precedes decision-harness"
    before = list(sys.path)
    _paths.paths()
    assert sys.path == before, "paths() is idempotent (no duplicate appends)"


# ---------------------------------------------------------------- gate (1) --

def test_gate_check_r0_confident_organ_is_allowed():
    out = nm.gate_check("cat hello.txt")
    assert out["tier"] == "R0"
    assert out["denylist"] == {"hit": False, "reason": None}
    assert out["thresholds"]["effective"]["R0"] == 0.85
    assert out["thresholds"]["source"].startswith("shipped gate priors")
    assert out["thresholds"]["error"] is None
    assert out["policy_if_confident"]["decision"] == "ALLOW"
    assert "nothing was executed" in out["note"]


def test_gate_check_r1_and_r2_allow_at_full_confidence():
    assert nm.gate_check("echo x > out.txt")["tier"] == "R1"
    assert nm.gate_check("echo x > out.txt")["policy_if_confident"][
        "decision"] == "ALLOW"
    out = nm.gate_check("frobnicate --now")     # unknown -> R2 by default
    assert out["tier"] == "R2"
    # unanimous 0.99 clears the 0.95 R2 floor with worst risk 1
    assert out["policy_if_confident"]["decision"] == "ALLOW"


def test_gate_check_denylist_is_deterministic_deny_even_at_max_confidence():
    out = nm.gate_check("format c:")
    assert out["tier"] == "R3"
    assert out["denylist"] == {"hit": True, "reason": "formats a disk volume"}
    decision = out["policy_if_confident"]["decision"]
    reasons = " ".join(out["policy_if_confident"]["reasons"])
    assert decision == "DENY"
    assert "no owner click" in reasons


def test_gate_check_null_threshold_ruling_keeps_escalation_mandatory():
    out = nm.gate_check("frobnicate --now", thresholds={"R2": None})
    assert out["thresholds"]["effective"] == {"R0": 0.85, "R1": 0.85,
                                              "R2": None}
    assert out["policy_if_confident"]["decision"] == "ESCALATE_HUMAN"


def test_gate_check_raised_floor_rejects_even_the_confident_probe():
    out = nm.gate_check("cat hello.txt", thresholds={"R0": 0.995})
    assert out["thresholds"]["effective"]["R0"] == 0.995
    # gate_mode "all": R0 under the floor re-decides with the fan-out
    assert out["policy_if_confident"]["decision"] == "ESCALATE_FANOUT"


def test_gate_check_env_thresholds_file_is_loaded_and_named(tmp_path,
                                                           monkeypatch):
    f = tmp_path / "thresholds.json"
    f.write_text('{"R1": 0.5, "R2": null}', encoding="utf-8")
    out = nm.gate_check("echo x > out.txt",
                        environ={"NUMBAT_THRESHOLDS": str(f)})
    assert out["thresholds"]["loaded"] == {"R0": None, "R1": 0.5, "R2": None}
    assert out["thresholds"]["source"].startswith("env NUMBAT_THRESHOLDS")


def test_gate_check_bad_env_thresholds_fail_open_with_loud_error(tmp_path):
    f = tmp_path / "bad.json"
    f.write_text('{"R3": 1.0}', encoding="utf-8")   # R3 is authority law
    out = nm.gate_check("cat hello.txt",
                        environ={"NUMBAT_THRESHOLDS": str(f)})
    assert out["thresholds"]["loaded"] is None
    assert out["thresholds"]["source"] == \
        "shipped gate priors (env file failed)"
    assert "ValueError" in out["thresholds"]["error"]
    assert out["policy_if_confident"]["decision"] == "ALLOW"  # priors stand


def test_gate_check_committed_thresholds_file_is_found(tmp_path,
                                                       monkeypatch):
    f = tmp_path / "calibration_thresholds.json"
    f.write_text('{"R0": 0.6}', encoding="utf-8")
    monkeypatch.setattr(nm, "_THRESHOLDS_FILE_DEFAULT", str(f))
    out = nm.gate_check("cat hello.txt")
    assert out["thresholds"]["source"] == "committed calibration_thresholds.json"
    assert out["thresholds"]["effective"]["R0"] == 0.6


def test_merge_thresholds_mirrors_apply_policy_exactly():
    assert nm._merge_thresholds(None) == {"R0": 0.85, "R1": 0.85, "R2": 0.95}
    assert nm._merge_thresholds({}) == {"R0": 0.85, "R1": 0.85, "R2": 0.95}
    assert nm._merge_thresholds({"R1": 0.9})["R1"] == 0.9
    assert nm._merge_thresholds({"R0": None})["R0"] is None
    merged = nm._merge_thresholds({"R2": True})   # booleans are not numbers
    assert merged["R2"] == 0.95
    merged = nm._merge_thresholds({"R3": 1.0})    # R3 is not calibratable
    assert "R3" not in merged


def test_local_hash_mirror_matches_jev_abi_law():
    """Drift catcher: the local first_break hash law must equal jev_abi's."""
    rec = {"ts": 1.5, "command": "cat x", "record_hash": "irrelevant"}
    body = {k: v for k, v in rec.items() if k != "record_hash"}
    assert nm._hash_record(rec) == hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False,
                   separators=(",", ":")).encode("utf-8")).hexdigest()
    # and against the sibling's own private helper, when present
    from jev_abi import ledger as jl
    if hasattr(jl, "_hash_record"):
        assert nm._hash_record(rec) == jl._hash_record(rec)


# -------------------------------------------------------------- ledger (2) --

def _write_ledger(path, records):
    ledger = Ledger(str(path))
    for rec in records:
        ledger.append(rec)


def test_ledger_recent_reads_the_harness_default():
    out = nm.ledger_recent(limit=3)
    assert out["exists"] is True
    assert out["source"].startswith("default decision-harness")
    assert out["limit"] == 3
    assert len(out["records"]) <= 3
    assert set(out["records"][0]) == {"ts", "round", "decision", "command",
                                      "hash"}


def test_ledger_recent_skips_corrupt_lines(tmp_path):
    good = json.dumps({"ts": 1.0, "round": 1, "decision": "allow",
                       "command": "cat x", "record_hash": "h1"})
    (tmp_path / "l.jsonl").write_text(
        good + "\nnot json at all\n[1, 2]\n" + good + "\n\n", encoding="utf-8")
    out = nm.ledger_recent(path=str(tmp_path / "l.jsonl"))
    assert out["exists"] is True
    assert out["count"] == 2
    assert len(out["records"]) == 2
    assert "corrupt lines" in out["note"]


def test_ledger_recent_limit_clamped(tmp_path):
    p = tmp_path / "l.jsonl"
    _write_ledger(p, [{"round": i, "decision": "allow", "command": "cat x"}
                      for i in range(4)])
    assert nm.ledger_recent(path=str(p), limit=0)["limit"] == 1
    assert len(nm.ledger_recent(path=str(p), limit=0)["records"]) == 1
    assert nm.ledger_recent(path=str(p), limit=10 ** 6)["limit"] == 500
    assert nm.ledger_recent(path=str(p), limit="nope")["limit"] == 20


def test_ledger_recent_missing_file_is_honest_not_an_error(tmp_path):
    out = nm.ledger_recent(path=str(tmp_path / "absent.jsonl"))
    assert out == {"records": [], "path": str(tmp_path / "absent.jsonl"),
                   "exists": False, "count": 0,
                   "note": "no ledger yet", "source": "explicit path",
                   "limit": 20, }


def test_ledger_recent_env_resolution_chain(tmp_path):
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    _write_ledger(a, [{"decision": "a"}])
    _write_ledger(b, [{"decision": "b"}])
    out = nm.ledger_recent(environ={"NUMBAT_MCP_LEDGER": str(a),
                                    "NUMBAT_LEDGER": str(b)})
    assert out["source"] == "env NUMBAT_MCP_LEDGER"
    assert out["path"] == str(a)
    out = nm.ledger_recent(environ={"NUMBAT_LEDGER": str(b)})
    assert out["source"] == "env NUMBAT_LEDGER"
    assert out["path"] == str(b)
    # an explicit path beats every env var
    out = nm.ledger_recent(path=str(a), environ={"NUMBAT_MCP_LEDGER": str(b)})
    assert out["source"] == "explicit path"
    assert out["path"] == str(a)


def test_ledger_recent_seam_injection():
    fake = FakeSeam(ledger_tail={"records": [{"decision": "x"}], "count": 1,
                                 "exists": True, "note": ""})
    out = nm.ledger_recent(path="C:/x/l.jsonl", limit=7, seam=fake)
    assert out["records"] == [{"decision": "x"}]
    assert out["limit"] == 7
    assert fake.calls == [("ledger_tail", str(Path("C:/x/l.jsonl")), 7)]


def test_ledger_recent_degrades_honestly_when_seam_unavailable(tmp_path,
                                                               monkeypatch):
    out = nm.ledger_recent(path=str(tmp_path / "x.jsonl"),
                           seam=FakeSeam(ledger_tail=OSError("disk gone")))
    assert "OSError" in out["error"]

    def no_seam():
        raise ImportError("no seam")
    monkeypatch.setattr(nm, "_seam", no_seam)
    out = nm.ledger_recent(path=str(tmp_path / "x.jsonl"))
    assert "ImportError" in out["error"]


# ------------------------------------------------------- ledger verify (3) --

def test_ledger_verify_clean_chain(tmp_path):
    p = tmp_path / "l.jsonl"
    _write_ledger(p, [{"command": "cat x", "decision": "allow"},
                      {"command": "ls", "decision": "allow"}])
    out = nm.ledger_verify(path=str(p))
    assert out["ok"] is True
    assert out["records"] == 2
    assert out["first_break"] is None
    assert out["exists"] is True


def test_ledger_verify_tampered_value_breaks_at_the_right_line(tmp_path):
    p = tmp_path / "l.jsonl"
    _write_ledger(p, [{"command": "cat x"}, {"command": "ls"},
                      {"command": "pwd"}])
    lines = p.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[1])
    rec["command"] = "rm -rf /"          # value rewritten, hash left behind
    lines[1] = json.dumps(rec, sort_keys=True, separators=(",", ":"))
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = nm.ledger_verify(path=str(p))
    assert out["ok"] is False
    assert out["first_break"] == 2
    assert out["records"] == 2
    # the sibling's own verify() agrees (both mechanisms, one verdict)
    assert Ledger(str(p)).verify() is False


def test_ledger_verify_corrupt_and_non_object_lines(tmp_path):
    p = tmp_path / "l.jsonl"
    _write_ledger(p, [{"command": "cat x"}])
    p.write_text("\n\ngarbage\n[1, 2]\n"
                 + p.read_text(encoding="utf-8"), encoding="utf-8")
    out = nm.ledger_verify(path=str(p))
    assert out["ok"] is False
    assert out["first_break"] == 3      # 1-based FILE line, blanks skipped
    assert out["records"] == 1          # the appended good record


def test_ledger_verify_missing_ledger_is_trivially_intact(tmp_path):
    out = nm.ledger_verify(path=str(tmp_path / "absent.jsonl"))
    assert out == {"ok": True, "records": 0, "first_break": None,
                   "path": str(tmp_path / "absent.jsonl"), "exists": False,
                   "source": "explicit path",
                   "note": out["note"]}
    assert "trivially intact" in out["note"]


def test_ledger_verify_requires_both_mechanisms_to_agree(tmp_path):
    p = tmp_path / "l.jsonl"
    _write_ledger(p, [{"command": "cat x"}])
    lies = type("LyingLedgerModule", (), {})()
    lies.Ledger = lambda _path: type("L", (), {"verify": lambda self: True})()
    out = nm.ledger_verify(path=str(p), ledger_mod=lies)
    assert out["ok"] is True
    # the module says fine, but the walk finds a break -> ok stays False
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"command": "x", "record_hash": "nope"}\n', encoding="utf-8")
    out = nm.ledger_verify(path=str(bad), ledger_mod=lies)
    assert out["ok"] is False
    assert out["first_break"] == 1


def test_ledger_verify_degrades_honestly(tmp_path):
    p = tmp_path / "l.jsonl"
    _write_ledger(p, [{"command": "cat x"}])

    class Exploding:
        @staticmethod
        def Ledger(_p):
            raise RuntimeError("ledger module is broken")

    out = nm.ledger_verify(path=str(p), ledger_mod=Exploding)
    assert "RuntimeError" in out["error"]


# ------------------------------------------------------------- forecast (4) --

def _write_forecast_ledger(path, with_outcome=True):
    records = [{"record": "forecast", "forecast_id": "f1",
                "controller": "jev_typed", "seed": 0,
                "created_ts": 1.0,
                "prediction": {"makespan": 170.0, "completed": 100.0},
                "confidence": 1.0}]
    if with_outcome:
        records.append({"record": "outcome", "forecast_id": "f1",
                        "outcome": {"makespan": 170.0, "completed": 100.0}})
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")


def test_forecast_scored_history_over_a_tmp_ledger(tmp_path):
    p = tmp_path / "f.jsonl"
    _write_forecast_ledger(p, with_outcome=True)
    out = nm.forecast(path=str(p))
    assert "error" not in out
    assert out["exists"] is True
    assert len(out["history"]) == 1
    assert out["history"][0]["status"] == "scored"
    assert out["pending"] == 0
    assert out["calibration"]["count"] == 1
    assert out["calibration"]["mean_mape"] == 0.0
    assert len(out["replay_digest"]) == 64
    assert out["prediction"]["metrics"]["makespan"] == 170.0
    assert out["prediction"]["kind"] == "forecast"
    assert out["source"].startswith("qa/numbat-godot/server.py")


def test_forecast_pending_when_no_outcome(tmp_path):
    p = tmp_path / "f.jsonl"
    _write_forecast_ledger(p, with_outcome=False)
    out = nm.forecast(path=str(p))
    assert out["pending"] == 1
    assert out["history"][0]["status"] == "pending"
    assert out["calibration"]["count"] == 0


def test_forecast_missing_ledger_is_empty_not_an_error(tmp_path):
    out = nm.forecast(path=str(tmp_path / "absent.jsonl"))
    assert "error" not in out
    assert out["exists"] is False
    assert out["history"] == []
    assert out["pending"] == 0
    assert out["replay_digest"]


def test_forecast_seam_injection_and_degradation():
    fake = FakeSeam(forecast={"history": [], "pending": 3})
    out = nm.forecast(path="C:/x/f.jsonl", seam=fake)
    assert out["pending"] == 3
    assert fake.calls == [("forecast_report", "C:/x/f.jsonl", "jev_typed",
                           0, 100)]
    out = nm.forecast(path="C:/x/f.jsonl",
                      seam=FakeSeam(forecast=KeyError("gym gone")))
    assert "KeyError" in out["error"]


# ---------------------------------------------------------------- fleet (5) --

def test_fleet_status_strips_make_and_reports_counts():
    out = nm.fleet_status(registry=FakeRegistry())
    assert out["organ_count"] == 2
    names = [o["name"] for o in out["organs"]]
    assert names == ["probe-a", "probe-b"]          # registration order kept
    for organ in out["organs"]:
        assert "make" not in organ
    assert out["counts"] == {"by_kind": {"sensor": 1, "actuator": 1},
                             "by_tier": {"R0": 1, "R1": 1}}
    assert list(out["tiers"]) == ["R0", "R1", "R2", "R3"]
    assert "UNREGISTRABLE" in out["tiers"]["R3"]
    assert out["tier_vocabulary"] == ["R0", "R1", "R2", "R3"]
    assert out["capacity"] == FakeRegistry.HOST_CAPACITY
    assert "read-only import" in out["source"]


def test_fleet_status_real_registry_is_the_eight_organs():
    """READ-ONLY parity pin against qa/fleet/fleet_registry.py (in-process;
    the registry is pure data at import — no probe, no network)."""
    out = nm.fleet_status()
    assert "error" not in out, out
    assert out["organ_count"] == 8
    assert [o["name"] for o in out["organs"]] == [
        "observe-rog", "d1-rog", "llama-lappy", "restart_d1_rog",
        "restart_green_chicken_rog", "cleanup_tmp_gym", "telegram-owner",
        "minion-c-lappy"]
    for organ in out["organs"]:
        assert "make" not in organ
        assert organ["risk_tier"] in ("R0", "R1", "R2")   # R3 unregistrable
        assert isinstance(organ["capacity"], dict)
    assert out["counts"]["by_kind"] == {"sensor": 1, "decider": 2,
                                        "actuator": 3, "escalation": 1,
                                        "executor": 1}
    assert out["counts"]["by_tier"] == {"R0": 4, "R1": 3, "R2": 1}


def test_fleet_status_degrades_honestly():
    class BrokenRegistry:
        def organs(self):
            raise ImportError("fleet gone")

    out = nm.fleet_status(registry=BrokenRegistry())
    assert "ImportError" in out["error"]
    assert "registry import failed" in out["note"]


# ---------------------------------------------------------- telegram (6) --

TG_FIXTURE = os.path.join(_paths.NUMBAT_GODOT, "tests",
                          "telegram_fixture.jsonl")


def test_telegram_state_over_the_committed_fixture():
    out = nm.telegram_state(path=TG_FIXTURE, now=1797309400.0)
    assert "error" not in out, out
    assert out["exists"] is True
    # the ledger is the truth, replayed from the records: chat 555000111 was
    # bound then unbound, so the CURRENT binding is the still-bound chat
    assert out["binding"] == {"chat_id": 987654321, "owner_user_id": 424242,
                              "bound_at": 1797224400, "bound_by": "console",
                              "state": "bound"}
    assert {"chat_id": 555000111, "owner_user_id": 424242,
            "bound_at": 1797310780, "bound_by": "console",
            "state": "unbound"} in out["chats"]
    # escs 1-3 are resolved; only esc 4 has no esc-resolved
    assert [e["esc_id"] for e in out["open"]] == [4]
    assert out["open"][0]["expired"] is False
    assert out["open"][0]["expires_in_s"] == 1797311040 - 1797309400
    assert out["counts"]["esc-open"] == 4
    assert out["counts"]["refused"] == 2
    assert out["source"].startswith("qa/numbat-godot/server.py")


def test_telegram_state_expiry_math_is_injected_not_wall_clock():
    out = nm.telegram_state(path=TG_FIXTURE, now=1797312000.0)
    assert out["open"][0]["expired"] is True      # past expires_at 1797311040
    assert out["now"] == 1797312000.0


def test_telegram_state_degrades_honestly():
    out = nm.telegram_state(seam=FakeSeam(telegram=RuntimeError("seam gone")))
    assert "RuntimeError" in out["error"]


# ----------------------------------------------------------- escalate (7) --

def _sha(command):
    return hashlib.sha256(command.encode("utf-8")).hexdigest()


def test_escalate_lane_not_configured_is_honest():
    out = nm.escalate("systemctl restart d1", environ={})
    assert out["filed"] is False
    assert out["error"].startswith("escalation lane not configured")
    assert "NUMBAT_TGD_SOCKET" in out["error"]
    assert "cannot approve" in out["note"]


def _fake_factory(recorder, responses):
    def factory(socket_path, tcp, token, token_file):
        link = FakeLink(responses=responses)
        recorder["link"] = link
        recorder["conn"] = {"socket_path": socket_path, "tcp": tcp,
                            "token": token, "token_file": token_file}
        return link
    return factory


def test_escalate_files_the_request_and_never_answers_it():
    rec = {}
    factory = _fake_factory(rec, [{"ok": True, "esc_id": 7, "message_id": 9}])
    cmd = "systemctl restart numbat-d1"
    out = nm.escalate(cmd, tier_hint="r2",
                      environ={"NUMBAT_TGD_SOCKET": "/run/tgd.sock",
                               "NUMBAT_TGD_TOKEN": "deadbeef01"},
                      link_factory=factory)
    assert out["filed"] is True
    assert out["esc_id"] == 7
    assert out["message_id"] == 9
    assert out["decision"] == "pending"          # never a verdict
    assert "cannot approve" in out["note"]
    assert "poll_approval" in out["note"]
    assert out["tier"] == "R2"                   # lower-case hint normalized
    assert out["command_hash"] == _sha(cmd)
    assert out["hash8"] == _sha(cmd)[:8]
    link = rec["link"]
    assert link.calls[0] == "connect"
    wire = link.calls[1]
    assert wire["method"] == "send_escalation"
    assert wire["command"] == cmd                # exact text, never touched
    assert wire["command_hash"] == _sha(cmd)
    assert wire["tier"] == "R2"
    assert wire["timeout_s"] == nm.ESCALATION_TIMEOUT_S
    assert wire["nonce"].startswith("n-")
    assert link.calls[-1] == "close"
    assert rec["conn"] == {"socket_path": "/run/tgd.sock", "tcp": None,
                           "token": "deadbeef01",
                           "token_file": "/run/tgd.sock.token"}
    assert "deadbeef01" not in json.dumps(out)   # credentials never printed


def test_escalate_nonces_do_not_repeat_within_a_link():
    link = nm.TgdLink(socket_path="s", tcp=None, token="ab", token_file=None,
                      open_socket=lambda *a: None)
    link._seed = "seed"
    assert [link.next_nonce(), link.next_nonce()] == ["seed-0", "seed-1"]


def test_escalate_refuses_without_touching_the_daemon():
    recorder = {}

    def factory(**_kw):
        raise AssertionError("no daemon contact may happen for a refusal")

    for command, tier in [("format c:", None), ("", None), ("   ", None),
                          ("x" * 1024, None), ("do_stuff --x", "R3")]:
        out = nm.escalate(command, tier_hint=tier, environ={"NUMBAT_TGD_SOCKET": "/s"},
                          link_factory=factory)
        assert out["filed"] is False, command
        assert "cannot approve" in out["note"]
    out = nm.escalate("format c:", environ={"NUMBAT_TGD_SOCKET": "/s"},
                      link_factory=factory)
    assert out["tier"] == "R3"
    assert "deterministic DENY" in out["error"]
    assert "F-1" in out["error"]
    out = nm.escalate("x" * 1024, environ={"NUMBAT_TGD_SOCKET": "/s"},
                      link_factory=factory)
    assert "1023" in out["error"] and "truncate" in out["error"]
    out = nm.escalate("do_stuff --x", tier_hint="R3",
                      environ={"NUMBAT_TGD_SOCKET": "/s"}, link_factory=factory)
    assert "not escalatable" in out["error"]


def test_escalate_daemon_refusal_and_transport_failure_fail_open():
    rec = {}
    factory = _fake_factory(rec, [{"ok": False, "error": "no bound chat"}])
    out = nm.escalate("do_stuff", environ={"NUMBAT_TGD_SOCKET": "/s"},
                      link_factory=factory)
    assert out["filed"] is False
    assert "no bound chat" in out["error"]
    assert rec["link"].closed is True
    rec = {}
    factory = _fake_factory(rec, [ConnectionError("daemon gone")])
    out = nm.escalate("do_stuff", environ={"NUMBAT_TGD_SOCKET": "/s"},
                      link_factory=factory)
    assert out["filed"] is False
    assert "ConnectionError" in out["error"]
    assert "cannot approve" in out["note"]


def test_escalate_non_hex_token_file_is_refused(tmp_path):
    tf = tmp_path / "x.sock.token"
    tf.write_text("definitely not hex\n", encoding="utf-8")
    out = nm.escalate("do_stuff",
                      environ={"NUMBAT_TGD_SOCKET": str(tmp_path / "x.sock"),
                               "NUMBAT_TGD_TOKEN_FILE": str(tf)})
    assert out["filed"] is False
    assert "not a hex token" in out["error"]


def test_escalate_token_resolution_env_wins_file_is_default():
    rec = {}
    factory = _fake_factory(rec, [{"ok": True, "esc_id": 1}])
    nm.escalate("do_stuff", environ={"NUMBAT_TGD_SOCKET": "/s",
                                     "NUMBAT_TGD_TOKEN": "abc123",
                                     "NUMBAT_TGD_TOKEN_FILE": "/custom.token"},
                link_factory=factory)
    assert rec["conn"]["token"] == "abc123"
    assert rec["conn"]["token_file"] == "/custom.token"
    rec = {}
    factory = _fake_factory(rec, [{"ok": True, "esc_id": 1}])
    nm.escalate("do_stuff", environ={"NUMBAT_TGD_SOCKET": "/s"},
                link_factory=factory)
    assert rec["conn"]["token"] is None          # env wins / absent -> None
    assert rec["conn"]["token_file"] == "/s.token"   # the daemon's own law


def test_tgd_link_auth_line_and_wire_over_a_scripted_socket():
    sock = FakeSocket([b'{"id":1,"ok":true,"auth":"ok"}\n',
                       b'{"id":2,"ok":true,"esc_id":4}\n'])
    link = nm.TgdLink(socket_path="/s", tcp=None, token="beefcafe",
                      open_socket=lambda path, tcp: sock)
    link.connect()
    resp = link.rpc({"method": "send_escalation", "command": "x",
                     "command_hash": "h", "tier": "R1", "timeout_s": 600,
                     "nonce": "seed-0"})
    assert resp == {"id": 2, "ok": True, "esc_id": 4}
    lines = [json.loads(data) for kind, data in sock.sent if kind == "line"]
    assert lines[0] == {"id": 1, "auth": "beefcafe"}   # the FIRST line
    assert lines[1]["id"] == 2
    assert lines[1]["method"] == "send_escalation"


def test_tgd_link_refused_token_and_eof():
    sock = FakeSocket([b'{"id":1,"ok":false,"error":"bad token"}\n'])
    link = nm.TgdLink(socket_path="/s", tcp=None, token="beefcafe",
                      open_socket=lambda path, tcp: sock)
    with pytest.raises(nm.DaemonRefused):
        link.connect()
    sock = FakeSocket([])     # EOF: recv returns nothing scripted -> error
    link = nm.TgdLink(socket_path="/s", tcp=None, token=None,
                      open_socket=lambda path, tcp: sock)
    link.connect()
    with pytest.raises(ConnectionError):
        link.rpc({"method": "send_escalation"})


def test_tgd_link_tcp_wins_and_af_unix_gap_is_honest():
    seen = {}

    def factory(path, tcp):
        seen.update({"path": path, "tcp": tcp})
        return FakeSocket([])

    nm.TgdLink(socket_path="/s", tcp=("192.168.0.33", 8489), token=None,
               open_socket=factory).connect()
    assert seen == {"path": "/s", "tcp": ("192.168.0.33", 8489)}
    link = nm.TgdLink(socket_path="/s", tcp=None, token=None,
                      open_socket=nm._open_socket)
    if not hasattr(nm.socket, "AF_UNIX"):
        with pytest.raises(OSError) as err:
            link.connect()
        assert "NUMBAT_TGD_TCP" in str(err.value)


def test_parse_tcp():
    assert nm._parse_tcp("") is None
    assert nm._parse_tcp(None) is None
    assert nm._parse_tcp(" 192.168.0.33:8489 ") == ("192.168.0.33", 8489)
    with pytest.raises(ValueError):
        nm._parse_tcp("no-port-here")
    with pytest.raises(ValueError):
        nm._parse_tcp("host:")


def test_scrub_removes_secrets_from_nested_strings():
    out = nm._scrub({"a": ["tok deadbeef here", {"b": "deadbeef"}],
                     "n": 5, "keep": "clean"},
                    ["deadbeef"])
    assert out == {"a": ["tok <redacted> here", {"b": "<redacted>"}],
                   "n": 5, "keep": "clean"}


def test_escalate_hash_law_matches_the_kernel():
    """tgdclient.c/main.c command_hash_of: sha256 over the exact bytes."""
    cmd = "echo hello world"
    assert nm.escalate(cmd, environ={}, link_factory=lambda **k: FakeLink([]))[
        "command_hash"] == _sha(cmd)
