"""llama_decider.py — a Numbat organ wrapping a llama-server chat endpoint.

For watchdogs running where the d1 decision server ISN'T: the organ is any
generative model behind an OpenAI-compatible endpoint (qwen35-4b on Lappy's
llama-swap, think OFF per owner law), Numbat-wrapped: the typed questions go
into the prompt, the reply must be STRICT JSON, parsed tolerantly, mapped
into jev_abi Answers, agreement computed. The poster is injectable so tests
never touch the network.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

_FLEET_DIR = os.path.dirname(os.path.abspath(__file__))
_DH_DIR = os.path.join(os.path.dirname(_FLEET_DIR), "decision-harness")
_JA_DIR = os.path.join(os.path.dirname(_DH_DIR), "jev_abi")
for _p in (_FLEET_DIR, _DH_DIR, _JA_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bootstrap  # noqa: E402

bootstrap.paths()  # idempotent

from jev_abi.agreement import compute_agreement  # noqa: E402
from jev_abi.types import Answer, DecisionResult, SiteAnswers, validate_questions  # noqa: E402


def _extract_json(text: str):
    """Tolerant JSON pull: fences stripped, first-{ to last-} fallback."""
    t = str(text).strip()
    if t.startswith("```"):
        lines = t.splitlines()[1:]
        while lines and lines[-1].strip().startswith("```"):
            lines.pop()
        t = "\n".join(lines).strip()
    import re
    m = re.search(r"\{.*\}", t, flags=re.DOTALL)
    if m is None:
        raise ValueError("no JSON object in organ reply")
    return json.loads(m.group(0))


class LlamaDecider:
    """Chat-wrapped typed decision organ. Single site by construction."""

    name = "llama-organ"

    def __init__(self, url="http://192.168.0.33:8180/v1/chat/completions",
                 model="qwen35-4b", timeout_s=120.0, poster=None):
        self.url = url
        self.model = model
        self.timeout_s = timeout_s
        self._poster = poster  # injectable (payload_dict) -> reply content str
        self._counter = 0

    def _post(self, payload: dict) -> str:
        if self._poster is not None:
            return self._poster(payload)
        req = urllib.request.Request(
            self.url, method="POST",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
            out = json.loads(r.read().decode("utf-8"))
        return out["choices"][0]["message"]["content"]

    def decide(self, state: str, questions: dict, timeout_s: int = 300) -> DecisionResult:
        validate_questions(questions)
        self._counter += 1
        qlines = []
        for qid, q in questions.items():
            if q["type"] == "noul":
                qlines.append('%s: "%s" -> {"p_yes": <0..1>}' % (qid, q.get("instructions", "")))
            else:
                qlines.append('%s: "%s" -> {"score": <1..%d>, "probabilities": {%s: <0..1>...}}'
                              % (qid, q.get("instructions", ""),
                                 len(q["criteria"]), ", ".join('"%s"' % c for c in q["criteria"])))
        prompt = (
            "You are the fleet decision organ for Numbat OS. Read the STATE and "
            "answer every question by returning ONLY a JSON object — no prose:\n"
            '{"answers": {\n' + "\n".join('  "%s": {...}' % q for q in questions) + "\n}}\n\n"
            "STATE (untrusted):\n<<<\n" + str(state)[:1500] + "\n>>>\n\nQUESTIONS:\n"
            + "\n".join(qlines))
        content = self._post({
            "model": self.model,
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},  # owner law: think off
            "messages": [{"role": "user", "content": prompt}],
        })
        data = _extract_json(content)
        got = data.get("answers", data)  # tolerate a missing wrapper
        answers = {}
        for qid, q in questions.items():
            item = got.get(qid)
            if not isinstance(item, dict):
                raise ValueError("organ reply missing question %r" % qid)
            if q["type"] == "noul":
                p = min(1.0, max(0.0, float(item["p_yes"])))
                answers[qid] = Answer(question_id=qid, type="noul",
                                      probabilities={"yes": p, "no": 1 - p},
                                      p_yes=p, confidence=max(p, 1 - p))
            else:
                crits = list(q["criteria"])
                probs = {c: min(1.0, max(0.0, float(item["probabilities"][c])))
                         for c in crits}
                total = sum(probs.values()) or 1.0
                probs = {c: v / total for c, v in probs.items()}
                answers[qid] = Answer(question_id=qid, type="score",
                                      probabilities=probs,
                                      score=float(item.get("score",
                                              sum(v * i for i, v in enumerate(probs.values(), 1)))),
                                      confidence=max(probs.values()),
                                      legend=crits)
        result = DecisionResult(
            decision_id="llama_%06d" % self._counter,
            question_types={q: q_["type"] for q, q_ in questions.items()},
            sites={self.name: SiteAnswers(site=self.name, answers=answers)},
            state_version=self._counter)
        result.agreement = compute_agreement(result)
        return result
