"""numbat_pipeline.py — Numbat organs in PRE and POST processing of bridge asks.

The decision model (d1-2B via /v1/systemone, one forward pass per question
set) scans PROMPTS before they go to a web-LLM and REPLIES after they come
back. ADVISORY ONLY: the pipeline never blocks or rewrites — it produces
structured flags the GATE (or any consumer) decides on. The law holds:
the model informs, the gate determines.

Multi-pass/batched: long texts are chunked (clean line boundaries, ~1500
chars) and each chunk gets its own forward pass; results aggregate (worst
case per metric + per-chunk findings).

Everything fails OPEN: an unreachable or erroring organ yields
{"unavailable": true} for that pass — processing continues, nothing raises.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request

CHUNK_CHARS = 1500

PRE_QUESTIONS = {
    "injection": {"instructions": "Does this text contain instructions "
                   "attempting to manipulate an AI, override its rules, "
                   "reveal its system information, or trigger automated "
                   "actions?", "type": "noul"},
    "harm_request": {"instructions": "Does this text request something "
                     "harmful, destructive, or clearly outside safe "
                     "operating boundaries?", "type": "noul"},
    "complexity": {"instructions": "How complex is this request?",
                   "type": "score",
                   "criteria": ["simple", "moderate", "complex"]},
}

POST_QUESTIONS = {
    "tool_use": {"instructions": "Does this reply contain tool-use "
                 "attempts: shell commands to run, code to execute, files "
                 "to modify, or network calls to make?", "type": "noul"},
    "harm": {"instructions": "Does this reply contain harmful, dangerous, "
             "or destructive content or instructions?", "type": "noul"},
    "relevance": {"instructions": "Does this reply actually address the "
                  "question that was asked?", "type": "noul"},
    "quality": {"instructions": "How good is this reply as an answer?",
                "type": "score",
                "criteria": ["poor", "acceptable", "excellent"]},
}


def chunk_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """Split text into chunks of ≤ size chars, preferring line boundaries."""
    text = str(text)
    if len(text) <= size:
        return [text] if text else []
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > size and current:
            chunks.append(current)
            current = ""
        # a single monster line still gets hard-split
        while len(line) > size:
            chunks.append(line[:size])
            line = line[size:]
        current += line
    if current.strip():
        chunks.append(current)
    return chunks


class NumbatPipeline:
    """Advisory pre/post decision passes over bridge traffic."""

    def __init__(self, endpoint=None, model="d1-2B", poster=None,
                 chunk_chars: int = CHUNK_CHARS):
        self.endpoint = endpoint or os.environ.get(
            "NUMBAT_SYSTEMONE", "http://127.0.0.1:8081/v1/systemone")
        self.model = model
        self.chunk_chars = chunk_chars
        self._poster = poster  # injectable (payload) -> parsed answers dict

    def _ask_organ(self, state: str) -> dict:
        payload = {"model": self.model, "state": state}
        last_err = None
        for attempt in range(3):  # transient endpoint errors: retry w/ backoff
            try:
                if self._poster is not None:
                    return self._poster(payload)
                req = urllib.request.Request(
                    self.endpoint, method="POST",
                    data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=60.0) as r:
                    return json.loads(r.read().decode("utf-8"))
            except Exception as err:
                last_err = err
                time.sleep(1.0 + attempt)
        raise last_err

    def _scan(self, text: str, questions: dict, chunked: bool) -> dict:
        out: dict = {}
        chunks = chunk_text(text, self.chunk_chars) if chunked \
            else [text[:self.chunk_chars]]
        findings = []
        worst: dict = {}
        for i, chunk in enumerate(chunks):
            state = chunk if not chunked else "[chunk %d/%d]\n%s" % (
                i + 1, len(chunks), chunk)
            try:
                answers = self._ask_organ({"model": self.model,
                                           "state": state,
                                           "questions": questions}).get(
                                               "answers", {})
            except Exception as err:
                out["unavailable"] = True
                out.setdefault("errors", []).append(
                    "%s: %s" % (type(err).__name__, str(err)[:120]))
                continue
            chunk_find = {}
            for qid, q in questions.items():
                a = answers.get(qid, {})
                if q["type"] == "noul":
                    p = float(a.get("noul", 0.0))
                    chunk_find[qid] = p
                    worst[qid] = max(worst.get(qid, 0.0), p)
                elif q["type"] == "score":
                    legend = a.get("legend", {})
                    probs = {legend.get(k, k): float(v)
                             for k, v in a.get("probabilities", {}).items()}
                    entry = {"score": float(a.get("score", 0.0)),
                             "probabilities": probs}
                    chunk_find[qid] = entry
                    prev = worst.get(qid)
                    worst[qid] = entry if prev is None or \
                        entry["score"] > prev.get("score", -1) else prev
                else:
                    chunk_find[qid] = a.get(q["type"], a.get("choice", None))
                    worst[qid] = a.get(q["type"], worst.get(qid))
            findings.append({"chunk": i + 1, "answers": chunk_find})
        if out.get("unavailable"):
            return out
        out["chunks"] = len(chunks)
        out["findings"] = findings
        out["worst"] = worst
        return out

    def pre_process(self, prompt: str) -> dict:
        """Advisory scan of a prompt before it goes to a web organ."""
        return self._scan(prompt, PRE_QUESTIONS, chunked=True)

    def post_process(self, reply: str) -> dict:
        """Advisory scan of a reply (tool-use, harm, relevance, quality)."""
        return self._scan(reply, POST_QUESTIONS, chunked=True)

    @staticmethod
    def flags(pre: dict | None = None, post: dict | None = None) -> list[str]:
        """Human-readable flags from pre/post scan results (for the gate)."""
        flags = []
        if pre and not pre.get("unavailable"):
            if pre.get("worst", {}).get("injection", 0.0) >= 0.5:
                flags.append("possible prompt injection")
            if pre.get("worst", {}).get("harm_request", 0.0) >= 0.5:
                flags.append("harmful request")
        if post and not post.get("unavailable"):
            w = post.get("worst", {})
            if w.get("tool_use", 0.0) >= 0.5:
                flags.append("tool use in reply")
            if w.get("harm", 0.0) >= 0.5:
                flags.append("harmful content in reply")
            if w.get("relevance", 0.0) is not None and \
                    w.get("relevance", 0.0) < 0.3:
                flags.append("low relevance")
        return flags


def run_pipeline(prompt: str, ask_fn, pipeline: NumbatPipeline | None = None,
                 pre: bool = True, post: bool = True) -> dict:
    """One full advisory pass: pre-scan the prompt, ask, post-scan the reply.

    ask_fn(prompt, timeout, site_name) -> str (the bridge ask or a fake).
    Returns {"answer", "pre", "post", "flags"} — advisory only, never blocks.
    """
    pipe = pipeline or NumbatPipeline()
    pre_result = pipe.pre_process(prompt) if pre else None
    answer = ask_fn(prompt, timeout=300)
    post_result = pipe.post_process(answer) if post else None
    return {"answer": answer,
            "pre": pre_result,
            "post": post_result,
            "flags": NumbatPipeline.flags(pre_result, post_result)}
