"""Pure tests for JevTypedController — no network; the poster is injected."""
from __future__ import annotations

import json
import urllib.error
from typing import Any

import pytest

from jev_os_gym import PersistentLedger, Simulator
from jev_typed import JevTypedController


def task(tid: str, **over: Any) -> dict[str, Any]:
    view = {"id": tid, "kind": "compile", "release": 0, "cpu_left": 3, "io_left": 1,
            "memory": 2, "priority": 5.0, "deadline": 50, "age": 2, "state": "waiting",
            "dependencies": []}
    view.update(over)
    return view


def snapshot(ready=(), runnable=(), disk=(), net=(), tick: int = 5) -> dict[str, Any]:
    return {"tick": tick,
            "resources": {"cpu_cores": 4, "memory_capacity": 64, "memory_free": 30,
                          "disk_channels": 2, "network_channels": 1},
            "ready": list(ready), "runnable": list(runnable),
            "disk_wait": list(disk), "network_wait": list(net),
            "recent_history": [], "ledger_profile": {}}


def test_happy_path_orders_by_probability() -> None:
    posted: dict[str, Any] = {}

    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        posted["url"] = url
        posted["payload"] = payload
        return {"answers": {"cpu": {"probabilities": {"T_c": 0.6, "T_a": 0.3}}}}

    controller = JevTypedController(poster=poster)
    snap = snapshot(runnable=[task("T_a"), task("T_b"), task("T_c")])
    out = controller.choose(snap)
    # Probability order (T_c 0.6 > T_a 0.3), NOT candidate order; T_b has no
    # probability and is appended last in sorted deterministic position.
    assert out["cpu"] == ["T_c", "T_a", "T_b"]
    assert out["admit"] == [] and out["disk"] == [] and out["network"] == []
    assert controller.calls == 1
    assert controller.errors == 0
    assert posted["url"].endswith("/v1/systemone")
    questions = posted["payload"]["questions"]
    assert set(questions) == {"cpu"}
    criteria = questions["cpu"]["criteria"]
    assert isinstance(criteria, dict)
    assert set(criteria) == {"T_a", "T_b", "T_c"}
    assert "cpu_left 3" in criteria["T_a"]


def test_all_empty_skips_http_call() -> None:
    calls: list[Any] = []

    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        calls.append((url, payload))
        return {}

    controller = JevTypedController(poster=poster)
    out = controller.choose(snapshot())
    assert out == {"admit": [], "cpu": [], "disk": [], "network": []}
    assert calls == []
    assert controller.calls == 0
    assert controller.errors == 0


def test_poster_error_falls_back() -> None:
    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("endpoint down")

    controller = JevTypedController(poster=poster)
    snap = snapshot(runnable=[task("T_a"), task("T_b")],
                    ready=[task("R_0", kind="interactive")])
    expected = controller.fallback.choose(snap)
    out = controller.choose(snap)
    assert out == expected
    assert controller.errors == 1
    assert controller.calls == 1
    assert set(out) == {"admit", "cpu", "disk", "network"}


def test_multi_domain_single_call_object_criteria() -> None:
    payloads: list[dict[str, Any]] = []

    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        payloads.append(payload)
        return {"answers": {"admit": {"probabilities": {"R_1": 0.9, "R_0": 0.1}},
                            "cpu": {"probabilities": {"C_1": 0.5}}}}

    controller = JevTypedController(poster=poster)
    snap = snapshot(ready=[task("R_0"), task("R_1")],
                    runnable=[task("C_0"), task("C_1")])
    out = controller.choose(snap)
    assert len(payloads) == 1
    payload = payloads[0]
    questions = payload["questions"]
    # Only non-empty domains get questions.
    assert set(questions) == {"admit", "cpu"}
    for question in questions.values():
        assert question["type"] == "choice"
        assert isinstance(question["criteria"], dict)
    assert set(questions["admit"]["criteria"]) == {"R_0", "R_1"}
    assert payload["model"] == controller.model
    assert isinstance(payload["state"], str) and 0 < len(payload["state"]) <= 1200
    assert out["admit"] == ["R_1", "R_0"]
    assert out["cpu"] == ["C_1", "C_0"]  # C_0 missing from probabilities
    assert out["disk"] == [] and out["network"] == []
    assert controller.calls == 1 and controller.errors == 0


# ------------------------------------------------ organ provenance (records)

def organ_block(controller: JevTypedController, domain: str) -> dict[str, Any]:
    return controller.last_organ_status[domain]


def test_answered_path_records_organ_and_latency() -> None:
    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"answers": {"cpu": {"probabilities": {"T_c": 0.6, "T_a": 0.3}}}}

    controller = JevTypedController(poster=poster)
    controller.choose(snapshot(runnable=[task("T_a"), task("T_b"), task("T_c")]))
    block = organ_block(controller, "cpu")
    assert block == {"organ": "d1-2B", "fallback_reason": None,
                     "p": pytest.approx(0.6), "latency_ms": block["latency_ms"]}
    assert isinstance(block["latency_ms"], int) and block["latency_ms"] >= 0
    assert controller.census_snapshot() == {
        "d1_answered": 1, "fallback": 0, "fallback_by_reason": {},
        "total_decisions": 1, "d1_post_calls": 1, "degrade_retries": 0}


def test_timeout_records_fallback_with_reason() -> None:
    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        raise TimeoutError("read timed out")

    controller = JevTypedController(poster=poster)
    snap = snapshot(runnable=[task("T_a"), task("T_b")])
    out = controller.choose(snap)
    assert out == controller.fallback.choose(snap)  # fail-closed, still decided
    block = organ_block(controller, "cpu")
    assert block["organ"] == "fallback"
    assert block["fallback_reason"] == "timeout"
    assert block["p"] is None
    assert isinstance(block["latency_ms"], int)
    census = controller.census_snapshot()
    assert census["fallback"] == 1 and census["d1_answered"] == 0
    assert census["fallback_by_reason"] == {"timeout": 1}


def test_http_error_records_fallback_with_reason() -> None:
    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        raise urllib.error.HTTPError(url, 500, "physical batch exceeded", None, None)

    controller = JevTypedController(poster=poster)
    controller.choose(snapshot(ready=[task("R_0")]))
    block = organ_block(controller, "admit")
    assert block["organ"] == "fallback"
    assert block["fallback_reason"] == "http-error"
    assert controller.census_snapshot()["fallback_by_reason"] == {"http-error": 1}


def test_bad_answer_records_fallback_with_reason() -> None:
    """A reply that arrives but is not a usable systemone answer."""
    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"unrelated": "shape"}  # missing answers

    controller = JevTypedController(poster=poster)
    snap = snapshot(net=[task("N_0", kind="network")])
    out = controller.choose(snap)
    assert out == controller.fallback.choose(snap)
    block = organ_block(controller, "network")
    assert block["organ"] == "fallback"
    assert block["fallback_reason"] == "bad-answer"
    assert controller.census_snapshot()["fallback_by_reason"] == {"bad-answer": 1}


def test_unknown_model_answer_is_filtered_to_fallback() -> None:
    """d1 'answered' but named only IDs the simulator never asked: the gym's
    safety shape filters unknown IDs, leaving zero usable probabilities —
    fail closed to the heuristic and mark the reason, never act on ghosts."""
    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"answers": {"cpu": {"probabilities": {"GHOST_9": 0.99, "GHOST_2": 0.01}}}}

    controller = JevTypedController(poster=poster)
    snap = snapshot(runnable=[task("T_a"), task("T_b")])
    out = controller.choose(snap)
    assert out == controller.fallback.choose(snap)
    assert not any(t.startswith("GHOST") for ranks in out.values() for t in ranks)
    block = organ_block(controller, "cpu")
    assert block["organ"] == "fallback"
    assert block["fallback_reason"] == "filtered"
    assert block["p"] is None
    assert controller.census_snapshot()["fallback_by_reason"] == {"filtered": 1}


def test_partial_unknown_answer_stays_answered() -> None:
    """Some askable candidates in the probabilities = an answer; unknown IDs
    are dropped per the gym's safety shape and the rest appended safely."""
    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"answers": {"cpu": {"probabilities": {"T_a": 0.7, "GHOST_9": 0.9}}}}

    controller = JevTypedController(poster=poster)
    out = controller.choose(snapshot(runnable=[task("T_a"), task("T_b")]))
    assert out["cpu"][0] == "T_a" and "GHOST_9" not in out["cpu"]
    block = organ_block(controller, "cpu")
    assert block["organ"] == "d1-2B" and block["fallback_reason"] is None
    assert block["p"] == pytest.approx(0.7)
    assert controller.census_snapshot()["d1_answered"] == 1


def test_per_domain_split_records_per_domain_status() -> None:
    """Large decision (> MAX_ASK candidates): one call per domain, one status
    block per domain — a domain that fails does not hide its neighbour's win."""
    calls: list[dict[str, Any]] = []

    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload["questions"])
        if "admit" in payload["questions"]:
            raise urllib.error.URLError("connection refused")
        (qid, q), = payload["questions"].items()
        return {"answers": {qid: {"probabilities": {cid: 0.8 for cid in q["criteria"]}}}}

    controller = JevTypedController(poster=poster)
    big = [task(f"C_{i:02d}") for i in range(13)]
    ready = [task(f"R_{i:02d}", kind="interactive") for i in range(13)]
    out = controller.choose(snapshot(ready=ready, runnable=big))
    # admit burns two POSTs (full ask + DEGRADE_ASK retry), cpu answers first try
    assert len(calls) == 3
    assert set(calls[0]) == {"admit"} and set(calls[1]) == {"admit"} and set(calls[2]) == {"cpu"}
    assert len(calls[1]["admit"]["criteria"]) == 6  # the degrade
    assert organ_block(controller, "admit")["fallback_reason"] == "http-error"
    assert organ_block(controller, "admit")["organ"] == "fallback"
    assert organ_block(controller, "cpu")["organ"] == "d1-2B"
    assert out["cpu"][0] == "C_00"
    census = controller.census_snapshot()
    assert census["d1_answered"] == 1 and census["fallback"] == 1
    assert census["total_decisions"] == 2
    assert census["d1_post_calls"] == 3 and census["degrade_retries"] == 1


def test_census_snapshot_is_repeatable_and_counts_mixed_reasons() -> None:
    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        raise TimeoutError("t")

    controller = JevTypedController(poster=poster)
    controller.choose(snapshot(ready=[task("R_0")]))
    controller.choose(snapshot(runnable=[task("C_0")]))
    first = controller.census_snapshot()
    assert first["total_decisions"] == 2
    assert first["fallback_by_reason"] == {"timeout": 2}
    assert controller.census_snapshot() == first


# ------------------------------------- organ provenance (ledger integration)

def _generic_ok_poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"answers": {qid: {"probabilities": {cid: 0.5 for cid in q["criteria"]}}
                        for qid, q in payload["questions"].items()}}


def test_ledger_decision_records_carry_organ_status(tmp_path) -> None:
    """Every decision the typed controller actually made carries an
    organ_status block in the gym ledger; cached replays and empty domains
    carry none; the episode summary carries the census."""
    controller = JevTypedController(poster=_generic_ok_poster)
    ledger_path = tmp_path / "ledger.jsonl"
    sim = Simulator(controller, 4400, PersistentLedger(ledger_path), decision_interval=2)
    result = sim.run()
    events = [json.loads(line) for line in
              ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    decisions = [e for e in events if e.get("event") == "decision"]
    flagged = [e for e in decisions if "organ_status" in e]
    assert flagged, "no organ_status on any decision record"
    for event in flagged:
        block = event["organ_status"]
        assert set(block) == {"organ", "fallback_reason", "p", "latency_ms"}
        assert block["organ"] in ("d1-2B", "fallback")
        assert block["fallback_reason"] in (None, "timeout", "http-error",
                                            "bad-answer", "filtered")
        if block["organ"] == "fallback":
            assert block["fallback_reason"] is not None and block["p"] is None
        else:
            assert block["fallback_reason"] is None
            assert isinstance(block["p"], float)
    census = controller.census_snapshot()
    # one block per (fresh choose, non-empty domain) — no replay double-count
    assert len(flagged) == census["total_decisions"]
    summary = [e for e in events if e.get("event") == "episode_summary"][0]
    assert summary["organ_census"] == census
    assert result["organ_census"]["total_decisions"] == census["total_decisions"]


def test_fallback_episode_ledger_shows_fallback_not_live(tmp_path) -> None:
    """The evidence-guard property: a TOTAL-fallback episode is readable as
    such from its ledger alone — organ fallback on every flagged decision."""
    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        raise urllib.error.URLError("endpoint down")

    controller = JevTypedController(poster=poster)
    ledger_path = tmp_path / "ledger.jsonl"
    sim = Simulator(controller, 4401, PersistentLedger(ledger_path), decision_interval=2)
    sim.run()
    events = [json.loads(line) for line in
              ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    flagged = [e for e in events if e.get("event") == "decision" and "organ_status" in e]
    assert flagged
    assert all(e["organ_status"] == {"organ": "fallback",
                                     "fallback_reason": "http-error",
                                     "p": None,
                                     "latency_ms": e["organ_status"]["latency_ms"]}
               for e in flagged)
    summary = [e for e in events if e.get("event") == "episode_summary"][0]
    assert summary["organ_census"]["d1_answered"] == 0
    assert summary["organ_census"]["fallback"] == len(flagged)
