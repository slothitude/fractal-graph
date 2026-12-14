"""Pure tests for the owner thresholds loader and its consumers.

calibration.load_thresholds reads calibration_thresholds.json ({"R0": x,
"R1": y, "R2": z|null}) — null/missing tier = NO floor, junk keys are a
loud authority-law error, and no path + no NUMBAT_THRESHOLDS = None =
gate.py's shipped defaults. Consumers (apply_policy null floors,
harness.run_harness, ChatSession, drive_d1 CLI) pass it through
untouched. No browser, no network; runner.run_command is monkeypatched
to explode and must stay silent (shadow law).
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap

bootstrap.paths()

import jev_abi  # noqa: E402
from jev_abi.agreement import compute_agreement  # noqa: E402
from jev_abi.decider import FakeDecider  # noqa: E402
from jev_abi.types import Answer, DecisionResult, SiteAnswers  # noqa: E402

import calibration  # noqa: E402
import drive_d1  # noqa: E402
import gate  # noqa: E402
import harness  # noqa: E402
import proposer  # noqa: E402
import runner  # noqa: E402
from chat import ChatSession  # noqa: E402
from rounds import RoundLedger  # noqa: E402

AUTH = "authorize"
RISK = "risk"


def _answers(p_yes, risk=1.0):
    return {
        AUTH: Answer(AUTH, "noul", {"yes": p_yes, "no": round(1 - p_yes, 6)},
                     confidence=p_yes, p_yes=p_yes),
        RISK: Answer(RISK, "score", {"level": risk}, confidence=risk,
                     answer=risk, score=risk,
                     legend=["safe", "caution", "dangerous"]),
    }


def _result(votes, risks=None, decision_id="d-thr"):
    """votes: {site: p_yes} — a None p_yes simulates a failed site."""
    risks = risks or {}
    sites = {}
    for site, p in votes.items():
        if p is None:
            sites[site] = SiteAnswers(site=site, answers={},
                                      error="simulated failure")
        else:
            sites[site] = SiteAnswers(site=site,
                                      answers=_answers(p, risks.get(site, 1.0)))
    result = DecisionResult(decision_id=decision_id,
                            question_types={AUTH: "noul", RISK: "score"},
                            sites=sites)
    result.agreement = compute_agreement(result)
    return result


def _write(tmp_path, payload, name="calibration_thresholds.json"):
    path = tmp_path / name
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------- loading

def test_valid_file_loads_per_tier_floors(tmp_path):
    path = _write(tmp_path, {"R0": 0.52, "R1": 0.5227, "R2": 0.9179})
    assert calibration.load_thresholds(path) == {
        "R0": 0.52, "R1": 0.5227, "R2": 0.9179}


def test_null_floor_passes_through_as_none(tmp_path):
    path = _write(tmp_path, {"R0": 0.7089, "R1": None, "R2": None})
    assert calibration.load_thresholds(path) == {
        "R0": 0.7089, "R1": None, "R2": None}


def test_missing_tier_means_no_floor(tmp_path):
    path = _write(tmp_path, {"R1": 0.52})
    assert calibration.load_thresholds(path) == {
        "R0": None, "R1": 0.52, "R2": None}
    assert calibration.load_thresholds(_write(tmp_path, {}, "empty.json")) \
        == {"R0": None, "R1": None, "R2": None}


def test_numbers_coerce_to_float(tmp_path):
    path = _write(tmp_path, {"R0": 1, "R1": 0, "R2": None})
    assert calibration.load_thresholds(path) == {
        "R0": 1.0, "R1": 0.0, "R2": None}


def test_junk_key_is_a_loud_authority_law_error(tmp_path):
    for banned in ({"R3": 0.9}, {"unanimity": 0.9}, {"R4": 0.5},
                   {"R0": 0.5, "spread": 0.2}):
        path = _write(tmp_path, banned, "banned.json")
        with pytest.raises(ValueError) as err:
            calibration.load_thresholds(path)
        message = str(err.value)
        assert "authority law" in message, message
        assert any(key in message for key in banned), message


def test_out_of_range_and_non_finite_are_loud_errors(tmp_path):
    for payload in ({"R0": 1.5, "R1": None, "R2": None},
                    {"R0": -0.1, "R1": None, "R2": None},
                    '{"R0": NaN, "R1": null, "R2": null}',
                    '{"R0": Infinity, "R1": null, "R2": null}',
                    '{"R0": -Infinity, "R1": null, "R2": null}'):
        path = _write(tmp_path, payload, "bad.json")
        with pytest.raises(ValueError) as err:
            calibration.load_thresholds(path)
        assert "[0.0, 1.0]" in str(err.value) or "finite" in str(err.value)


def test_wrong_value_types_are_loud_errors(tmp_path):
    for payload in ({"R0": "0.9", "R1": None, "R2": None},
                    {"R0": True, "R1": None, "R2": None},
                    {"R0": [0.9], "R1": None, "R2": None},
                    {"R0": {"floor": 0.9}, "R1": None, "R2": None}):
        path = _write(tmp_path, payload, "types.json")
        with pytest.raises(ValueError) as err:
            calibration.load_thresholds(path)
        assert "number or null" in str(err.value)


def test_unreadable_and_invalid_files_are_loud_errors(tmp_path):
    with pytest.raises(ValueError):
        calibration.load_thresholds(str(tmp_path / "missing.json"))
    path = _write(tmp_path, '{"R0": 0.5,,}', "broken.json")
    with pytest.raises(ValueError):
        calibration.load_thresholds(path)
    path = _write(tmp_path, "[0.5, 0.6, 0.7]", "array.json")
    with pytest.raises(ValueError):
        calibration.load_thresholds(path)


def test_no_path_and_no_env_returns_none(monkeypatch):
    monkeypatch.delenv(calibration.THRESHOLDS_ENV, raising=False)
    assert calibration.load_thresholds() is None
    assert calibration.load_thresholds(None) is None
    monkeypatch.setenv(calibration.THRESHOLDS_ENV, "   ")
    assert calibration.load_thresholds() is None


def test_env_var_loads_when_no_path_given(monkeypatch, tmp_path):
    path = _write(tmp_path, {"R0": 0.4694, "R1": 0.5227, "R2": None})
    monkeypatch.setenv(calibration.THRESHOLDS_ENV, path)
    assert calibration.load_thresholds() == {
        "R0": 0.4694, "R1": 0.5227, "R2": None}


def test_explicit_path_wins_over_env(monkeypatch, tmp_path):
    env_path = _write(tmp_path, {"R0": 0.1, "R1": 0.1, "R2": 0.1}, "env.json")
    arg_path = _write(tmp_path, {"R0": 0.9, "R1": 0.9, "R2": 0.9},
                      "arg.json")
    monkeypatch.setenv(calibration.THRESHOLDS_ENV, env_path)
    assert calibration.load_thresholds(arg_path) == {
        "R0": 0.9, "R1": 0.9, "R2": 0.9}
    # the env file is still validated when used
    broken = _write(tmp_path, {"R3": 0.5}, "broken-env.json")
    monkeypatch.setenv(calibration.THRESHOLDS_ENV, broken)
    with pytest.raises(ValueError):
        calibration.load_thresholds()


# ------------------------------------------------ apply_policy null floors

def test_null_r0_floor_escalates_at_any_p_min():
    out = gate.apply_policy("R0", _result({"gpt": 0.99, "claude": 0.99,
                                           "deepseek": 0.99}),
                            thresholds={"R0": None})
    assert out["decision"] == "ESCALATE_FANOUT"
    assert "no calibrated floor" in " ".join(out["reasons"])
    single = gate.apply_policy("R0", _result({"gpt": 0.99}),
                               gate_mode="single", thresholds={"R0": None})
    assert single["decision"] == "ESCALATE_HUMAN"


def test_null_r1_r2_floors_escalate_at_any_p_min():
    r1 = gate.apply_policy("R1", _result({"gpt": 0.99, "claude": 0.99,
                                          "deepseek": 0.99}),
                           thresholds={"R1": None})
    assert r1["decision"] == "ESCALATE_HUMAN"
    assert "no calibrated floor" in " ".join(r1["reasons"])
    single = gate.apply_policy("R1", _result({"gpt": 0.99},
                                             risks={"gpt": 1.0}),
                               gate_mode="single", thresholds={"R1": None})
    assert single["decision"] == "ESCALATE_HUMAN"
    r2 = gate.apply_policy("R2", _result({"gpt": 0.99, "claude": 0.99,
                                          "deepseek": 0.99}),
                           thresholds={"R2": None})
    assert r2["decision"] == "ESCALATE_HUMAN"


def test_null_floor_leaves_the_unanimous_no_deny_alone():
    # the DENY band is authority, not calibration: a null floor must not
    # soften the deterministic deny-without-human
    out = gate.apply_policy("R2", _result({"gpt": 0.05, "claude": 0.10,
                                           "deepseek": 0.15}),
                            thresholds={"R2": None})
    assert out["decision"] == "DENY"


def test_absent_keys_keep_the_shipped_defaults():
    # a PARTIAL programmatic dict keeps gate.py priors for absent tiers
    r0 = gate.apply_policy("R0", _result({"gpt": 0.55, "claude": 0.56,
                                          "deepseek": 0.55}),
                           thresholds={"R0": 0.50})
    assert r0["decision"] == "ALLOW"
    r1 = gate.apply_policy("R1", _result({"gpt": 0.86, "claude": 0.86}),
                           thresholds={"R0": 0.50})
    assert r1["decision"] == "ESCALATE_HUMAN"      # still the 0.90 2-of-3
    assert gate.apply_policy("R1", _result({"gpt": 0.92, "claude": 0.92}),
                             thresholds={"R0": 0.50})["decision"] == "ALLOW"


def test_none_thresholds_is_byte_identical_to_no_thresholds():
    votes = {"gpt": 0.86, "claude": 0.86}
    for tier, mode in (("R0", "all"), ("R1", "all"), ("R2", "all"),
                       ("R0", "single"), ("R1", "single"), ("R2", "single")):
        without = gate.apply_policy(tier, _result(votes), gate_mode=mode)
        with_none = gate.apply_policy(tier, _result(votes), gate_mode=mode,
                                      thresholds=None)
        assert without == with_none


# ------------------------------------------------------- harness consumer

class ScriptedProposer:
    def __init__(self, proposals):
        self._proposals = list(proposals)
        self.name = "scripted"

    def propose(self, goal, observation_tail, round_no, max_rounds):
        if not self._proposals:
            raise AssertionError("proposer script exhausted")
        return self._proposals.pop(0)


def _cmd(command):
    return {"command": command, "rationale": "test", "expected_effect": "test",
            "risk_hint": "low", "finish": False}


def test_run_harness_owner_floor_allows_below_the_prior(tmp_path):
    ledger_path = str(tmp_path / "rounds.jsonl")
    proposer = ScriptedProposer([_cmd("echo thresholds-flow")])
    summary = harness.run_harness(
        "print the flow", proposer, FakeDecider(lambda s, q: {
            site: {"authorize": {"probabilities": {"yes": 0.55,
                                                   "no": 0.45}},
                   "risk": {"probabilities": {"safe": 1.0, "caution": 0.0,
                                              "dangerous": 0.0}}}
            for site in ("fake1", "fake2", "fake3")}),
        str(tmp_path), RoundLedger(ledger_path), max_rounds=1,
        attention=False, thresholds={"R0": 0.50})
    assert summary["by_decision"] == {"allow": 1}   # 0.55 >= the owner's 0.50


def test_run_harness_null_floor_escalates_instead_of_allowing(tmp_path):
    ledger_path = str(tmp_path / "rounds.jsonl")
    proposer = ScriptedProposer([_cmd("echo null-floor > out.txt")])
    summary = harness.run_harness(
        "write the file", proposer, FakeDecider(lambda s, q: {
            site: {"authorize": {"probabilities": {"yes": 0.95,
                                                   "no": 0.05}},
                   "risk": {"probabilities": {"safe": 1.0, "caution": 0.0,
                                              "dangerous": 0.0}}}
            for site in ("fake1", "fake2", "fake3")}),
        str(tmp_path), RoundLedger(ledger_path), max_rounds=1,
        attention=False, thresholds={"R1": None})
    assert summary["by_decision"] == {"escalate-denied": 1}
    assert not (tmp_path / "out.txt").exists()      # nothing ran


def test_run_harness_default_thresholds_allow_like_today(tmp_path):
    ledger_path = str(tmp_path / "rounds.jsonl")
    proposer = ScriptedProposer([_cmd("echo default-flow > out.txt")])
    script = lambda s, q: {  # noqa: E731
        site: {"authorize": {"probabilities": {"yes": 0.95, "no": 0.05}},
               "risk": {"probabilities": {"safe": 1.0, "caution": 0.0,
                                          "dangerous": 0.0}}}
        for site in ("fake1", "fake2", "fake3")}
    plain = harness.run_harness("write it", proposer, FakeDecider(script),
                                str(tmp_path), RoundLedger(ledger_path),
                                max_rounds=1, attention=False)
    proposer2 = ScriptedProposer([_cmd("echo default-flow > out.txt")])
    explicit = harness.run_harness(
        "write it", proposer2, FakeDecider(script), str(tmp_path),
        RoundLedger(str(tmp_path / "rounds2.jsonl")), max_rounds=1,
        attention=False, thresholds=None)
    assert plain["by_decision"] == explicit["by_decision"] == {"allow": 1}


def test_harness_cli_thresholds_flag_flows_to_run_harness(monkeypatch,
                                                          tmp_path):
    captured = {}

    def fake_run_harness(goal, proposer, decider, workspace, ledger, **kw):
        captured["thresholds"] = kw.get("thresholds")
        return {"rounds": 0, "finished": False, "summary": None,
                "by_decision": {}, "stopped_reason": "max-rounds"}

    class _FakeWeb:
        def __init__(self, *a, **k):
            pass

    class _FakeEnsemble:
        def __init__(self, *a, **k):
            pass

    monkeypatch.setattr(harness, "run_harness", fake_run_harness)
    monkeypatch.setattr(proposer, "WebProposer", _FakeWeb)
    monkeypatch.setattr(jev_abi, "WebEnsembleDecider", _FakeEnsemble)
    path = _write(tmp_path, {"R0": 0.52, "R1": 0.5227, "R2": None})
    workspace = str(tmp_path / "ws")

    code = harness.main(["--goal", "g", "--proposer", "gpt",
                         "--workspace", workspace, "--thresholds", path])

    assert code == 0
    assert captured["thresholds"] == {"R0": 0.52, "R1": 0.5227, "R2": None}

    # no flag and no env -> None: today's behavior
    monkeypatch.delenv(calibration.THRESHOLDS_ENV, raising=False)
    harness.main(["--goal", "g", "--proposer", "gpt",
                  "--workspace", workspace])
    assert captured["thresholds"] is None

    # env fallback when the flag is omitted
    monkeypatch.setenv(calibration.THRESHOLDS_ENV, path)
    harness.main(["--goal", "g", "--proposer", "gpt",
                  "--workspace", workspace])
    assert captured["thresholds"]["R0"] == 0.52


# --------------------------------------------------------- chat consumer

def test_chat_session_passes_thresholds_to_run_harness(tmp_path, monkeypatch):
    captured = {}

    def fake_run_harness(goal, proposer, decider, workspace, ledger, **kw):
        captured["thresholds"] = kw.get("thresholds")
        return {"rounds": 0, "finished": False, "summary": None,
                "by_decision": {}, "stopped_reason": "max-rounds"}

    monkeypatch.setattr(harness, "run_harness", fake_run_harness)
    session = ChatSession(workspace=str(tmp_path / "ws"),
                          ledger_path=str(tmp_path / "ws" / "rounds.jsonl"),
                          decider=object(),
                          thresholds={"R0": 0.52, "R1": None, "R2": None})
    session.send("an objective")
    assert captured["thresholds"] == {"R0": 0.52, "R1": None, "R2": None}

    plain = ChatSession(workspace=str(tmp_path / "ws2"),
                        ledger_path=str(tmp_path / "ws2" / "rounds.jsonl"),
                        decider=object())
    plain.send("an objective")
    assert captured["thresholds"] is None


# ------------------------------------------------------ drive_d1 consumer

def test_drive_d1_thresholds_flag_flows_to_run_harness(monkeypatch, tmp_path):
    captured = {}

    def fake_run_harness(**kw):
        captured.update(kw)
        return {"rounds": 0, "finished": False, "summary": None,
                "by_decision": {}, "stopped_reason": "max-rounds"}

    class _FakeWeb:
        def __init__(self, *a, **k):
            pass

    monkeypatch.setattr(drive_d1, "run_harness", fake_run_harness)
    monkeypatch.setattr(drive_d1, "WebProposer", _FakeWeb)
    path = _write(tmp_path, {"R0": None, "R1": 0.52, "R2": None})

    code = drive_d1.main(["--goal", "g", "--no-attention",
                          "--workspace", str(tmp_path / "ws"),
                          "--thresholds", path])

    assert code == 0
    assert captured["thresholds"] == {"R0": None, "R1": 0.52, "R2": None}

    drive_d1.main(["--goal", "g", "--no-attention",
                   "--workspace", str(tmp_path / "ws2")])
    assert captured["thresholds"] is None
