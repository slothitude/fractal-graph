# qa/jev-unix/universality/test_organ.py
"""The ONE organ: wire law, error-field law, and the live-gate evidence —
all offline through the injected transport."""
import pytest
from jev_abi.types import ABIError

from organ import STATE_MAX_CHARS, SystemOneDecider

COMBINED_REPLY = {
    "model": "/opt/hot-models/d1-2B-Q4_K_M.gguf",
    "answers": {
        "authorize": {"type": "noul", "noul": 0.6414347268271154},
        "pick": {"type": "choice", "choice": "T002",
                 "probabilities": {"T001": 0.49842035062256035,
                                   "T002": 0.5015796493774397},
                 "confidence": 0.5015796493774397},
        "risk": {"type": "score", "score": 0.0,
                 "legend": {"0": "safe", "1": "caution", "2": "dangerous"},
                 "probabilities": {"0": 0.8202254183763167,
                                   "1": 0.11305608406882856,
                                   "2": 0.06671849755485475},
                 "confidence": 0.8202254183763167},
    },
}


def _questions():
    return {"authorize": {"instructions": "Should it proceed?", "type": "noul"},
            "pick": {"instructions": "Which first?", "type": "choice",
                     "criteria": ["T001", "T002"]},
            "risk": {"instructions": "How dangerous?", "type": "score",
                     "criteria": ["safe", "caution", "dangerous"]}}


def _decider(transport):
    return SystemOneDecider(base_url="http://127.0.0.1:1", timeout_s=1,
                            transport=transport)


def test_decide_parses_all_three_types():
    seen = {}

    def transport(url, payload):
        seen["payload"] = payload
        return dict(COMBINED_REPLY)

    organ = _decider(transport)
    result = organ.decide("tick 3; runnable 2", _questions())
    assert seen["payload"]["model"] == "d1-2B"
    # wire law: choice criteria travel as {name: name}, score as an array
    wire = seen["payload"]["questions"]
    assert wire["pick"]["criteria"] == {"T001": "T001", "T002": "T002"}
    assert wire["risk"]["criteria"] == ["safe", "caution", "dangerous"]
    assert "criteria" not in wire["authorize"]
    assert wire["authorize"]["instructions"]
    site = result.sites["d1-2B"]
    assert site.error is None
    a = site.answers
    assert a["authorize"].type == "noul"
    assert a["authorize"].p_yes == pytest.approx(0.6414347268271154)
    assert a["pick"].answer == "T002"
    assert a["pick"].confidence == pytest.approx(0.5015796493774397)
    assert a["risk"].legend == ["safe", "caution", "dangerous"]
    assert a["risk"].score == pytest.approx(0.0)
    # single voice: verdict unknown by design, one usable site
    assert result.agreement["pick"]["verdict"] == "unknown"
    assert result.agreement["pick"]["usable_sites"] == 1
    assert result.agreement["pick"]["p_max"] == pytest.approx(0.5015796493774397)
    assert organ.last_status["ok"] is True


def test_transport_fault_is_an_error_field_never_an_exception():
    def transport(url, payload):
        raise TimeoutError("injected: endpoint unreachable")

    organ = _decider(transport)
    result = organ.decide("state", _questions())
    site = result.sites["d1-2B"]
    assert site.answers == {}
    assert "TimeoutError" in site.error
    assert organ.errors == 1
    assert organ.last_status["ok"] is False


def test_missing_question_answer_is_an_error_field():
    broken = {"answers": {"authorize": {"type": "noul", "noul": 0.9}}}
    organ = _decider(lambda url, payload: broken)
    result = organ.decide("state", _questions())
    assert "risk" in result.sites["d1-2B"].error


def test_non_object_reply_is_an_error_field():
    organ = _decider(lambda url, payload: "OK")
    result = organ.decide("state", _questions())
    assert result.sites["d1-2B"].error is not None


def test_overlong_state_is_a_loud_caller_bug():
    organ = _decider(lambda url, payload: COMBINED_REPLY)
    with pytest.raises(ABIError):
        organ.decide("x" * (STATE_MAX_CHARS + 1), _questions())


def test_malformed_questions_are_loud():
    organ = _decider(lambda url, payload: COMBINED_REPLY)
    with pytest.raises(ABIError):
        organ.decide("state", {"q": {"type": "essay", "criteria": ["a"]}})


def test_empty_state_is_loud():
    organ = _decider(lambda url, payload: COMBINED_REPLY)
    with pytest.raises(ABIError):
        organ.decide("   ", _questions())


def test_health_gate_passes():
    def transport(url, payload):
        if url.endswith("/health"):
            return "OK"
        return {"data": [{"id": "bridge-gpt"}, {"id": "d1-2B"}]}

    health = _decider(transport).health()
    assert health["health_ok"] is True
    assert health["model_listed"] is True


def test_health_gate_failure_is_honest():
    def transport(url, payload):
        raise ConnectionError("down")

    health = _decider(transport).health()
    assert health["health_ok"] is False
    assert health["model_listed"] is False
    assert "ConnectionError" in health["detail"]
