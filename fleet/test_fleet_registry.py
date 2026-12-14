"""Pure fleet-registry tests — no network, no organ constructed at import.

SPEC-36 M0 gate: unknown-name refusal, duplicate-name refusal, R3 refusal,
declaration-shape validation; the existing fleet tests still pass.
"""
import os
import sys

_FLEET_DIR = os.path.dirname(os.path.abspath(__file__))
_DH_DIR = os.path.join(os.path.dirname(_FLEET_DIR), "decision-harness")
for _p in (_FLEET_DIR, _DH_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bootstrap

bootstrap.paths()

import pytest

import fleet_registry
import gate
import llama_decider
import minion_organ
import ops
from fleet_registry import (ESCALATION_PATHS, HOST_CAPACITY, HOSTS, KINDS,
                            ORGANS, TIERS, get_organ, instantiate, register)

SEEDED = {"observe-rog", "d1-rog", "llama-lappy", "restart_d1_rog",
          "restart_green_chicken_rog", "cleanup_tmp_gym", "telegram-owner",
          "minion-c-lappy"}


# ----------------------------------------------------------------- fakes --

def _decl(**over):
    """A minimal VALID declaration template, overridden per test."""
    base = {"name": "test-organ", "kind": "sensor", "host": "rog",
            "transport": "local-proc", "health_probe": None,
            "risk_tier": "R0", "capacity": {"class": "cpu-only"},
            "make": lambda: None}
    base.update(over)
    return base


def _boom():
    raise AssertionError("make() must never be called at registration time")


@pytest.fixture
def registry():
    """Save/restore the process-wide registry around each mutating test."""
    saved = dict(ORGANS)
    yield fleet_registry
    ORGANS.clear()
    ORGANS.update(saved)


# ------------------------------------------------------------------ seeds --

def test_seeded_declaration_set_is_exactly_today():
    """Seeded from exactly what runs today (SPEC-36 §3.1), nothing invented."""
    assert set(ORGANS) == SEEDED


def test_seeded_kinds_hosts_transports():
    expect = {
        "observe-rog": ("sensor", "rog", "local-proc"),
        "d1-rog": ("decider", "rog", "http"),
        "llama-lappy": ("decider", "lappy", "http"),
        "restart_d1_rog": ("actuator", "rog", "local-proc"),
        "restart_green_chicken_rog": ("actuator", "rog", "local-proc"),
        "cleanup_tmp_gym": ("actuator", "rog", "local-proc"),
        "telegram-owner": ("escalation", "rog", "bot-api"),
        "minion-c-lappy": ("executor", "lappy", "ssh"),
    }
    for name, (kind, host, transport) in expect.items():
        decl = get_organ(name)
        assert (decl["kind"], decl["host"], decl["transport"]) \
            == (kind, host, transport), name


def test_seeded_tiers_deciders_and_sensor_are_r0():
    """R0 = observe — read-only; deciding never mutates (SPEC-36 §3.1)."""
    for name in ("observe-rog", "d1-rog", "llama-lappy"):
        assert get_organ(name)["risk_tier"] == "R0", name


def test_seeded_tiers_actuators_track_ops_exactly():
    """Actuator tiers stay in lockstep with ops.py — one vocabulary, two
    registries, drift-proofed by this test (holds before AND after the
    SPEC-36 §3.2 migration: ops.py is the source for op tiers)."""
    for name in SEEDED:
        decl = get_organ(name)
        if decl.get("op"):
            assert decl["risk_tier"] == ops.get_op(decl["op"])["tier"], name


def test_seeded_minion_is_r2_cross_machine():
    assert get_organ("minion-c-lappy")["risk_tier"] == "R2"
    # the registry folds minion_organ.register()'s shape in
    manifest = minion_organ.MinionOrgan().register()
    decl = get_organ("minion-c-lappy")
    assert decl["proves"] == manifest["proves"]
    assert decl["requires"] == manifest["requires"]
    assert decl["risk_note"] == manifest["risk_note"]
    assert "OBSERVATIONS" in decl["notes"]


def test_escalation_path_actuators_only():
    for name in SEEDED:
        decl = get_organ(name)
        if decl["kind"] == "actuator":
            assert decl["escalation_path"] in ESCALATION_PATHS, name
        else:
            assert decl["escalation_path"] is None, name
    # the pocket organ carries no probe by default (SPEC-36 §7 open question)
    assert get_organ("telegram-owner")["health_probe"] is None


def test_every_declaration_carries_host_capacity():
    for name, decl in ORGANS.items():
        assert isinstance(decl["capacity"], dict) and decl["capacity"], name
        assert decl["host"] in HOST_CAPACITY, name


def test_host_capacity_table_matches_vision7_today():
    assert set(HOST_CAPACITY) == {"rog", "lappy", "ryan", "pi"}
    assert HOST_CAPACITY["rog"]["class"] == "cpu-only"
    assert HOST_CAPACITY["lappy"]["class"] == "gpu-6gb"
    assert HOST_CAPACITY["ryan"]["class"] == "idle"
    assert HOST_CAPACITY["pi"]["class"] == "offline"
    assert HOST_CAPACITY["ryan"]["fits"] == []   # spare worker, no organs


# ------------------------------------------------------ deny-by-default --

def test_get_organ_refuses_unknown_names():
    with pytest.raises(ValueError):
        get_organ("format_c_drive")
    with pytest.raises(ValueError):
        get_organ("observe_rog")            # wrong name is still unknown
    with pytest.raises(ValueError):
        get_organ("restart_d1_rog_extra")
    with pytest.raises(ValueError):
        get_organ("")


def test_register_refuses_duplicate_name(registry):
    with pytest.raises(ValueError, match="already registered"):
        register(_decl(name="observe-rog"))
    # the refusal left the registry untouched
    assert set(ORGANS) == SEEDED


def test_register_refuses_any_r3_entry(registry):
    with pytest.raises(ValueError, match="unregistrable"):
        register(_decl(name="format-everything", risk_tier="R3"))
    with pytest.raises(ValueError, match="unregistrable"):
        register(_decl(name="wipe-lappy", kind="actuator", host="lappy",
                       transport="ssh", risk_tier="R3",
                       escalation_path="dialog",
                       make=lambda: {"cmd": "rm -rf /"}))
    # an R3 never exists to be executed later
    assert "format-everything" not in ORGANS and "wipe-lappy" not in ORGANS


def test_unknown_tier_values_are_shape_refusals(registry):
    for bad in ("R4", "r1", "Tier1", 1, None):
        with pytest.raises(ValueError):
            register(_decl(risk_tier=bad))


# ----------------------------------------------------------- shape rules --

def test_required_keys_are_enforced(registry):
    required = ("name", "kind", "host", "transport", "risk_tier", "make",
                "capacity")
    for key in required:
        decl = _decl()
        del decl[key]
        with pytest.raises(ValueError, match="missing required key"):
            register(decl)


def test_unknown_keys_are_refused(registry):
    with pytest.raises(ValueError, match="unknown declaration keys"):
        register(_decl(sudo=True))


def test_kind_host_transport_vocabulary_enforced(registry):
    with pytest.raises(ValueError):
        register(_decl(kind="minister"))
    with pytest.raises(ValueError):
        register(_decl(host="localhost"))
    with pytest.raises(ValueError):
        register(_decl(transport="carrier-pigeon"))


def test_make_must_be_callable(registry):
    with pytest.raises(ValueError, match="make must be a callable"):
        register(_decl(make="not-a-callable"))


def test_capacity_must_be_a_dict(registry):
    with pytest.raises(ValueError, match="capacity must be a dict"):
        register(_decl(capacity="cpu-only"))


def test_health_probe_shape_enforced(registry):
    with pytest.raises(ValueError, match="health_probe"):
        register(_decl(health_probe="http://x"))           # not a dict
    with pytest.raises(ValueError, match="health_probe"):
        register(_decl(health_probe={}))                    # empty
    with pytest.raises(ValueError, match="health_probe"):
        register(_decl(health_probe={"url": "http://x"}))   # unknown key
    with pytest.raises(ValueError, match="health_probe"):
        register(_decl(health_probe={"port": 0}))           # non-positive
    with pytest.raises(ValueError, match="health_probe"):
        register(_decl(health_probe={"port": "8081"}))      # not an int
    ok = register(_decl(name="probe-ok", health_probe={"port": 8081}))
    assert ok["health_probe"] == {"port": 8081}


def test_escalation_path_rules(registry):
    # actuators REQUIRE an escalation path
    with pytest.raises(ValueError, match="escalation_path"):
        register(_decl(name="no-path", kind="actuator",
                       make=lambda: {"cmd": "echo hi"}))
    with pytest.raises(ValueError, match="escalation_path"):
        register(_decl(name="bad-path", kind="actuator",
                       escalation_path="fax",
                       make=lambda: {"cmd": "echo hi"}))
    # non-actuators must NOT carry one
    with pytest.raises(ValueError, match="actuators-only"):
        register(_decl(escalation_path="telegram"))
    # a valid actuator registers
    ok = register(_decl(name="good-act", kind="actuator",
                        escalation_path="none",
                        make=lambda: {"cmd": "echo hi"}))
    assert ok["escalation_path"] == "none"


def test_op_key_must_reference_a_registered_op(registry):
    with pytest.raises(ValueError, match="not a registered op"):
        register(_decl(name="ghost-op", kind="actuator",
                       escalation_path="dialog", op="format_c_drive",
                       make=lambda: {"cmd": "x"}))
    with pytest.raises(ValueError, match="actuators-only"):
        register(_decl(op="cleanup_tmp_gym"))  # on a sensor
    ok = register(_decl(name="op-ok", kind="actuator",
                        escalation_path="dialog", op="cleanup_tmp_gym",
                        make=lambda: {"cmd": "x"}))
    assert ok["op"] == "cleanup_tmp_gym"


def test_notes_proves_requires_types_enforced(registry):
    with pytest.raises(ValueError, match="proves"):
        register(_decl(proves="read_file"))
    with pytest.raises(ValueError, match="requires"):
        register(_decl(requires=[1, 2]))
    with pytest.raises(ValueError, match="notes"):
        register(_decl(notes=42))


def test_declaration_is_copied_not_aliased(registry):
    decl = _decl(name="copy-me", capacity={"class": "cpu-only"},
                 health_probe={"port": 9})
    stored = register(decl)
    decl["risk_tier"] = "R3"                       # mutate the caller's copy
    decl["capacity"]["class"] = "tampered"
    assert get_organ("copy-me")["risk_tier"] == "R0"
    assert get_organ("copy-me")["capacity"]["class"] == "cpu-only"
    assert stored["risk_tier"] == "R0"             # the returned copy too


# ------------------------------------------------- zero I/O at import --

def test_registration_and_lookup_never_call_make(registry):
    """Zero I/O at import: make() is stored, not run — instantiate() is the
    only caller."""
    calls = []
    register(_decl(name="lazy-organ", make=lambda: calls.append(1)))
    assert calls == []                       # registration did not build it
    decl = get_organ("lazy-organ")           # lookup neither
    assert calls == [] and callable(decl["make"])
    instantiate("lazy-organ")                # only instantiate builds
    assert calls == [1]


def test_seed_makes_stay_lazy_until_instantiated():
    """The seeded seeds never constructed organs at import — instantiating
    now works offline (constructors are I/O-free; the d1 decider's
    decision-harness import is lazy inside its make)."""
    sensor = instantiate("observe-rog")
    assert hasattr(sensor, "rows")
    llama = instantiate("llama-lappy")
    assert isinstance(llama, llama_decider.LlamaDecider)
    assert llama.model == "qwen35-4b"        # the seeded decider's canon
    minion = instantiate("minion-c-lappy")
    assert isinstance(minion, minion_organ.MinionOrgan)
    d1 = instantiate("d1-rog")               # lazy drive_d1 import, offline
    assert d1.name == "d1-rog"
    assert callable(instantiate("telegram-owner").ask)


# ------------------------------------------------- actuator/op tracking --

def test_actuator_declarations_serve_the_registered_ops():
    """The three actuator organs wrap the ops.py ops they declare — same
    object, same denylist-clean strings, verify definitions intact."""
    for name in ("restart_d1_rog", "restart_green_chicken_rog",
                 "cleanup_tmp_gym"):
        decl = get_organ(name)
        assert decl["op"] == name
        op = instantiate(name)
        assert op is ops.get_op(name)        # the op dict itself, not a copy
        for key in ("cmd", "start_cmd"):
            if key in op:
                assert gate.deny_hit(op[key]) is None, name


def test_organs_by_kind_preserves_registration_order():
    """The loop's proposer scans candidates in registration order — the
    actuators must appear in ops.OPS order for match parity."""
    actuator_names = [d["name"] for d in fleet_registry.organs_by_kind("actuator")]
    assert actuator_names == [n for n in ops.OPS]
    with pytest.raises(ValueError):
        fleet_registry.organs_by_kind("minister")


# ============================================================ SPEC-36 M1 ==
# ------------------------- tier migration + the tier-authority rule -------

def test_ops_retiered_rog_local_restarts_are_r1():
    """SPEC-36 §3.2 migration: a Rog-local restart is R1 — same class as the
    temp cleanup. The direction is tightening (R2 in the new vocabulary
    means cross-machine and never auto-runs)."""
    assert ops.get_op("restart_d1_rog")["tier"] == "R1"
    assert ops.get_op("restart_green_chicken_rog")["tier"] == "R1"
    assert ops.get_op("cleanup_tmp_gym")["tier"] == "R1"
    assert set(ops.OPS) == {"restart_d1_rog", "restart_green_chicken_rog",
                            "cleanup_tmp_gym"}   # nothing added, nothing lost


def test_tier_census_the_registrys_final_organ_table():
    """The whole vocabulary lands: R0 read-only, R1 host-local, R2 the one
    cross-machine organ, R3 nowhere — it can never register."""
    census = {}
    for name, decl in ORGANS.items():
        census.setdefault(decl["risk_tier"], set()).add(name)
    assert census == {
        "R0": {"observe-rog", "d1-rog", "llama-lappy", "telegram-owner"},
        "R1": {"restart_d1_rog", "restart_green_chicken_rog",
               "cleanup_tmp_gym"},
        "R2": {"minion-c-lappy"},   # cross-machine: Rog -> Lappy over SSH
    }
    assert "R3" not in census       # unregistrable by design


def test_tier_rule_r1_still_auto_heals_under_the_floors():
    """R1's authority is exactly the existing floors — nothing looser."""
    from watchdog import tier_rule, watchdog_policy
    assert tier_rule("R1", watchdog_policy(0.95, 1.0)) == "EXECUTE"
    assert tier_rule("R1", watchdog_policy(0.90, 2.0)) == "EXECUTE"  # inclusive
    # below the floors the rule only ever skips, and the flavor survives
    assert tier_rule("R1", watchdog_policy(0.75, 1.0)) == "SKIP_UNCERTAIN"
    assert tier_rule("R1", watchdog_policy(0.95, 3.0)) == "SKIP_UNSAFE"
    assert tier_rule("R1", watchdog_policy(None, None)) == "SKIP_UNSAFE"
    # a fleet approval never promotes an R1 skip — there is nothing to ask
    assert tier_rule("R1", "SKIP_UNCERTAIN", escalation_approved=True) \
        == "SKIP_UNCERTAIN"


def test_tier_rule_r2_never_auto_executes_without_approval():
    from watchdog import tier_rule
    assert tier_rule("R2", "EXECUTE") == "SKIP_UNCERTAIN"   # demoted: owner path
    assert tier_rule("R2", "EXECUTE", escalation_approved=True) == "EXECUTE"
    # skips pass through unchanged; approval cannot promote them either
    assert tier_rule("R2", "SKIP_UNCERTAIN") == "SKIP_UNCERTAIN"
    assert tier_rule("R2", "SKIP_UNSAFE", escalation_approved=True) \
        == "SKIP_UNSAFE"


def test_tier_rule_r2_property_over_injected_policies():
    """Acceptance: an R2 declaration can never produce EXECUTE without an
    approved escalation — swept over the whole policy input space."""
    from watchdog import tier_rule, watchdog_policy
    p_yeses = [None, 0.0, 0.5, 0.69, 0.70, 0.75, 0.89, 0.90, 0.91, 0.95, 1.0]
    risks = [None, 0.0, 1.0, 2.0, 2.5, 3.0]
    for p in p_yeses:
        for risk in risks:
            verdict = watchdog_policy(p, risk)
            assert tier_rule("R2", verdict) != "EXECUTE", (p, risk)
            # even a claimed approval cannot rescue an unsafe/uncertain read
            if verdict != "EXECUTE":
                assert tier_rule("R2", verdict, escalation_approved=True) \
                    == verdict, (p, risk)


def test_tier_rule_r3_and_unknown_tiers_fail_closed():
    """R3 is unregistrable — and the rule still refuses it (as it refuses
    any tier it does not know). Defense in depth, never a shortcut."""
    from watchdog import tier_rule
    for tier in ("R3", "R9", None, "", "r1"):
        assert tier_rule(tier, "EXECUTE") == "SKIP_UNSAFE", tier
        assert tier_rule(tier, "EXECUTE", escalation_approved=True) \
            == "SKIP_UNSAFE", tier


def test_tier_rule_never_loosens_a_skip():
    """For every tier, a non-EXECUTE verdict comes back unchanged — the
    rule tightens only."""
    from watchdog import tier_rule
    for tier in ("R0", "R1", "R2", "R3", None):
        assert tier_rule(tier, "SKIP_UNCERTAIN") == "SKIP_UNCERTAIN"
        assert tier_rule(tier, "SKIP_UNSAFE") == "SKIP_UNSAFE"


def test_tier_rule_r0_passes_through():
    """R0 = observe: no approval needed — a policy EXECUTE stands."""
    from watchdog import tier_rule
    assert tier_rule("R0", "EXECUTE") == "EXECUTE"


def test_seeded_actuators_are_r1_under_the_organ_registry():
    for name in ("restart_d1_rog", "restart_green_chicken_rog",
                 "cleanup_tmp_gym"):
        assert get_organ(name)["risk_tier"] == "R1", name


# ============================================================ SPEC-36 M4 ==
# -- telegram + minion declarations COMPLETED with host and capacity -------

def test_m4_escalation_and_executor_declarations_completed():
    """M4: telegram-owner and minion-c-lappy completed with host and
    capacity — the pocket organ as a registered escalation citizen, the
    bounded minion as the cross-machine executor."""
    tg = get_organ("telegram-owner")
    assert (tg["kind"], tg["host"], tg["transport"]) \
        == ("escalation", "rog", "bot-api")
    assert tg["capacity"] == HOST_CAPACITY["rog"]
    # escalation organs carry no escalation_path (actuators-only) and no
    # probe by default (§7: probing would send a real message — undecided)
    assert tg["escalation_path"] is None and tg["health_probe"] is None
    mn = get_organ("minion-c-lappy")
    assert (mn["kind"], mn["host"], mn["transport"]) \
        == ("executor", "lappy", "ssh")
    assert mn["capacity"] == HOST_CAPACITY["lappy"]
    assert mn["risk_tier"] == "R2"        # cross-machine: Rog -> Lappy SSH


def test_m4_every_declaration_capacity_is_its_hosts_row():
    for name, decl in ORGANS.items():
        assert decl["capacity"] == HOST_CAPACITY[decl["host"]], name


def test_m4_capacity_table_answers_what_fits_where():
    """§3.4, honest about today: Rog CPU-only, Lappy GPU through the
    gpu-manager queue law, Ryan idle spare, Pi deferred. Declarations
    only — placement DECISIONS are not built in this spec."""
    assert HOST_CAPACITY["rog"]["class"] == "cpu-only"
    assert "d1-2B" in HOST_CAPACITY["rog"]["fits"]
    assert HOST_CAPACITY["lappy"]["class"] == "gpu-6gb"
    assert any("gpu-manager queue law" in fit
               for fit in HOST_CAPACITY["lappy"]["fits"])
    assert HOST_CAPACITY["ryan"]["class"] == "idle"
    assert HOST_CAPACITY["ryan"]["fits"] == []      # spare worker, no organs
    assert HOST_CAPACITY["pi"]["class"] == "offline"
