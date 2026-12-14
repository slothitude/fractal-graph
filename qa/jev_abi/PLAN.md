# JEV Decision ABI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One provider-neutral decision ABI (`qa\jev_abi\`) that both the decision-harness (shell gating) and the jev-unix gym (scheduler experiments) speak: typed questions → normalized answers → agreement verdicts → JSONL ledger.

**Architecture:** Small pure-Python package. Core (`questions/answers/agreement/ledger`) has zero dependencies beyond stdlib. One adapter module (`web.py`) imports gpt-bridge's `system_one` for the live web ensemble; `FakeDecider` serves every test. Consumers inject a `Decider` — the ABI never opens a browser itself.

**Tech Stack:** Python 3.13 stdlib only (dataclasses, json, hashlib, time). Tests: pytest, no network, no browser.

**Spec:** `qa\decision-harness\SPEC.md` (gate policy consumer) + `qa\jev-unix\VISION.md` §20 (decision ABI shapes).

## Global Constraints

- Tests must never open a browser or touch the network — every test uses `FakeDecider` or pure functions (owner law, enforced after the 12-13 incident).
- Windows: forward slashes in Python paths; bash shell conventions.
- Python: the gpt-bridge venv (`qa\gpt-bridge\.venv`) runs everything for now (has pytest + mcp); `sys.path.insert` the sibling dirs, no packaging.
- Probability values are floats in [0,1]; distributions normalize to sum 1.0.
- Types match VISION.md §20 shapes: noul | choice | score.

---

### Task 1: Package scaffold + neutral types

**Files:**
- Create: `qa/jev_abi/__init__.py`
- Create: `qa/jev_abi/types.py`
- Test: `qa/jev_abi/test_types.py`

**Interfaces:**
- Produces: `validate_questions(questions: dict) -> None` (raises `ABIError`), `Answer`, `SiteAnswers`, `DecisionResult` dataclasses, `ABIError(RuntimeError)`.

- [ ] **Step 1: Write the failing test**

```python
# qa/jev_abi/test_types.py
"""Tests for jev_abi neutral types — pure, no browser, no network."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import jev_abi


def test_validate_questions_accepts_core_three():
    qs = {
        "safe": {"instructions": "ok?", "type": "noul"},
        "route": {"instructions": "pick", "type": "choice",
                  "criteria": ["a", "b"]},
        "rate": {"instructions": "rate", "type": "score",
                 "criteria": ["low", "mid", "high"]},
    }
    jev_abi.validate_questions(qs)  # must not raise


def test_validate_questions_rejects_bad_type_and_criteria():
    with pytest.raises(jev_abi.ABIError):
        jev_abi.validate_questions({"x": {"type": "text"}})
    with pytest.raises(jev_abi.ABIError):
        jev_abi.validate_questions(
            {"x": {"type": "choice", "criteria": ["only"]}})
    with pytest.raises(jev_abi.ABIError):
        jev_abi.validate_questions({})  # empty


def test_answer_and_result_shapes_exist():
    a = jev_abi.Answer(question_id="q", type="noul",
                       probabilities={"yes": 0.9, "no": 0.1},
                       p_yes=0.9, confidence=0.9)
    s = jev_abi.SiteAnswers(site="gpt", answers={"q": a})
    r = jev_abi.DecisionResult(decision_id="d1", question_types={"q": "noul"},
                               sites={"gpt": s})
    assert r.sites["gpt"].answers["q"].p_yes == 0.9
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_types.py -v`
Expected: FAIL — `No module named 'jev_abi'`

- [ ] **Step 3: Write minimal implementation**

```python
# qa/jev_abi/__init__.py
"""jev_abi — provider-neutral decision ABI (noul/choice/score).

Shared by decision-harness (shell gating) and jev-unix gym (schedulers).
Core is stdlib-only; web.py adapts the gpt-bridge web ensemble.
"""
from jev_abi.types import (ABIError, Answer, DecisionResult, SiteAnswers,
                           validate_questions)

__all__ = ["ABIError", "Answer", "DecisionResult", "SiteAnswers",
           "validate_questions"]
```

```python
# qa/jev_abi/types.py
"""Neutral types + question validation for the JEV decision ABI."""
from __future__ import annotations

from dataclasses import dataclass, field

TYPES = ("noul", "choice", "score")


class ABIError(RuntimeError):
    """The decision request itself is malformed — fail loudly."""


def validate_questions(questions) -> None:
    if not isinstance(questions, dict) or not questions:
        raise ABIError("questions must be a non-empty {id: {...}} dict")
    for qid, q in questions.items():
        if not isinstance(q, dict) or q.get("type") not in TYPES:
            raise ABIError("question %r needs type in %s" % (qid, list(TYPES)))
        if q["type"] == "noul":
            continue
        crit = q.get("criteria")
        if (not isinstance(crit, list) or len(crit) < 2
                or not all(isinstance(c, str) and c.strip() for c in crit)):
            raise ABIError("question %r (%s) needs criteria: >=2 named strings"
                           % (qid, q["type"]))
        if q["type"] == "score" and len(crit) > 10:
            raise ABIError("question %r: score supports 2-10 levels" % qid)
        lowers = [c.strip().lower() for c in crit]
        if len(set(lowers)) != len(lowers):
            raise ABIError("question %r: criteria names must be unique" % qid)


@dataclass
class Answer:
    question_id: str
    type: str
    probabilities: dict
    confidence: float = 0.0
    p_yes: float | None = None      # noul
    answer: str | None = None       # choice/score top pick
    score: float | None = None      # score: 1-based weighted median
    legend: list = field(default_factory=list)


@dataclass
class SiteAnswers:
    site: str
    answers: dict                   # qid -> Answer
    error: str | None = None        # set when the site failed outright


@dataclass
class DecisionResult:
    decision_id: str
    question_types: dict            # qid -> type
    sites: dict                     # site -> SiteAnswers
    state_version: int | None = None
    agreement: dict = field(default_factory=dict)  # qid -> verdict dict
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_types.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Commit**

```bash
git add qa/jev_abi/__init__.py qa/jev_abi/types.py qa/jev_abi/test_types.py
git commit -m "jev_abi: neutral types + question validation"
```

---

### Task 2: Agreement verdicts

**Files:**
- Create: `qa/jev_abi/agreement.py`
- Modify: `qa/jev_abi/__init__.py` (export)
- Test: `qa/jev_abi/test_agreement.py`

**Interfaces:**
- Consumes: `Answer`, `SiteAnswers`, `DecisionResult` from Task 1.
- Produces: `compute_agreement(result: DecisionResult) -> dict` mapping qid →
  `{"verdict": "unanimous"|"split"|"unknown", "picks": {site: pick},
  "p_min": float|None, "p_max": float|None, "spread": float|None,
  "usable_sites": int}`. Only sites without `error` count. `p_min/p_max`
  come from noul `p_yes` when present, else the top-option probability.

- [ ] **Step 1: Write the failing test**

```python
# qa/jev_abi/test_agreement.py
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import jev_abi


def _noul(p):
    return jev_abi.Answer(question_id="q", type="noul",
                          probabilities={"yes": p, "no": 1 - p},
                          p_yes=p, confidence=max(p, 1 - p))


def _result(per_site):
    sites = {}
    for site, p in per_site.items():
        if p is None:
            sites[site] = jev_abi.SiteAnswers(site=site, answers={},
                                              error="boom")
        else:
            sites[site] = jev_abi.SiteAnswers(
                site=site, answers={"q": _noul(p)})
    return jev_abi.DecisionResult(decision_id="d", question_types={"q": "noul"},
                                  sites=sites)


def test_unanimous_with_spread():
    ag = jev_abi.compute_agreement(_result({"gpt": 0.9, "claude": 0.95,
                                            "deepseek": 0.85}))["q"]
    assert ag["verdict"] == "unanimous"
    assert ag["p_min"] == 0.85 and ag["p_max"] == 0.95
    assert abs(ag["spread"] - 0.1) < 1e-9
    assert ag["usable_sites"] == 3


def test_split_verdict():
    ag = jev_abi.compute_agreement(_result({"gpt": 0.9, "claude": 0.1,
                                            "deepseek": 0.9}))["q"]
    assert ag["verdict"] == "split"


def test_error_site_never_votes_and_two_sites_rule():
    ag = jev_abi.compute_agreement(
        _result({"gpt": 0.7, "claude": None, "deepseek": 0.6}))["q"]
    assert ag["usable_sites"] == 2
    assert "claude" not in ag["picks"]
    assert ag["verdict"] == "unanimous"  # 2 sites, same side of 0.5


def test_single_site_is_unknown():
    ag = jev_abi.compute_agreement(_result({"gpt": 0.9, "claude": None,
                                            "deepseek": None}))["q"]
    assert ag["verdict"] == "unknown"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_agreement.py -v`
Expected: FAIL — `module 'jev_abi' has no attribute 'compute_agreement'`

- [ ] **Step 3: Write minimal implementation**

```python
# qa/jev_abi/agreement.py
"""Cross-site agreement over a DecisionResult.

Unknown (failed/timed-out) sites never vote. p_min/p_max/spread are computed
over responding sites only; a single responding site cannot form a verdict.
"""
from __future__ import annotations


def _pick(answer):
    if answer.type == "noul":
        return "yes" if (answer.p_yes or 0.0) >= 0.5 else "no"
    return answer.answer


def _prob(answer):
    if answer.type == "noul":
        return answer.p_yes
    return answer.confidence  # top-option probability


def compute_agreement(result) -> dict:
    out = {}
    for qid, qtype in result.question_types.items():
        picks, probs = {}, []
        for site, sa in result.sites.items():
            if sa.error is not None:
                continue  # unknown never votes
            a = sa.answers.get(qid)
            if a is None:
                continue
            picks[site] = _pick(a)
            p = _prob(a)
            if p is not None:
                probs.append(p)
        if len(picks) >= 2:
            verdict = "unanimous" if len(set(picks.values())) == 1 else "split"
        else:
            verdict = "unknown"
        lo = min(probs) if probs else None
        hi = max(probs) if probs else None
        out[qid] = {"verdict": verdict, "picks": picks,
                    "p_min": lo, "p_max": hi,
                    "spread": (hi - lo) if lo is not None else None,
                    "usable_sites": len(picks)}
    return out
```

Modify `qa/jev_abi/__init__.py` — add to imports and `__all__`:

```python
from jev_abi.agreement import compute_agreement
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_agreement.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add qa/jev_abi/agreement.py qa/jev_abi/test_agreement.py qa/jev_abi/__init__.py
git commit -m "jev_abi: agreement verdicts (unknown never votes)"
```

---

### Task 3: FakeDecider + Decider protocol

**Files:**
- Create: `qa/jev_abi/decider.py`
- Modify: `qa/jev_abi/__init__.py` (export)
- Test: `qa/jev_abi/test_decider.py`

**Interfaces:**
- Produces: `Decider` (Protocol with `decide(state: str, questions: dict, timeout_s: int = 300) -> DecisionResult`), `FakeDecider(script: callable(state, questions) -> {site: {qid: {probabilities...}}}, sites=("fake1","fake2","fake3"))`. FakeDecider normalizes raw probability dicts into full Answers (noul p_yes; choice/score top + median) — the same normalization the web adapter must produce, so tests exercise the real shapes.

- [ ] **Step 1: Write the failing test**

```python
# qa/jev_abi/test_decider.py
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import jev_abi

QUESTIONS = {
    "go": {"instructions": "go?", "type": "noul"},
    "pick": {"instructions": "pick", "type": "choice",
             "criteria": ["a", "b", "c"]},
    "rate": {"instructions": "rate", "type": "score",
             "criteria": ["low", "mid", "high"]},
}


def _script(state, questions):
    return {
        "fake1": {"go": {"probabilities": {"yes": 0.9, "no": 0.1}},
                  "pick": {"probabilities": {"a": 0.6, "b": 0.3, "c": 0.1}},
                  "rate": {"probabilities": {"low": 0.2, "mid": 0.5,
                                             "high": 0.3}}},
        "fake2": {"go": {"probabilities": {"yes": 0.8, "no": 0.2}},
                  "pick": {"probabilities": {"a": 0.5, "b": 0.4, "c": 0.1}},
                  "rate": {"probabilities": {"low": 0.2, "mid": 0.5,
                                             "high": 0.3}}},
        "fake3": {"go": {"probabilities": {"yes": 0.1, "no": 0.9}},
                  "pick": {"probabilities": {"a": 0.1, "b": 0.8, "c": 0.1}},
                  "rate": {"probabilities": {"low": 0.9, "mid": 0.1,
                                             "high": 0.0}}},
    }


def test_fake_decider_normalizes_all_types():
    d = jev_abi.FakeDecider(_script)
    r = d.decide("state", QUESTIONS)
    a = r.sites["fake1"].answers
    assert abs(a["go"].p_yes - 0.9) < 1e-9
    assert a["pick"].answer == "a" and a["pick"].confidence == 0.6
    assert abs(a["rate"].score - (0.2 * 1 + 0.5 * 2 + 0.3 * 3)) < 1e-9
    assert a["rate"].legend == ["low", "mid", "high"]


def test_fake_decider_agreement_split():
    r = jev_abi.FakeDecider(_script).decide("state", QUESTIONS)
    assert r.agreement["go"]["verdict"] == "split"  # fake3 says no
    assert r.agreement["go"]["p_min"] == 0.1 and r.agreement["go"]["p_max"] == 0.9
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_decider.py -v`
Expected: FAIL — `no attribute 'FakeDecider'`

- [ ] **Step 3: Write minimal implementation**

```python
# qa/jev_abi/decider.py
"""Decider protocol + FakeDecider. WebEnsembleDecider lives in web.py so the
core ABI never imports gpt-bridge."""
from __future__ import annotations

from typing import Protocol

from jev_abi.types import Answer, DecisionResult, SiteAnswers, validate_questions


class Decider(Protocol):
    """Anything that can answer typed questions for a state."""

    def decide(self, state: str, questions: dict,
               timeout_s: int = 300) -> DecisionResult: ...


class FakeDecider:
    """Scripted decider for tests: script(state, questions) ->
    {site: {qid: {"probabilities": {...}}}}. Normalizes exactly like the
    web path so tests exercise real answer shapes."""

    def __init__(self, script, sites=("fake1", "fake2", "fake3"),
                 state_version=0):
        self.script = script
        self.sites = sites
        self.state_version = state_version
        self._counter = 0

    def decide(self, state, questions, timeout_s=300):
        validate_questions(questions)
        self._counter += 1
        raw = self.script(state, questions)
        sites = {}
        for site in self.sites:
            per = raw.get(site)
            if per is None:
                sites[site] = SiteAnswers(site=site, answers={},
                                          error="scripted site failure")
                continue
            answers = {qid: _normalize(qid, questions[qid], item)
                       for qid, item in per.items()}
            sites[site] = SiteAnswers(site=site, answers=answers)
        from jev_abi.agreement import compute_agreement
        result = DecisionResult(decision_id="d_%06d" % self._counter,
                                question_types={q: q_["type"] for q, q_ in
                                                questions.items()},
                                sites=sites,
                                state_version=self.state_version)
        result.agreement = compute_agreement(result)
        return result


def _normalize(qid, question, item):
    probs = {k: min(1.0, max(0.0, float(v)))
             for k, v in item["probabilities"].items()}
    total = sum(probs.values()) or 1.0
    probs = {k: v / total for k, v in probs.items()}
    top = max(probs, key=probs.get)
    qtype = question["type"]
    if qtype == "noul":
        p_yes = probs.get("yes", 0.0)
        return Answer(question_id=qid, type="noul", probabilities=probs,
                      p_yes=p_yes, confidence=max(p_yes, 1 - p_yes))
    if qtype == "choice":
        return Answer(question_id=qid, type="choice", probabilities=probs,
                      answer=top, confidence=probs[top])
    median = sum(p * i for i, p in enumerate(probs.values(), 1))
    return Answer(question_id=qid, type="score", probabilities=probs,
                  answer=top, score=median, confidence=probs[top],
                  legend=list(question["criteria"]))
```

Modify `qa/jev_abi/__init__.py` — add `from jev_abi.decider import Decider, FakeDecider` (define `Decider` as a `typing.Protocol` in decider.py) and extend `__all__`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_decider.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add qa/jev_abi/decider.py qa/jev_abi/test_decider.py qa/jev_abi/__init__.py
git commit -m "jev_abi: Decider protocol + FakeDecider with real-shape normalization"
```

---

### Task 4: WebEnsembleDecider adapter

**Files:**
- Create: `qa/jev_abi/web.py`
- Test: `qa/jev_abi/test_web.py`

**Interfaces:**
- Consumes: gpt-bridge `system_one.decide_all` / `system_one.decide` (existing signatures: `decide_all(state, questions, timeout_s=300, sites=ALL_SITES, ask=None)` → `{"sites": {site: {"site","answers"} | {"site","error"}}, "agreement": {...}}`).
- Produces: `WebEnsembleDecider(sites=("gpt","claude","deepseek")) -> DecisionResult`. Maps `system_one` answer dicts (`{"type","p_yes"|"answer"|"score","probabilities","confidence","legend?"}`) into ABI `Answer`s. Test injects `ask` (the same hook system_one already supports) — **no browser**.

- [ ] **Step 1: Write the failing test**

```python
# qa/jev_abi/test_web.py
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "gpt-bridge"))

import jev_abi
from jev_abi.web import WebEnsembleDecider

QUESTIONS = {"go": {"instructions": "go?", "type": "noul"}}


def _fake_ask(prompt, timeout=300, site_name="gpt"):
    return json.dumps({"answers": {"go": {"probabilities":
                                          {"yes": 0.9, "no": 0.1}}}})


def test_web_ensemble_maps_to_abi_shapes():
    d = WebEnsembleDecider(sites=("gpt", "claude"),
                           ask=_fake_ask)
    r = d.decide("state", QUESTIONS)
    a = r.sites["gpt"].answers["go"]
    assert a.type == "noul" and abs(a.p_yes - 0.9) < 1e-9
    assert r.agreement["go"]["verdict"] == "unanimous"
    assert r.agreement["go"]["usable_sites"] == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_web.py -v`
Expected: FAIL — `No module named 'jev_abi.web'`

- [ ] **Step 3: Write minimal implementation**

```python
# qa/jev_abi/web.py
"""Adapter: the gpt-bridge web ensemble as a Decider. The only place the
ABI touches gpt-bridge."""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BRIDGE = os.path.join(os.path.dirname(_HERE), "gpt-bridge")
if _BRIDGE not in sys.path:
    sys.path.insert(0, _BRIDGE)

import system_one  # noqa: E402  (gpt-bridge)

from jev_abi.types import Answer, DecisionResult, SiteAnswers, validate_questions  # noqa: E402


def _to_answer(qid, qtype, item):
    probs = item.get("probabilities", {})
    base = dict(probabilities=probs, confidence=item.get("confidence", 0.0))
    if qtype == "noul":
        return Answer(question_id=qid, type="noul", p_yes=item.get("p_yes"),
                      **base)
    if qtype == "choice":
        return Answer(question_id=qid, type="choice",
                      answer=item.get("answer"), **base)
    return Answer(question_id=qid, type="score", answer=item.get("answer"),
                  score=item.get("score"), legend=item.get("legend") or [],
                  **base)


class WebEnsembleDecider:
    def __init__(self, sites=("gpt", "claude", "deepseek"), ask=None,
                 state_version=0):
        self.sites = sites
        self.ask = ask  # injectable: tests pass a fake, live runs leave None
        self.state_version = state_version
        self._counter = 0

    def decide(self, state, questions, timeout_s=300):
        validate_questions(questions)
        self._counter += 1
        if self.ask is not None:
            out = system_one.decide_all(state, questions, timeout_s,
                                        sites=self.sites, ask=self.ask)
        elif len(self.sites) == 1:
            one = system_one.decide(self.sites[0], state, questions, timeout_s)
            out = {"sites": {self.sites[0]: one}}
        else:
            out = system_one.decide_all(state, questions, timeout_s,
                                        sites=self.sites)
        sites = {}
        for site, res in out["sites"].items():
            if "error" in res:
                sites[site] = SiteAnswers(site=site, answers={},
                                          error=res["error"])
                continue
            answers = {qid: _to_answer(qid, questions[qid]["type"], item)
                       for qid, item in res["answers"].items()}
            sites[site] = SiteAnswers(site=site, answers=answers)
        from jev_abi.agreement import compute_agreement
        result = DecisionResult(decision_id="d_%06d" % self._counter,
                                question_types={q: q_["type"] for q, q_ in
                                                questions.items()},
                                sites=sites,
                                state_version=self.state_version)
        result.agreement = compute_agreement(result)
        return result
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_web.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add qa/jev_abi/web.py qa/jev_abi/test_web.py
git commit -m "jev_abi: WebEnsembleDecider adapter over gpt-bridge"
```

---

### Task 5: JSONL ledger

**Files:**
- Create: `qa/jev_abi/ledger.py`
- Modify: `qa/jev_abi/__init__.py` (export)
- Test: `qa/jev_abi/test_ledger.py`

**Interfaces:**
- Produces: `Ledger(path)` with `append(record: dict) -> dict` (adds `ts` + `record_hash` = sha256 of canonical JSON of the record sans hash; returns the stored record), `iter_records() -> iterator of dicts`, `verify() -> bool` (recomputes every hash; corrupt/missing hash → False).

- [ ] **Step 1: Write the failing test**

```python
# qa/jev_abi/test_ledger.py
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import jev_abi


def test_append_iter_and_hash(tmp_path):
    led = jev_abi.Ledger(str(tmp_path / "log.jsonl"))
    r1 = led.append({"round": 1, "command": "echo hi"})
    r2 = led.append({"round": 2, "command": "echo bye"})
    assert "record_hash" in r1 and r1["record_hash"] != r2["record_hash"]
    recs = list(led.iter_records())
    assert [r["round"] for r in recs] == [1, 2]
    assert led.verify() is True


def test_verify_detects_tampering(tmp_path):
    path = tmp_path / "log.jsonl"
    led = jev_abi.Ledger(str(path))
    led.append({"round": 1, "command": "echo hi"})
    text = path.read_text(encoding="utf-8").replace("echo hi", "echo EVIL")
    path.write_text(text, encoding="utf-8")
    assert jev_abi.Ledger(str(path)).verify() is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_ledger.py -v`
Expected: FAIL — `no attribute 'Ledger'`

- [ ] **Step 3: Write minimal implementation**

```python
# qa/jev_abi/ledger.py
"""Append-only JSONL ledger with per-record integrity hashes.

Records are immutable in historical meaning: corrections are new records.
record_hash = sha256 over the canonical JSON of the record WITHOUT the hash
field, so any tampering with content breaks verification.
"""
from __future__ import annotations

import hashlib
import json
import os
import time


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _hash_record(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "record_hash"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


class Ledger:
    def __init__(self, path: str):
        self.path = path

    def append(self, record: dict) -> dict:
        stored = dict(record)
        stored.setdefault("ts", time.time())
        stored["record_hash"] = _hash_record(stored)
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(_canonical(stored) + "\n")
        return stored

    def iter_records(self):
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    yield json.loads(line)

    def verify(self) -> bool:
        for record in self.iter_records():
            expected = _hash_record(record)
            if record.get("record_hash") != expected:
                return False
        return True
```

Modify `qa/jev_abi/__init__.py` — add `from jev_abi.ledger import Ledger`, extend `__all__`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi/test_ledger.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add qa/jev_abi/ledger.py qa/jev_abi/test_ledger.py qa/jev_abi/__init__.py
git commit -m "jev_abi: append-only JSONL ledger with integrity hashes"
```

---

### Task 6: README + full-suite green

**Files:**
- Create: `qa/jev_abi/README.md`
- Modify: none else

- [ ] **Step 1: Write README** — what the ABI is, the four surfaces (types/agreement/deciders/ledger), how consumers inject `FakeDecider` vs `WebEnsembleDecider`, the testing law, and the consumer map (decision-harness, jev-unix gym).

- [ ] **Step 2: Run the whole ABI suite**

Run: `cd C:/Users/aaron/qa && qa/gpt-bridge/.venv/Scripts/python.exe -m pytest jev_abi -q`
Expected: PASS (all)

- [ ] **Step 3: Commit**

```bash
git add qa/jev_abi/README.md
git commit -m "jev_abi: README — the shared decision ABI"
```

---

## Follow-up plans (written after this plan lands)

- **Plan 2 — decision-harness**: per approved SPEC (`qa\decision-harness\SPEC.md`): gate.py (denylist/risk-classifier/policy), proposer.py, runner.py, harness.py, ledger wiring via jev_abi. Consumes `WebEnsembleDecider` + `Ledger` + `compute_agreement`.
- **Plan 3 — jev-unix gym**: simulator (processes, CPU ticks, workload generator), `SchedulerDecider` questions (choice over runnable tasks), benchmark comparators (round-robin, priority), shadow mode, metrics. Consumes the same ABI.
