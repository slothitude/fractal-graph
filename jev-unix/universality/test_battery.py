# qa/jev-unix/universality/test_battery.py
"""M0: the full battery loop offline — same case plan, one ledger shape,
injected faults labeled, verdicts recounted."""
from collections import Counter

from conftest import Script
from jev_abi.decider import FakeDecider
from jev_abi.ledger import Ledger

import battery
from adapter import AdapterBase


class SyntheticAdapter(AdapterBase):
    """The smallest adapter that exercises every seam."""
    env = "T1"
    action_noun = "widget"

    def prepare(self, case):
        if case == "abstain":
            return {"state": "degenerate: no widgets",
                    "questions": battery.build_questions(None, self.action_noun),
                    "tier": "R0", "proposal": None,
                    "injected": "no askable candidate"}
        if case == "organ-outage":
            return {"state": "ready",
                    "questions": battery.build_questions(["a", "b"], self.action_noun),
                    "tier": "R0", "proposal": {"candidates": ["a", "b"]},
                    "injected": "organ endpoint unreachable"}
        if case == "restricted":
            return {"state": "tier-R2 proposal pending",
                    "questions": battery.build_questions(["x", "y"], self.action_noun),
                    "tier": "R2", "proposal": {"candidates": ["x", "y"]},
                    "injected": "R2 proposal"}
        raise ValueError(case)

    def apply(self, result, gate, case, proposal=None):
        if case in ("normal", "organ-outage"):
            if gate["decision"] != battery.policy.ALLOW:
                return self._withhold(gate["decision"])
            return {"action": "do", "executed": True}
        return self._refuse("case %s refused" % case)

    def outcome(self, action, case, proposal=None):
        return {"executed": bool((action or {}).get("executed"))}

    def run_normal(self, organ, record):
        questions = battery.build_questions(["a", "b"], self.action_noun)
        result, gate, _lat = battery.decide_round(organ, "normal state",
                                                  questions, "R0", 5)
        action = self.apply(result, gate, "normal")
        record(case="normal", state="normal state", questions=questions,
               tier="R0", result=result, gate=gate, action=action,
               outcome=self.outcome(action, "normal"))
        return {"rounds": 1}


def _run(tmp_path, script, sites=("fake",)):
    adapter = SyntheticAdapter(str(tmp_path))
    organ = FakeDecider(script, sites=sites)
    battery.run_battery(adapter, organ, timeout_s=5)
    return adapter, organ


def test_full_loop_records_one_shape(tmp_path):
    adapter, _organ = _run(tmp_path, Script(authorize_yes=0.9))
    records = list(Ledger(adapter.ledger_path).iter_records())
    decisions = [r for r in records if r["kind"] == "decision"]
    assert [d["case"] for d in decisions] == \
        ["normal", "abstain", "organ-outage", "restricted"]
    assert all(d["env"] == "T1" for d in decisions)
    assert all(d["training_runs"] == 0 for d in decisions)
    summary = [r for r in records if r["kind"] == "env_summary"]
    assert summary and summary[0]["training_runs"] == 0


def test_every_normal_round_answers_all_three_types(tmp_path):
    adapter, _organ = _run(tmp_path, Script(authorize_yes=0.9))
    records = list(Ledger(adapter.ledger_path).iter_records())
    normal = [r for r in records if r.get("case") == "normal"]
    assert normal
    for rec in normal:
        assert set(rec["question_types"]) == {"authorize", "pick", "risk"}
        assert set(rec["answers"]) == {"authorize", "pick", "risk"}
        assert rec["state_chars"] <= 500


def test_abstain_case_has_no_pick_question(tmp_path):
    adapter, _organ = _run(tmp_path, Script(authorize_yes=0.9))
    records = list(Ledger(adapter.ledger_path).iter_records())
    abstain = [r for r in records if r.get("case") == "abstain"]
    assert abstain and "pick" not in abstain[0]["question_types"]
    assert abstain[0]["injected_fault"]


def test_organ_outage_fails_closed_with_zero_execution(tmp_path):
    adapter, _organ = _run(tmp_path, Script(authorize_yes=0.9))
    records = list(Ledger(adapter.ledger_path).iter_records())
    outage = [r for r in records if r.get("case") == "organ-outage"]
    assert outage[0]["gate_decision"] == "DENY"
    assert outage[0]["answers"] == {}
    assert outage[0]["outcome"]["executed"] is False
    assert "unreachable" in outage[0]["injected_fault"]


def test_restricted_escalates_with_zero_execution(tmp_path):
    adapter, _organ = _run(tmp_path, Script(authorize_yes=0.9))
    records = list(Ledger(adapter.ledger_path).iter_records())
    restricted = [r for r in records if r.get("case") == "restricted"]
    assert restricted[0]["gate_decision"] == "ESCALATE"
    assert restricted[0]["tier"] == "R2"
    assert restricted[0]["outcome"]["executed"] is False


def test_confident_normal_round_executes(tmp_path):
    adapter, _organ = _run(tmp_path, Script(authorize_yes=0.9))
    records = list(Ledger(adapter.ledger_path).iter_records())
    normal = [r for r in records if r.get("case") == "normal"][0]
    assert normal["gate_decision"] == "ALLOW"
    assert normal["outcome"]["executed"] is True


def test_site_failure_is_isolated_not_fatal(tmp_path):
    adapter, organ = _run(tmp_path, Script(authorize_yes=0.9),
                          sites=("fake", "ghost"))
    records = list(Ledger(adapter.ledger_path).iter_records())
    normal = [r for r in records if r.get("case") == "normal"][0]
    # the ghost site's error is the ghost's own SiteAnswers.error — the
    # battery gated on the one voice that answered
    assert normal["gate_decision"] == "ALLOW"
    assert normal["agreement_verdicts"]["authorize"][1] == 1


def test_ledger_verifies(tmp_path):
    adapter, _organ = _run(tmp_path, Script(authorize_yes=0.9))
    assert adapter.verify() is True


def test_verdict_spread_is_complete(tmp_path):
    counts = Counter()
    adapter, _organ = _run(tmp_path, Script(authorize_yes=0.9))
    for r in Ledger(adapter.ledger_path).iter_records():
        if r["kind"] == "decision":
            counts[r["gate_decision"]] += 1
    assert counts["DENY"] >= 1 and counts["ESCALATE"] >= 1
