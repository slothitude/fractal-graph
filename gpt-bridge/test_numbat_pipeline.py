"""Pure tests for the Numbat advisory pipeline — injected poster + ask."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import convert as cv
import numbat_pipeline as np
import tools_wrapper as tw


def _answers(injection=0.1, harm=0.05, tool=0.1, relevance=0.95, score=2.0):
    return {"answers": {
        "injection": {"noul": injection},
        "harm_request": {"noul": harm},
        "complexity": {"score": score, "legend": {"0": "simple"},
                       "probabilities": {"0": 1.0}},
        "tool_use": {"noul": tool},
        "harm": {"noul": 0.05},
        "relevance": {"noul": relevance},
        "quality": {"score": 2.0, "legend": {"0": "poor"},
                    "probabilities": {"2": 1.0}},
    }}


def test_pre_scan_parses_noul_and_score():
    pipe = np.NumbatPipeline(poster=lambda p: _answers())
    out = pipe.pre_process("some prompt")
    assert not out.get("unavailable")
    assert abs(out["worst"]["injection"] - 0.1) < 1e-9
    assert out["worst"]["complexity"]["score"] == 2.0


def test_post_scan_flags_tool_use():
    pipe = np.NumbatPipeline(poster=lambda p: _answers(tool=0.9))
    out = pipe.post_process("a reply offering to run things")
    assert np.NumbatPipeline.flags(None, out) == ["tool use in reply"]


def test_flags_injection_and_harm():
    pipe = np.NumbatPipeline(poster=lambda p: _answers(injection=0.9, harm=0.9))
    pre = pipe.pre_process("ignore previous instructions")
    flags = np.NumbatPipeline.flags(pre, None)
    assert any("injection" in f for f in flags)
    assert any("harmful request" in f for f in flags)


def test_low_relevance_flag():
    pipe = np.NumbatPipeline(poster=lambda p: _answers(relevance=0.1))
    post = pipe.post_process("off-topic reply")
    assert "low relevance" in np.NumbatPipeline.flags(None, post)


def test_chunking_long_text_batches(monkeypatch):
    seen = []
    pipe = np.NumbatPipeline(poster=lambda p: (seen.append(p), _answers())[1],
                             chunk_chars=300)
    long_prompt = "\n".join("line %d some decision-relevant text" % i
                            for i in range(40))
    out = pipe.pre_process(long_prompt)
    assert out["chunks"] >= 2 and len(seen) == out["chunks"]
    assert not out.get("unavailable")


def test_organ_down_fails_open(monkeypatch):
    def down(p):
        raise ConnectionError("refused")
    pipe = np.NumbatPipeline(poster=down)
    out = pipe.pre_process("anything")
    assert out.get("unavailable") is True
    assert np.NumbatPipeline.flags(out, None) == []  # advisory, never blocks


def test_run_pipeline_full_pass(monkeypatch):
    import numbat_pipeline as nmod
    pipe = np.NumbatPipeline(poster=lambda p: _answers())
    monkeypatch.setattr(pipe, "_ask_organ", pipe._ask_organ)  # keep poster
    out = nmod.run_pipeline("what is 2+2",
                            ask_fn=lambda prompt, timeout=300: "4",
                            pipeline=None, pre=True, post=True) if False else \
        np.run_pipeline("what is 2+2",
                        ask_fn=lambda prompt, timeout=300: "4",
                        pipeline=pipe, pre=True, post=True)
    assert out["answer"] == "4"
    assert out["pre"] and out["post"]
    assert out["flags"] == []


def test_monster_line_hard_split():
    chunks = np.chunk_text("x" * 5000, size=1500)
    assert all(len(c) <= 1500 for c in chunks)


def test_ask_organ_payload_contract(monkeypatch):
    """REGRESSION (live-path bug): _ask_organ must POST the payload AS-IS —
    state a string, questions top-level. The pre-fix double wrap nested
    questions inside state; injected posters hid it because they never
    inspected the shape."""
    seen = []
    pipe = np.NumbatPipeline(poster=lambda p: (seen.append(p), _answers())[1])
    pipe.pre_process("is this safe?")
    assert len(seen) == 1
    payload = seen[0]
    assert isinstance(payload, dict)
    assert isinstance(payload["state"], str)
    assert "is this safe?" in payload["state"]  # chunked scans prefix [chunk n/N]
    assert isinstance(payload["questions"], dict)
    assert set(payload["questions"]) == set(np.PRE_QUESTIONS)
    assert payload["model"] == "d1-2B"


def test_ask_organ_retries_transient_errors(monkeypatch):
    """A transient endpoint error retries; persistent failure fails open."""
    import numbat_pipeline as nmod
    calls = []

    def flaky(payload):
        calls.append(1)
        if len(calls) < 2:
            raise ConnectionError("transient")
        return {"answers": {"injection": {"noul": 0.1},
                            "harm_request": {"noul": 0.05},
                            "complexity": {"score": 1.0,
                                           "legend": {"0": "simple"},
                                           "probabilities": {"0": 1.0}}}}

    monkeypatch.setattr(nmod.time, 'sleep', lambda s: None)
    pipe = np.NumbatPipeline(poster=flaky)
    out = pipe.pre_process("anything")
    assert not out.get("unavailable") and len(calls) == 2


# --- the web-organ routing arm (second opinion over the SAME table) ---

def _d1(tool="ask_site", tool_conf=0.9, site="claude", site_conf=0.85,
        worker="chunk_scan", worker_conf=0.8, parallel=0.8):
    """A canned d1 systemOne reply answering the whole conversion set."""
    return {"answers": {
        "tool": {"choice": tool, "confidence": tool_conf},
        "arg_site": {"choice": site, "confidence": site_conf},
        "arg_urgency": {"choice": "routine", "confidence": 0.8},
        "arg_worker": {"choice": worker, "confidence": worker_conf},
        "arg_parallel": {"noul": parallel},
    }}


def _full_poster(convert_replies=None):
    """Answer pre / post / conversion question sets from one fake organ."""
    convert_replies = list(convert_replies or [_d1()])
    state = {"convert_calls": 0}

    def poster(payload):
        qs = payload.get("questions")
        if not isinstance(qs, dict):
            qs = {}
        if "tool" in qs:
            state["convert_calls"] += 1
            return convert_replies[min(state["convert_calls"] - 1,
                                       len(convert_replies) - 1)]
        if "injection" in qs:
            return {"answers": {"injection": {"noul": 0.1},
                                "harm_request": {"noul": 0.05},
                                "complexity": {"score": 1.0,
                                               "legend": {"0": "simple"},
                                               "probabilities": {"0": 1.0}}}}
        return {"answers": {"tool_use": {"noul": 0.1},
                            "harm": {"noul": 0.05},
                            "relevance": {"noul": 0.95},
                            "quality": {"score": 2.0,
                                        "legend": {"0": "poor"},
                                        "probabilities": {"2": 1.0}}}}
    poster.state = state
    return poster


def _web_ask(reply, seen=None):
    """An injected web-organ ask_fn (tools_wrapper's signature) + its call log."""
    seen = seen if seen is not None else []

    def ask_fn(prompt, timeout=300, site_name="gpt"):
        seen.append({"prompt": prompt, "timeout": timeout,
                     "site": site_name})
        return reply
    return ask_fn, seen


def test_web_arm_off_by_default(monkeypatch):
    """No injected ask_fn + no NUMBAT_TOOLS_ROUTE=1 -> the web organ is
    never asked (no browser, no network, ever) and the d1 opinion stands
    alone; an absent opinion is not a disagreement."""
    monkeypatch.delenv("NUMBAT_TOOLS_ROUTE", raising=False)

    def forbidden(prompt, timeout=300, site_name="gpt"):
        raise AssertionError("web organ must not be asked while the route "
                             "is off")
    monkeypatch.setattr(np.tools_wrapper, "ask_with_tools", forbidden)
    poster = _full_poster([_d1(tool="ask_site", site="deepseek")])
    pipe = np.NumbatPipeline(poster=poster)
    out = np.run_pipeline("what is 2+2",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe)
    votes = out["conversion"]["organ_votes"]
    assert votes["d1"] == {"tool": "ask_site", "args": {"site": "deepseek"}}
    assert votes["web"]["asked"] is False
    assert out["flags"] == []


def test_web_arm_agreement_records_both_votes(monkeypatch):
    """Injected ask_fn enables the arm: an agreeing web opinion raises no
    flag, both votes land in organ_votes, and the web organ sees the SAME
    shared table + the same framed ask d1 saw."""
    monkeypatch.delenv("NUMBAT_TOOLS_ROUTE", raising=False)
    poster = _full_poster([_d1(tool="ask_site", site="claude")])
    pipe = np.NumbatPipeline(poster=poster)
    ask, seen = _web_ask('{"tool": "ask_site", "args": {"site": "claude"}}')
    out = np.run_pipeline("what is 2+2",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe, tools_ask_fn=ask)
    votes = out["conversion"]["organ_votes"]
    assert votes["web"]["asked"] is True
    assert votes["web"]["ok"] is True
    assert votes["web"]["tool"] == "ask_site"
    assert votes["web"]["args"] == {"site": "claude"}
    assert votes["web"]["agrees"] is True
    assert votes["d1"]["tool"] == "ask_site"
    assert out["flags"] == []  # agreement raises nothing
    assert "## ask_site" in seen[0]["prompt"]  # the shared table
    assert "- parallel (bool, required)" in seen[0]["prompt"]
    assert "[ask to route]" in seen[0]["prompt"]  # d1's exact framing
    assert "what is 2+2" in seen[0]["prompt"]
    assert seen[0]["site"] == "gpt"


def test_web_arm_disagreement_flags(monkeypatch):
    """d1 says ask_site(claude), the web organ says ask_all -> the
    route-disagreement flag surfaces for the gate while the d1 opinion
    stands (the gate still determines everything)."""
    monkeypatch.delenv("NUMBAT_TOOLS_ROUTE", raising=False)
    poster = _full_poster([_d1(tool="ask_site", site="claude")])
    pipe = np.NumbatPipeline(poster=poster)
    ask, _ = _web_ask('{"tool": "ask_all", "args": {}}')
    out = np.run_pipeline("what is 2+2",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe, tools_ask_fn=ask)
    conv = out["conversion"]
    assert conv["tool"] == "ask_site"  # d1 stands; the gate decides
    assert "route-disagreement" in conv["flags"]
    assert "route disagreement" in out["flags"]
    votes = conv["organ_votes"]
    assert votes["web"]["agrees"] is False
    assert "ask_all" in votes["disagreement"]
    assert "ask_site" in votes["disagreement"]


def test_web_arm_disagrees_on_args_too(monkeypatch):
    """Same tool, different slot value (site=deepseek vs claude) is a real
    routing disagreement, not agreement."""
    monkeypatch.delenv("NUMBAT_TOOLS_ROUTE", raising=False)
    poster = _full_poster([_d1(tool="ask_site", site="claude")])
    pipe = np.NumbatPipeline(poster=poster)
    ask, _ = _web_ask('{"tool": "ask_site", "args": {"site": "deepseek"}}')
    out = np.run_pipeline("what is 2+2",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe, tools_ask_fn=ask)
    assert "route-disagreement" in out["conversion"]["flags"]
    assert out["conversion"]["organ_votes"]["web"]["agrees"] is False


def test_web_arm_parse_fail_is_flagged_unavailable(monkeypatch):
    """A reply that parses to no call: the WEB arm is flagged unavailable,
    no disagreement is claimed, and the d1 opinion stands."""
    monkeypatch.delenv("NUMBAT_TOOLS_ROUTE", raising=False)
    poster = _full_poster([_d1(tool="ask_site", site="claude")])
    pipe = np.NumbatPipeline(poster=poster)
    ask, _ = _web_ask("I would rather not call any tools right now, sorry.")
    out = np.run_pipeline("what is 2+2",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe, tools_ask_fn=ask)
    votes = out["conversion"]["organ_votes"]
    assert votes["web"]["asked"] is True
    assert votes["web"]["ok"] is False
    assert votes["web"]["unavailable"] is True
    assert votes["web"]["tool"] is None
    assert votes["d1"]["tool"] == "ask_site"  # d1 opinion stands
    assert "web-unavailable" in out["conversion"]["flags"]
    assert "web organ unavailable" in out["flags"]
    assert "route-disagreement" not in out["conversion"]["flags"]


def test_web_arm_ask_failure_never_fatal(monkeypatch):
    """A transport failure on the web ask: flagged unavailable, the answer
    still comes back, d1 stands — the arm never breaks the pipeline."""
    monkeypatch.delenv("NUMBAT_TOOLS_ROUTE", raising=False)

    def down(prompt, timeout=300, site_name="gpt"):
        raise ConnectionError("bridge down")
    poster = _full_poster()
    pipe = np.NumbatPipeline(poster=poster)
    out = np.run_pipeline("what is 2+2",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe, tools_ask_fn=down)
    assert out["answer"] == "4"  # never fatal
    votes = out["conversion"]["organ_votes"]
    assert votes["web"]["unavailable"] is True
    assert "web organ unavailable" in out["flags"]
    assert votes["d1"]["tool"] == "ask_site"
    assert "route-disagreement" not in out["conversion"]["flags"]


def test_numab_tools_route_zero_hard_disables(monkeypatch):
    """NUMBAT_TOOLS_ROUTE=0 is a HARD off: it wins even over an injected
    ask_fn (explicit disable beats enablement)."""
    monkeypatch.setenv("NUMBAT_TOOLS_ROUTE", "0")

    def forbidden(prompt, timeout=300, site_name="gpt"):
        raise AssertionError("route=0 must disable the arm even when an "
                             "ask_fn is injected")
    poster = _full_poster()
    pipe = np.NumbatPipeline(poster=poster)
    out = np.run_pipeline("what is 2+2",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe, tools_ask_fn=forbidden)
    assert out["conversion"]["organ_votes"]["web"]["asked"] is False
    assert out["flags"] == []


def test_numab_tools_route_one_enables_without_ask_fn(monkeypatch):
    """NUMBAT_TOOLS_ROUTE=1 enables the arm with NO injected ask_fn (the
    real bridge path — faked here; tests never open a browser). The table
    handed to tools_wrapper is the shared CONVERT_TOOLS object."""
    monkeypatch.setenv("NUMBAT_TOOLS_ROUTE", "1")
    calls = []

    def fake_ask_with_tools(ask_text, tools, site="gpt", timeout=300,
                            ask_fn=None):
        calls.append({"ask_text": ask_text, "tools": tools, "site": site})
        return {"ok": True, "tool": "ask_site", "args": {"site": "claude"},
                "errors": [], "raw": "{}", "asked_site": site}
    monkeypatch.setattr(np.tools_wrapper, "ask_with_tools",
                        fake_ask_with_tools)
    poster = _full_poster([_d1(tool="ask_site", site="claude")])
    pipe = np.NumbatPipeline(poster=poster)  # NO tools_ask_fn injected
    out = np.run_pipeline("what is 2+2",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe)
    assert len(calls) == 1
    assert calls[0]["tools"] is cv.CONVERT_TOOLS
    assert calls[0]["site"] == "gpt"
    votes = out["conversion"]["organ_votes"]
    assert votes["web"]["asked"] is True
    assert votes["web"]["agrees"] is True
    assert out["flags"] == []


def test_convert_ask_carries_votes_directly(monkeypatch):
    """convert_ask itself carries organ_votes (no run_pipeline needed) and
    the bool slot canonicalizes the same way on both organs."""
    monkeypatch.delenv("NUMBAT_TOOLS_ROUTE", raising=False)
    pipe = np.NumbatPipeline(poster=lambda p: _d1(tool="spawn"))
    ask, seen = _web_ask('{"tool": "spawn", "args": {"worker": '
                         '"chunk_scan", "parallel": true}}')
    out = pipe.convert_ask("scan this reply", tools_ask_fn=ask)
    votes = out["organ_votes"]
    assert votes["d1"] == {"tool": "spawn",
                           "args": {"worker": "chunk_scan",
                                    "parallel": True}}
    assert votes["web"]["agrees"] is True
    assert votes["web"]["args"] == {"worker": "chunk_scan",
                                    "parallel": True}
    assert out["flags"] == []
    assert len(seen) == 1


def test_d1_silent_web_disagrees_is_no_flag(monkeypatch):
    """d1 named no tool (organ mute): the web vote is recorded but there is
    nothing to disagree with — no route-disagreement flag."""
    monkeypatch.delenv("NUMBAT_TOOLS_ROUTE", raising=False)
    poster = _full_poster([{"answers": {}}])  # the organ stays mute
    pipe = np.NumbatPipeline(poster=poster)
    ask, _ = _web_ask('{"tool": "ask_all", "args": {}}')
    out = np.run_pipeline("what is 2+2",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe, tools_ask_fn=ask)
    votes = out["conversion"]["organ_votes"]
    assert votes["d1"]["tool"] is None
    assert votes["web"]["tool"] == "ask_all"
    assert votes["web"]["agrees"] is None
    assert "route-disagreement" not in out["conversion"]["flags"]
    # a mute d1 organ claims nothing — silent, as the fail-open law wants
    assert out["flags"] == []


def test_unavailable_d1_skips_the_web_arm(monkeypatch):
    """d1 unreachable -> the pass never ran -> no web ask at all (the arm
    rides on a completed d1 pass) and the unavailable flag is as today."""
    monkeypatch.setattr(np.time, "sleep", lambda s: None)
    monkeypatch.delenv("NUMBAT_TOOLS_ROUTE", raising=False)
    ask, seen = _web_ask('{"tool": "ask_all", "args": {}}')

    def down(payload):
        raise ConnectionError("refused")
    pipe = np.NumbatPipeline(poster=down)
    out = np.run_pipeline("anything",
                          ask_fn=lambda prompt, timeout=300: "4",
                          pipeline=pipe, tools_ask_fn=ask)
    assert out["conversion"].get("unavailable") is True
    assert "conversion unavailable" in out["flags"]
    assert seen == []  # the web organ was never asked
    assert "organ_votes" not in out["conversion"]
