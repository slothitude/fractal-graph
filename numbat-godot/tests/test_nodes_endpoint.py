"""SPEC-35 M2 — pytest coverage for the seam's nodes_report() / GET /nodes.

Pure tests: no network, no server process — they call the exact function the
HTTP handler JSON-encodes, on the fixture in tests/nodes_fixture.json. The
telemetry gather and the hostname are INJECTABLE, so almost nothing here
touches real hardware; the two loose-bounds sanity tests are the deliberate
exception (read-only OS facts, no probes, no writes).

  * the shape     -> exactly {local, hosts, fixture, source}, every time
  * the live row  -> loose bounds vs system truth (count, RAM, disks, GPU)
  * the fixture   -> Lappy/Pi/Ryan declared unreachable with a reason; Rog's
                     declared capacity/organs projected onto the local row
  * fixture paths -> default, env NUMBAT_NODES_FIXTURE, explicit arg
  * fail-open     -> missing file, corrupt file, wrong local_host, a raising
                     telemetry gather — all honest payloads, never a raise
                     (the endpoint never 500s)
  * stability     -> the DECLARED part is byte-identical across calls
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "nodes_fixture.json"

SHAPE_KEYS = {"local", "hosts", "fixture", "source"}
LOCAL_KEYS = {"name", "reach", "capacity", "organs", "cpu", "ram", "disks",
              "gpu", "notes"}
HOST_KEYS = {"name", "reach", "reason", "capacity", "organs"}
FIXTURE_KEYS = {"path", "exists", "note"}

TINY_TELEMETRY = {
    "cpu": {"count": 4, "load_pct": 12.5, "load_note": ""},
    "ram": {"total_bytes": 8 * 1024**3, "used_bytes": 4 * 1024**3,
            "free_bytes": 4 * 1024**3, "used_pct": 50.0},
    "disks": [{"path": "C:/", "total_bytes": 100 * 1024**3,
               "free_bytes": 25 * 1024**3, "free_pct": 25.0}],
    "gpu": {"probed": False, "reason": "v1 is local-only"},
    "notes": [],
}


@pytest.fixture()
def server_module() -> Any:
    """The seam module loaded by explicit path (no sys.path shadow games)."""
    spec = importlib.util.spec_from_file_location("numbat_seam_server_nodes", ROOT / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def clean_env(monkeypatch) -> None:
    monkeypatch.delenv("NUMBAT_NODES_FIXTURE", raising=False)


# ------------------------------------------------------------------ the shape

def test_fixture_report_carries_the_exact_shape(server_module, clean_env) -> None:
    rep = server_module.nodes_report(FIXTURE)
    assert set(rep) == SHAPE_KEYS                       # the §3.2 shape, exactly
    assert set(rep["local"]) == LOCAL_KEYS
    assert rep["local"]["reach"] == "live"
    for host in rep["hosts"]:
        assert set(host) == HOST_KEYS
        assert host["reach"] == "unreachable"
        assert host["reason"]
    assert set(rep["fixture"]) == FIXTURE_KEYS
    assert rep["fixture"]["exists"] is True
    assert rep["fixture"]["path"].endswith("nodes_fixture.json")
    assert "SPEC-36" in rep["source"] and "declared" in rep["source"]


def test_fixture_declares_the_three_remote_hosts_unreachable(server_module, clean_env) -> None:
    rep = server_module.nodes_report(FIXTURE, hostname="rog")
    names = [h["name"] for h in rep["hosts"]]
    assert names == ["lappy", "ryan", "pi"]             # rog is the local row
    for host in rep["hosts"]:
        assert "owner-gated" in host["reason"]
        assert "SPEC-35" in host["reason"]
        # honesty: unreachable hosts carry DECLARED inventory, not telemetry
        assert "cpu" not in host and "ram" not in host and "disks" not in host


def test_local_row_projects_rogs_declared_inventory(server_module, clean_env) -> None:
    rep = server_module.nodes_report(FIXTURE, hostname="rog", telemetry=lambda: dict(TINY_TELEMETRY))
    local = rep["local"]
    assert local["name"] == "rog"
    assert local["capacity"]["class"] == "cpu-only"     # SPEC-36 §3.4, projected
    organ_names = [o["name"] for o in local["organs"]]
    assert "observe-rog" in organ_names and "d1-rog" in organ_names
    tiers = {o["name"]: o["tier"] for o in local["organs"]}
    assert tiers["d1-rog"] == "R0" and tiers["cleanup_tmp_gym"] == "R1"
    # and the live telemetry is the injected one, not the machine's
    assert local["cpu"]["count"] == 4
    assert local["ram"]["total_bytes"] == 8 * 1024**3
    assert local["notes"] == []


# ------------------------------------------------------------- the live row
# The deliberate real-hardware exception: loose bounds against system truth.

def test_live_local_row_sanity_loose_bounds(server_module, clean_env) -> None:
    rep = server_module.nodes_report(FIXTURE)
    local = rep["local"]
    assert local["cpu"]["count"] == os.cpu_count() or local["cpu"]["count"] >= 1
    assert local["cpu"]["count"] < 4096
    if local["ram"] is not None:                        # 1 GiB .. 1 TiB
        assert 2**30 <= local["ram"]["total_bytes"] <= 2**40
        assert 0.0 <= local["ram"]["used_pct"] <= 100.0
        assert local["ram"]["used_bytes"] + local["ram"]["free_bytes"] \
            == local["ram"]["total_bytes"]
    assert isinstance(local["disks"], list) and local["disks"]
    for d in local["disks"]:
        assert d["free_bytes"] >= 0 and 0.0 <= d["free_pct"] <= 100.0
    assert local["gpu"]["probed"] is False and local["gpu"]["reason"]


def test_live_cpu_load_honest_about_sampling(server_module, clean_env) -> None:
    first = server_module.nodes_report(FIXTURE)["local"]["cpu"]
    second = server_module.nodes_report(FIXTURE)["local"]["cpu"]
    for sample in (first, second):
        assert sample["count"] >= 1
        if sample["load_pct"] is None:                  # the honest first sample
            assert "sampling" in sample["load_note"]
        else:
            assert 0.0 <= sample["load_pct"] <= 100.0


# ------------------------------------------------------------ fixture paths

def test_default_fixture_path(server_module, clean_env) -> None:
    rep = server_module.nodes_report(hostname="rog")
    assert rep["fixture"]["path"] == str(server_module.NODES_FIXTURE_DEFAULT)
    assert rep["fixture"]["exists"] is True


def test_env_fixture_path_override(server_module, tmp_path, monkeypatch) -> None:
    void = tmp_path / "void.json"
    monkeypatch.setenv("NUMBAT_NODES_FIXTURE", str(void))
    rep = server_module.nodes_report(hostname="rog")
    assert rep["fixture"]["path"] == str(void)
    assert rep["fixture"]["exists"] is False


def test_explicit_fixture_path_wins_over_env(server_module, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("NUMBAT_NODES_FIXTURE", str(tmp_path / "env.json"))
    rep = server_module.nodes_report(FIXTURE, hostname="rog")
    assert rep["fixture"]["path"] == str(FIXTURE)


# ---------------------------------------------------------------- fail-open

def test_missing_fixture_keeps_the_live_row(server_module, tmp_path, clean_env) -> None:
    rep = server_module.nodes_report(tmp_path / "nope.json", hostname="rog")
    assert "error" not in rep
    assert rep["fixture"]["exists"] is False
    assert "no inventory fixture" in rep["fixture"]["note"]
    assert rep["hosts"] == []
    assert rep["local"]["reach"] == "live"              # telemetry never depended on it
    assert rep["local"]["capacity"] is None             # no declaration to project
    assert rep["local"]["organs"] == []
    assert rep["local"]["cpu"]["count"] >= 1


def test_corrupt_fixture_degrades_with_a_note(server_module, tmp_path, clean_env) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json at all", encoding="utf-8")
    rep = server_module.nodes_report(bad, hostname="rog")
    assert "error" not in rep
    assert rep["fixture"]["exists"] is True
    assert "fixture unreadable" in rep["fixture"]["note"]
    assert rep["hosts"] == []
    assert rep["local"]["cpu"]["count"] >= 1


def test_fixture_without_hosts_list_is_ignored(server_module, tmp_path, clean_env) -> None:
    odd = tmp_path / "odd.json"
    odd.write_text(json.dumps({"local_host": "rog", "hosts": "not-a-list"}),
                   encoding="utf-8")
    rep = server_module.nodes_report(odd, hostname="rog")
    assert "error" not in rep
    assert "no hosts list" in rep["fixture"]["note"]
    assert rep["hosts"] == []


def test_hostname_mismatch_does_not_borrow_declarations(server_module, clean_env) -> None:
    """The fixture's rog declarations never land on a machine that isn't rog."""
    rep = server_module.nodes_report(FIXTURE, hostname="somewhere-else")
    local = rep["local"]
    assert local["capacity"] is None
    assert local["organs"] == []
    assert any("not projected" in n for n in local["notes"])
    assert local["cpu"]["count"] >= 1                   # live telemetry still flows


def test_raising_telemetry_fails_open(server_module, clean_env) -> None:
    def boom():
        raise RuntimeError("simulated ctypes loss")

    rep = server_module.nodes_report(FIXTURE, telemetry=boom, hostname="rog")
    assert "error" not in rep
    local = rep["local"]
    assert local["cpu"] is None and local["ram"] is None
    assert local["disks"] == []
    assert any("telemetry gather failed" in n and "RuntimeError" in n
               for n in local["notes"])
    assert local["reach"] == "live"
    assert [h["name"] for h in rep["hosts"]] == ["lappy", "ryan", "pi"]


def test_garbage_telemetry_shapes_are_coerced(server_module, clean_env) -> None:
    rep = server_module.nodes_report(
        FIXTURE, telemetry=lambda: {"cpu": "no", "ram": 7, "disks": "no",
                                    "gpu": None, "notes": "no"},
        hostname="rog")
    local = rep["local"]
    assert local["cpu"] == "no"                         # passthrough: the view renders the dash
    assert local["ram"] == 7
    assert local["disks"] == []                         # non-list -> []
    assert local["gpu"]["probed"] is False              # non-dict -> the honest v1 GPU
    assert local["notes"] == []


# --------------------------------------------------------------- stability

def test_declared_part_is_byte_stable_across_calls(server_module, clean_env) -> None:
    """The declared inventory is static — two calls must render it identically.

    (Live telemetry may tick between calls, so the stability law here is
    scoped to the declared part — SPEC-34's frozen-ledger digest law does NOT
    apply to live machine facts, and the spec names no digest for /nodes.)
    """
    first = server_module.nodes_report(FIXTURE, hostname="rog")
    second = server_module.nodes_report(FIXTURE, hostname="rog")
    assert json.dumps(first["hosts"], sort_keys=True) \
        == json.dumps(second["hosts"], sort_keys=True)
    assert json.dumps(first["fixture"], sort_keys=True) \
        == json.dumps(second["fixture"], sort_keys=True)
    assert first["local"]["capacity"] == second["local"]["capacity"]
    assert first["local"]["organs"] == second["local"]["organs"]
    # the stable machine facts, too (count and totals do not tick between calls)
    assert first["local"]["cpu"]["count"] == second["local"]["cpu"]["count"]
    assert first["local"]["ram"]["total_bytes"] == second["local"]["ram"]["total_bytes"]
