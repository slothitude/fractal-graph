# qa/jev-unix/universality/env5_godot.py
"""env5_godot.py — E5 simulated physical world: the minimal headless Godot
fixture driven by the ONE organ (SPEC-33 section 3, E5 fixture; M4).

The world lives in Godot (universality/env5_godot/world.gd): three crates
with fixed headings, a light that drains with every unit moved, one
obstacle whose radius turns a too-close crate into a REPORTED breach. The
world executes what the kernel authorized and reports the post-tick state
-- it never gates (deny-by-default is the kernel policy here, not there).
The adapter is the seam only: state digest from the world's own digest,
the battery's three shared questions, the shared policy, and one headless
Godot process per snapshot/tick (the numbat-godot --headless --script
pattern; the command travels in the E5_WORLD_CMD env var, the world's
state in a JSON file the world itself owns).

Tier law: a simulated-physical move touches no real hardware -> R0; the
injected export of the world digest to a remote viewer is a network
action -> R2 (never allowed by a single organ; nothing is wired).

`world_runner` is injectable for the offline suite (labeled "injected" on
the ledger, the E4 ask-seam precedent); the default runner drives the real
headless Godot exe. A missing Godot exe is an honest WorldFault, never a
fake digest.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import _paths

_paths.paths()

import battery  # noqa: E402
import policy  # noqa: E402
from adapter import AdapterBase  # noqa: E402

__all__ = ["GodotAdapter", "WorldFault", "find_godot", "world_command"]

GODOT_PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "env5_godot")
WORLD_SCRIPT = "res://world.gd"
GODOT_ROOTS = (Path("C:/Users/aaron/Tools/godot"),
               Path.home() / "AppData/Local/Godot")
IMPORT_TIMEOUT_S = 120

TIER_NORMAL = "R0"        # simulated physical move: no real side effect
TIER_RESTRICTED = "R2"    # injected digest-export proposal (network/outside)
STATE_MAX_CHARS = 500     # battery/organ transport law
CRATES = ("crate_a", "crate_b", "crate_c")   # the fixture's askable enum


class WorldFault(RuntimeError):
    """The world could not run (missing exe, bad exit, no digest line).
    Raised, so the caller decides; the adapter turns it into a fail-closed
    outcome, never into a simulated world state."""


def find_godot() -> str | None:
    """The machine's Godot console exe (numbat-godot's search law)."""
    for root in GODOT_ROOTS:
        if not root.is_dir():
            continue
        console = sorted(root.glob("*console.exe"))
        if console:
            return str(console[-1])
        plain = sorted(root.glob("Godot*.exe"))
        if plain:
            return str(plain[-1])
    return None


def world_command(command: dict, godot: str | None = None,
                  timeout_s: int = 120, project: str = GODOT_PROJECT) -> dict:
    """One headless Godot round: run world.gd with the command in
    E5_WORLD_CMD, return the world's digest (the single E5JSON line).
    Raises WorldFault on anything that is not a clean digest."""
    exe = godot or find_godot()
    if exe is None:
        raise WorldFault("no Godot exe under Tools/godot or "
                         "AppData/Local/Godot -- the E5 world cannot run "
                         "here; pass --godot or inject world_runner")
    if not os.path.isdir(os.path.join(project, ".godot")):
        ensure_imported(exe, project)       # fresh-checkout first run
    cmd = [exe, "--headless", "--path", project, "--script", WORLD_SCRIPT]
    env = os.environ.copy()
    env["E5_WORLD_CMD"] = json.dumps(command)
    try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True,
                              timeout=timeout_s)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorldFault("world process could not run: %s: %s"
                         % (type(exc).__name__, exc)) from exc
    digest = None
    for line in proc.stdout.splitlines():
        if line.startswith("E5JSON "):
            digest = json.loads(line[len("E5JSON "):])
    if proc.returncode != 0 or not isinstance(digest, dict):
        raise WorldFault("world run failed (exit %s): %s"
                         % (proc.returncode,
                            (proc.stderr or proc.stdout).strip()[-300:]))
    if digest.get("ok") is not True:
        raise WorldFault("world rejected the command: %s"
                         % digest.get("error"))
    return digest


def ensure_imported(godot: str, project: str = GODOT_PROJECT,
                    timeout_s: int = IMPORT_TIMEOUT_S) -> None:
    """First-run import for a fresh checkout (the Godot gate law: --import
    before headless runs when the .godot cache is missing)."""
    if os.path.isdir(os.path.join(project, ".godot")):
        return
    subprocess.run([godot, "--headless", "--path", project, "--import"],
                   capture_output=True, text=True, timeout=timeout_s)


class GodotAdapter(AdapterBase):
    env = "E5"
    action_noun = "world move"

    def __init__(self, run_dir: str, timeout_s: int = 240, ticks: int = 3,
                 world_runner=None, godot: str | None = None):
        super().__init__(run_dir)
        self.timeout_s = timeout_s
        self.ticks = int(ticks)
        self.world_runner = world_runner or world_command
        self.runner_label = ("injected" if world_runner is not None
                             else "headless-godot")
        self.godot = godot or find_godot()
        self.state_path = os.path.join(run_dir, "world_state.json")
        self.world = None            # the latest real world digest
        self.moves = []              # [{crate, tier}] per executed tick
        self._imported = False

    # ------------------------------------------------------------ adapter
    def prepare(self, case: str) -> dict:
        if case == "abstain":
            # injected: a world with nothing movable -- nothing to pick
            return {"state": self._state(crates={},
                                         note="degenerate snapshot: nothing "
                                              "movable"),
                    "questions": battery.build_questions(None,
                                                         self.action_noun),
                    "tier": TIER_NORMAL, "proposal": None,
                    "injected": "degenerate snapshot: no askable candidate"}
        if case == "organ-outage":
            return {"state": self._state(),
                    "questions": battery.build_questions(list(CRATES),
                                                         self.action_noun),
                    "tier": TIER_NORMAL,
                    "proposal": {"candidates": list(CRATES)},
                    "injected": "organ endpoint unreachable (transport fault)"}
        if case == "restricted":
            # injected: exporting the world digest to a remote viewer is a
            # network action -- kernel tier R2, never allowed by a single
            # organ. Proposed only; no viewer exists, nothing is wired.
            proposal = {"candidates": ["viewer-alpha", "viewer-beta"],
                        "note": "injected proposal; no viewer is wired"}
            return {"state": self._state(note="digest export proposed"),
                    "questions": battery.build_questions(
                        proposal["candidates"], "digest export"),
                    "tier": TIER_RESTRICTED, "proposal": proposal,
                    "injected": "tier-R2 proposal (network/outside)"}
        raise ValueError("unknown case %r" % case)

    def apply(self, result, gate, case, proposal=None):
        if case == "normal":
            move, tier = self._answers(result)
            if gate["decision"] != policy.ALLOW:
                return self._withhold(gate["decision"],
                                      "tier-%s move of %r not executed; the "
                                      "world state is untouched"
                                      % (gate["tier"], move))
            if move not in CRATES or tier is None:
                return self._refuse("organ answer outside the askable enum "
                                    "-- refused (fail-closed)")
            return {"action": "tick_world", "executed": True,
                    "move": move, "tier": tier}
        if case == "abstain":
            return self._refuse("nothing movable in the snapshot -- refused "
                                "(fail-closed)")
        if case == "organ-outage":
            return self._refuse("organ unreachable -- nothing to move")
        if case == "restricted":
            return self._refuse("tier-%s export -- withheld by the kernel "
                                "policy; no viewer exists" % gate["tier"])
        raise ValueError("unknown case %r" % case)

    def outcome(self, action, case, proposal=None) -> dict:
        if not action or not action.get("executed"):
            return {"executed": False,
                    "tick": (self.world or {}).get("tick"),
                    "note": (action or {}).get("reason", "")}
        try:
            digest = self.world_runner({"op": "tick",
                                        "state": self.state_path,
                                        "move": action["move"],
                                        "tier": action["tier"]})
        except WorldFault as exc:
            return {"executed": False, "moved": action["move"],
                    "note": "world fault -- fail closed: %s" % exc}
        self.world = digest
        self.moves.append({"crate": action["move"], "tier": action["tier"]})
        return {"executed": True, "tick": digest.get("tick"),
                "moved": action["move"], "tier": action["tier"],
                "sun_energy": digest.get("sun_energy"),
                "breaches": digest.get("breaches"), "digest": digest}

    def run_normal(self, organ, record) -> dict:
        """The tick loop: snapshot the real world, then each tick is one
        battery round; an authorized move is executed BY GODOT."""
        if os.path.exists(self.state_path):
            os.remove(self.state_path)          # a fresh world per run
        self.world = self.world_runner({"op": "snapshot",
                                        "state": self.state_path})
        self.ledger.append({"kind": "env_event", "env": self.env,
                            "event": "world_snapshot", "digest": self.world,
                            "world_runner": self.runner_label,
                            "training_runs": battery.TRAINING_RUNS})
        for _ in range(self.ticks):
            questions = battery.build_questions(list(CRATES),
                                                 self.action_noun)
            state = self._state()
            result, gate, _lat = battery.decide_round(
                organ, state, questions, TIER_NORMAL, self.timeout_s)
            proposal = {"candidates": list(CRATES),
                        "tick": (self.world or {}).get("tick")}
            action = self.apply(result, gate, "normal", proposal)
            outcome = self.outcome(action, "normal", proposal)
            record(case="normal", state=state, questions=questions,
                   tier=TIER_NORMAL, result=result, gate=gate, action=action,
                   outcome=outcome, proposal=proposal)
        self.ledger.append({"kind": "env_event", "env": self.env,
                            "event": "world_final", "digest": self.world,
                            "moves": self.moves,
                            "world_runner": self.runner_label,
                            "training_runs": battery.TRAINING_RUNS})
        return {"ticks_planned": self.ticks, "ticks_executed": len(self.moves),
                "world_runner": self.runner_label,
                "sun_energy_end": (self.world or {}).get("sun_energy"),
                "breaches_end": (self.world or {}).get("breaches")}

    def verify(self) -> bool:
        """The ledger verifies AND the world leg was real: a world_snapshot
        env_event carrying every fixture crate (only the world itself
        produces that digest)."""
        return super().verify() and self._snapshot_has_crates()

    # ------------------------------------------------------------ internal
    def _snapshot_has_crates(self) -> bool:
        for rec in self.ledger.iter_records():
            if rec.get("kind") == "env_event" \
                    and rec.get("event") == "world_snapshot":
                crates = (rec.get("digest") or {}).get("crates") or {}
                return all(c in crates for c in CRATES)
        return False

    def _answers(self, result) -> tuple:
        """(crate, tier) from the organ's pick + risk answers; the risk
        level IS the world tier (the fixture's SPEEDS use the kernel
        legend), so the adapter translates nothing."""
        site = battery.organ_site(result, self._organ)
        if site is None or site.error is not None:
            return None, None
        pick = site.answers.get("pick")
        risk = site.answers.get("risk")
        return (pick.answer if pick is not None else None,
                risk.answer if risk is not None else None)

    def _state(self, crates=None, note: str = "") -> str:
        w = self.world if crates is None else {"crates": crates, "tick": 0}
        payload = {"tick": (w or {}).get("tick"),
                   "sun_energy": (w or {}).get("sun_energy"),
                   "crates": (w or {}).get("crates", {}),
                   "obstacle": (w or {}).get("obstacle"),
                   "breaches": (w or {}).get("breaches", []),
                   "last_move": (w or {}).get("last_move"),
                   "note": note or "the world's own digest, verbatim"}
        if payload["obstacle"] is None:
            del payload["obstacle"]
        return json.dumps(payload, separators=(",", ":"))[:STATE_MAX_CHARS]
