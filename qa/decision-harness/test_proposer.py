"""Pure tests for the proposal contract and proposers — no browser, no network."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest

import proposer

VALID = '{"command": "ls -la", "rationale": "list dir", "expected_effect": "names appear", "risk_hint": "low", "finish": false}'


def test_parse_valid_json():
    out = proposer.parse_proposal(VALID)
    assert out["command"] == "ls -la"
    assert out["finish"] is False
    assert out["risk_hint"] == "low"


def test_parse_fenced_json():
    fenced = "```json\n" + VALID + "\n```"
    out = proposer.parse_proposal(fenced)
    assert out["command"] == "ls -la"


def test_parse_smart_quotes():
    curly = VALID.replace('"', "”")  # web LLMs emit curly quotes instead of "
    with pytest.raises(json.JSONDecodeError):  # provably invalid before repair
        json.loads(curly)
    out = proposer.parse_proposal(curly)
    assert out["command"] == "ls -la"


def test_parse_unknown_key_rejected():
    raw = '{"command": "ls", "finish": false, "bypass_gate": true}'
    with pytest.raises(proposer.ProposalError) as exc:
        proposer.parse_proposal(raw)
    assert "bypass_gate" in str(exc.value)


def test_parse_missing_required_keys_rejected():
    with pytest.raises(proposer.ProposalError):
        proposer.parse_proposal('{"rationale": "no command or finish"}')


def test_parse_finish_without_summary_rejected():
    raw = '{"command": "ls", "finish": true, "summary": ""}'
    with pytest.raises(proposer.ProposalError):
        proposer.parse_proposal(raw)


def test_parse_rationale_too_long_rejected():
    raw = '{"command": "ls", "rationale": "%s", "finish": false}' % ("x" * 201)
    with pytest.raises(proposer.ProposalError):
        proposer.parse_proposal(raw)


def test_parse_risk_hint_invalid_rejected():
    raw = '{"command": "ls", "risk_hint": "extreme", "finish": false}'
    with pytest.raises(proposer.ProposalError):
        proposer.parse_proposal(raw)


def test_web_proposer_retries_once_then_succeeds():
    calls = []

    def fake_ask(prompt, timeout=300, site_name="gpt"):
        calls.append((prompt, timeout, site_name))
        if len(calls) == 1:
            return "garbage with no braces at all"
        return '{"command": "echo hi", "finish": false}'

    p = proposer.WebProposer(site="claude", ask=fake_ask)
    out = p.propose("list the files", ["total 4"], 2, 30)
    assert out["command"] == "echo hi"
    assert len(calls) == 2
    assert calls[0][1] == 300 and calls[0][2] == "claude"
    # Retry resends the original full prompt with the error appended.
    assert "invalid" in calls[1][0]
    assert "list the files" in calls[1][0]  # goal context carried on retry


def test_web_proposer_raises_after_second_failure():
    def fake_ask(prompt, timeout=300, site_name="gpt"):
        return "still no json"

    p = proposer.WebProposer(site="gpt", ask=fake_ask)
    with pytest.raises(proposer.ProposalError):
        p.propose("goal", [], 1, 30)


def test_prompt_contains_goal_round_and_observations():
    prompt = proposer.build_prompt(
        "count the files", ["old output text", "newer output text"], 2, 30
    )
    assert "count the files" in prompt
    assert "round 2 of 30" in prompt
    assert "old output text" in prompt
    assert "newer output text" in prompt
    assert '"command"' in prompt  # contract shape shown


def test_prompt_truncates_and_orders_observations():
    long_obs = "Z" * 900
    prompt = proposer.build_prompt("goal", ["A old", long_obs, "B mid", "C new"], 1, 30)
    assert "Z" * 400 in prompt       # exactly 400 chars kept
    assert "Z" * 401 not in prompt   # nothing beyond 400 survived
    # only the last three kept: A old dropped, order oldest -> newest
    assert "A old" not in prompt
    assert "B mid" in prompt and "C new" in prompt
    assert prompt.index("B mid") < prompt.index("C new")


def test_human_proposer_reads_line(monkeypatch, capsys):
    monkeypatch.setattr(
        "builtins.input", lambda *a: '{"command": "pwd", "finish": false}'
    )
    p = proposer.HumanProposer()
    out = p.propose("show directory", [], 1, 30)
    assert out["command"] == "pwd"
    assert "show directory" in capsys.readouterr().out
