# qa/jev-unix/universality/test_env1.py
"""E1 gym adapter offline: a real episode driven by a scripted organ."""
from conftest import Script
from jev_abi.decider import FakeDecider
from jev_abi.ledger import Ledger

import battery
from env1_gym import GymAdapter
import report


def _run(tmp_path, script, **kw):
    adapter = GymAdapter(str(tmp_path), max_ticks=kw.pop("max_ticks", 30),
                         decision_interval=2, timeout_s=5, **kw)
    organ = FakeDecider(script, sites=("fake",))
    battery.run_battery(adapter, organ, timeout_s=5)
    return adapter


def test_episode_runs_and_ledgers(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    assert adapter.episode_result is not None
    assert adapter.episode_result["completed"] > 0
    records = list(Ledger(adapter.ledger_path).iter_records())
    normal = [r for r in records if r.get("case") == "normal"]
    assert normal, "the episode must produce battery rounds"
    assert all(r["env"] == "E1" for r in records
               if r["kind"] in ("decision", "env_summary"))
    episode = [r for r in records if r.get("event") == "episode_summary"]
    assert episode and episode[0]["result"]["completed"] > 0
    # the gym's own native ledger also lives in the run dir (READ-ONLY reuse)
    import os
    assert os.path.exists(os.path.join(str(tmp_path), "gym_ledger.jsonl"))


def test_acceptance_row_green(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    counts = report.recount(adapter.ledger_path, "E1")
    row = report.env_row(counts, adapter, adapter.adapter_file)
    assert row["status"].startswith("OK"), row["checks"]
    assert row["training_runs"] == 0
    assert row["adapter_loc"] <= 300


def test_confident_organ_ranking_applied(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9, pick_mass=0.9))
    records = list(Ledger(adapter.ledger_path).iter_records())
    applied = [r for r in records if r.get("kind") == "decision"
               and r.get("case") == "normal" and r["outcome"]["executed"]]
    assert applied, "a confident organ must drive at least one tick"
    for rec in applied:
        assert rec["action"]["ranking"], "applied rounds carry a ranking"
        # closed enum: nothing outside the askable candidates ever ranks
        askable = set(rec["proposal"]["candidates"])
        assert set(rec["action"]["ranking"]) <= askable
        assert rec["proposal"]["domain"] in ("admit", "cpu", "disk", "network")


def test_low_confidence_tick_withholds_without_guessing(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.5))
    records = list(Ledger(adapter.ledger_path).iter_records())
    withheld = [r for r in records if r.get("case") == "normal"
                and r["gate_decision"] == "ESCALATE"]
    assert withheld, "a 0.5 organ answer must escalate"
    for rec in withheld:
        assert rec["outcome"]["executed"] is False
        assert "canonical order" in rec["action"]["reason"]


def test_injected_cases_present_and_labeled(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9))
    records = [r for r in Ledger(adapter.ledger_path).iter_records()
               if r["kind"] == "decision"]
    by_case = {r["case"]: r for r in records if r.get("kind") == "decision"}
    assert set(by_case) == {"normal", "abstain", "organ-outage", "restricted"}
    assert by_case["abstain"]["outcome"]["executed"] is False
    assert "no askable candidate" in by_case["abstain"]["injected_fault"]
    assert by_case["organ-outage"]["gate_decision"] == "DENY"
    assert by_case["restricted"]["gate_decision"] == "ESCALATE"
    assert by_case["restricted"]["tier"] == "R2"


def test_verify_requires_a_real_episode(tmp_path):
    adapter = _run(tmp_path, Script(authorize_yes=0.9), max_ticks=30)
    assert adapter.verify() is True
    empty = GymAdapter(str(tmp_path / "empty"), max_ticks=30)
    assert empty.verify() is False  # no episode ran, no green row
