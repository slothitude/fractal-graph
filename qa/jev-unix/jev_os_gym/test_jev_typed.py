"""Pure tests for JevTypedController — no network; the poster is injected."""
from __future__ import annotations

from typing import Any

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
