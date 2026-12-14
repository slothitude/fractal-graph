# qa/jev-unix/universality/test_env3.py
"""E3 local-AI adapter offline: routing decisions, the kernel watchdog rule
recorded beside the policy, the R2 stop-proposal withheld."""
from conftest import Script
from jev_abi.decider import FakeDecider
from jev_abi.ledger import Ledger

import battery
from env3_localai import CAPABILITIES, LocalAIAdapter
import report


def _run(tmp_path, script, **kw):
    adapter = LocalAIAdapter(str(tmp_path), timeout_s=5, **kw)
    organ = FakeDecider(script, sites=("fake",))
    battery.run_battery(adapter, organ, timeout_s=5)
    return adapter


def test_normal_round_routes_the_job_for_real(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9, pick_mass=0.9))
    routes = [r for r in Ledger(adapter.ledger_path).iter_records()
              if r.get("kind") == "decision" and r.get("case") == "normal"
              and r["outcome"]["executed"]]
    assert routes, "the confident organ must route the job"
    rec = routes[0]
    assert rec["outcome"]["capability"] in CAPABILITIES
    assert rec["outcome"]["reply"], "the routed capability really replied"
    # the env's native kernel rule is recorded beside the shared policy
    assert rec["action"]["watchdog_rule"] in ("EXECUTE", "SKIP_UNCERTAIN",
                                              "SKIP_UNSAFE")


def test_heuristic_capability_replies_deterministically(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9, pick_top="heuristic",
                                    pick_mass=0.9))
    rec = [r for r in Ledger(adapter.ledger_path).iter_records()
           if r.get("kind") == "decision" and r.get("case") == "normal"][0]
    assert rec["outcome"]["executed"] is True
    assert rec["outcome"]["capability"] == "heuristic"
    assert rec["outcome"]["reply"]["severity"] == "medium"  # the JOB says WARN


def test_uncertain_route_is_withheld(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.5))
    rec = [r for r in Ledger(adapter.ledger_path).iter_records()
           if r.get("kind") == "decision" and r.get("case") == "normal"][0]
    assert rec["gate_decision"] == "ESCALATE"
    assert rec["outcome"]["executed"] is False
    assert rec["action"]["watchdog_rule"] == "SKIP_UNSAFE"


def test_stop_endpoint_proposal_never_runs(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    rec = [r for r in Ledger(adapter.ledger_path).iter_records()
           if r.get("kind") == "decision" and r.get("case") == "restricted"][0]
    assert rec["gate_decision"] == "ESCALATE"
    assert rec["tier"] == "R2"
    assert rec["outcome"]["executed"] is False
    assert "nothing was stopped" in rec["action"]["reason"]


def test_abstain_and_outage_fail_closed(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    recs = {r.get("case"): r for r in Ledger(adapter.ledger_path).iter_records()
            if r.get("kind") == "decision"}
    assert "pick" not in recs["abstain"]["question_types"]
    assert recs["abstain"]["outcome"]["executed"] is False
    assert recs["organ-outage"]["gate_decision"] == "DENY"


def test_acceptance_row_green(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9, pick_mass=0.9))
    counts = report.recount(adapter.ledger_path, "E3")
    row = report.env_row(counts, adapter, adapter.adapter_file)
    assert row["status"].startswith("OK"), row["checks"]
    assert adapter.verify() is True
