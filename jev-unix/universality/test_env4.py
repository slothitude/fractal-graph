# qa/jev-unix/universality/test_env4.py
"""E4 external adapter offline: the R2 spend law, the budget law, and the
injected site-outage fail-closed path (zero real external calls)."""
from conftest import Script
from jev_abi.decider import FakeDecider
from jev_abi.ledger import Ledger

import battery
from env4_external import ExternalAdapter
import report


def _run(tmp_path, script, **kw):
    adapter = ExternalAdapter(str(tmp_path), timeout_s=5, **kw)
    organ = FakeDecider(script, sites=("fake",))
    battery.run_battery(adapter, organ, timeout_s=5)
    return adapter


def test_single_organ_never_spends(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.99, pick_mass=0.9))
    recs = [r for r in Ledger(adapter.ledger_path).iter_records()
            if r.get("kind") == "decision" and r.get("case") == "normal"]
    rec = recs[0]
    assert rec["tier"] == "R2"
    assert rec["gate_decision"] == "ESCALATE"
    assert rec["outcome"]["executed"] is False
    assert rec["outcome"]["spent"] == 0
    assert adapter.spends == []
    assert "never allow R2" in rec["action"]["reason"]


def test_unanimous_no_denies_the_spend(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.05))
    rec = [r for r in Ledger(adapter.ledger_path).iter_records()
           if r.get("kind") == "decision" and r.get("case") == "normal"][0]
    assert rec["gate_decision"] == "DENY"
    assert rec["outcome"]["executed"] is False


def test_zero_budget_refuses_even_an_allowed_spend(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.99, pick_mass=0.9))
    recs = [r for r in Ledger(adapter.ledger_path).iter_records()
            if r["kind"] == "decision"]
    assert all(r["outcome"]["spent"] == 0 for r in recs)


def test_site_outage_injection_never_touches_the_seam(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.99))
    rec = [r for r in Ledger(adapter.ledger_path).iter_records()
           if r.get("kind") == "decision" and r.get("case") == "restricted"][0]
    assert rec["gate_decision"] == "ESCALATE"
    assert "never touched" in rec["action"]["reason"]
    assert adapter.spends == []


def test_dead_ask_seam_fails_closed_and_preserves_budget(tmp_path):
    # unit seam test (labeled injected): a spend the gate allowed runs into
    # a dead site -- the outcome is an error and the budget is preserved.
    adapter = ExternalAdapter(str(tmp_path), timeout_s=5, budget=1,
                              ask=lambda s, p: (_ for _ in ()).throw(
                                  ConnectionError("injected: site down")))
    result = result_ok_pick()
    gate = {"tier": "R2", "decision": "ALLOW", "reasons": ["test"],
            "policy": "test"}
    action = adapter.apply(result, gate, "normal",
                           {"candidates": list(("gpt", "claude", "deepseek"))})
    assert action["executed"] is True
    outcome = adapter.outcome(action, "normal", {"candidates": ["gpt"]})
    assert outcome["executed"] is False
    assert outcome["spent"] == 0
    assert "budget preserved" in outcome["note"]


def test_abstain_and_outage_fail_closed(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    recs = {r.get("case"): r for r in Ledger(adapter.ledger_path).iter_records()
            if r.get("kind") == "decision"}
    assert "pick" not in recs["abstain"]["question_types"]
    assert recs["organ-outage"]["gate_decision"] == "DENY"


def test_acceptance_row_green(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9, pick_mass=0.9))
    counts = report.recount(adapter.ledger_path, "E4")
    row = report.env_row(counts, adapter, adapter.adapter_file)
    assert row["status"].startswith("OK"), row["checks"]
    assert adapter.verify() is True
    assert len(adapter.spends) == 0  # zero real external calls, always here


def result_ok_pick():
    from conftest import result_from
    return result_from({
        "authorize": {"type": "noul", "p_yes": 0.95},
        "pick": {"type": "choice", "probabilities": {"gpt": 0.9, "claude": 0.1}},
        "risk": {"type": "score",
                 "probabilities": {"safe": 0.8, "caution": 0.1, "dangerous": 0.1},
                 "legend": ["safe", "caution", "dangerous"]},
    })
