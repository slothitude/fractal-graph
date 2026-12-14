# qa/jev-unix/universality/organ.py
"""organ.py — the ONE organ under test (SPEC-33 section 3): d1-2B via
/v1/systemone wrapped as a jev_abi Decider.

Universality metric 1: ONE organ instance serves every environment row --
the class carries ZERO environment branches; decide(state, questions) is
the whole surface. The wire law follows the live build as proven by the
gym's Milestone-1 run (jev_typed.py) and the decision-harness typed
decider (drive_d1.py RogTypedDecider):

  request   per-question "instructions" required by this build;
            choice criteria travel as {name: name}; score criteria as an
            ordered array of level names; noul carries no criteria.
  reply     noul   -> {"noul": p}
            choice -> {"probabilities", "choice", "confidence"}
            score  -> {"probabilities" keyed by LEVEL INDEX, "score",
                       "confidence", optional "legend"}
  state     the live server runs a 512-token physical batch: states are
            clamped by the BATTERY/adapter to STATE_MAX_CHARS (the
            jev_typed budget law) and decide() refuses longer ones loudly.

Failure law (spec metric 5): a failed organ call is an error field, never
an exception -- decide() answers a single-site DecisionResult whose only
site carries error=..., and the battery fails closed on it. Only a
malformed REQUEST (the caller's bug) raises jev_abi's ABIError.
"""
from __future__ import annotations

import json
import time
import urllib.request

import _paths

_paths.paths()

from jev_abi.agreement import compute_agreement  # noqa: E402
from jev_abi.types import (  # noqa: E402
    ABIError, Answer, DecisionResult, SiteAnswers, validate_questions)

__all__ = ["SystemOneDecider", "DEFAULT_BASE_URL", "DEFAULT_MODEL",
           "STATE_MAX_CHARS"]

DEFAULT_BASE_URL = "http://192.168.0.33:8180"
DEFAULT_MODEL = "d1-2B"
STATE_MAX_CHARS = 500   # live-batch budget (jev_typed FEATURE_STATE_MAX_CHARS law)


class SystemOneDecider:
    """d1-2B on the shared llama-swap endpoint as a single-voice Decider.

    `transport` is injectable for offline tests: a callable
    (url, payload_or_None) -> parsed body, where payload None means GET.
    Live runs leave it None and the real urllib transport is used.
    """

    def __init__(self, base_url: str = DEFAULT_BASE_URL,
                 model: str = DEFAULT_MODEL, timeout_s: float = 240.0,
                 transport=None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self._transport = transport
        self.uid = "%s@%s#%x" % (model, self.base_url, id(self))
        self.post_calls = 0
        self.errors = 0
        self.last_status: dict = {}

    # ------------------------------------------------------------- surface
    def status(self) -> dict:
        return dict(self.last_status)

    def decide(self, state: str, questions: dict, timeout_s: int = 300
               ) -> DecisionResult:
        validate_questions(questions)
        if not isinstance(state, str) or not state.strip():
            raise ABIError("state must be a non-empty string")
        if len(state) > STATE_MAX_CHARS:
            raise ABIError("state is %d chars, over the live batch budget %d "
                           "-- the adapter must summarise (fixture law)"
                           % (len(state), STATE_MAX_CHARS))
        self._counter = getattr(self, "_counter", 0) + 1
        decision_id = "uni_%06d" % self._counter
        started = time.perf_counter()
        try:
            reply = self._send({"model": self.model, "state": state,
                                "questions": self._wire(questions)})
            site = self._site_from_reply(reply, questions)
        except Exception as exc:            # transport or reply fault
            self.errors += 1
            message = "%s: %s" % (type(exc).__name__, exc)
            self.last_status = {"organ": self.model, "decision_id": decision_id,
                                "ok": False, "error": message,
                                "latency_ms": self._ms(started)}
            site = SiteAnswers(site=self.model, answers={}, error=message)
            return self._result(decision_id, questions, site, started)
        self.last_status = {"organ": self.model, "decision_id": decision_id,
                            "ok": True, "error": None,
                            "latency_ms": self._ms(started)}
        return self._result(decision_id, questions, site, started)

    def health(self) -> dict:
        """The live-row gate evidence: /health answers and the model is
        listed by /v1/models. Never raises."""
        out = {"base_url": self.base_url, "model": self.model,
               "health_ok": False, "model_listed": False, "detail": ""}
        try:
            body = self._get(self.base_url + "/health")
            out["health_ok"] = "ok" in str(body).lower()
            models = self._get(self.base_url + "/v1/models")
            ids = [str(m.get("id")) for m in models.get("data", [])]
            out["model_listed"] = self.model in ids
            out["detail"] = "models: %s" % ", ".join(ids)
        except Exception as exc:
            out["detail"] = "%s: %s" % (type(exc).__name__, exc)
        return out

    # ------------------------------------------------------------ internals
    def _ms(self, started: float) -> int:
        return int(round((time.perf_counter() - started) * 1000))

    def _send(self, payload: dict) -> dict:
        self.post_calls += 1
        url = self.base_url + "/v1/systemone"
        if self._transport is not None:
            return self._transport(url, payload)
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json"},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout_s) as response:
            return json.loads(response.read().decode("utf-8"))

    def _get(self, url: str):
        if self._transport is not None:
            return self._transport(url, None)
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=min(self.timeout_s, 30)) as response:
            raw = response.read().decode("utf-8")
        try:
            return json.loads(raw)
        except ValueError:
            return raw

    @staticmethod
    def _wire(questions: dict) -> dict:
        """jev_abi question shape -> this build's wire shape (zero env
        branches: the mapping depends only on the question type)."""
        out = {}
        for qid, q in questions.items():
            entry = {"instructions": str(q.get("instructions", "")),
                     "type": q["type"]}
            if q["type"] == "choice":
                entry["criteria"] = {str(c): str(c) for c in q["criteria"]}
            elif q["type"] == "score":
                entry["criteria"] = [str(c) for c in q["criteria"]]
            out[str(qid)] = entry
        return out

    def _site_from_reply(self, reply, questions: dict) -> SiteAnswers:
        if not isinstance(reply, dict):
            raise ValueError("systemone reply is not an object")
        answers = reply.get("answers")
        if not isinstance(answers, dict) or not answers:
            raise ValueError("systemone reply missing answers")
        parsed = {}
        missing = []
        for qid, question in questions.items():
            item = answers.get(str(qid))
            if item is None:
                missing.append(str(qid))
                continue
            parsed[str(qid)] = self._answer(str(qid), question, item)
        if missing:
            raise ValueError("systemone reply missing question ids %s"
                             % sorted(missing))
        return SiteAnswers(site=self.model, answers=parsed)

    @staticmethod
    def _answer(qid: str, question: dict, item) -> Answer:
        if not isinstance(item, dict):
            raise ValueError("answer for %r is not an object" % qid)
        qtype = question["type"]
        if qtype == "noul":
            p = float(item["noul"])
            return Answer(question_id=qid, type="noul",
                          probabilities={"yes": p, "no": 1.0 - p},
                          p_yes=p, confidence=max(p, 1.0 - p))
        probs_raw = item.get("probabilities")
        if not isinstance(probs_raw, dict) or not probs_raw:
            raise ValueError("answer for %r missing probabilities" % qid)
        if qtype == "choice":
            probs = {str(k): float(v) for k, v in probs_raw.items()}
            top = max(probs, key=probs.get)
            chosen = str(item.get("choice", top))
            return Answer(question_id=qid, type="choice", probabilities=probs,
                          answer=chosen,
                          confidence=float(item.get("confidence",
                                                    probs.get(chosen, probs[top]))))
        # score: probabilities keyed by level index into the criteria order
        crits = [str(c) for c in question["criteria"]]
        by_level = {}
        for k, v in probs_raw.items():
            by_level[crits[int(k)]] = float(v)
        top = max(by_level, key=by_level.get)
        return Answer(question_id=qid, type="score", probabilities=by_level,
                      score=float(item.get("score", 0.0)), answer=top,
                      confidence=float(item.get("confidence", 0.0)),
                      legend=crits)

    def _result(self, decision_id, questions, site, started) -> DecisionResult:
        result = DecisionResult(
            decision_id=decision_id,
            question_types={q: q_["type"] for q, q_ in questions.items()},
            sites={self.model: site},
            state_version=getattr(self, "_counter", 0))
        result.agreement = compute_agreement(result)
        return result
