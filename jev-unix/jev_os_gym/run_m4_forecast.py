#!/usr/bin/env python3
"""SPEC-34 M4: real forecast+outcome pairs into the forecast ledger.

For each pre-registered episode, in this order:
  1. BEFORE the episode: EpisodePredictor().predict(controller, seed, tasks)
     -> ForecastRecord -> ForecastLedger.add_forecast().  The PREDICTION is
     its own ledger line; its outcome/error fields stay None on that line
     forever (append-only law — an outcome never edits its forecast).
  2. The episode runs through the gym's own run_episode() code path.  The
     organ is LIVE: the gym's jev_typed controller driving d1-2B over
     /v1/systemone on the shared llama-swap endpoint.
  3. AFTER the episode: ForecastLedger.record_outcome(forecast_id, outcome)
     with exactly the four metrics the predictor forecast (an
     episode_summary subset) — a NEW outcome line carrying the scored
     error (MAPE relative to the PREDICTION, forecast.score_forecast).

Bounded horizon, pre-registered in <gym-ledger-dir>/preregistration.json
BEFORE anything is written: d1-2B runs ttl -1 on the shared endpoint — one
llama-swap reload per call after idle (observed 15s-4.6min) — so each live
episode is bounded to --max-ticks 24 at --decision-interval 4, the exact
E1-adapter precedent (universality/live_run.py's default --max-ticks 24).
run_episode() itself has no horizon parameter, so the runner temporarily
swaps gym.Simulator for a horizon-pinned subclass and restores it in a
``finally`` (the gym's code path — ledger, organ census, fallback law — is
otherwise untouched).  The flagship's full 100-task sweep stays untouched
as Milestone-1 evidence.  These episodes measure the FORECAST ORGAN
(predicted vs fact), not scheduling superiority, and the v1 predictor's
full-horizon basis will score a LARGE MAPE against a bounded horizon by
construction — that is the honesty law working: the crude model is meant
to be measured, not right.

Run:  python run_m4_forecast.py
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path
from typing import Any

import jev_os_gym as gym
from forecast import FORECAST_METRICS, EpisodePredictor, ForecastLedger, ForecastRecord

DEFAULT_BASE_URL = "http://192.168.0.33:8180"
DEFAULT_MODEL = "d1-2B"
DEFAULT_FORECAST_LEDGER = Path(__file__).resolve().parent / "forecast_ledger.jsonl"
DEFAULT_GYM_LEDGER_DIR = Path(__file__).resolve().parent / "ledger_m4"
WARM_TIMEOUT_S = 900       # ceiling sized to a full llama-swap reload (4.6min worst)
PAIR_FLOOR = 3             # the honesty law's band threshold (bands render at n>=3)


def _get(url: str, timeout_s: float) -> Any:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout_s) as response:
        raw = response.read().decode("utf-8")
    try:
        return json.loads(raw)
    except ValueError:
        return raw  # /health answers plain text ("OK") — organ.py's law


def health_gate(base_url: str, model: str) -> dict[str, Any]:
    """The live-row gate (the universality live_run law): /health answers and
    the model is listed by /v1/models.  Never raises."""
    out: dict[str, Any] = {"base_url": base_url, "model": model,
                           "health_ok": False, "model_listed": False, "detail": ""}
    try:
        body = _get(base_url + "/health", 30)
        out["health_ok"] = "ok" in str(body).lower()
        models = _get(base_url + "/v1/models", 30)
        ids = [str(m.get("id")) for m in models.get("data", [])]
        out["model_listed"] = model in ids
        out["detail"] = "models: %s" % ", ".join(ids)
    except Exception as exc:  # noqa: BLE001 — the gate reports, it never crashes
        out["detail"] = "%s: %s" % (type(exc).__name__, exc)
    return out


def warm_organ(base_url: str, model: str, timeout_s: float) -> dict[str, Any]:
    """One real POST so THIS run pays the llama-swap reload (ttl -1) up front
    and the episodes' own organ calls run warm.  Returns reload evidence."""
    payload = {
        "model": model,
        "state": "SPEC-34 M4 warm-up: bounded-horizon forecast episodes follow",
        "questions": {"warm": {"instructions": "Is the organ ready?",
                               "type": "noul"}},
    }
    req = urllib.request.Request(
        base_url + "/v1/systemone", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as response:
            body = json.loads(response.read().decode("utf-8"))
        return {"ok": True, "latency_s": round(time.perf_counter() - started, 1),
                "answers": sorted((body.get("answers") or {}).keys())}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "latency_s": round(time.perf_counter() - started, 1),
                "error": "%s: %s" % (type(exc).__name__, exc)}


def run_bounded_episode(max_ticks: int, **run_kwargs: Any):
    """gym.run_episode with the horizon pinned to max_ticks.

    run_episode() hardcodes Simulator(..., max_ticks=500); the horizon law
    (universality/env1_gym.py) needs the bounded value, so the module
    attribute is swapped for a pinned subclass and restored in ``finally`` —
    run_episode stays the one and only entry point (the gym's own controller
    construction, ledger and census all run).
    """
    original = gym.Simulator
    pinned = int(max_ticks)

    class _BoundedSimulator(original):
        # run_episode never passes max_ticks, so the subclass does not accept
        # one either — the pre-registered horizon is pinned from the closure
        # and an unbounded default can never sneak back in.
        def __init__(self, controller, seed, ledger,
                     decision_interval: int = 2) -> None:
            super().__init__(controller, seed, ledger, max_ticks=pinned,
                             decision_interval=decision_interval)

    gym.Simulator = _BoundedSimulator
    try:
        return gym.run_episode(**run_kwargs)
    finally:
        gym.Simulator = original


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed-start", type=int, default=4600)
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--max-ticks", type=int, default=24,
                    help="bounded episode horizon (the E1-adapter precedent; "
                         "d1-2B runs ttl -1 on the shared endpoint)")
    ap.add_argument("--decision-interval", type=int, default=4)
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--forecast-ledger", type=Path, default=DEFAULT_FORECAST_LEDGER,
                    help="the ledger the Deck's /forecast reads (env "
                         "NUMBAT_FORECAST_LEDGER, else this default)")
    ap.add_argument("--gym-ledger-dir", type=Path, default=DEFAULT_GYM_LEDGER_DIR)
    ap.add_argument("--tasks", type=int, default=100)
    args = ap.parse_args()

    seeds = [args.seed_start + i for i in range(max(1, args.seeds))]
    args.gym_ledger_dir.mkdir(parents=True, exist_ok=True)

    # -- pre-registration, BEFORE any forecast exists (bounded horizon law) --
    prereg = {
        "spec": "SPEC-34 M4",
        "created_ts": time.time(),
        "organ": "%s via /v1/systemone (the gym's jev_typed controller, LIVE)"
                 % args.model,
        "endpoint": args.base_url,
        "seeds": seeds,
        "tasks_per_episode": args.tasks,
        "max_ticks": args.max_ticks,
        "decision_interval": args.decision_interval,
        "horizon_reason": (
            "d1-2B runs ttl -1 on the shared llama-swap endpoint: one reload "
            "per call after idle (observed 15s-4.6min), so the live episodes "
            "are bounded exactly like universality's E1 adapter (live_run.py "
            "--max-ticks 24). The flagship's full 100-task sweep stays "
            "untouched Milestone-1 evidence."),
        "forecast_ledger": str(args.forecast_ledger),
        "gym_ledger_dir": str(args.gym_ledger_dir),
        "pair_floor": PAIR_FLOOR,
        "honesty_note": (
            "the v1 predictor's basis is the full 100-task shipped baseline; "
            "a bounded-horizon outcome scores a large MAPE by construction — "
            "recorded as measured, never hidden"),
    }
    prereg_path = args.gym_ledger_dir / "preregistration.json"
    prereg_path.write_text(json.dumps(prereg, indent=2, sort_keys=True),
                           encoding="utf-8")
    print("pre-registered: %s" % prereg_path, flush=True)
    print(json.dumps(prereg, indent=2, sort_keys=True), flush=True)

    # -- live gate: no forecast is written until the endpoint proves live --
    gate = health_gate(args.base_url, args.model)
    print("live gate: /health ok=%s %s listed=%s"
          % (gate["health_ok"], args.model, gate["model_listed"]), flush=True)
    if not (gate["health_ok"] and gate["model_listed"]):
        print("LIVE GATE FAILED: no episode was run and no forecast was "
              "written (detail: %s)" % gate["detail"], flush=True)
        return 2

    warm = warm_organ(args.base_url, args.model, WARM_TIMEOUT_S)
    print("warm-up: %s (the llama-swap reload is paid here, up front: %s)"
          % ("ok" if warm["ok"] else "FAILED", json.dumps(warm, sort_keys=True)),
          flush=True)
    if not warm["ok"]:
        print("WARM-UP FAILED: no forecast written; %s" % warm.get("error"),
              flush=True)
        return 2

    ledger = ForecastLedger(args.forecast_ledger)
    predictor = EpisodePredictor()
    rows: list[dict[str, Any]] = []
    for seed in seeds:
        # 1. PREDICTION first — its own ledger line, before any fact exists.
        prediction = predictor.predict("jev_typed", seed, {"tasks": args.tasks})
        stored = ledger.add_forecast(ForecastRecord(controller="jev_typed",
                                                    seed=seed,
                                                    prediction=prediction))
        fid = stored["forecast_id"]
        print("[seed %d] FORECAST %s: %s"
              % (seed, fid, json.dumps(prediction, sort_keys=True)), flush=True)

        # 2. the FACT: one live, bounded gym episode through run_episode.
        started = time.time()
        result, _ = run_bounded_episode(
            args.max_ticks, controller_name="jev_typed", seed=seed,
            ledger_path=args.gym_ledger_dir / ("jev_typed_seed%d.jsonl" % seed),
            typed=(args.base_url, args.model),
            decision_interval=args.decision_interval)
        wall = round(time.time() - started, 1)

        # 3. the OUTCOME: a NEW ledger record; the forecast line is never edited.
        outcome = {m: result.get(m) for m in FORECAST_METRICS}
        outcome_rec = ledger.record_outcome(fid, outcome)
        error = outcome_rec["error"]
        census = result.get("organ_census") or {}
        rows.append({"seed": seed, "forecast_id": fid, "prediction": prediction,
                     "outcome": outcome, "error": error,
                     "organ_census": census, "wall_s": wall,
                     "gym_ledger": str(args.gym_ledger_dir
                                       / ("jev_typed_seed%d.jsonl" % seed))})
        print("[seed %d] OUTCOME %s: %s"
              % (seed, fid, json.dumps(outcome, sort_keys=True)), flush=True)
        print("[seed %d] ERROR mean_mape=%s per_metric=%s | wall=%ss census=%s"
              % (seed, error["mean_mape"],
                 json.dumps(error["per_metric"], sort_keys=True), wall,
                 json.dumps(census, sort_keys=True)), flush=True)

    summary = ledger.score()
    report = {
        "spec": "SPEC-34 M4",
        "preregistration": str(prereg_path),
        "organ": "%s via %s/v1/systemone" % (args.model, args.base_url),
        "max_ticks": args.max_ticks,
        "decision_interval": args.decision_interval,
        "warm_up": warm,
        "live_gate": gate,
        "episodes": rows,
        "calibration": {"count": summary["count"],
                        "per_metric": summary["per_metric"],
                        "mean_mape": summary["mean_mape"]},
        "pending": len(ledger.pending()),
        "forecast_ledger": str(ledger.path),
        "pair_floor": PAIR_FLOOR,
        "pair_floor_met": summary["count"] >= PAIR_FLOOR,
    }
    report_path = args.gym_ledger_dir / "m4_run_report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True),
                           encoding="utf-8")
    print("\nCALIBRATION count=%d per_metric=%s mean_mape=%s"
          % (summary["count"], json.dumps(summary["per_metric"], sort_keys=True),
             summary["mean_mape"]), flush=True)
    print("ledger %s: %d records, %d pending, report: %s"
          % (ledger.path, len(ledger.records), report["pending"], report_path),
          flush=True)
    if not report["pair_floor_met"]:
        print("PAIR FLOOR NOT MET (%d < %d): the Deck stays UNCALIBRATED under "
              "the honesty law" % (summary["count"], PAIR_FLOOR), flush=True)
        return 1
    print("PAIR FLOOR MET: %d scored pairs (>= %d) — the MAPE band renders"
          % (summary["count"], PAIR_FLOOR), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
