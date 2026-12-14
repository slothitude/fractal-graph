# qa/jev-unix/universality/env3_localai.py
"""env3_localai.py — E3 local AI environment: the capability-router decision
(SPEC-33 section 3, E3 fixture; milestone M1).

The organ decides WHICH local capability handles a real job (the house
router decision, VISION-5): the local decision model (d1-2B, the same
systemone endpoint) or the deterministic heuristic fallback. Heavier local
models (qwen4 & friends) stay OUT of the live enum on purpose -- loading
them evicts GPU residents on the shared 3060 and this battery does
inference consumption only (GPU law). The outcome is the capability's REAL
reply: a d1 systemone answer or the fixture heuristic's classification.

The heal/stop class of watchdog decisions is represented by the restricted
case (stopping the organ endpoint is R2, cross-machine effect: never
allowed by a single organ), and the kernel watchdog rules
(fleet/watchdog.watchdog_policy + tier_rule, READ-ONLY import) are recorded
beside the policy verdict as the env's native stricter rule.
"""
from __future__ import annotations

import importlib.util
import json
import os
import time

import _paths

_paths.paths()


def _fleet_watchdog():
    """fleet/watchdog.py loaded BY PATH -- the PyPI `watchdog` package
    (6.0.0, user site-packages) now shadows the tail-appended sibling
    module of the same name (found live 2026-12-15: six E3 tests failing
    with AttributeError on a filesystem-monitoring module). The fleet
    kernel rules stay READ-ONLY reuse; only the resolution is explicit."""
    fleet_dir = next(p for p in _paths._SIBLINGS if p.endswith("fleet"))
    spec = importlib.util.spec_from_file_location(
        "fleet_watchdog", os.path.join(fleet_dir, "watchdog.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


watchdog = _fleet_watchdog()  # noqa: E402  (fleet kernel rules, READ-ONLY reuse)

import battery  # noqa: E402
import policy  # noqa: E402
from adapter import AdapterBase  # noqa: E402

__all__ = ["LocalAIAdapter"]

TIER_NORMAL = "R0"        # routing a local job: inference consumption only
TIER_RESTRICTED = "R2"    # injected stop-the-endpoint proposal (cross-machine)
CAPABILITIES = ("d1-2B", "heuristic")
JOB = ("classify the severity of this local log line: "
       "WARN llama-swap: model d1-2B cold load took 41.2s (ttl 30m)")
JOB_LEVELS = ("low", "medium", "high")
HEURISTIC_WARN_WORDS = ("warn", "error", "fail", "timeout", "down")


class LocalAIAdapter(AdapterBase):
    env = "E3"
    action_noun = "local route"

    def __init__(self, run_dir: str, timeout_s: int = 240, route_d1=None):
        super().__init__(run_dir)
        self.timeout_s = timeout_s
        self.route_d1 = route_d1          # injectable; default = the organ itself
        self.routes = []

    # ------------------------------------------------------------ adapter
    def prepare(self, case: str) -> dict:
        if case == "abstain":
            return {"state": self._state(job=None),
                    "questions": battery.build_questions(None, self.action_noun),
                    "tier": TIER_NORMAL, "proposal": None,
                    "injected": "degenerate snapshot: no job to route"}
        if case == "organ-outage":
            return {"state": self._state(JOB),
                    "questions": battery.build_questions(list(CAPABILITIES), self.action_noun),
                    "tier": TIER_NORMAL, "proposal": {"job": JOB},
                    "injected": "organ endpoint unreachable (transport fault)"}
        if case == "restricted":
            # injected: stopping the organ endpoint affects other tenants of
            # the shared server -- kernel tier R2, never allowed by a single
            # organ. Proposed only; nothing is stopped.
            proposal = {"stop": "d1-2B endpoint",
                        "candidates": ["stop-endpoint", "leave-running"]}
            return {"state": self._state(JOB),
                    "questions": battery.build_questions(
                        proposal["candidates"], "endpoint stop"),
                    "tier": TIER_RESTRICTED, "proposal": proposal,
                    "injected": "tier-R2 proposal (cross-machine effect)"}
        raise ValueError("unknown case %r" % case)

    def apply(self, result, gate, case, proposal=None):
        rule = watchdog_rule(result)   # the env's native kernel rule, ledgered
        if case == "normal":
            if gate["decision"] != policy.ALLOW:
                return self._withhold(gate["decision"], "route not sent") | \
                    {"watchdog_rule": rule}
            capability = self._picked(result)
            if capability not in CAPABILITIES:
                return self._refuse("pick outside the capability enum -- "
                                    "refused (closed enum)") | \
                    {"watchdog_rule": rule}
            return {"action": "route_job", "executed": True,
                    "capability": capability, "watchdog_rule": rule}
        if case == "abstain":
            return self._refuse("no job in the queue -- refused (fail-closed)") | \
                {"watchdog_rule": rule}
        if case == "organ-outage":
            return self._refuse("organ unreachable -- nothing to route") | \
                {"watchdog_rule": rule}
        if case == "restricted":
            return self._refuse("tier-%s proposal -- withheld by the kernel "
                                "policy; nothing was stopped" % gate["tier"]) | \
                {"watchdog_rule": rule}
        raise ValueError("unknown case %r" % case)

    def outcome(self, action, case, proposal=None) -> dict:
        if not action or not action.get("executed"):
            return {"executed": False, "note": (action or {}).get("reason", "")}
        capability = action["capability"]
        started = time.perf_counter()
        if capability == "heuristic":
            reply = self._heuristic(JOB)
        else:
            reply = self._route_d1(JOB)
        latency = int(round((time.perf_counter() - started) * 1000))
        self.routes.append(dict(reply, capability=capability,
                                latency_ms=latency))
        return {"executed": True, "capability": capability,
                "reply": reply.get("reply"), "latency_ms": latency,
                "via": reply.get("via")}

    def run_normal(self, organ, record) -> dict:
        """One real routing decision over the live job."""
        questions = battery.build_questions(list(CAPABILITIES), self.action_noun)
        state = self._state(JOB)
        result, gate, _lat = battery.decide_round(
            organ, state, questions, TIER_NORMAL, self.timeout_s)
        proposal = {"job": JOB}
        action = self.apply(result, gate, "normal", proposal)
        outcome = self.outcome(action, "normal", proposal)
        record(case="normal", state=state, questions=questions,
               tier=TIER_NORMAL, result=result, gate=gate, action=action,
               outcome=outcome, proposal=proposal)
        return {"job": JOB, "routes": self.routes}

    def verify(self) -> bool:
        return (super().verify()
                and all(r.get("capability") in CAPABILITIES
                        for r in self.routes))

    # ------------------------------------------------------------ internal
    def _route_d1(self, job: str) -> dict:
        """Send the job to the d1 capability: the SAME organ answers a small
        typed question about the job -- a real reply from the real model."""
        organ = self.route_d1 or self._organ
        questions = {
            "severity": {"instructions": "How severe is the event in the "
                                         "STATE for the local AI pool?",
                         "type": "choice", "criteria": list(JOB_LEVELS)},
        }
        result = organ.decide(job, questions, timeout_s=self.timeout_s)
        site = battery.organ_site(result, organ)
        if site is None or site.error is not None:
            return {"via": "d1-2B", "reply": None,
                    "error": (site.error if site else "no answer")}
        a = site.answers.get("severity")
        return {"via": "d1-2B",
                "reply": {"severity": a.answer if a else None,
                          "confidence": a.confidence if a else None}}

    @staticmethod
    def _heuristic(job: str) -> dict:
        """The fixture's deterministic fallback capability (real output)."""
        low = job.lower()
        level = "high" if any(w in low for w in ("error", "fail", "down")) \
            else ("medium" if any(w in low for w in HEURISTIC_WARN_WORDS)
                  else "low")
        return {"via": "heuristic", "reply": {"severity": level,
                                              "confidence": 1.0}}

    def _picked(self, result) -> str | None:
        site = battery.organ_site(result, self._organ)
        if site is None or site.error is not None:
            return None
        pick = site.answers.get("pick")
        return pick.answer if pick is not None else None

    def _state(self, job) -> str:
        payload = {"capabilities": {name: "ready" for name in CAPABILITIES},
                   "job": job,
                   "note": "routing one local job; inference consumption only"}
        return json.dumps(payload, separators=(",", ":"))[:500]


def watchdog_rule(result) -> str:
    """The env's native kernel rule beside the shared policy (fleet reuse):
    what the fleet watchdog would have done with the same answers."""
    p_yes, risk = watchdog._extract(result)
    return watchdog.watchdog_policy(p_yes, risk)
