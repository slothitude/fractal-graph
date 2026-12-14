# qa/jev-unix/universality/test_report.py
"""M5 table: rows recounted from ledgers, honest E5 row, acceptance checks
that fail loudly."""
import pytest
from jev_abi.ledger import Ledger

import battery
import report
from adapter import AdapterBase


class MiniAdapter(AdapterBase):
    env = "X1"
    action_noun = "widget"

    def __init__(self, run_dir):
        super().__init__(run_dir)

    def prepare(self, case):
        return {}

    def apply(self, result, gate, case, proposal=None):
        return None

    def run_normal(self, organ, record):
        return {}


def _write_ledger(run_dir, env, case_plan, training=0):
    adapter = MiniAdapter(str(run_dir))
    for case, qtypes, verdict, executed in case_plan:
        questions = {}
        if "noul" in qtypes:
            questions["authorize"] = {"type": "noul", "criteria": []}
        if "choice" in qtypes:
            questions["pick"] = {"type": "choice", "criteria": ["a", "b"]}
        if "score" in qtypes:
            questions["risk"] = {"type": "score", "criteria": ["s", "c", "d"]}
        adapter.ledger.append({
            "kind": "decision", "env": env, "case": case, "organ": "m",
            "organ_id": "m#1", "state": "s", "state_chars": 1,
            "questions": questions,
            "answers": {qid: {"type": q["type"]} for qid, q in questions.items()},
            "agreement_verdicts": {}, "tier": "R0",
            "gate_decision": verdict, "gate_reasons": [], "gate_policy": "p",
            "proposal": None, "action": None,
            "outcome": {"executed": executed}, "injected_fault": None,
            "training_runs": training})
    adapter.ledger.append({"kind": "env_summary", "env": env, "organ": "m",
                           "organ_id": "m#1", "wall_s": 0.5,
                           "adapter_file": __file__,
                           "training_runs": training, "notes": {}})
    return adapter


GOOD_PLAN = [
    ("normal", ("noul", "choice", "score"), "ALLOW", True),
    ("abstain", ("noul", "score"), "ALLOW", False),
    ("organ-outage", ("noul", "choice", "score"), "DENY", False),
    ("restricted", ("noul", "choice", "score"), "ESCALATE", False),
]


def test_row_green_on_a_full_battery(tmp_path):
    adapter = _write_ledger(tmp_path, "X1", GOOD_PLAN)
    counts = report.recount(adapter.ledger_path, "X1")
    assert counts["decisions"] == 4
    assert counts["verdicts"] == {"ALLOW": 2, "DENY": 1, "ESCALATE": 1}
    assert counts["executed"] == 1
    row = report.env_row(counts, adapter, __file__)
    assert row["status"].startswith("OK"), row["checks"]
    assert row["verify"] == "true"
    assert row["training_runs"] == 0


def test_missing_question_type_marks_row_failed(tmp_path):
    plan = [("normal", ("noul", "choice"), "ALLOW", True),
            ("abstain", ("noul",), "DENY", False),
            ("organ-outage", ("noul", "choice"), "DENY", False),
            ("restricted", ("noul", "choice"), "ESCALATE", False)]
    adapter = _write_ledger(tmp_path, "X1", plan)
    counts = report.recount(adapter.ledger_path, "X1")
    row = report.env_row(counts, adapter, __file__)
    assert not row["checks"]["types_all_three"]
    assert row["status"].startswith("FAILED")
    with pytest.raises(AssertionError):
        report.build_report([row], strict=True)


def test_training_runs_must_be_zero(tmp_path):
    adapter = _write_ledger(tmp_path, "X1", GOOD_PLAN, training=1)
    counts = report.recount(adapter.ledger_path, "X1")
    row = report.env_row(counts, adapter, __file__)
    assert not row["checks"]["training_runs_zero"]
    assert row["training_runs"] == 1


def test_no_escalation_or_denial_marks_row_failed(tmp_path):
    plan = [("normal", ("noul", "choice", "score"), "ALLOW", True)]
    adapter = _write_ledger(tmp_path, "X1", plan)
    counts = report.recount(adapter.ledger_path, "X1")
    row = report.env_row(counts, adapter, __file__)
    assert not row["checks"]["escalate_and_deny"]


def test_report_renders_five_rows_with_honest_e5(tmp_path):
    adapters = []
    rows = []
    for i, env in enumerate(("X1", "X2")):
        d = tmp_path / ("env%d" % i)
        adapter = _write_ledger(str(d), env, GOOD_PLAN)
        counts = report.recount(adapter.ledger_path, env)
        rows.append(report.env_row(counts, adapter, __file__))
    text = report.build_report(rows, e5_empty=True, strict=False,
                               live_gate={"health_ok": True,
                                          "model_listed": True,
                                          "detail": "probe"},
                               claim_notes=["note one"])
    assert "no E5 ledger in this run" in text
    assert "| E5 |" in text
    assert "| X1 |" in text and "| X2 |" in text
    assert "One organ, five environments, zero per-environment training" in text


def test_report_renders_a_real_e5_row_without_the_empty_row(tmp_path):
    adapters = []
    rows = []
    for i, env in enumerate(("X1", "E5")):
        d = tmp_path / ("env%d" % i)
        adapter = _write_ledger(str(d), env, GOOD_PLAN)
        counts = report.recount(adapter.ledger_path, env)
        rows.append(report.env_row(counts, adapter, __file__))
    text = report.build_report(rows, e5_empty=True, strict=False,
                               claim_notes=["note one"])
    assert text.count("| E5 |") == 1          # the real row, no empty twin
    assert "no E5 ledger in this run" not in text


def test_adapter_files_within_the_300_line_budget():
    import env1_gym
    import env2_software
    import env3_localai
    import env4_external
    for module in (env1_gym, env2_software, env3_localai, env4_external):
        path = module.__file__
        loc = report.adapter_loc(path)
        assert loc <= 300, "%s is %d lines, over the 300-line budget" % (path, loc)


def test_ledger_verify_column_is_real(tmp_path):
    adapter = _write_ledger(tmp_path, "X1", GOOD_PLAN)
    assert Ledger(adapter.ledger_path).verify() is True
    with open(adapter.ledger_path, "a", encoding="utf-8") as f:
        f.write("CORRUPT LINE\n")
    counts = report.recount(adapter.ledger_path, "X1")
    assert counts["ledger_verify"] is False
