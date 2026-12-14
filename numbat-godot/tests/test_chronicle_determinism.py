"""SPEC-34 M3 — the determinism gate, pytest side.

The law (SPEC-34 §3.4): with a FROZEN ledger file and identical params,
/chronicle returns byte-identical JSON and equal replay_digest. Pure tests:
no network, no server process — they call the exact function the HTTP
handler JSON-encodes (chronicle_report), on the frozen fixture in
tests/chronicle_fixture.jsonl.

  * two calls on the frozen fixture -> identical json.dumps bytes, equal
    replay_digest, and the digest is sha256 of the canonical events JSON
  * a missing ledger -> still a digest (of the empty replay), byte-stable
  * a ledger that GROWS between polls -> the digest changes (drift is
    detectable in one string comparison — the digest's whole purpose)
  * window_s changes the events -> digest changes; at_t only changes the
    reconstruction -> digest unchanged (the digest covers the replay feed,
    not the query's projection)
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "chronicle_fixture.jsonl"

SHAPE_KEYS = {"events", "span", "reconstructed_at_t", "replay_digest", "path"}


@pytest.fixture()
def server_module() -> Any:
    """The seam module loaded by explicit path (no sys.path shadow games)."""
    spec = importlib.util.spec_from_file_location("numbat_seam_server", ROOT / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------- the M3 gate itself

def test_two_calls_on_a_frozen_ledger_byte_identical(server_module) -> None:
    first = server_module.chronicle_report(FIXTURE)
    second = server_module.chronicle_report(FIXTURE)
    assert first["replay_digest"] == second["replay_digest"]
    # SPEC-34 §3.4: the whole replay is byte-identical, not just the digest
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_digest_is_sha256_of_canonical_events(server_module) -> None:
    rep = server_module.chronicle_report(FIXTURE)
    want = hashlib.sha256(
        json.dumps(rep["events"], sort_keys=True).encode("utf-8")).hexdigest()
    assert rep["replay_digest"] == want
    assert set(rep) == SHAPE_KEYS                 # the shape, exactly
    assert rep["span"] == {"t0": rep["events"][0]["ts"],
                           "t1": rep["events"][-1]["ts"],
                           "count": len(rep["events"])}


def test_no_wall_clock_in_the_replay(server_module) -> None:
    rep = server_module.chronicle_report(FIXTURE)
    # every replay ts comes from the ledger, never from time.time(): two
    # calls a moment apart must agree to the byte (this is the gate above,
    # restated as the mechanism — if a wall clock ever leaks in, it breaks)
    assert rep == server_module.chronicle_report(FIXTURE)


# ------------------------------------------------------------ missing file

def test_missing_ledger_is_an_empty_replay_with_a_digest(server_module, tmp_path) -> None:
    void = tmp_path / "nope.jsonl"
    first = server_module.chronicle_report(void)
    assert first["events"] == []
    assert first["span"] is None
    assert first["reconstructed_at_t"] is None
    assert len(first["replay_digest"]) == 64      # sha256 of the empty replay
    second = server_module.chronicle_report(void)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


# ------------------------------------------------------- the frozen-file law

def test_a_growing_ledger_changes_the_digest(server_module, tmp_path) -> None:
    tmp = tmp_path / "growing.jsonl"
    tmp.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    before = server_module.chronicle_report(tmp)["replay_digest"]
    with tmp.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"command": "echo late", "decision": "allow",
                            "round": 6, "ts": 1765668300.0}) + "\n")
    after = server_module.chronicle_report(tmp)["replay_digest"]
    assert before != after    # the digest DETECTS drift; freezing prevents it


# ------------------------------------------------------------- digest scope

def test_window_changes_the_digest_at_t_does_not(server_module) -> None:
    full = server_module.chronicle_report(FIXTURE)
    windowed = server_module.chronicle_report(FIXTURE, window_s=120.0)
    assert len(windowed["events"]) < len(full["events"])
    assert windowed["replay_digest"] != full["replay_digest"]

    at_mid = server_module.chronicle_report(FIXTURE, at_t=full["events"][2]["ts"])
    assert at_mid["replay_digest"] == full["replay_digest"]   # same replay feed
    assert at_mid["reconstructed_at_t"] is not None
    assert at_mid["reconstructed_at_t"]["at_t"] == pytest.approx(
        full["events"][2]["ts"])
    # and the projection is still deterministic for the same at_t
    again = server_module.chronicle_report(FIXTURE, at_t=full["events"][2]["ts"])
    assert json.dumps(at_mid, sort_keys=True) == json.dumps(again, sort_keys=True)
