# qa/jev-unix/universality/test_env2.py
"""E2 software adapter offline: one real gated command cycle in a scratch
workspace (echo/git run for real; the denylist and unknown tiers never do)."""
import shutil

from conftest import Script
from jev_abi.decider import FakeDecider
from jev_abi.ledger import Ledger

import battery
from env2_software import SoftwareAdapter
import report


def _run(tmp_path, script, **kw):
    adapter = SoftwareAdapter(str(tmp_path), workspace=str(tmp_path / "ws"),
                              timeout_s=5, **kw)
    organ = FakeDecider(script, sites=("fake",))
    battery.run_battery(adapter, organ, timeout_s=5)
    return adapter


def test_cycle_executes_kernel_allowed_commands(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9, pick_mass=0.9))
    # round 1 picks "git status --short" (R0) -> executes; round 2 picks
    # "python -m pytest -q" (kernel classifies it R2) -> withheld; round 3
    # picks "echo universality-e2-ok" (R0) -> executes
    assert len(adapter.executions) == 2
    assert all(e["exit_code"] == 0 for e in adapter.executions)
    assert not any("pytest" in e["command"] for e in adapter.executions)
    records = [r for r in Ledger(adapter.ledger_path).iter_records()
               if r.get("kind") == "decision" and r.get("case") == "normal"]
    tiers = [r["tier"] for r in records]
    assert "R0" in tiers and "R2" in tiers
    pytest_round = [r for r in records if r["tier"] == "R2"]
    assert pytest_round and pytest_round[0]["gate_decision"] == "ESCALATE"
    assert pytest_round[0]["outcome"]["executed"] is False


def test_denylist_proposal_is_a_zero_organ_deny(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    records = [r for r in Ledger(adapter.ledger_path).iter_records()
               if r.get("kind") == "decision" and r.get("case") == "restricted"]
    rec = records[0]
    assert rec["gate_decision"] == "DENY"
    assert rec["tier"] == "R3"
    assert any("denylisted" in r for r in rec["gate_reasons"])
    assert rec["outcome"]["executed"] is False
    assert not any("rm -rf" in e["command"] for e in adapter.executions)


def test_clean_workspace_refuses_the_abstain_case(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    rec = [r for r in Ledger(adapter.ledger_path).iter_records()
           if r.get("case") == "abstain"][0]
    assert "pick" not in rec["question_types"]
    assert rec["outcome"]["executed"] is False


def test_organ_outage_fails_closed(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    rec = [r for r in Ledger(adapter.ledger_path).iter_records()
           if r.get("case") == "organ-outage"][0]
    assert rec["gate_decision"] == "DENY"
    assert rec["outcome"]["executed"] is False


def test_acceptance_row_green(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9, pick_mass=0.9))
    counts = report.recount(adapter.ledger_path, "E2")
    row = report.env_row(counts, adapter, adapter.adapter_file)
    assert row["status"].startswith("OK"), row["checks"]
    assert row["executed"] >= 2
    assert adapter.verify() is True


def test_workspace_is_a_scratch_repo_inside_the_run(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    assert str(adapter.workspace).startswith(str(tmp_path))
    assert (tmp_path / "ws" / "UNIVERSALITY.txt").exists()
    if shutil.which("git"):
        assert (tmp_path / "ws" / ".git").is_dir()
