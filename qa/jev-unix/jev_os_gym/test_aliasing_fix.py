"""Pure tests for the aliasing-fix experiment — no network.

Covers: (1) the ``use_features`` wiring in JevTypedController (False keeps the
flat state byte-identical and the combined single-POST protocol; True posts
one features.state_digest per non-empty domain and logs it per domain), and
(2) the experiment's comparison math (d1 top tie-break, skip laws, agreement /
abstention / sim_mean arithmetic) on canned full-decision records.
"""
from __future__ import annotations

import json
from typing import Any

import features

import experiment_aliasing_fix as exp
import jev_typed as jt
from jev_typed import JevTypedController, MAX_ASK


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


def full_rec(tick: int, domain: str, candidates: list[str], probs: dict[str, float],
             state_text: str, *, asked: list[str] | None = None,
             fallback: bool = False, per_domain_state: bool = True) -> dict[str, Any]:
    """One full-decision record in the flagship/feature controller's schema."""
    dr: dict[str, Any] = {"candidates": list(candidates),
                          "asked": list(asked or candidates),
                          "probabilities": dict(probs),
                          "top": None,
                          "fallback": fallback,
                          "views": [{"id": c, "kind": "compile", "priority": 5.0,
                                     "release": 0, "cpu_left": 2, "deadline": 50,
                                     "age": 1} for c in candidates]}
    if probs and not fallback:
        dr["top"] = max(probs, key=lambda c: (probs[c], -candidates.index(c)))
    if per_domain_state:
        dr["state_text"] = state_text
    return {"seed": 4500, "tick": tick, "fallback": fallback,
            "domain_ranks": {domain: dr}, "state_text": state_text}


# ------------------------------------------------- 1. flat path byte parity
def test_use_features_false_keeps_flat_state(tmp_path) -> None:
    payloads: list[dict[str, Any]] = []
    log = tmp_path / "flat.jsonl"

    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        payloads.append(payload)
        return {"answers": {"cpu": {"probabilities": {"T_a": 0.6, "T_b": 0.3}}}}

    snap = snapshot(runnable=[task("T_a"), task("T_b"), task("T_c")])
    controller = JevTypedController(poster=poster, log_full=True, full_log_path=log)
    out = controller.choose(snap)

    # Small decision, flat protocol: ONE combined POST carrying the flat text.
    assert len(payloads) == 1
    assert payloads[0]["state"] == controller._compact_state(snap)
    assert out["cpu"] == ["T_a", "T_b", "T_c"]   # scored by prob, then unscored
    record = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert record["state_text"] == controller._compact_state(snap)
    # Flat records stay byte-comparable with the flagship: no per-domain key.
    assert "state_text" not in record["domain_ranks"]["cpu"]


# ------------------------------------- 2. feature path posts per-domain digest
def test_use_features_true_posts_per_domain_digest(tmp_path) -> None:
    payloads: list[dict[str, Any]] = []
    log = tmp_path / "feat.jsonl"

    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        payloads.append(payload)
        domain = next(iter(payload["questions"]))
        first = list(payload["questions"][domain]["criteria"])[0]
        return {"answers": {domain: {"probabilities": {first: 0.9}}}}

    snap = snapshot(ready=[task("R_a"), task("R_b")], runnable=[task("C_a")])
    controller = JevTypedController(poster=poster, log_full=True,
                                    full_log_path=log, use_features=True)
    out = controller.choose(snap)

    # Per-domain states cannot share one POST: one call per non-empty domain,
    # each carrying exactly that domain's decision-relevant digest.
    assert len(payloads) == 2
    by_domain = {next(iter(p["questions"])): p for p in payloads}
    assert set(by_domain) == {"admit", "cpu"}
    for domain, view_key in (("admit", "ready"), ("cpu", "runnable")):
        assert by_domain[domain]["state"] == features.state_digest(snap, view_key)
    assert out["admit"] == ["R_a", "R_b"]
    assert out["cpu"] == ["C_a"]
    assert controller.calls == 1 and controller.errors == 0

    record = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert record["domain_ranks"]["admit"]["state_text"] == features.state_digest(snap, "ready")
    assert record["domain_ranks"]["cpu"]["state_text"] == features.state_digest(snap, "runnable")
    # Pooled top-level log text is feature-rich too and inside the budget.
    assert record["state_text"].startswith("domain=")
    assert len(record["state_text"]) <= 1200


# --------------------------- 3. feature path keeps the MAX_ASK candidate cap
def test_use_features_true_keeps_max_ask_cap() -> None:
    payloads: list[dict[str, Any]] = []

    def poster(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        payloads.append(payload)
        domain = next(iter(payload["questions"]))
        criteria = payload["questions"][domain]["criteria"]
        return {"answers": {domain: {"probabilities": {list(criteria)[0]: 0.5}}}}

    snap = snapshot(runnable=[task(f"T{i:03d}") for i in range(MAX_ASK + 3)])
    controller = JevTypedController(poster=poster, use_features=True)
    controller.choose(snap)

    assert len(payloads) == 1                      # forced split: cpu only
    question = payloads[0]["questions"]["cpu"]
    assert len(question["criteria"]) == MAX_ASK    # unchanged downstream law
    # The POSTed state is the digest fitted to the live server's token budget.
    assert payloads[0]["state"] == jt.fit_state_budget(
        features.state_digest(snap, "runnable"))
    assert len(payloads[0]["state"]) <= jt.FEATURE_STATE_MAX_CHARS


# ------------------- 3b. token-budget fitting drops the least-urgent tail
def test_fit_state_budget_drops_least_urgent_tail() -> None:
    snap = snapshot(ready=[task(f"T{i:03d}", deadline=20 + i, priority=float(i % 12))
                           for i in range(20)])
    raw = features.state_digest(snap, "ready")
    assert len(raw) > jt.FEATURE_STATE_MAX_CHARS   # 20 lines cannot fit raw
    fitted = jt.fit_state_budget(raw)
    assert len(fitted) <= jt.FEATURE_STATE_MAX_CHARS
    raw_lines = raw.split("\n")
    fitted_lines = fitted.split("\n")
    assert fitted_lines[0] == raw_lines[0]         # header survives
    assert fitted_lines[1] == raw_lines[1]         # MOST urgent line survives
    assert len(fitted_lines) < len(raw_lines)      # tail lines were dropped
    # Whole lines only: the fitted text is exactly a prefix of the raw lines.
    assert fitted == "\n".join(raw_lines[:len(fitted_lines)])
    assert jt.fit_state_budget("short state", 500) == "short state"


# ------------------------------------------------- 4. d1 top pick tie-breaks
def test_d1_top_tiebreak_matches_flagship_law() -> None:
    assert exp.d1_top({"T1": 0.8, "T2": 0.2}) == "T1"
    assert exp.d1_top({"T1": 0.5, "T2": 0.5}) == "T1"          # tie -> id order
    assert exp.d1_top({"T2": 0.3, "T0": 0.3}) == "T0"
    assert exp.d1_top({}) is None


# ------------------------------------------------------------ 5. skip laws
def test_domain_decisions_skip_laws() -> None:
    good_state = "domain=cpu tick=5 n=2\nT1 compile slack=3\nT2 compile slack=9"
    records = [
        full_rec(5, "cpu", ["T1", "T2"], {"T1": 0.8, "T2": 0.2}, good_state),
        full_rec(6, "cpu", ["T3", "T4"], {"T3": 0.9}, "x", fallback=True),   # fallback
        full_rec(7, "cpu", ["T5", "T6"], {}, "x"),                           # no probs
        full_rec(8, "cpu", ["T7"], {"T7": 1.0}, "x"),                        # < 2 candidates
        {"seed": 4500, "tick": 9, "fallback": False, "domain_ranks": {}},    # no domains
    ]
    decisions = list(exp.domain_decisions(records))
    assert len(decisions) == 1
    assert decisions[0]["domain"] == "cpu"
    assert decisions[0]["top"] == "T1"
    assert decisions[0]["state_text"] == good_state
    assert exp.skipped_units(records) == 2          # fallback + no probs


# ------------------------------ 6. flat records fall back to top-level state
def test_flat_records_fall_back_to_top_level_state() -> None:
    flat = "flat compact state text tick=5"
    records = [full_rec(5, "cpu", ["T1", "T2"], {"T1": 0.7, "T2": 0.3}, flat,
                        per_domain_state=False)]
    decision = next(iter(exp.domain_decisions(records)))
    assert decision["state_text"] == flat


# ----------------------- 7. agreement / abstention / sim_mean math (canned)
def test_evaluate_agreement_and_abstention_math() -> None:
    shared = ("domain=cpu tick=12 mem_free=30 n=2\n"
              "T001 compile slack=3 age=2 cpu_left=2 mem=2 pri=6.5\n"
              "T002 link slack=8 age=1 cpu_left=3 mem=4 pri=7.0")
    train = [full_rec(t, "cpu", ["T001", "T002"], {"T001": 0.8, "T002": 0.2}, shared)
             for t in range(5)]                    # 5 agreeing exemplars -> support 5/5
    test = [
        # Same state as TRAIN: organ answers T001, agreeing with d1.
        full_rec(50, "cpu", ["T001", "T002"], {"T001": 0.9, "T002": 0.1}, shared),
        # Same state but disjoint candidate set: every neighbour outcome (T001)
        # is outside the options -> the organ must abstain this decision.
        full_rec(51, "cpu", ["Z1", "Z2"], {"Z1": 0.1, "Z2": 0.9}, shared),
    ]
    report = exp.evaluate(train, test)

    assert report["train_decisions_remembered"] == 5
    assert report["test_domain_units"] == 2
    assert report["test_units_skipped_d1_fallback"] == 0

    p2 = report["policies"]["P2_embeddings_no_abstention"]
    assert p2["answered"] == 2
    assert p2["top1_agreement_d1"] == 0.5          # unit 1 hit; unit 2 tie-break miss
    assert p2["mean_kendall_tau"] == 0.0           # (+1.0 unit 1, -1.0 unit 2) / 2

    p3 = report["policies"]["P3_numbat_abstention"]
    assert p3["abstained"] == 1
    assert p3["abstention_rate"] == 0.5
    assert p3["answered_non_abstained"] == 1
    assert p3["top1_agreement_d1"] == 0.5          # flagship denominator: all units
    assert p3["top1_agreement_among_answered"] == 1.0
    assert p3["abstain_reasons"] == {"no neighbor outcome among options": 1}
    assert p3["mean_kendall_tau"] == 0.5           # +1.0 over the single answer

    sim = report["sim_mean_distribution"]
    assert sim["n"] == 2
    assert sim["mean"] == sim["max"] == sim["min"] == 1.0   # identical text
    assert sim["frac_ge_0.70"] == 1.0
    assert sim["frac_below_abstain_floor"] == 0.0


# ------------------------------------ 8. abstention on a truly novel state
def test_evaluate_low_similarity_abstains() -> None:
    train = [full_rec(t, "cpu", ["T001", "T002"], {"T001": 0.8, "T002": 0.2},
                      "alpha beta gamma delta epsilon zeta eta theta")
             for t in range(5)]
    # Novel query sharing (almost) no tokens with the store: neighbour
    # similarity lands far below the organ's 0.35 floor -> abstain.
    test = [full_rec(50, "cpu", ["T001", "T002"], {"T001": 0.9, "T002": 0.1},
                     "omega psi chi phi lambda mu nu xi omicron")]
    report = exp.evaluate(train, test)
    p3 = report["policies"]["P3_numbat_abstention"]
    sim = report["sim_mean_distribution"]
    assert p3["abstained"] == 1
    assert p3["abstain_reasons"] == {"low similarity": 1}
    assert sim["min"] < exp.ABSTAIN_SIM_MEAN
    assert sim["frac_below_abstain_floor"] == 1.0
    assert report["policies"]["P2_embeddings_no_abstention"]["answered"] == 1


# ------------------------------- 9. organ memory text law: state + ' ' + domain
def test_organ_text_law() -> None:
    assert exp.organ_text("domain=cpu x", "cpu") == "domain=cpu x cpu"
