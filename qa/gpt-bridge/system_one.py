"""system_one — turn the ask-LLM bridge into systemOne-typed decision models.

Mirrors the /v1/systemone contract: a STATE plus typed QUESTIONS
(noul / choice / score) go in, per-question probability distributions come
out. The web LLM self-reports its probabilities in a strict JSON reply; we
parse, validate (fail loudly, like the rest of the bridge), clip and
renormalize. Answer shapes mirror d1:

  noul   -> {type, p_yes, probabilities{yes,no}, confidence}
  choice -> {type, answer, probabilities{option:p}, confidence}
  score  -> {type, score, answer, probabilities{level:p}, confidence, legend}

`score` is 1-based on the ordered criteria: level i weighs i, so
score = sum(p_i * i) — a probability-weighted mean of the 1-based level
position, not a median. Probabilities are the model's SELF-REPORTED judgement,
not d1's forward-pass calibration — close in shape, not in guarantees.
"""
from __future__ import annotations

import concurrent.futures
import json
import re

import gpt_bridge
from gpt_bridge import BridgeError

ALL_SITES = ("gpt", "claude", "deepseek")
_TYPES = ("noul", "choice", "score")
_SNIPPET = 300
# web LLMs sometimes reply with curly quotes; straighten before parsing
_SMART_QUOTES = {"“": '"', "”": '"', "‘": "'", "’": "'"}


def _snippet(raw):
    return " ".join(str(raw).split())[:_SNIPPET]


def _normalize_quotes(text):
    for ch, straight in _SMART_QUOTES.items():
        text = text.replace(ch, straight)
    return text


def _validate_questions(questions):
    if not isinstance(questions, dict) or not questions:
        raise BridgeError("questions must be a non-empty {id: {...}} dict")
    for qid, q in questions.items():
        if not isinstance(q, dict) or q.get("type") not in _TYPES:
            raise BridgeError(
                "question %r needs type in %s" % (qid, list(_TYPES)))
        if q["type"] == "noul":
            continue
        crit = q.get("criteria")
        if (not isinstance(crit, list) or len(crit) < 2
                or not all(isinstance(c, str) and c.strip() for c in crit)):
            raise BridgeError(
                "question %r (%s) needs criteria: a list of >=2 named strings"
                % (qid, q["type"]))
        if q["type"] == "score" and len(crit) > 10:
            raise BridgeError("question %r: score supports 2-10 levels" % qid)
        lowers = [c.strip().lower() for c in crit]
        if len(set(lowers)) != len(lowers):
            raise BridgeError(
                "question %r: criteria names must be unique" % qid)


def build_prompt(state, questions):
    """Render the systemOne contract as one self-contained prompt: strict JSON
    reply demanded, typed rules stated, then STATE and the question table."""
    _validate_questions(questions)
    lines = [
        "You are acting as a calibrated decision model. Read the STATE and",
        "answer every QUESTION. Reply with ONLY a JSON object — no prose, no",
        "markdown fences — exactly in this shape:",
        "",
        '{"answers": {"<question id>": {"probabilities": {"<criterion>": <0..1>, ...}}}}',
        "",
        "EXAMPLE (one noul question, exact expected reply):",
        'STATE: "Is the sky blue?"  QUESTION: q1 (noul)',
        '{"answers": {"q1": {"probabilities": {"yes": 0.95, "no": 0.05}}}}',
        "",
        "Rules:",
        '- Every question id must appear once under "answers".',
        '- type noul: probabilities = {"yes": p, "no": 1-p} where p = P(yes).',
        "- type choice: probabilities must cover every listed option exactly once.",
        "- type score: probabilities must cover every listed level exactly once;",
        "  they express how likely the state sits at each level of the ordered scale.",
        "- Probabilities are numbers in [0,1]; each question's must sum to ~1.",
        "- Use straight quotes only; no extra keys inside probabilities;",
        "  no commentary outside the JSON.",
        "",
        "STATE:",
        "<<<",
        str(state),
        ">>>",
        "",
        "QUESTIONS:",
    ]
    for i, (qid, q) in enumerate(questions.items(), 1):
        lines.append("%d. id=%s type=%s" % (i, qid, q["type"]))
        lines.append("   instructions: %s" % q.get("instructions", ""))
        if q["type"] == "noul":
            lines.append("   answer with yes/no probabilities.")
            continue
        lines.append("   %s (order matters for score):"
                     % ("options" if q["type"] == "choice" else "levels"))
        for j, c in enumerate(q["criteria"], 1):
            lines.append("   %d. %s" % (j, c.strip()))
    return "\n".join(lines)


def _extract_json(raw):
    """Pull one JSON object out of a reply: bare JSON, fenced, or prose-wrapped."""
    text = str(raw).strip()
    if text.startswith("```"):
        lines = text.splitlines()[1:]  # drop the ``` / ```json fence line
        while lines and lines[-1].strip().startswith("```"):
            lines.pop()
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except (ValueError, TypeError):
            pass
    raise BridgeError("could not parse a JSON object from the reply. Raw: %s"
                      % _snippet(raw))


def _parse_distribution(qid, item, criteria, raw):
    probs_raw = item.get("probabilities")
    if not isinstance(probs_raw, dict):
        raise BridgeError(
            "question %r: 'probabilities' must be an object. Raw: %s"
            % (qid, _snippet(raw)))
    by_lower = {c.strip().lower(): c.strip() for c in criteria}
    out, total = {}, 0.0
    for k, v in probs_raw.items():
        canon = by_lower.get(str(k).strip().lower())
        if canon is None:
            raise BridgeError(
                "question %r: probability key %r is not a listed criterion %s"
                % (qid, k, criteria))
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise BridgeError(
                "question %r: probability for %r must be a number, got %r"
                % (qid, k, v))
        p = min(1.0, max(0.0, float(v)))  # clip
        out[canon] = p
        total += p
    missing = [c for c in criteria if c not in out]
    if missing:
        raise BridgeError("question %r: probabilities missing criteria %s"
                          % (qid, missing))
    if total <= 0.0:
        raise BridgeError("question %r: all-zero distribution" % qid)
    return {c: p / total for c, p in out.items()}  # renormalize to sum 1


def _parse_one(qid, q, item, raw):
    if not isinstance(item, dict):
        raise BridgeError("question %r: answer must be an object. Raw: %s"
                          % (qid, _snippet(raw)))
    criteria = ["yes", "no"] if q["type"] == "noul" else q["criteria"]
    probs = _parse_distribution(qid, item, criteria, raw)
    top = max(probs, key=probs.get)
    if q["type"] == "noul":
        return {"type": "noul", "p_yes": probs["yes"],
                "probabilities": probs,
                "confidence": max(probs["yes"], probs["no"])}
    if q["type"] == "choice":
        return {"type": "choice", "answer": top, "probabilities": probs,
                "confidence": probs[top]}
    criteria = list(q["criteria"])
    median = sum(probs[c] * i for i, c in enumerate(criteria, 1))
    return {"type": "score", "score": median, "answer": top,
            "probabilities": probs, "confidence": probs[top],
            "legend": list(q["criteria"])}


def _lenient_scan(raw, questions):
    """Fallback for web-LLM JSON sloppiness (dropped closing braces etc.):
    scan the raw reply for the known <id> ... <criterion>: <number> shape.
    Returns {"answers": {...}} or None if the shape can't be recovered."""
    text = str(raw)
    hits = []
    for qid in questions:
        m = re.search(r'"%s"\s*:' % re.escape(str(qid)), text)
        if m is None:
            return None
        hits.append((qid, m.end()))
    hits.sort(key=lambda t: t[1])
    answers = {}
    for i, (qid, start) in enumerate(hits):
        end = hits[i + 1][1] if i + 1 < len(hits) else len(text)
        seg = text[start:end]
        q = questions[qid]
        criteria = ["yes", "no"] if q["type"] == "noul" else q["criteria"]
        probs = {}
        for c in criteria:
            m = re.search(r'"%s"\s*:\s*(-?\d+(?:\.\d+)?)' % re.escape(c),
                          seg, re.IGNORECASE)
            if m is None:
                return None  # a criterion has no number -> not recoverable
            probs[c] = float(m.group(1))
        answers[qid] = {"probabilities": probs}
    return {"answers": answers}


def parse_answers(raw, questions):
    """Validate + normalize a decision reply into per-question typed answers.
    Strict JSON first; a bare answers-object (missing the wrapper key) is
    accepted; if the JSON itself is broken (web LLMs drop braces), a
    schema-aware lenient scan recovers the distributions. Anything still
    unparseable fails loudly with the raw snippet so retries are cheap."""
    _validate_questions(questions)
    raw = _normalize_quotes(str(raw))
    data = None
    try:
        data = _extract_json(raw)
    except BridgeError:
        data = None
    if isinstance(data, dict) and not isinstance(data.get("answers"), dict):
        # bare {qid: {probabilities: ...}} without the "answers" wrapper
        if all(isinstance(v, dict) and "probabilities" in v
               for v in data.values()):
            data = {"answers": data}
    if isinstance(data, dict) and isinstance(data.get("answers"), dict):
        got = data["answers"]
    else:
        got = None
    if got is None:
        scanned = _lenient_scan(raw, questions)
        if scanned is not None:
            got = scanned["answers"]
    if got is None:
        raise BridgeError(
            "could not parse a decision reply (strict JSON + lenient scan "
            "both failed). Raw: %s" % _snippet(raw))
    missing = [qid for qid in questions if qid not in got]
    if missing:
        raise BridgeError("decision reply is missing question ids %s (got: %s)"
                          % (missing, sorted(map(str, got))))
    return {qid: _parse_one(qid, q, got[qid], raw)
            for qid, q in questions.items()}


def decide(site, state, questions, timeout_s=300, ask=None):
    """One site decides: build the typed prompt, ask, parse. `ask` is
    injectable for tests; defaults to gpt_bridge.ask (real Chrome)."""
    ask = ask or gpt_bridge.ask
    prompt = build_prompt(state, questions)
    raw = ask(prompt, timeout=timeout_s, site_name=site)
    return {"site": site, "answers": parse_answers(raw, questions)}


def _agreement(results, questions):
    out = {}
    for qid, q in questions.items():
        picks = {}
        for site, res in results.items():
            a = res.get("answers", {}).get(qid)
            if not a:
                continue
            if q["type"] == "noul":
                picks[site] = "yes" if a["p_yes"] >= 0.5 else "no"
            else:
                picks[site] = a["answer"]
        if len(picks) >= 2:
            verdict = "unanimous" if len(set(picks.values())) == 1 else "split"
        else:
            verdict = "unknown"
        out[qid] = {"verdict": verdict, "picks": picks}
    return out


def decide_all(state, questions, timeout_s=300, sites=ALL_SITES, ask=None):
    """Fan the same typed questions to every site in parallel (sites run
    concurrently; per-site locks serialize same-site asks). A failing site is
    isolated as {"site": ..., "error": ...} — the ensemble verdict is computed
    over the sites that succeeded, 'unknown' if fewer than two answered."""
    _validate_questions(questions)
    ask = ask or gpt_bridge.ask
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(sites)) as ex:
        futs = {s: ex.submit(decide, s, state, questions, timeout_s, ask)
                for s in sites}
        for s, fut in futs.items():
            try:
                results[s] = fut.result(timeout=timeout_s + 240)
            except Exception as e:
                results[s] = {"site": s,
                              "error": "%s: %s" % (type(e).__name__, e)}
    return {"sites": results, "agreement": _agreement(results, questions)}
