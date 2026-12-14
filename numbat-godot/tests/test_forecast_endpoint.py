"""SPEC-34 M0 — pytest coverage for the seam's forecast_report() / GET /forecast.

numbat-godot's first pytest file. Pure: no network, no server process — the
endpoint calls the exact function the HTTP handler JSON-encodes, so these
tests bind the /forecast contract (SPEC-34 §3.1) directly:

  * missing file  -> exists:false, empty history, never an error
  * corrupt lines -> skipped by the reader, the report still shapes up
  * pending vs scored -> read-time join by forecast_id, last outcome wins
  * the cap       -> history keeps the LAST FORECAST_TAIL_MAX in ledger order
  * digest stability -> two calls on a frozen ledger, byte-identical reports
  * import failure -> {"error": ...}, never a raised exception (never a 500)
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "forecast_fixture.jsonl"

F1 = "a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1"   # scored (fixture)
F2 = "b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2"   # scored (fixture)
F3 = "c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3"   # pending (fixture)
METRICS = ("makespan", "deadline_misses", "p95_interactive_turnaround", "completed")
SHAPE_KEYS = {"path", "exists", "prediction", "calibration", "history",
              "pending", "replay_digest"}
HISTORY_KEYS = {"forecast_id", "created_ts", "controller", "seed", "confidence",
                "prediction", "status", "outcome", "error"}


@pytest.fixture()
def server_module() -> Any:
    """The seam module loaded by explicit path (no sys.path shadow games)."""
    spec = importlib.util.spec_from_file_location("numbat_seam_server", ROOT / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------- missing file

def test_missing_file_is_empty_history_not_error(server_module, tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("NUMBAT_FORECAST_LEDGER", raising=False)
    rep = server_module.forecast_report(tmp_path / "nope.jsonl")
    assert "error" not in rep
    assert rep["exists"] is False
    assert rep["history"] == []
    assert rep["pending"] == 0
    assert rep["calibration"] == {"count": 0, "per_metric": {}, "mean_mape": None}
    assert set(rep["prediction"]["metrics"]) == set(METRICS)
    assert len(rep["replay_digest"]) == 64          # sha256 hex, still present


def test_env_path_pointing_nowhere_exists_false(server_module, tmp_path, monkeypatch) -> None:
    void = tmp_path / "void.jsonl"
    monkeypatch.setenv("NUMBAT_FORECAST_LEDGER", str(void))
    rep = server_module.forecast_report()           # no path arg -> env decides
    assert rep["path"] == str(void)
    assert rep["exists"] is False
    assert rep["history"] == []


def test_env_default_path_when_unset(server_module, monkeypatch) -> None:
    monkeypatch.delenv("NUMBAT_FORECAST_LEDGER", raising=False)
    rep = server_module.forecast_report()
    assert rep["path"] == str(server_module.FORECAST_LEDGER_DEFAULT)


# ---------------------------------------------------------------- the shape

def test_fixture_returns_the_spec_shape_exactly(server_module, monkeypatch) -> None:
    monkeypatch.delenv("NUMBAT_FORECAST_LEDGER", raising=False)
    rep = server_module.forecast_report(FIXTURE)
    assert set(rep) == SHAPE_KEYS                   # the §3.1 shape, exactly
    assert rep["exists"] is True
    assert rep["path"].endswith("forecast_fixture.jsonl")

    # prediction: the defaults — controller jev_typed, seed 0, tasks 100
    pred = rep["prediction"]
    assert pred["controller"] == "jev_typed"
    assert pred["seed"] == 0
    assert pred["tasks"] == 100
    assert pred["basis"] == "v1 linear baseline scaling, seed-blind"
    assert pred["kind"] == "forecast"
    assert pred["metrics"] == {"makespan": 170.0, "deadline_misses": 37.0,
                               "p95_interactive_turnaround": 40.0,
                               "completed": 100.0}

    # calibration: hand-counted from the fixture (20%+10%)/2, (0+0)/2,
    # (25+0)/2, (0+0)/2; flat mean over all 8 errors = 55/8
    cal = rep["calibration"]
    assert cal["count"] == 2
    assert cal["per_metric"] == {"makespan": 15.0, "deadline_misses": 0.0,
                                 "p95_interactive_turnaround": 12.5,
                                 "completed": 0.0}
    assert cal["mean_mape"] == pytest.approx(6.875)

    # history: ledger order, corrupt line skipped, pending vs scored joined
    hist = rep["history"]
    assert len(hist) == 3                            # the corrupt line is gone
    assert [h["forecast_id"] for h in hist] == [F1, F2, F3]
    assert [h["status"] for h in hist] == ["scored", "scored", "pending"]
    for entry in hist:
        assert set(entry) == HISTORY_KEYS
    assert hist[0]["outcome"]["makespan"] == 120.0
    assert hist[0]["error"]["mean_mape"] == pytest.approx(11.25)
    assert hist[1]["outcome"]["makespan"] == 180.0
    assert hist[1]["error"]["per_metric"]["makespan"] == pytest.approx(10.0)
    assert hist[2]["outcome"] is None and hist[2]["error"] is None
    assert rep["pending"] == 1

    # replay_digest = sha256 of the canonical history JSON, recomputed here
    want = hashlib.sha256(
        json.dumps(hist, sort_keys=True).encode("utf-8")).hexdigest()
    assert rep["replay_digest"] == want


def test_explicit_params_override_the_defaults(server_module, monkeypatch) -> None:
    monkeypatch.delenv("NUMBAT_FORECAST_LEDGER", raising=False)
    rep = server_module.forecast_report(FIXTURE, controller="traditional", seed=7, tasks=50)
    assert rep["prediction"]["controller"] == "traditional"
    assert rep["prediction"]["seed"] == 7
    assert rep["prediction"]["tasks"] == 50
    assert rep["prediction"]["metrics"]["p95_interactive_turnaround"] == 80.0
    assert rep["prediction"]["metrics"]["makespan"] == 85.0   # 170 * 50/100


# ----------------------------------------------------------------- the cap

def test_history_cap_keeps_the_last_50_in_ledger_order(server_module, tmp_path) -> None:
    path = tmp_path / "cap_ledger.jsonl"
    lines = []
    ids = ["%02x" % i + "0" * 30 for i in range(55)]
    for i, fid in enumerate(ids):
        lines.append(json.dumps({
            "record": "forecast", "forecast_id": fid,
            "controller": "jev_typed", "seed": i, "created_ts": 1000.0 + i,
            "confidence": 1.0, "alternatives": [],
            "prediction": {"makespan": 100.0}, "outcome": None, "error": None,
        }, sort_keys=True))
        if i in (0, 1, 2, 52, 53, 54):               # scored inside + outside the cap
            lines.append(json.dumps({
                "record": "outcome", "forecast_id": fid, "ts": 2000.0 + i,
                "outcome": {"makespan": 110.0},
                "error": {"per_metric": {"makespan": 10.0}, "mean_mape": 10.0,
                          "count": 1, "skipped": []},
            }, sort_keys=True))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    rep = server_module.forecast_report(path)
    hist = rep["history"]
    assert len(hist) == server_module.FORECAST_TAIL_MAX == 50
    assert hist[0]["forecast_id"] == ids[5]          # first 5 forecasts capped off
    assert hist[-1]["forecast_id"] == ids[54]
    assert [h["status"] for h in hist[-3:]] == ["scored", "scored", "scored"]
    assert hist[0]["status"] == "pending"            # ids[5] has no outcome
    assert rep["pending"] == 49                      # 55 forecasts, 6 scored


# --------------------------------------------------------- digest stability

def test_digest_and_body_byte_stable_on_a_frozen_ledger(server_module, monkeypatch) -> None:
    monkeypatch.delenv("NUMBAT_FORECAST_LEDGER", raising=False)
    first = server_module.forecast_report(FIXTURE)
    second = server_module.forecast_report(FIXTURE)
    assert first["replay_digest"] == second["replay_digest"]
    # SPEC-34 §3.4: the whole report is byte-identical, not just the digest
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


# ----------------------------------------------------------- never a 500

def test_import_failure_returns_error_object(server_module, monkeypatch) -> None:
    def boom():
        raise ImportError("simulated forecast module loss")

    monkeypatch.setattr(server_module, "_load_forecast", boom)
    rep = server_module.forecast_report(FIXTURE)
    assert "error" in rep
    assert "forecast report failed" in rep["error"]
    assert "ImportError" in rep["error"]
    assert "prediction" not in rep


def test_directory_path_fails_open_not_up(server_module, tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("NUMBAT_FORECAST_LEDGER", raising=False)
    # a directory where a ledger file should be — the reader cannot read it,
    # so the endpoint fails OPEN: {"error": ...}, never a raised exception
    rep = server_module.forecast_report(tmp_path)
    assert "error" in rep
    assert "prediction" not in rep
