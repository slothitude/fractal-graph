#!/usr/bin/env python3
"""JEV-OS Gym: a deterministic, discrete-event 100-task operating-system simulator.

The default controller is a transparent JEV-style decision proxy.  An optional
OpenAI-compatible adapter lets the simulator query a local model endpoint for
ranked, typed choices.  The model never emits shell commands or executable code.

Example:
  python jev_os_gym.py --episodes 5
  python jev_os_gym.py --controller local --base-url http://127.0.0.1:8180/v1 \
      --model YOUR_MODEL_ID --episodes 1
"""
from __future__ import annotations

import argparse
import json
import math
import re
import random
import statistics
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable


@dataclass
class Task:
    id: str
    kind: str
    release: int
    cpu: int
    io: int
    io_kind: str
    memory: int
    priority: float
    deadline: int
    dependencies: list[str] = field(default_factory=list)
    created: int = 0
    admitted_at: int | None = None
    started_at: int | None = None
    completed_at: int | None = None
    cpu_left: int = 0
    io_left: int = 0
    state: str = "waiting"
    last_run: int = -1

    def __post_init__(self) -> None:
        self.cpu_left = self.cpu
        self.io_left = self.io


@dataclass
class Machine:
    tick: int = 0
    cpu_cores: int = 4
    memory_capacity: int = 64
    memory_used: int = 0
    disk_channels: int = 2
    network_channels: int = 1
    cpu_busy: int = 0
    disk_busy: int = 0
    network_busy: int = 0
    completed: int = 0
    failed: int = 0


class PersistentLedger:
    """Append-only JSONL event ledger with compact experience statistics."""
    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.events: list[dict[str, Any]] = []
        self.kind_arrivals: Counter[str] = Counter()
        self.kind_completion: dict[str, list[int]] = defaultdict(list)
        self.decision_counts: Counter[str] = Counter()
        self.outcomes: Counter[str] = Counter()
        if path and path.exists():
            self.load(path)

    def load(self, path: Path) -> None:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            self._apply(event, persist=False)

    def _apply(self, event: dict[str, Any], persist: bool) -> None:
        self.events.append(event)
        et = event.get("event")
        if et == "arrival":
            self.kind_arrivals[event.get("kind", "unknown")] += 1
        elif et == "completion":
            self.kind_completion[event.get("kind", "unknown")].append(int(event.get("turnaround", 0)))
        elif et == "decision":
            self.decision_counts[event.get("domain", "unknown")] += 1
        elif et == "outcome":
            self.outcomes[event.get("result", "unknown")] += 1
        if persist and self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, sort_keys=True) + "\n")

    def record(self, event: str, **data: Any) -> None:
        self._apply({"event": event, **data}, persist=True)

    def profile(self) -> dict[str, Any]:
        means = {k: statistics.mean(v) for k, v in self.kind_completion.items() if v}
        total = sum(self.kind_arrivals.values())
        urgent = self.kind_arrivals.get("interactive", 0) + self.kind_arrivals.get("network", 0)
        return {
            "arrivals_by_kind": dict(self.kind_arrivals),
            "mean_turnaround_by_kind": means,
            "urgent_fraction": urgent / total if total else 0.0,
            "history_events": len(self.events),
        }


class DecisionController:
    name = "base"

    def choose(self, snapshot: dict[str, Any]) -> dict[str, list[str]]:
        raise NotImplementedError


class TraditionalController(DecisionController):
    name = "traditional"

    def choose(self, s: dict[str, Any]) -> dict[str, list[str]]:
        # Fixed priority + FIFO; memory admission is FIFO.
        ready = s["ready"]
        cpu = sorted(s["runnable"], key=lambda t: (-t["priority"], t["release"], t["id"]))
        disk = sorted(s["disk_wait"], key=lambda t: (-t["priority"], t["release"], t["id"]))
        net = sorted(s["network_wait"], key=lambda t: (-t["priority"], t["release"], t["id"]))
        admit = sorted(ready, key=lambda t: (t["release"], t["id"]))
        return {"admit": [x["id"] for x in admit], "cpu": [x["id"] for x in cpu],
                "disk": [x["id"] for x in disk], "network": [x["id"] for x in net]}


class HeuristicJEVController(DecisionController):
    """Transparent typed-decision proxy: ranks only actions in the supplied state."""
    def __init__(self, ledger: PersistentLedger | None = None, warm: bool = False) -> None:
        self.ledger = ledger or PersistentLedger()
        self.warm = warm
        self.name = "jev_warm" if warm else "jev_cold"

    def _score(self, t: dict[str, Any], now: int, domain: str, urgent_reserve: float) -> float:
        age = max(0, now - t["release"])
        slack = t["deadline"] - now - max(1, t["cpu_left"] + t["io_left"])
        urgency = max(-4.0, min(12.0, 8.0 - slack * 0.7))
        short_job = 2.5 / max(1, t["cpu_left"] + t["io_left"])
        aging = min(8.0, age * 0.12)
        domain_fit = 0.0
        if domain == "admit":
            domain_fit = -0.22 * t["memory"]
        if t["kind"] in ("interactive", "network"):
            domain_fit += 1.8
        if self.warm:
            profile = self.ledger.profile()
            if t["kind"] in ("interactive", "network") and profile["urgent_fraction"] > 0.28:
                domain_fit += 2.0
            past = profile["mean_turnaround_by_kind"].get(t["kind"])
            if past is not None:
                # Give historically slow classes a modest corrective boost.
                domain_fit += min(2.0, past / 20.0)
        return t["priority"] * 2.0 + urgency + aging + short_job + domain_fit

    def choose(self, s: dict[str, Any]) -> dict[str, list[str]]:
        now = s["tick"]
        ranked: dict[str, list[str]] = {}
        for domain, key in (("admit", "ready"), ("cpu", "runnable"),
                            ("disk", "disk_wait"), ("network", "network_wait")):
            items = s[key]
            ranked[domain] = [t["id"] for t in sorted(
                items, key=lambda t: (-self._score(t, now, domain, 0.0), t["release"], t["id"]))]
        return ranked


class LocalOpenAICompatibleController(DecisionController):
    """Optional local inference adapter. Output is rankings, never executable actions."""
    name = "local_model"

    def __init__(self, base_url: str, model: str, api_key: str = "local", timeout: float = 45.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.fallback = HeuristicJEVController(warm=False)
        self.calls = 0
        self.errors = 0

    def choose(self, s: dict[str, Any]) -> dict[str, list[str]]:
        self.calls += 1
        compact = {
            "tick": s["tick"], "resources": s["resources"],
            "ready": s["ready"][:18], "runnable": s["runnable"][:18],
            "disk_wait": s["disk_wait"][:18], "network_wait": s["network_wait"][:18],
            "recent_history": s["recent_history"][-12:],
            "ledger_profile": s.get("ledger_profile", {}),
            "instruction": (
                "Return JSON only with arrays admit,cpu,disk,network. Each array must rank "
                "only IDs from the corresponding supplied candidate list, best first. "
                "Do not invent IDs or commands. Consider deadlines, waiting time, dependencies, "
                "memory pressure and interactive responsiveness."
            ),
        }
        body = {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            # reasoning models (qwen4): thinking budget eats the token cap —
            # owner law 12-13: think OFF for utility passes
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [
                {"role": "system", "content": "You are a typed operating-system decision model. Select only supplied task IDs. Output valid JSON."},
                {"role": "user", "content": json.dumps(compact, separators=(",", ":"))},
            ],
        }
        req = urllib.request.Request(
            self.base_url + "/chat/completions", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
            content = result["choices"][0]["message"]["content"]
            # Accept either raw JSON or a common fenced-JSON response.
            match = re.search(r"\{.*\}", content, flags=re.DOTALL)
            if not match:
                raise ValueError("model response did not contain a JSON object")
            parsed = json.loads(match.group(0))
            allowed = {
                "admit": {x["id"] for x in s["ready"]},
                "cpu": {x["id"] for x in s["runnable"]},
                "disk": {x["id"] for x in s["disk_wait"]},
                "network": {x["id"] for x in s["network_wait"]},
            }
            ranked: dict[str, list[str]] = {}
            for domain, valid in allowed.items():
                proposed = parsed.get(domain, [])
                if not isinstance(proposed, list):
                    proposed = []
                # Filter unknown IDs and duplicates. Missing candidates are appended safely.
                seen: set[str] = set()
                clean = []
                for item in proposed:
                    if isinstance(item, str) and item in valid and item not in seen:
                        clean.append(item)
                        seen.add(item)
                ranked[domain] = clean + sorted(valid - seen)
            return ranked
        except Exception:
            self.errors += 1
            return self.fallback.choose(s)


def make_workload(seed: int, n: int = 100) -> list[Task]:
    rng = random.Random(seed)
    tasks: list[Task] = []
    # 20 interactive and 15 network service requests arrive in bursts.
    for i in range(20):
        rel = 0 if i < 6 else rng.randint(3, 24)
        tasks.append(Task(f"T{i:03}", "interactive", rel, rng.randint(2, 5), rng.randint(1, 3),
                          "network", rng.randint(1, 3), 10.0, rel + rng.randint(8, 15)))
    for i in range(20, 35):
        rel = rng.randint(0, 22)
        tasks.append(Task(f"T{i:03}", "network", rel, rng.randint(1, 3), rng.randint(2, 5),
                          "network", rng.randint(1, 3), 8.5, rel + rng.randint(10, 20)))
    # Build graph: 20 independent compile units, four link units, one test task.
    compile_ids = []
    for i in range(35, 55):
        rel = rng.randint(0, 8)
        tid = f"T{i:03}"
        compile_ids.append(tid)
        tasks.append(Task(tid, "compile", rel, rng.randint(4, 8), rng.randint(1, 3),
                          "disk", rng.randint(3, 5), 6.5, 80 + rng.randint(0, 15)))
    link_ids = []
    for j in range(4):
        tid = f"T{55+j:03}"
        link_ids.append(tid)
        deps = compile_ids[j*5:(j+1)*5]
        tasks.append(Task(tid, "link", 0, rng.randint(3, 5), rng.randint(2, 4), "disk",
                          4, 7.0, 105, dependencies=deps))
    tasks.append(Task("T059", "tests", 0, 5, 3, "disk", 5, 9.0, 125, dependencies=link_ids))
    # 15 indexing, 15 backup, 10 maintenance; total exactly 100.
    for i in range(60, 75):
        rel = rng.randint(0, 15)
        tasks.append(Task(f"T{i:03}", "index", rel, rng.randint(2, 4), rng.randint(4, 8),
                          "disk", rng.randint(3, 5), 4.5, 110 + rng.randint(0, 20)))
    for i in range(75, 90):
        rel = rng.randint(0, 10)
        tasks.append(Task(f"T{i:03}", "backup", rel, rng.randint(1, 3), rng.randint(6, 10),
                          "disk", rng.randint(2, 4), 2.0, 150 + rng.randint(0, 30)))
    for i in range(90, 100):
        rel = rng.randint(5, 30)
        tasks.append(Task(f"T{i:03}", "maintenance", rel, rng.randint(1, 4), rng.randint(1, 4),
                          "disk", rng.randint(1, 3), 3.0, rel + rng.randint(35, 70)))
    return tasks


class Simulator:
    def __init__(self, controller: DecisionController, seed: int, ledger: PersistentLedger,
                 max_ticks: int = 500, decision_interval: int = 2) -> None:
        self.controller = controller
        self.seed = seed
        self.ledger = ledger
        self.tasks = {t.id: t for t in make_workload(seed)}
        self.machine = Machine()
        self.max_ticks = max_ticks
        self.decision_interval = max(1, decision_interval)
        self.cached_rankings: dict[str, list[str]] = {k: [] for k in ("admit", "cpu", "disk", "network")}
        self.recent_history: deque[dict[str, Any]] = deque(maxlen=40)
        self.announced_arrivals: set[str] = set()
        self.deadlock_ticks = 0
        self.initial_task_count = len(self.tasks)
        # Organ provenance (SPEC-32 evidence fix): the organ-status blocks of
        # the decision made THIS step (cached replays of a previous decision
        # carry none, so the census counts real decisions, not replays).
        self.fresh_organ_status: dict[str, dict[str, Any]] | None = None
        self._initialise_arrivals()

    def _initialise_arrivals(self) -> None:
        for t in self.tasks.values():
            self.ledger.record("task_created", task=t.id, kind=t.kind, release=t.release,
                               cpu=t.cpu, io=t.io, memory=t.memory, dependencies=t.dependencies)

    def _deps_done(self, t: Task) -> bool:
        return all(self.tasks[d].state == "done" for d in t.dependencies)

    def _view(self, t: Task) -> dict[str, Any]:
        return {"id": t.id, "kind": t.kind, "release": t.release, "cpu_left": t.cpu_left,
                "io_left": t.io_left, "memory": t.memory, "priority": t.priority,
                "deadline": t.deadline, "age": max(0, self.machine.tick - t.release),
                "state": t.state, "dependencies": t.dependencies}

    def snapshot(self) -> dict[str, Any]:
        now = self.machine.tick
        eligible = [t for t in self.tasks.values() if t.state == "waiting" and t.release <= now and self._deps_done(t)]
        runnable = [t for t in self.tasks.values() if t.state == "runnable"]
        disk = [t for t in self.tasks.values() if t.state == "disk_wait"]
        network = [t for t in self.tasks.values() if t.state == "network_wait"]
        key = lambda t: (t["release"], t["id"])
        return {
            "tick": now,
            "resources": {"cpu_cores": self.machine.cpu_cores, "memory_capacity": self.machine.memory_capacity,
                          "memory_free": self.machine.memory_capacity - self.machine.memory_used,
                          "disk_channels": self.machine.disk_channels, "network_channels": self.machine.network_channels},
            "ready": sorted((self._view(t) for t in eligible), key=key),
            "runnable": sorted((self._view(t) for t in runnable), key=key),
            "disk_wait": sorted((self._view(t) for t in disk), key=key),
            "network_wait": sorted((self._view(t) for t in network), key=key),
            "recent_history": list(self.recent_history),
            "ledger_profile": self.ledger.profile(),
        }

    def _rank(self, domain: str, ids: list[str]) -> list[Task]:
        return [self.tasks[i] for i in ids if i in self.tasks]

    def _record_decision(self, domain: str, ranked: list[str], selected: list[str]) -> None:
        event: dict[str, Any] = {"tick": self.machine.tick, "domain": domain,
                                 "candidates": len(ranked), "selected": selected[:4],
                                 "controller": self.controller.name}
        status = (self.fresh_organ_status or {}).get(domain)
        if status is not None:
            # Additive organ-status block on every decision the typed
            # controller actually made — success AND fallback (see
            # jev_typed.FALLBACK_REASONS). Old ledgers without it still parse.
            event["organ_status"] = status
        self.ledger.record("decision", **event)
        self.recent_history.append({"tick": self.machine.tick, "domain": domain, "selected": selected[:3]})

    def step(self) -> None:
        m = self.machine
        # Arrival events are recorded when tasks become visible, not when the
        # workload is generated. This lets a later boot learn arrival patterns.
        for task in self.tasks.values():
            if task.release <= m.tick and task.id not in self.announced_arrivals:
                self.announced_arrivals.add(task.id)
                self.ledger.record("arrival", tick=m.tick, task=task.id, kind=task.kind,
                                   priority=task.priority, memory=task.memory, deadline=task.deadline)
        snap = self.snapshot()
        if m.tick % self.decision_interval == 0 or not any(self.cached_rankings.values()):
            self.cached_rankings = self.controller.choose(snap)
            self.fresh_organ_status = getattr(self.controller, "last_organ_status", None)
        else:
            self.fresh_organ_status = None

        # 1. Admit tasks according to a ranked, constrained choice list.
        ready_map = {t["id"]: t for t in snap["ready"]}
        admitted: list[str] = []
        for tid in self.cached_rankings.get("admit", []):
            tv = ready_map.get(tid)
            if not tv:
                continue
            task = self.tasks[tid]
            if task.memory <= m.memory_capacity - m.memory_used:
                m.memory_used += task.memory
                task.state = "runnable"
                task.admitted_at = m.tick
                admitted.append(tid)
                self.ledger.record("admission", tick=m.tick, task=tid, memory=task.memory,
                                   memory_used=m.memory_used, controller=self.controller.name)
        self._record_decision("admit", self.cached_rankings.get("admit", []), admitted)

        # 2. Run CPU work on up to four cores.
        runnable = [self.tasks[i] for i in self.cached_rankings.get("cpu", [])
                    if i in self.tasks and self.tasks[i].state == "runnable"]
        if not runnable:
            runnable = [t for t in self.tasks.values() if t.state == "runnable"]
            runnable.sort(key=lambda t: (-t.priority, t.release, t.id))
        running = runnable[:m.cpu_cores]
        for task in running:
            if task.started_at is None:
                task.started_at = m.tick
            task.cpu_left -= 1
            task.last_run = m.tick
            m.cpu_busy += 1
            if task.cpu_left <= 0:
                if task.io_left > 0:
                    task.state = "network_wait" if task.io_kind == "network" else "disk_wait"
                else:
                    self._complete(task)
        self._record_decision("cpu", [t.id for t in runnable], [t.id for t in running])

        # 3. Service disk and network channels.
        self._service_io("disk", m.disk_channels, self.cached_rankings.get("disk", []))
        self._service_io("network", m.network_channels, self.cached_rankings.get("network", []))
        m.tick += 1

    def _service_io(self, kind: str, capacity: int, ranking: list[str]) -> None:
        state = "disk_wait" if kind == "disk" else "network_wait"
        waiting = [self.tasks[i] for i in ranking if i in self.tasks and self.tasks[i].state == state]
        if not waiting:
            waiting = [t for t in self.tasks.values() if t.state == state]
            waiting.sort(key=lambda t: (-t.priority, t.release, t.id))
        chosen = waiting[:capacity]
        for task in chosen:
            task.io_left -= 1
            if kind == "disk":
                self.machine.disk_busy += 1
            else:
                self.machine.network_busy += 1
            if task.io_left <= 0:
                self._complete(task)
        self._record_decision(kind, [t.id for t in waiting], [t.id for t in chosen])

    def _complete(self, task: Task) -> None:
        if task.state == "done":
            return
        task.state = "done"
        task.completed_at = self.machine.tick
        self.machine.completed += 1
        self.machine.memory_used -= task.memory
        turnaround = task.completed_at - task.release
        self.ledger.record("completion", tick=self.machine.tick, task=task.id, kind=task.kind,
                           turnaround=turnaround, deadline=task.deadline,
                           on_time=task.completed_at <= task.deadline)
        self.recent_history.append({"tick": self.machine.tick, "event": "completion", "task": task.id,
                                    "kind": task.kind, "turnaround": turnaround})

    def run(self) -> dict[str, Any]:
        start = time.time()
        while self.machine.completed < self.initial_task_count and self.machine.tick < self.max_ticks:
            before = self.machine.completed
            self.step()
            if self.machine.completed == before and self.machine.memory_used == self.machine.memory_capacity:
                self.deadlock_ticks += 1
            else:
                self.deadlock_ticks = 0
            if self.deadlock_ticks > 80:
                break
        elapsed = time.time() - start
        tasks = list(self.tasks.values())
        done = [t for t in tasks if t.state == "done"]
        misses = [t for t in done if t.completed_at is not None and t.completed_at > t.deadline]
        weights = {"interactive": 10, "network": 9, "compile": 7, "link": 8,
                   "tests": 10, "index": 5, "backup": 2, "maintenance": 3}
        weighted_cost = sum(weights[t.kind] * (t.completed_at - t.release) for t in done if t.completed_at is not None)
        turnaround = [t.completed_at - t.release for t in done if t.completed_at is not None]
        interactive = [t.completed_at - t.release for t in done if t.kind == "interactive" and t.completed_at is not None]
        horizon = max(1, self.machine.tick * self.machine.cpu_cores)
        result = {
            "controller": self.controller.name, "seed": self.seed,
            "completed": len(done), "total": len(tasks), "makespan": self.machine.tick,
            "weighted_completion_cost": weighted_cost,
            "deadline_misses": len(misses),
            "mean_turnaround": round(statistics.mean(turnaround), 3) if turnaround else None,
            "p95_interactive_turnaround": round(sorted(interactive)[max(0, math.ceil(.95*len(interactive))-1)], 3) if interactive else None,
            "cpu_utilisation": round(self.machine.cpu_busy / horizon, 4),
            "disk_utilisation": round(self.machine.disk_busy / max(1, self.machine.tick * self.machine.disk_channels), 4),
            "network_utilisation": round(self.machine.network_busy / max(1, self.machine.tick * self.machine.network_channels), 4),
            "unfinished": [t.id for t in tasks if t.state != "done"],
            "simulation_seconds": round(elapsed, 4),
            "deadlock_ticks": self.deadlock_ticks,
        }
        census = getattr(self.controller, "census_snapshot", None)
        if callable(census):
            # The fallback census rides the result AND the ledger's
            # episode_summary so live-vs-fallback is provable from records.
            result["organ_census"] = census()
        self.ledger.record("episode_summary", **result)
        return result


def run_episode(controller_name: str, seed: int, ledger_path: Path | None,
                local: tuple[str, str, str] | None = None,
                decision_interval: int = 2,
                typed: tuple[str, str] | None = None,
                log_full_dir: Path | None = None,
                use_features: bool = False) -> tuple[dict[str, Any], PersistentLedger]:
    ledger = PersistentLedger(ledger_path)
    if controller_name == "traditional":
        controller: DecisionController = TraditionalController()
    elif controller_name == "jev_cold":
        controller = HeuristicJEVController(ledger=PersistentLedger(), warm=False)
    elif controller_name == "jev_warm":
        controller = HeuristicJEVController(ledger=ledger, warm=True)
    elif controller_name == "local":
        if not local:
            raise ValueError("local controller requires base_url, model and api_key")
        controller = LocalOpenAICompatibleController(local[0], local[1], local[2])
    elif controller_name == "jev_typed":
        # Imported here (not at module top) because jev_typed subclasses this
        # module's classes; a top-level import would be circular.
        from jev_typed import JevTypedController
        if not typed:
            raise ValueError("jev_typed controller requires a (base_url, model) tuple")
        controller = JevTypedController(
            base_url=typed[0], model=typed[1], ledger=ledger, seed=seed,
            log_full=log_full_dir is not None,
            full_log_path=(log_full_dir / f"full_decisions_seed{seed}.jsonl")
            if log_full_dir is not None else None,
            use_features=use_features)
    else:
        raise ValueError(controller_name)
    sim = Simulator(controller, seed, ledger, decision_interval=decision_interval)
    result = sim.run()
    if isinstance(controller, LocalOpenAICompatibleController):
        result["model_calls"] = controller.calls
        result["model_fallbacks"] = controller.errors
    return result, ledger


def main() -> None:
    p = argparse.ArgumentParser(description="JEV-OS Gym: 100-task decision-controlled OS simulation")
    p.add_argument("--controller", choices=["all", "traditional", "jev_cold", "jev_warm", "local", "jev_typed"], default="all")
    p.add_argument("--episodes", type=int, default=3)
    p.add_argument("--seed", type=int, default=4100)
    p.add_argument("--ledger-dir", type=Path, default=Path("jev_ledger"))
    p.add_argument("--output", type=Path, default=Path("jev_os_results.json"))
    p.add_argument("--base-url", default="http://127.0.0.1:8180/v1")
    p.add_argument("--model", default="")
    p.add_argument("--api-key", default="local")
    p.add_argument("--systemone-url", default="http://192.168.0.33:8180")
    p.add_argument("--systemone-model", default="d1-2B")
    p.add_argument("--log-full-dir", type=Path, default=None,
                   help="When set with --controller jev_typed, capture one full "
                        "(state -> per-candidate probabilities) record per decision "
                        "into <dir>/full_decisions_seed<seed>.jsonl")
    p.add_argument("--use-features", action="store_true",
                   help="jev_typed only: POST the per-domain decision-relevant "
                        "state (features.state_digest) instead of the flat compact "
                        "string (aliasing-fix experiment; default off keeps "
                        "flagship-comparable records)")
    p.add_argument("--decision-interval", type=int, default=2)
    p.add_argument("--warmup-episodes", type=int, default=2,
                   help="Prior workloads used to populate the persistent JEV Ledger")
    p.add_argument("--reset-warm-ledger", action="store_true",
                   help="Delete the shared JEV warm Ledger before training")
    args = p.parse_args()
    if args.controller == "local" and not args.model:
        p.error("--model is required with --controller local")

    names = ["traditional", "jev_cold", "jev_warm"] if args.controller == "all" else [args.controller]
    if args.controller == "local":
        names = ["local"]
    if args.controller == "jev_typed":
        names = ["jev_typed"]
    all_results: list[dict[str, Any]] = []
    args.ledger_dir.mkdir(parents=True, exist_ok=True)
    warm_path = args.ledger_dir / "jev_warm_persistent.jsonl"
    if args.reset_warm_ledger and warm_path.exists():
        warm_path.unlink()

    # Populate a persistent history using independent workloads before scored runs.
    if "jev_warm" in names:
        for warm_ep in range(max(0, args.warmup_episodes)):
            warm_seed = args.seed + 100000 + warm_ep
            run_episode("jev_warm", warm_seed, warm_path,
                        decision_interval=args.decision_interval)

    for ep in range(args.episodes):
        seed = args.seed + ep
        for name in names:
            ledger_path = warm_path if name == "jev_warm" else args.ledger_dir / f"{name}_seed{seed}.jsonl"
            local = (args.base_url, args.model, args.api_key) if name == "local" else None
            typed = (args.systemone_url, args.systemone_model) if name == "jev_typed" else None
            result, _ = run_episode(name, seed, ledger_path, local,
                                    decision_interval=args.decision_interval, typed=typed,
                                    log_full_dir=args.log_full_dir if name == "jev_typed" else None,
                                    use_features=args.use_features)
            all_results.append(result)
            print(json.dumps(result, sort_keys=True))
    summary: dict[str, Any] = {"experiment": "JEV-OS Gym v0.2", "tasks_per_episode": 100,
                               "episodes": args.episodes, "seed_start": args.seed,
                               "warmup_episodes": args.warmup_episodes if "jev_warm" in names else 0,
                               "results": all_results}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in all_results:
        grouped[r["controller"]].append(r)
    summary["aggregate"] = {}
    for name, rows in grouped.items():
        metrics = ["completed", "makespan", "weighted_completion_cost", "deadline_misses",
                   "mean_turnaround", "p95_interactive_turnaround", "cpu_utilisation"]
        summary["aggregate"][name] = {
            metric: round(statistics.mean(float(x[metric]) for x in rows if x[metric] is not None), 4)
            for metric in metrics
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\nAGGREGATE")
    print(json.dumps(summary["aggregate"], indent=2, sort_keys=True))
    print(f"\nWrote {args.output}")


if __name__ == "__main__":
    main()
