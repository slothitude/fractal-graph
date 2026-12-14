#!/usr/bin/env python3
"""JEV-NAV forecast organ: prediction records for the Numbat OS gym.

Before an episode runs, an organ FORECASTS the metrics the gym's
episode_summary will later report; after the run the OUTCOME is appended to
this ledger and the ERROR (MAPE) is computed.  This module is the
calibration-data generator behind VISION-2's law — "compare what it thought
would happen versus what actually happened" — and VISION-9 §9's controlled
improvement loop (ledger evidence -> analysis -> candidate predictor ->
evaluation -> rollout).

The ledger is append-only JSONL, the same discipline as the gym's
PersistentLedger: an outcome NEVER edits its forecast line; the pairing
happens at read time by forecast_id.

The v1 EpisodePredictor is a deliberately crude linear model hardcoded from
the known shipped results.  Its purpose is to be measured and improved, not
to be right.
"""
from __future__ import annotations

import json
import time
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

# --- v1 crude linear model: known shipped gym results -----------------------
# Traditional-controller baseline approximations (episode_summary shape).
BASELINE: dict[str, float] = {
    "makespan": 170.0,
    "deadline_misses": 37.0,
    "p95_interactive_turnaround": 80.0,
    "completed": 100.0,
}
# Interactive tail latency multiplier per controller (JEV beats baseline).
JEV_FACTOR: dict[str, float] = {
    "jev_cold": 0.55,
    "jev_warm": 0.55,
    "jev_typed": 0.5,
    "local": 0.6,
}
FORECAST_METRICS = tuple(BASELINE)
WORKLOAD_SIZE = 100  # tasks per shipped gym episode (make_workload default n)


@dataclass
class ForecastRecord:
    """One forecast: identity, prediction, confidence, alternatives.

    ``outcome``/``error`` stay None on the forecast line forever — they are
    appended later as separate ledger records (append-only law).
    """
    forecast_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    controller: str = ""
    seed: int = 0
    created_ts: float = field(default_factory=time.time)
    prediction: dict[str, float] = field(default_factory=dict)
    confidence: float = 1.0
    alternatives: list[dict[str, Any]] = field(default_factory=list)
    outcome: dict[str, Any] | None = None
    error: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= float(self.confidence) <= 1.0:
            raise ValueError(f"confidence must be in [0, 1], got {self.confidence}")


def score_forecast(prediction: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
    """Percentage error per metric + mean, guarding zero/missing denominators.

    Error convention (calibration contract): |prediction - outcome| relative to
    the PREDICTION, so prediction 100 vs outcome 120 is a 20% miss — "how wrong
    was what the organ claimed", not the textbook actual-denominator MAPE.
    A zero prediction has no defined percentage error and is skipped.

    Returns {"per_metric": {metric: percent | None}, "mean_mape": percent | None,
    "count": metrics scored, "skipped": [metrics with no defined error]}.
    """
    per_metric: dict[str, float | None] = {}
    skipped: list[str] = []
    scored: list[float] = []
    for metric, predicted in prediction.items():
        try:
            p = float(predicted)
            a = float(outcome.get(metric))
        except (TypeError, ValueError):
            per_metric[metric] = None
            skipped.append(metric)
            continue
        if p == 0.0:  # guard zero denominator: % error is undefined
            per_metric[metric] = None
            skipped.append(metric)
            continue
        error = abs(p - a) / abs(p) * 100.0
        per_metric[metric] = round(error, 4)
        scored.append(error)
    mean = round(sum(scored) / len(scored), 4) if scored else None
    return {"per_metric": per_metric, "mean_mape": mean,
            "count": len(scored), "skipped": skipped}


class ForecastLedger:
    """Append-only JSONL ledger of forecasts and their recorded outcomes.

    Wire format — two record kinds, one per line:
      {"record": "forecast", "forecast_id": ..., "controller": ..., ...}
      {"record": "outcome", "forecast_id": ..., "outcome": {...}, "error": {...}}
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.records: list[dict[str, Any]] = []
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue  # same tolerance as the gym's PersistentLedger
            if isinstance(event, dict):
                self.records.append(event)

    def _append(self, record: dict[str, Any]) -> None:
        self.records.append(record)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")

    def add_forecast(self, rec: ForecastRecord) -> dict[str, Any]:
        stored = {"record": "forecast", **asdict(rec)}
        self._append(stored)
        return stored

    def record_outcome(self, forecast_id: str, outcome: dict[str, Any]) -> dict[str, Any]:
        """Append a NEW outcome record for forecast_id; never edits the original."""
        forecast = self._forecast_index().get(forecast_id)
        if forecast is None:
            raise KeyError(f"unknown forecast_id: {forecast_id}")
        error = score_forecast(forecast.get("prediction", {}), outcome)
        stored = {"record": "outcome", "forecast_id": forecast_id,
                  "ts": time.time(), "outcome": outcome, "error": error}
        self._append(stored)
        return stored

    def pending(self) -> list[ForecastRecord]:
        """Forecasts that have no outcome record yet."""
        outcomes = self._outcome_index()
        return [self._to_record(rec) for fid, rec in self._forecast_index().items()
                if fid not in outcomes]

    def score(self) -> dict[str, Any]:
        """Aggregate MAPE over every forecast that has an outcome."""
        forecasts = self._forecast_index()
        outcomes = self._outcome_index()
        per_metric: dict[str, list[float]] = defaultdict(list)
        details: dict[str, dict[str, Any]] = {}
        for fid, forecast in forecasts.items():
            outcome_rec = outcomes.get(fid)
            if outcome_rec is None:
                continue
            result = score_forecast(forecast.get("prediction", {}),
                                    outcome_rec.get("outcome", {}))
            details[fid] = result
            for metric, error in result["per_metric"].items():
                if error is not None:
                    per_metric[metric].append(error)
        flat = [e for errors in per_metric.values() for e in errors]
        return {
            "count": len(details),
            "per_metric": {m: round(sum(v) / len(v), 4)
                           for m, v in sorted(per_metric.items())},
            "mean_mape": round(sum(flat) / len(flat), 4) if flat else None,
            "forecasts": details,
        }

    # -- internals -----------------------------------------------------------
    def _forecast_index(self) -> dict[str, dict[str, Any]]:
        return {rec["forecast_id"]: rec for rec in self.records
                if rec.get("record") == "forecast"}

    def _outcome_index(self) -> dict[str, dict[str, Any]]:
        # Last outcome wins: corrections append, they never rewrite history.
        index: dict[str, dict[str, Any]] = {}
        for rec in self.records:
            if rec.get("record") == "outcome":
                index[rec["forecast_id"]] = rec
        return index

    @staticmethod
    def _to_record(stored: dict[str, Any]) -> ForecastRecord:
        names = {f.name for f in fields(ForecastRecord)}
        return ForecastRecord(**{k: v for k, v in stored.items() if k in names})


class EpisodePredictor:
    """v1 rule-based episode predictor: no LLM, deliberately crude.

    The prediction is the shipped traditional baseline scaled linearly by
    workload size, with interactive tail latency multiplied by a per-controller
    JEV factor.  The point is not accuracy — it is a fixed calibration target
    whose MAPE the ForecastLedger measures episode over episode so v2 can be
    fit against recorded outcomes (VISION-9 §9).
    """

    def predict(self, controller: str, seed: int,
                workload_hint: Any = None) -> dict[str, float]:
        """Forecast episode_summary metrics. ``seed`` is accepted but the v1
        model is seed-blind (a known limitation to be measured); workload_hint
        may be a task count or {"tasks": n}."""
        scale = self._task_estimate(workload_hint) / WORKLOAD_SIZE
        factor = JEV_FACTOR.get(controller, 1.0)
        return {
            "makespan": round(BASELINE["makespan"] * scale, 4),
            "deadline_misses": round(BASELINE["deadline_misses"] * scale, 4),
            "p95_interactive_turnaround": round(
                BASELINE["p95_interactive_turnaround"] * factor, 4),
            "completed": round(BASELINE["completed"] * scale, 4),
        }

    @staticmethod
    def _task_estimate(workload_hint: Any) -> float:
        if workload_hint is None:
            return float(WORKLOAD_SIZE)
        if isinstance(workload_hint, dict):
            return float(workload_hint.get("tasks", WORKLOAD_SIZE))
        try:
            value = float(workload_hint)
        except (TypeError, ValueError):
            return float(WORKLOAD_SIZE)
        return value if value > 0 else float(WORKLOAD_SIZE)
