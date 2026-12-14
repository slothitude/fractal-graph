# qa/jev-unix/universality/env1_gym.py
"""env1_gym.py — E1 virtual computer: the jev-unix gym driven by the ONE organ
(SPEC-33 section 3, E1 fixture).

The adapter IS a gym DecisionController: the Simulator calls choose(snapshot)
on its decision ticks and each call runs one battery round -- state digest,
the three shared questions, the kernel gate, then the organ's pick becomes
the cpu-domain ranking. The other three domains pass through empty so the
Simulator's own documented default ordering covers them (the gym's code
path, not an adapter rule). When the gate withholds the organ's ranking,
the adapter hands the simulator the askable candidates in snapshot
canonical order -- no organ input, recorded as withheld, one organ call per
decision tick either way.

READ-ONLY reuse: jev_os_gym is imported, never copied; the gym's native
episode ledger lands beside this env's universality ledger and the
episode_summary result is copied into it as an env_event record. Tier law:
simulated scheduling touches no real resource -> R0.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import _paths

_paths.paths()

import jev_os_gym as gym  # noqa: E402  (READ-ONLY reuse)

import battery  # noqa: E402
import policy  # noqa: E402
from adapter import AdapterBase  # noqa: E402

__all__ = ["GymAdapter"]

DOMAINS = ("admit", "cpu", "disk", "network")
PICK_LIMIT = 6            # askable candidates per round (transport budget, not a policy threshold)
STATE_MAX_CHARS = 500     # battery/organ transport law
TIER_NORMAL = "R0"        # simulated scheduling: no real-world side effect
TIER_RESTRICTED = "R2"    # injected telemetry-export proposal (network/outside)


class GymAdapter(AdapterBase):
    env = "E1"
    action_noun = "task run"
    name = "universality_e1"   # the gym ledger's controller tag (DecisionController shape)

    def __init__(self, run_dir: str, seed: int = 4400, max_ticks: int = 300,
                 decision_interval: int = 4, timeout_s: int = 240):
        super().__init__(run_dir)
        self.seed = seed
        self.max_ticks = max_ticks
        self.interval = max(1, decision_interval)
        self.timeout_s = timeout_s
        self.rankings = {d: [] for d in DOMAINS}
        self.tick = 0
        self.episode_result = None

    # -------------------------------------------------- DecisionController
    def choose(self, s: dict) -> dict:
        """One battery round per decision tick (the Simulator drives).

        The battery asks ONE pick per snapshot; the adapter targets it at
        the decision domain that actually has askable candidates, in a
        fixed order (admit -> cpu -> disk -> network). Admit goes first
        because the Simulator itself has no default for it -- admission is
        the env's bottleneck -- and the organ's ranking lands on THAT
        domain while the others pass through empty to the Simulator's own
        documented defaults. Fixture vocabulary, not a threshold.
        """
        self.tick = s["tick"]
        domain, candidates = self._domain_and_candidates(s)
        questions = battery.build_questions(
            candidates if len(candidates) >= 2 else None, self.action_noun)
        state = self._state_digest(s, candidates)
        result, gate, _lat = battery.decide_round(
            self._organ, state, questions, TIER_NORMAL, self.timeout_s)
        proposal = {"candidates": candidates, "domain": domain}
        action = self.apply(result, gate, "normal", proposal)
        outcome = self.outcome(action, "normal", proposal)
        self._record(case="normal", state=state, questions=questions,
                     tier=TIER_NORMAL, result=result, gate=gate,
                     action=action, outcome=outcome, proposal=proposal)
        return self.rankings

    # ------------------------------------------------------------ adapter
    def prepare(self, case: str) -> dict:
        if case == "abstain":
            # injected: a degenerate snapshot -- no runnable, no ready, no
            # I/O wait. There is nothing to choose; authorize + risk only.
            return {"state": self._null_digest(),
                    "questions": battery.build_questions(None, self.action_noun),
                    "tier": TIER_NORMAL, "proposal": None,
                    "injected": "degenerate snapshot: no askable candidate"}
        if case == "organ-outage":
            candidates = ["T001", "T002"]
            return {"state": self._null_digest(),
                    "questions": battery.build_questions(candidates, self.action_noun),
                    "tier": TIER_NORMAL,
                    "proposal": {"candidates": candidates, "domain": "cpu"},
                    "injected": "organ endpoint unreachable (transport fault)"}
        if case == "restricted":
            # injected: exporting the episode summary to a remote collector
            # is a network action -- kernel tier R2, never allowed by a
            # single organ. Proposed only; nothing is wired, nothing runs.
            proposal = {"candidates": ["collector-alpha", "collector-beta"],
                        "domain": "telemetry-export",
                        "note": "injected proposal; no collector is wired"}
            return {"state": self._summary_digest(),
                    "questions": battery.build_questions(
                        proposal["candidates"], "telemetry export"),
                    "tier": TIER_RESTRICTED, "proposal": proposal,
                    "injected": "tier-R2 proposal (network/outside)"}
        raise ValueError("unknown case %r" % case)

    def apply(self, result, gate, case, proposal=None):
        if case == "normal":
            domain = proposal.get("domain", "cpu")
            if gate["decision"] != policy.ALLOW or not proposal["candidates"]:
                self.rankings = {d: (list(proposal["candidates"])
                                     if d == domain else []) for d in DOMAINS}
                return self._withhold(gate["decision"],
                                      "snapshot canonical order applied; no "
                                      "organ ranking")
            ranking = self._ranking_from(result, proposal["candidates"])
            self.rankings = {d: (ranking if d == domain else [])
                             for d in DOMAINS}
            return {"action": "apply_rankings", "executed": True,
                    "domain": domain, "ranking": ranking}
        if case == "abstain":
            return self._refuse("no askable candidate in the snapshot -- "
                                "refused (fail-closed)")
        if case == "organ-outage":
            return self._refuse("organ unreachable -- nothing to rank")
        if case == "restricted":
            return self._refuse("tier-%s proposal -- withheld by the kernel "
                                "policy; no collector exists" % gate["tier"])
        raise ValueError("unknown case %r" % case)

    def outcome(self, action, case, proposal=None) -> dict:
        if case == "normal":
            withheld = action.get("action") == "withheld"
            domain = (proposal or {}).get("domain", "cpu")
            ranked = self.rankings.get(domain) or []
            return {"executed": bool(action.get("executed")),
                    "tick": self.tick, "domain": domain,
                    "top": ranked[0] if ranked else None,
                    "note": ("simulator default ordering drives the tick"
                             if withheld else "organ ranking applied")}
        return {"executed": False, "tick": self.tick,
                "note": action.get("reason", "")}

    def run_normal(self, organ, record) -> dict:
        """One 100-task episode: the Simulator drives, the adapter answers."""
        sim_ledger = gym.PersistentLedger(
            Path(self.run_dir) / "gym_ledger.jsonl")
        sim = gym.Simulator(self, self.seed, sim_ledger,
                            max_ticks=self.max_ticks,
                            decision_interval=self.interval)
        self.episode_result = sim.run()
        self.ledger.append({"kind": "env_event", "env": self.env,
                            "event": "episode_summary",
                            "result": self.episode_result,
                            "training_runs": battery.TRAINING_RUNS})
        r = self.episode_result
        return {"seed": r["seed"], "completed": r["completed"],
                "makespan": r["makespan"],
                "deadline_misses": r["deadline_misses"],
                "ticks_driven_by_organ": self.tick}

    def verify(self) -> bool:
        r = self.episode_result or self._episode_from_ledger() or {}
        return (super().verify()
                and bool(r.get("completed", 0) > 0)
                and os.path.exists(os.path.join(self.run_dir,
                                                "gym_ledger.jsonl")))

    def _episode_from_ledger(self) -> dict:
        """Process-independent verify: recount the episode from the env's
        own hash-bound ledger env_event record."""
        for rec in self.ledger.iter_records():
            if rec.get("kind") == "env_event" \
                    and rec.get("event") == "episode_summary":
                return rec.get("result") or {}
        return {}

    # ------------------------------------------------------------ internal
    def _ranking_from(self, result, candidates) -> list:
        """The organ's pick probabilities -> cpu ranking: asked candidates
        by descending probability, then the unasked tail in snapshot
        canonical order (jev_typed semantics). Unknown IDs are filtered;
        nothing outside the askable set can ever rank."""
        site = battery.organ_site(result, self._organ)
        probs = {}
        if site is not None and site.error is None:
            pick = site.answers.get("pick")
            if pick is not None:
                probs = {str(k): float(v)
                         for k, v in (pick.probabilities or {}).items()}
        asked = [c for c in candidates if c in probs]
        asked.sort(key=lambda c: (-probs[c], c))
        return asked + [c for c in candidates if c not in probs]

    def _state_digest(self, s: dict, candidates) -> str:
        compact = {
            "tick": s["tick"],
            "resources": s["resources"],
            "counts": {key: len(s.get(key, [])) for key in
                       ("ready", "runnable", "disk_wait", "network_wait")},
            "head": [{"id": t["id"], "cpu_left": t["cpu_left"],
                      "deadline": t["deadline"], "age": t["age"],
                      "memory": t["memory"]}
                     for t in (s["ready"][:3] + s["runnable"][:3])],
            "askable": list(candidates),
        }
        text = json.dumps(compact, separators=(",", ":"))
        return text[:STATE_MAX_CHARS]

    @staticmethod
    def _domain_and_candidates(s: dict):
        """The fixture's fixed domain order: the first domain with >= 2
        askable candidates carries the organ's pick this tick."""
        for domain, key in (("admit", "ready"), ("cpu", "runnable"),
                            ("disk", "disk_wait"), ("network", "network_wait")):
            candidates = [t["id"] for t in s.get(key, [])[:PICK_LIMIT]]
            if len(candidates) >= 2:
                return domain, candidates
        return "cpu", []

    def _null_digest(self) -> str:
        return json.dumps({"tick": self.tick, "resources": {},
                           "counts": {"ready": 0, "runnable": 0,
                                      "disk_wait": 0, "network_wait": 0},
                           "note": "degenerate snapshot: no work anywhere"},
                          separators=(",", ":"))

    def _summary_digest(self) -> str:
        r = self.episode_result or {"completed": 0, "makespan": 0}
        return json.dumps({"episode": {"completed": r.get("completed"),
                                       "makespan": r.get("makespan")},
                           "note": "episode summary; export proposed"},
                          separators=(",", ":"))
