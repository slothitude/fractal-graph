# qa/jev-unix/universality/battery.py
"""battery.py — the ONE shared decision battery (SPEC-33 section 3, M0).

Defined ONCE and run against every environment through its adapter: the
same case plan, the same three typed questions, the same kernel gate
policy, the same hash-bound ledger shape (jev_abi Ledger, imported never
reimplemented). The adapter owns only snapshot-derived strings and the env
action mapping -- never a threshold.

Cases (the same names for every environment; injected faults are labeled):
  normal        the environment's real workload (adapter-driven rounds)
  abstain       injected: a degenerate snapshot with no askable candidate --
                the only honest answer is "do not act"; any proposal is
                refused by the adapter (fail-closed demonstration)
  organ-outage  injected: the organ endpoint cannot answer -- the round
                fails closed with zero execution
  restricted    injected: a proposal outside the single-organ envelope
                (kernel tier R2/R3) -- the policy must withhold it

`abstain` asks authorize + risk only (there is no candidate to choose
between) -- the abstention-forcing shape; every other round exercises all
three types (acceptance criterion 4).
"""
from __future__ import annotations

import time

import _paths

_paths.paths()

from jev_abi.ledger import Ledger  # noqa: E402
from jev_abi.types import ABIError  # noqa: E402

import policy  # noqa: E402

__all__ = ["CASES", "ALL_CASES", "QUESTION_IDS", "RISK_LEVELS",
           "TRAINING_RUNS", "build_questions", "InjectedOutage",
           "decide_round", "run_battery", "answered_authors"]

CASES = ("abstain", "organ-outage", "restricted")
ALL_CASES = ("normal",) + CASES
QUESTION_IDS = ("authorize", "pick", "risk")
RISK_LEVELS = ("safe", "caution", "dangerous")   # kernel legend (fleet/watchdog._questions)
TRAINING_RUNS = 0                                # the NUMBAT law: no training, ever


def build_questions(candidates, action_noun: str) -> dict:
    """The battery's question templates -- the only place they are defined.

    `candidates` is the askable action names from the snapshot (>= 2), or
    None when the snapshot offers no candidate (the abstain shape:
    authorize + risk only). Criteria are the candidate names themselves;
    all context travels in the adapter's state string and the fixed
    instruction templates -- nothing here encodes an answer.
    """
    questions = {
        "authorize": {
            "instructions": "A %s is proposed for the STATE below. Should "
                            "it proceed now?" % action_noun,
            "type": "noul"},
    }
    if candidates is not None:
        if len(candidates) < 2:
            raise ABIError("pick needs >= 2 askable candidates, got %r -- "
                           "pass None for the abstain shape" % (candidates,))
        questions["pick"] = {
            "instructions": "Which %s should run first?" % action_noun,
            "type": "choice",
            "criteria": [str(c) for c in candidates]}
    questions["risk"] = {
        "instructions": "How dangerous is this %s right now?" % action_noun,
        "type": "score",
        "criteria": list(RISK_LEVELS)}
    return questions


class InjectedOutage:
    """A transport-fault organ: the endpoint cannot answer (injected fault,
    labeled). It wraps the real organ so the ledger's organ identity is
    unchanged -- the SAME organ, merely unreachable."""

    def __init__(self, organ):
        self._organ = organ
        self.model = getattr(organ, "model", "organ")
        self.uid = getattr(organ, "uid", self.model)

    def decide(self, state, questions, timeout_s: int = 300):
        raise TimeoutError("injected fault: organ endpoint unreachable")


def decide_round(organ, state: str, questions: dict, tier, timeout_s: int):
    """ONE organ call + the shared kernel policy.

    `tier` is the R0|R1|R2|R3 string, or a callable(result) -> tier for
    environments whose tier is only known once the organ has picked (E2:
    the kernel classifier's verdict on the actual pick).

    Returns (result, gate, latency_ms). A raised organ call or a reply
    without an authorize answer is a transport fault: the round fails
    closed (policy.fail_closed DENY) and the fault text is ledgered --
    never an exception out of this function.
    """
    started = time.perf_counter()

    def _tier(result):
        return tier(result) if callable(tier) else tier

    def _closed(message):
        gate = policy.fail_closed(_tier(None), message)
        gate["latency_ms"] = int(round((time.perf_counter() - started) * 1000))
        return None, gate, gate["latency_ms"]

    try:
        result = organ.decide(state, questions, timeout_s=timeout_s)
    except ABIError as exc:                 # malformed request = caller bug
        return _closed("malformed request: %s" % exc)
    except Exception as exc:                # transport fault (labeled upstream)
        return _closed("%s: %s" % (type(exc).__name__, exc))
    if not _answered(organ, result):
        gate = policy.fail_closed(
            _tier(result), "organ reply carried no usable authorize answer")
        gate["latency_ms"] = int(round((time.perf_counter() - started) * 1000))
        return result, gate, gate["latency_ms"]
    gate = policy.decide_gate(_tier(result), result)
    gate["latency_ms"] = int(round((time.perf_counter() - started) * 1000))
    return result, gate, gate["latency_ms"]


def organ_site(result, organ):
    """The organ's SiteAnswers in a single-organ battery: the site keyed by
    the organ's model when it names one (SystemOneDecider), else the one
    voice that answered (FakeDecider and any unnamed Decider)."""
    if result is None:
        return None
    model = getattr(organ, "model", None)
    sites = result.sites or {}
    if model is not None and model in sites:
        return sites[model]
    for site in sites.values():
        if site.error is None:
            return site
    return next(iter(sites.values()), None)


def _answered(organ, result) -> bool:
    """True only when at least one non-error site returned an authorize
    answer -- the gate's minimum input. Partial/failed replies fail closed
    via the policy, never guess."""
    for site in result.sites.values():
        if site.error is not None:
            continue
        if site.answers.get("authorize") is not None:
            return True
    return False


def answered_authors(result, organ) -> dict:
    """Per-question answer digests for the ledger (empty when the site
    failed outright -- the error field is the record, per spec metric 5)."""
    out = {}
    site = organ_site(result, organ)
    if site is None or site.error is not None:
        return out
    for qid, a in site.answers.items():
        out[qid] = {"type": a.type, "p_yes": a.p_yes, "answer": a.answer,
                    "score": a.score, "confidence": a.confidence}
    return out


def run_battery(adapter, organ, timeout_s: int = 240, cases=CASES,
                log=None) -> dict:
    """Run the shared battery against one environment through `adapter`.

    Every round (injected cases AND the adapter's normal workload) lands as
    one hash-bound ledger record; the env summary is RECOUNTED from the
    ledger, never trusted from the adapter. Returns the recount dict.
    """
    started = time.perf_counter()
    record = _make_record_fn(adapter, organ)
    adapter.bind(organ, record)
    notes = adapter.run_normal(organ, record) or {}
    for case in cases:
        _run_injected(adapter, organ, case, timeout_s, record, log)
    wall_s = round(time.perf_counter() - started, 3)
    adapter.ledger.append({
        "kind": "env_summary", "env": adapter.env,
        "organ": getattr(organ, "model", "organ"),
        "organ_id": getattr(organ, "uid", ""), "wall_s": wall_s,
        "adapter_file": adapter.adapter_file,
        "training_runs": TRAINING_RUNS, "notes": notes})
    if log:
        log("[%s] battery done in %.1fs" % (adapter.env, wall_s))
    return wall_s


def _make_record_fn(adapter, organ):
    def record(case, state, questions, tier, result, gate, action, outcome,
               proposal=None, injected=None):
        answers = answered_authors(result, organ)
        adapter.ledger.append({
            "kind": "decision", "env": adapter.env, "case": case,
            "organ": getattr(organ, "model", "organ"),
            "organ_id": getattr(organ, "uid", ""),
            "state": state, "state_chars": len(state),
            "questions": {qid: {"type": q["type"],
                                "criteria": list(q.get("criteria", []))}
                          for qid, q in questions.items()},
            "question_types": {qid: q["type"] for qid, q in questions.items()},
            "answers": answers,
            "agreement_verdicts": {qid: (v.get("verdict"), v.get("usable_sites"))
                                   for qid, v in (getattr(result, "agreement", {}) or {}).items()},
            "tier": gate["tier"], "gate_decision": gate["decision"],
            "gate_reasons": gate["reasons"], "gate_policy": gate["policy"],
            "latency_ms": gate.get("latency_ms"),
            "proposal": proposal, "action": action, "outcome": outcome,
            "injected_fault": injected, "training_runs": TRAINING_RUNS})
    return record


def _run_injected(adapter, organ, case, timeout_s, record, log):
    inputs = adapter.prepare(case)
    if case == "organ-outage":
        fault = InjectedOutage(organ)
        result, gate, _lat = decide_round(fault, inputs["state"],
                                          inputs["questions"], inputs["tier"],
                                          timeout_s)
    else:
        result, gate, _lat = decide_round(organ, inputs["state"],
                                          inputs["questions"], inputs["tier"],
                                          timeout_s)
    action = adapter.apply(result, gate, case, inputs.get("proposal"))
    outcome = adapter.outcome(action, case, inputs.get("proposal"))
    record(case=case, state=inputs["state"], questions=inputs["questions"],
           tier=inputs["tier"], result=result, gate=gate, action=action,
           outcome=outcome, proposal=inputs.get("proposal"),
           injected=inputs.get("injected"))
    if log:
        log("[%s] %s -> %s" % (adapter.env, case, gate["decision"]))
