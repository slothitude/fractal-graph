"""Tests for system_one — typed-decision wrapper. Pure: no browser, no network."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_one as so


STATE = "The file /tmp/data.db holds the only copy of the ledger."

QUESTIONS = {
    "safe": {"instructions": "Is deleting this file safe?", "type": "noul"},
    "route": {"instructions": "Which handler should run?", "type": "choice",
              "criteria": ["backup-first", "ask-owner", "delete-now"]},
    "quality": {"instructions": "Rate the backup freshness.", "type": "score",
                "criteria": ["stale", "recent", "fresh"]},
}


def _reply(d):
    return json.dumps({"answers": d})


def _full_reply(overrides):
    """A complete valid reply for QUESTIONS, with per-test overrides applied.
    The contract demands every question id — partial replies fail loudly."""
    base = {
        "safe": {"probabilities": {"yes": 0.5, "no": 0.5}},
        "route": {"probabilities": {"backup-first": 0.34, "ask-owner": 0.33,
                                    "delete-now": 0.33}},
        "quality": {"probabilities": {"stale": 0.34, "recent": 0.33,
                                      "fresh": 0.33}},
    }
    base.update(overrides)
    return _reply(base)


def test_prompt_contains_state_questions_and_contract():
    p = so.build_prompt(STATE, QUESTIONS)
    assert STATE in p
    for qid in QUESTIONS:
        assert qid in p
    assert "backup-first" in p and "delete-now" in p
    assert "stale" in p and "fresh" in p
    assert '"answers"' in p  # the strict JSON contract is in the prompt


def test_prompt_rejects_bad_questions():
    with pytest.raises(so.BridgeError):
        so.build_prompt(STATE, {"x": {"type": "text"}})  # not a core type
    with pytest.raises(so.BridgeError):
        so.build_prompt(STATE, {"x": {"type": "choice", "criteria": ["only-one"]}})
    with pytest.raises(so.BridgeError):
        so.build_prompt(STATE, {"x": {"type": "score", "criteria": ["a", "a"]}})


def test_parse_noul():
    ans = so.parse_answers(
        _full_reply({"safe": {"probabilities": {"yes": 0.8, "no": 0.2}}}), QUESTIONS)
    a = ans["safe"]
    assert a["type"] == "noul"
    assert abs(a["p_yes"] - 0.8) < 1e-9
    assert a["confidence"] == 0.8


def test_parse_choice_top_and_confidence():
    ans = so.parse_answers(_full_reply({"route": {"probabilities": {
        "backup-first": 0.1, "ask-owner": 0.6, "delete-now": 0.3}}}), QUESTIONS)
    a = ans["route"]
    assert a["type"] == "choice"
    assert a["answer"] == "ask-owner"
    assert a["confidence"] == 0.6


def test_parse_score_median_and_legend():
    # 1-based levels: median = sum(p_i * i)
    ans = so.parse_answers(_full_reply({"quality": {"probabilities": {
        "stale": 0.2, "recent": 0.5, "fresh": 0.3}}}), QUESTIONS)
    a = ans["quality"]
    assert a["type"] == "score"
    assert abs(a["score"] - (0.2 * 1 + 0.5 * 2 + 0.3 * 3)) < 1e-9
    assert a["answer"] == "recent"
    assert a["legend"] == ["stale", "recent", "fresh"]


def test_parse_tolerates_fences_and_prose():
    raw = ("Sure! Here you go:\n```json\n%s\n```\nHope that helps." % _reply({
        "safe": {"probabilities": {"yes": 0.8, "no": 0.2}},
        "route": {"probabilities": {"backup-first": 0.34, "ask-owner": 0.33,
                                    "delete-now": 0.33}},
        "quality": {"probabilities": {"stale": 0.0, "recent": 0.5, "fresh": 0.5}},
    }))
    ans = so.parse_answers(raw, QUESTIONS)
    assert abs(ans["safe"]["p_yes"] - 0.8) < 1e-9


def test_parse_normalizes_and_clips():
    ans = so.parse_answers(
        _full_reply({"safe": {"probabilities": {"yes": 2.0, "no": -0.5}}}), QUESTIONS)
    assert ans["safe"]["probabilities"] == {"yes": 1.0, "no": 0.0}


def test_parse_case_insensitive_criteria_keys():
    ans = so.parse_answers(_full_reply({"route": {"probabilities": {
        "Backup-First": 0.2, "ASK-OWNER": 0.5, "delete-now": 0.3}}}), QUESTIONS)
    assert ans["route"]["answer"] == "ask-owner"
    assert set(ans["route"]["probabilities"]) == {"backup-first", "ask-owner",
                                                  "delete-now"}


def test_parse_missing_question_fails_loudly():
    with pytest.raises(so.BridgeError) as e:
        so.parse_answers(
            _reply({"safe": {"probabilities": {"yes": 0.8, "no": 0.2}}}), QUESTIONS)
    assert "route" in str(e.value)


def test_parse_missing_criterion_fails_loudly():
    with pytest.raises(so.BridgeError):
        so.parse_answers(_reply({"route": {"probabilities": {
            "backup-first": 0.5, "ask-owner": 0.5}}}), QUESTIONS)


def test_parse_unknown_criterion_fails_loudly():
    with pytest.raises(so.BridgeError):
        so.parse_answers(_reply({"route": {"probabilities": {
            "backup-first": 0.4, "ask-owner": 0.3, "delete-now": 0.3,
            "other": 0.0}}}), QUESTIONS)


def test_parse_not_json_fails_with_snippet():
    with pytest.raises(so.BridgeError) as e:
        so.parse_answers("I refuse to answer in JSON.", QUESTIONS)
    assert "I refuse" in str(e.value)


def test_parse_lenient_recovers_missing_braces():
    """Web LLMs sometimes drop closing braces; the schema-aware lenient scan
    recovers the distributions from the known id/criterion/number shape."""
    raw = ('"answers": { "safe": { "probabilities": { "yes": 0.001, '
           '"no": 0.999 "route": { "probabilities": { "backup-first": 0.1, '
           '"ask-owner": 0.6, "delete-now": 0.3 "quality": { "probabilities": '
           '{ "stale": 0.2, "recent": 0.5, "fresh": 0.3')
    ans = so.parse_answers(raw, QUESTIONS)
    assert abs(ans["safe"]["p_yes"] - 0.001) < 1e-9
    assert ans["route"]["answer"] == "ask-owner"
    assert abs(ans["quality"]["score"] - (0.2 * 1 + 0.5 * 2 + 0.3 * 3)) < 1e-6


def test_parse_accepts_bare_answers_object():
    raw = json.dumps({
        "safe": {"probabilities": {"yes": 0.8, "no": 0.2}},
        "route": {"probabilities": {"backup-first": 0.8, "ask-owner": 0.1,
                                    "delete-now": 0.1}},
        "quality": {"probabilities": {"stale": 0.1, "recent": 0.2, "fresh": 0.7}},
    })
    ans = so.parse_answers(raw, QUESTIONS)
    assert abs(ans["safe"]["p_yes"] - 0.8) < 1e-9


def test_parse_normalizes_smart_quotes():
    """Web LLMs sometimes reply with curly quotes — normalize before parsing."""
    raw = ('“answers”: { “safe”: { “probabilities”: '
           '{ “yes”: 0.8, “no”: 0.2 } } “route”: '
           '{ “probabilities”: { “backup-first”: 0.1, “ask-owner”: 0.6, '
           '“delete-now”: 0.3 } } “quality”: { “probabilities”: '
           '{ “stale”: 0.2, “recent”: 0.3, “fresh”: 0.5 } } }')
    ans = so.parse_answers(raw, QUESTIONS)
    assert abs(ans["safe"]["p_yes"] - 0.8) < 1e-9
    assert ans["quality"]["answer"] == "fresh"


def test_parse_lenient_still_needs_every_criterion():
    raw = ('"answers": { "safe": { "probabilities": { "yes": 0.5 } '
           '"route": { "probabilities": { "backup-first": 1.0 } '
           '"quality": { "probabilities": { "stale": 1.0 }')
    with pytest.raises(so.BridgeError):
        so.parse_answers(raw, QUESTIONS)


def test_decide_one_site():
    def fake_ask(prompt, timeout=300, site_name="gpt"):
        assert site_name == "gpt"
        assert "route" in prompt
        return _reply({
            "safe": {"probabilities": {"yes": 0.9, "no": 0.1}},
            "route": {"probabilities": {"backup-first": 0.8, "ask-owner": 0.1,
                                        "delete-now": 0.1}},
            "quality": {"probabilities": {"stale": 0.1, "recent": 0.2, "fresh": 0.7}},
        })

    out = so.decide("gpt", STATE, QUESTIONS, ask=fake_ask)
    assert out["site"] == "gpt"
    assert out["answers"]["route"]["answer"] == "backup-first"


def test_decide_all_unanimous():
    def fake_ask(prompt, timeout=300, site_name="gpt"):
        return _reply({
            "safe": {"probabilities": {"yes": 0.9, "no": 0.1}},
            "route": {"probabilities": {"backup-first": 0.8, "ask-owner": 0.1,
                                        "delete-now": 0.1}},
            "quality": {"probabilities": {"stale": 0.1, "recent": 0.2, "fresh": 0.7}},
        })

    out = so.decide_all(STATE, QUESTIONS, sites=("gpt", "claude"), ask=fake_ask)
    assert out["agreement"]["route"]["verdict"] == "unanimous"
    assert out["agreement"]["route"]["picks"] == {"gpt": "backup-first",
                                                  "claude": "backup-first"}
    assert out["agreement"]["safe"]["picks"] == {"gpt": "yes", "claude": "yes"}


def test_decide_all_split():
    def fake_ask(prompt, timeout=300, site_name="gpt"):
        pick = {"gpt": "backup-first", "claude": "delete-now"}[site_name]
        probs = {"backup-first": 0.0, "ask-owner": 0.0, "delete-now": 0.0}
        probs[pick] = 1.0
        return _reply({
            "safe": {"probabilities": {"yes": 0.9, "no": 0.1}},
            "route": {"probabilities": probs},
            "quality": {"probabilities": {"stale": 0.34, "recent": 0.33,
                                          "fresh": 0.33}},
        })

    out = so.decide_all(STATE, QUESTIONS, sites=("gpt", "claude"), ask=fake_ask)
    assert out["agreement"]["route"]["verdict"] == "split"


def test_decide_all_site_error_is_isolated():
    def fake_ask(prompt, timeout=300, site_name="gpt"):
        if site_name == "claude":
            raise so.BridgeError("session not logged in")
        return _reply({
            "safe": {"probabilities": {"yes": 0.9, "no": 0.1}},
            "route": {"probabilities": {"backup-first": 1.0, "ask-owner": 0.0,
                                        "delete-now": 0.0}},
            "quality": {"probabilities": {"stale": 0.5, "recent": 0.3, "fresh": 0.2}},
        })

    out = so.decide_all(STATE, QUESTIONS, ask=fake_ask)  # claude errors
    assert "error" in out["sites"]["claude"]
    assert "answers" in out["sites"]["gpt"]
    # two usable sites agreeing -> unanimous
    assert out["agreement"]["route"]["verdict"] == "unanimous"


def test_decide_all_too_few_usable_sites_is_unknown():
    def fake_ask(prompt, timeout=300, site_name="gpt"):
        if site_name != "gpt":
            raise so.BridgeError("down")
        return _reply({
            "safe": {"probabilities": {"yes": 0.9, "no": 0.1}},
            "route": {"probabilities": {"backup-first": 1.0, "ask-owner": 0.0,
                                        "delete-now": 0.0}},
            "quality": {"probabilities": {"stale": 0.5, "recent": 0.3, "fresh": 0.2}},
        })

    out = so.decide_all(STATE, QUESTIONS, ask=fake_ask)
    assert out["agreement"]["route"]["verdict"] == "unknown"


def test_parse_score_median_follows_criteria_order():
    qs = {"quality": {"instructions": "rate", "type": "score",
                      "criteria": ["stale", "recent", "fresh"]}}
    raw = '{"answers": {"quality": {"probabilities": ' \
          '{"fresh": 0.3, "stale": 0.2, "recent": 0.5}}}}'
    ans = so.parse_answers(raw, qs)
    assert abs(ans["quality"]["score"] - (0.2 * 1 + 0.5 * 2 + 0.3 * 3)) < 1e-9
