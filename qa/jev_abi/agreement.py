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
