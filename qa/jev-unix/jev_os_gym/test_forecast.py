"""Pure tests for the JEV-NAV forecast organ — no network, no LLM, no gym run."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from forecast import (BASELINE, JEV_FACTOR, EpisodePredictor, ForecastLedger,
                      ForecastRecord, score_forecast)

METRICS = ("makespan", "deadline_misses", "p95_interactive_turnaround", "completed")


def make_record(**over: Any) -> ForecastRecord:
    kwargs: dict[str, Any] = {
        "controller": "jev_typed",
        "seed": 4100,
        "prediction": {"makespan": 100.0, "deadline_misses": 37.0,
                       "p95_interactive_turnaround": 40.0, "completed": 100.0},
        "confidence": 0.8,
    }
    kwargs.update(over)
    return ForecastRecord(**kwargs)


def test_record_defaults_and_confidence_validation() -> None:
    rec = make_record()
    assert len(rec.forecast_id) == 32
    assert all(c in "0123456789abcdef" for c in rec.forecast_id)  # uuid4 hex
    assert rec.created_ts > 0
    assert rec.outcome is None and rec.error is None
    assert rec.alternatives == []
    with pytest.raises(ValueError):
        make_record(confidence=1.5)
    with pytest.raises(ValueError):
        make_record(confidence=-0.1)


def test_add_and_pending_lifecycle(tmp_path: Path) -> None:
    path = tmp_path / "forecast_ledger.jsonl"
    ledger = ForecastLedger(path)
    rec = make_record()
    ledger.add_forecast(rec)
    assert [r.forecast_id for r in ledger.pending()] == [rec.forecast_id]
    ledger.record_outcome(rec.forecast_id, {"makespan": 120.0})
    assert ledger.pending() == []
    # Append-only JSONL: a fresh instance reloads the same state from disk.
    reloaded = ForecastLedger(path)
    assert reloaded.pending() == []
    assert reloaded.score()["count"] == 1


def test_outcome_appends_new_record_original_untouched(tmp_path: Path) -> None:
    path = tmp_path / "forecast_ledger.jsonl"
    ledger = ForecastLedger(path)
    rec = make_record()
    ledger.add_forecast(rec)
    lines_before = path.read_text(encoding="utf-8").splitlines()
    assert len(lines_before) == 1
    ledger.record_outcome(rec.forecast_id, {"makespan": 120.0, "deadline_misses": 30.0,
                                            "p95_interactive_turnaround": 50.0,
                                            "completed": 100.0})
    lines_after = path.read_text(encoding="utf-8").splitlines()
    assert len(lines_after) == 2
    assert lines_after[0] == lines_before[0]  # original forecast line byte-identical
    outcome_line = json.loads(lines_after[1])
    assert outcome_line["record"] == "outcome"
    assert outcome_line["forecast_id"] == rec.forecast_id
    assert outcome_line["outcome"]["makespan"] == 120.0
    assert outcome_line["error"]["per_metric"]["makespan"] == pytest.approx(20.0)
    # The caller's in-memory record is never mutated either.
    assert rec.outcome is None and rec.error is None


def test_score_mape_known_numbers() -> None:
    s = score_forecast({"m": 100.0}, {"m": 120.0})
    assert s["per_metric"]["m"] == pytest.approx(20.0)  # 100 vs 120 -> 20%
    assert s["mean_mape"] == pytest.approx(20.0)
    assert s["count"] == 1
    multi = score_forecast({"a": 100.0, "b": 50.0}, {"a": 150.0, "b": 60.0})
    assert multi["per_metric"]["a"] == pytest.approx(50.0)
    assert multi["per_metric"]["b"] == pytest.approx(20.0)
    assert multi["mean_mape"] == pytest.approx(35.0)
    assert multi["count"] == 2


def test_score_zero_denominator_guard() -> None:
    # Error is relative to the PREDICTION: a zero prediction is undefined.
    guarded = score_forecast({"x": 0}, {"x": 5.0})
    assert guarded["per_metric"]["x"] is None
    assert guarded["count"] == 0
    assert guarded["mean_mape"] is None
    mixed = score_forecast({"x": 0, "y": 100.0}, {"x": 5.0, "y": 120.0})
    assert mixed["per_metric"]["x"] is None
    assert mixed["per_metric"]["y"] == pytest.approx(20.0)
    assert mixed["mean_mape"] == pytest.approx(20.0)
    assert mixed["count"] == 1
    assert mixed["skipped"] == ["x"]


def test_predictor_returns_all_metrics() -> None:
    predictor = EpisodePredictor()
    for controller in ("traditional", "jev_cold", "jev_warm", "jev_typed", "local"):
        pred = predictor.predict(controller, 4100, 100)
        assert set(pred) == set(METRICS)
        assert all(isinstance(v, (int, float)) for v in pred.values())
    traditional = predictor.predict("traditional", 4100, 100)
    assert traditional["makespan"] == BASELINE["makespan"]
    assert traditional["p95_interactive_turnaround"] == BASELINE["p95_interactive_turnaround"]
    typed = predictor.predict("jev_typed", 4100, 100)
    assert typed["p95_interactive_turnaround"] == (
        BASELINE["p95_interactive_turnaround"] * JEV_FACTOR["jev_typed"])


def test_predictor_deterministic() -> None:
    predictor = EpisodePredictor()
    first = predictor.predict("jev_warm", 4100, 100)
    assert predictor.predict("jev_warm", 4100, 100) == first
    # The v1 model is seed-blind: only the controller factor moves p95.
    assert predictor.predict("jev_warm", 4101, 100) == first
    assert (predictor.predict("traditional", 4100, 100)["p95_interactive_turnaround"]
            != first["p95_interactive_turnaround"])


def test_ledger_score_aggregates_mape(tmp_path: Path) -> None:
    ledger = ForecastLedger(tmp_path / "forecast_ledger.jsonl")
    f1 = make_record(prediction={"makespan": 100.0})
    f2 = make_record(controller="traditional", seed=4101, prediction={"makespan": 200.0})
    f3 = make_record(controller="local", seed=4102, prediction={"makespan": 150.0})
    for rec in (f1, f2, f3):
        ledger.add_forecast(rec)
    ledger.record_outcome(f1.forecast_id, {"makespan": 120.0})  # 20% error
    ledger.record_outcome(f2.forecast_id, {"makespan": 200.0})  # 0% error
    report = ledger.score()
    assert report["count"] == 2
    assert report["per_metric"]["makespan"] == pytest.approx(10.0)
    assert report["mean_mape"] == pytest.approx(10.0)
    # f3 has no outcome yet: stays pending, contributes nothing to the score.
    assert [r.forecast_id for r in ledger.pending()] == [f3.forecast_id]


def test_record_outcome_unknown_id_raises(tmp_path: Path) -> None:
    ledger = ForecastLedger(tmp_path / "forecast_ledger.jsonl")
    with pytest.raises(KeyError):
        ledger.record_outcome("nope", {"makespan": 1.0})
