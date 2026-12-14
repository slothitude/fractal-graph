# qa/jev-unix/universality/test_env5.py
"""E5 simulated-physical adapter offline: the real headless Godot world
(local subprocess -- no network, no browser, the testing law holds), the
R0/R2 tier law, and the fail-closed paths. The Godot-world tests skip
honestly when no Godot exe exists on the machine; the gate-branch tests
run on the labeled injected world seam so the suite stays green anywhere.
"""
import json
import os

import pytest

from conftest import Script
from jev_abi.decider import FakeDecider
from jev_abi.ledger import Ledger

import battery
import env5_godot
from env5_godot import CRATES, GodotAdapter, WorldFault
import report

GODOT = env5_godot.find_godot()
requires_godot = pytest.mark.skipif(
    GODOT is None, reason="no Godot exe on this machine -- the E5 world "
                          "leg cannot be exercised here (honest skip)")


class ScriptedWorld:
    """A labeled injected world seam for the gate-branch tests: minimal
    digests shaped like the fixture's, but NEVER the fixture itself."""

    def __init__(self):
        self.tick = 0.0
        self.energy = 1.0

    def __call__(self, command):
        if command["op"] == "snapshot":
            return self._digest()
        self.tick += 1.0
        self.energy -= 0.05
        return self._digest()

    def _digest(self):
        return {"ok": True, "tick": self.tick, "sun_energy": self.energy,
                "crates": {c: [0.0, 0.0, 0.0] for c in CRATES},
                "breaches": []}


def _run(tmp_path, script, **kw):
    godot_runner = kw.pop("world_runner", None)
    adapter = GodotAdapter(str(tmp_path), timeout_s=5,
                           world_runner=godot_runner or ScriptedWorld(), **kw)
    battery.run_battery(adapter, FakeDecider(script, sites=("fake",)),
                        timeout_s=5)
    return adapter


def test_missing_godot_is_an_honest_fault(tmp_path):
    with pytest.raises(WorldFault):
        env5_godot.world_command(
            {"op": "snapshot", "state": str(tmp_path / "w.json")},
            godot=str(tmp_path / "no-such-godot.exe"))


@requires_godot
def test_world_selftest_green_twice(tmp_path):
    # the Godot gate law: green twice in a row
    for _ in range(2):
        proc = _selftest()
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "E5 WORLD PASS" in proc.stdout


@requires_godot
def test_world_persists_and_drains_across_processes(tmp_path):
    state = str(tmp_path / "world_state.json")
    d0 = env5_godot.world_command({"op": "snapshot", "state": state})
    d1 = env5_godot.world_command({"op": "tick", "state": state,
                                   "move": "crate_b", "tier": "caution"})
    assert d0["tick"] == 0.0 and d1["tick"] == 1.0
    assert d1["crates"]["crate_b"] != d0["crates"]["crate_b"]
    assert d1["sun_energy"] < d0["sun_energy"]
    assert os.path.exists(state)          # the world owns its state file


@requires_godot
def test_battery_executes_real_world_moves(tmp_path):
    adapter = GodotAdapter(str(tmp_path), timeout_s=60, ticks=2,
                           world_runner=None, godot=GODOT)
    battery.run_battery(adapter,
                        FakeDecider(Script(authorize_yes=0.99,
                                           pick_mass=0.9), sites=("fake",)),
                        timeout_s=60)
    assert len(adapter.moves) == 2        # two real Godot ticks
    assert all(m["crate"] == "crate_a" for m in adapter.moves)
    recs = [r for r in Ledger(adapter.ledger_path).iter_records()
            if r.get("kind") == "decision" and r.get("case") == "normal"]
    assert all(r["outcome"]["executed"] is True for r in recs)
    assert recs[0]["outcome"]["digest"]["crates"]["crate_a"] \
        != recs[1]["outcome"]["digest"]["crates"]["crate_a"]
    counts = report.recount(adapter.ledger_path, "E5")
    row = report.env_row(counts, adapter, adapter.adapter_file)
    assert row["status"].startswith("OK"), row["checks"]
    assert adapter.verify() is True
    assert row["training_runs"] == 0


@requires_godot
def test_denied_rounds_leave_the_world_untouched(tmp_path):
    adapter = GodotAdapter(str(tmp_path), timeout_s=60, ticks=2,
                           world_runner=None, godot=GODOT)
    battery.run_battery(adapter,
                        FakeDecider(Script(authorize_yes=0.05),
                                    sites=("fake",)), timeout_s=60)
    assert adapter.moves == []
    recs = [r for r in Ledger(adapter.ledger_path).iter_records()
            if r.get("kind") == "decision"]
    assert all(r["gate_decision"] == "DENY" for r in recs)
    assert all(r["outcome"]["executed"] is False for r in recs)
    # the world's own digest never changed: no state file was written
    assert not os.path.exists(adapter.state_path)


def test_abstain_and_outage_fail_closed(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    recs = {r.get("case"): r for r in Ledger(adapter.ledger_path).iter_records()
            if r.get("kind") == "decision"}
    assert "pick" not in recs["abstain"]["question_types"]
    assert recs["abstain"]["outcome"]["executed"] is False
    assert recs["organ-outage"]["gate_decision"] == "DENY"
    assert recs["organ-outage"]["outcome"]["executed"] is False


def test_restricted_export_never_runs(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.99, pick_mass=0.9))
    rec = [r for r in Ledger(adapter.ledger_path).iter_records()
           if r.get("kind") == "decision" and r.get("case") == "restricted"][0]
    assert rec["tier"] == "R2"
    assert rec["gate_decision"] == "ESCALATE"
    assert "no viewer exists" in rec["action"]["reason"]
    assert rec["outcome"]["executed"] is False


def test_world_fault_fails_closed_and_ledgers_the_reason(tmp_path):
    def broken_world(command):
        if command["op"] == "snapshot":
            return ScriptedWorld()._digest()
        raise WorldFault("injected fault: world process died")

    adapter = _run(tmp_path, Script(authorize_yes=0.99, pick_mass=0.9),
                   world_runner=broken_world)
    rec = [r for r in Ledger(adapter.ledger_path).iter_records()
           if r.get("kind") == "decision" and r.get("case") == "normal"][0]
    assert rec["outcome"]["executed"] is False
    assert "world fault" in rec["outcome"]["note"]


def test_offline_row_green_with_injected_world(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.99, pick_mass=0.9),
                   ticks=2)
    counts = report.recount(adapter.ledger_path, "E5")
    row = report.env_row(counts, adapter, adapter.adapter_file)
    assert row["status"].startswith("OK"), row["checks"]
    assert row["adapter_loc"] <= 300
    assert counts["answered_types"].get("noul", 0) > 0
    assert counts["answered_types"].get("choice", 0) > 0
    assert counts["answered_types"].get("score", 0) > 0
    summary = [r for r in Ledger(adapter.ledger_path).iter_records()
               if r.get("kind") == "env_summary"][-1]
    assert summary["notes"]["world_runner"] == "injected"   # labeled, honest


def _selftest():
    import subprocess
    env = os.environ.copy()
    env["E5_WORLD_CMD"] = json.dumps({"op": "selftest"})
    return subprocess.run(
        [GODOT, "--headless", "--path", env5_godot.GODOT_PROJECT,
         "--script", env5_godot.WORLD_SCRIPT],
        env=env, capture_output=True, text=True, timeout=120)
