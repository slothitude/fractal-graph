"""fleet_registry.py — the Numbat fleet ORGAN registry (deny-by-default).

SPEC-36 M0. ops.py declares the fleet's ACTIONS; this registry declares the
fleet's ORGANS — every sensor, decider, actuator, escalation path and
executor declared ONCE (name, kind, host, transport, health probe, risk
tier, escalation path, capacity), so the fleet is one declared system
instead of a bag of working parts. The registry IS the allowlist, mirroring
ops.get_op: `get_organ` refuses any name that is not declared, and
`register` refuses a second declaration of the same name and refuses ANY R3
entry outright — a destructive organ can never exist here to be executed
later (SPEC-36 §3.2: R3 is "not registrable — the registry refuses").

Tier vocabulary (SPEC-36 §3.2 — the deny-by-default vocabulary):

  R0  observe — read-only; no approval needed, always runs
  R1  mutation on the declaring host — auto-runs only under the existing
      floors (p_yes >= 0.90 AND risk <= 2, watchdog_policy)
  R2  cross-machine effect — NEVER auto-runs; requires owner approval
      through a registered escalation organ, else skip
  R3  destructive — UNREGISTRABLE; the registry refuses the declaration

Seeded from exactly what runs today, nothing invented (SPEC-36 §3.1):
observe-rog (sensor); d1-rog and llama-lappy (deciders, R0 — deciding
never mutates); restart_d1_rog / restart_green_chicken_rog /
cleanup_tmp_gym (actuators, tiers tracking ops.py); telegram-owner
(escalation); minion-c-lappy (executor, R2 — cross-machine SSH).

Zero I/O at import: the seeds are pure data, `make` callables are STORED,
never called at registration — `instantiate(name)` is the only make()
caller. No network, no probes, no organ construction at import time.
"""
from __future__ import annotations

import os
import sys

# Path prologue (see observe.py): bare fleet imports + sibling qa/ projects.
_FLEET_DIR = os.path.dirname(os.path.abspath(__file__))
_DH_DIR = os.path.join(os.path.dirname(_FLEET_DIR), "decision-harness")
for _p in (_FLEET_DIR, _DH_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bootstrap

bootstrap.paths()  # idempotent; precedes the sibling bare imports

import llama_decider  # noqa: E402
import minion_organ  # noqa: E402
import ops  # noqa: E402
import telegram_organ  # noqa: E402  (stdlib-only at import)
from observe import fleet_snapshot  # noqa: E402

__all__ = ["KINDS", "HOSTS", "TRANSPORTS", "TIERS", "ESCALATION_PATHS",
           "UNREGISTRABLE_TIER", "HOST_CAPACITY", "ORGANS", "register",
           "get_organ", "organs", "organs_by_kind", "instantiate",
           "SnapshotSensor", "TelegramOwner"]

# ------------------------------------------------------------ vocabulary --

KINDS = ("sensor", "decider", "actuator", "escalation", "executor")
HOSTS = ("rog", "lappy", "ryan", "pi")
TRANSPORTS = ("local-proc", "http", "ssh", "bot-api")
TIERS = ("R0", "R1", "R2", "R3")
ESCALATION_PATHS = ("telegram", "dialog", "none")
UNREGISTRABLE_TIER = "R3"

# Capacity awareness per SPEC-36 §3.4 (VISION-7), honest about today.
# Declarations only — placement DECISIONS are not built in this spec.
HOST_CAPACITY = {
    "rog": {"class": "cpu-only",
            "note": "Z1 Extreme 8c/16t, CPU-only",
            "fits": ["d1-2B", "green-chicken", "the watchdog", "sensors"]},
    "lappy": {"class": "gpu-6gb",
              "note": "RTX 3060 Laptop 6GB + 40GB RAM",
              "fits": ["llama-swap :8180 (qwen35-4b decider)", "minion-c",
                       "GPU jobs via the gpu-manager queue law"]},
    "ryan": {"class": "idle",
             "note": "16GB, 468GB NVMe — spare worker",
             "fits": []},
    "pi": {"class": "offline",
           "note": "VISION-7 control node — deferred, not a SPEC-36 "
                   "dependency",
           "fits": []},
}

# ------------------------------------------------------------- adapters --


class SnapshotSensor:
    """The observe-rog sensor organ: pure-read fleet_snapshot rows."""

    name = "observe-rog"

    def rows(self, services, probe=None):
        """One snapshot pass: {name, up, detail} rows + the host row."""
        return fleet_snapshot(services, probe=probe)


class TelegramOwner:
    """The telegram-owner escalation organ: the pocket ask.

    Fail-closed is inherited, not reimplemented: telegram_organ.telegram_ask
    answers False on silence, deny, or ANY failure.
    """

    name = "telegram-owner"

    def ask(self, command, verdicts, timeout_s=600.0) -> bool:
        return bool(telegram_organ.telegram_ask(command, verdicts,
                                                timeout_s=timeout_s))


# --------------------------------------------------------------- makes --
# Stored, never called at import. One thin factory per organ.


def _make_snapshot_sensor():
    return SnapshotSensor()


def _make_d1_decider():
    # lazy: drive_d1 pulls the decision-harness family (gate/harness);
    # the import stays out of fleet_registry's import path entirely.
    from drive_d1 import RogTypedDecider  # noqa: PLC0415 (deliberate)
    return RogTypedDecider()


def _make_llama_decider():
    return llama_decider.LlamaDecider()


def _make_op_restart_d1():
    return ops.get_op("restart_d1_rog")


def _make_op_restart_green_chicken():
    return ops.get_op("restart_green_chicken_rog")


def _make_op_cleanup_tmp_gym():
    return ops.get_op("cleanup_tmp_gym")


def _make_telegram_owner():
    return TelegramOwner()


def _make_minion():
    return minion_organ.MinionOrgan()


# ---------------------------------------------------------------- seeds --

# minion_organ.register() already carries proves / requires / risk_note —
# the registry folds that shape in (single source of truth; the call is pure).
_MINION_MANIFEST = minion_organ.MinionOrgan().register()

_SEEDS = (
    {"name": "observe-rog",
     "kind": "sensor",
     "host": "rog",
     "transport": "local-proc",
     "health_probe": None,
     "risk_tier": "R0",
     "capacity": HOST_CAPACITY["rog"],
     "make": _make_snapshot_sensor,
     "notes": ("fleet_snapshot: pure-read rows — HTTP health GET with TCP "
               "fallback + a host row reading C: free disk; nothing writes, "
               "kills, or restarts")},
    {"name": "d1-rog",
     "kind": "decider",
     "host": "rog",
     "transport": "http",
     "health_probe": {"health_url": "http://127.0.0.1:8081/health",
                      "port": 8081},
     "risk_tier": "R0",
     "capacity": HOST_CAPACITY["rog"],
     "make": _make_d1_decider,
     "notes": ("RogTypedDecider: d1-2B on Rog :8081/v1/systemone — "
               "deciding never mutates")},
    {"name": "llama-lappy",
     "kind": "decider",
     "host": "lappy",
     "transport": "http",
     "health_probe": {"port": 8180},
     "risk_tier": "R0",
     "capacity": HOST_CAPACITY["lappy"],
     "make": _make_llama_decider,
     "notes": ("LlamaDecider: qwen35-4b on Lappy llama-swap :8180, think "
               "OFF per owner law; single site by construction")},
    {"name": "restart_d1_rog",
     "kind": "actuator",
     "host": "rog",
     "transport": "local-proc",
     "health_probe": None,          # the op carries its own verify (ops.py)
     "risk_tier": "R1",             # Rog-local restart — SPEC-36 §3.2
                                    # migration (was the old R2 label)
     "escalation_path": "dialog",   # run_watchdog's default owner path
     "capacity": HOST_CAPACITY["rog"],
     "op": "restart_d1_rog",
     "make": _make_op_restart_d1},
    {"name": "restart_green_chicken_rog",
     "kind": "actuator",
     "host": "rog",
     "transport": "local-proc",
     "health_probe": None,
     "risk_tier": "R1",             # Rog-local restart — SPEC-36 §3.2 migration
     "escalation_path": "dialog",
     "capacity": HOST_CAPACITY["rog"],
     "op": "restart_green_chicken_rog",
     "make": _make_op_restart_green_chicken},
    {"name": "cleanup_tmp_gym",
     "kind": "actuator",
     "host": "rog",
     "transport": "local-proc",
     "health_probe": None,
     "risk_tier": "R1",
     "escalation_path": "dialog",
     "capacity": HOST_CAPACITY["rog"],
     "op": "cleanup_tmp_gym",
     "make": _make_op_cleanup_tmp_gym},
    {"name": "telegram-owner",
     "kind": "escalation",
     "host": "rog",                 # the ask runs where the watchdog runs;
     "transport": "bot-api",        # the message reaches the owner off-host
     "health_probe": None,          # default no probe (SPEC-36 §7 open question)
     "risk_tier": "R0",             # carries questions, never executes acts
     "capacity": HOST_CAPACITY["rog"],
     "make": _make_telegram_owner,
     "notes": ("Bot API over stdlib HTTPS; token/chat stay in ~/.env — "
               "fail-closed: silence, deny, or any failure answers False")},
    {"name": "minion-c-lappy",
     "kind": "executor",
     "host": "lappy",
     "transport": "ssh",
     "health_probe": None,          # probing = an SSH round-trip; not wired
     "risk_tier": "R2",             # cross-machine (Rog -> Lappy over SSH)
     "capacity": HOST_CAPACITY["lappy"],
     "proves": _MINION_MANIFEST["proves"],
     "requires": _MINION_MANIFEST["requires"],
     "risk_note": _MINION_MANIFEST["risk_note"],
     "notes": _MINION_MANIFEST["notes"],
     "make": _make_minion},
)

# ---------------------------------------------------------------- state --

# The registry IS the allowlist. Registration order is significant: the
# loop's proposer scans candidates in registration order, mirroring
# ops.OPS insertion order (watchdog.match_op parity).
ORGANS: dict = {}


# ----------------------------------------------------------- validation --

_REQUIRED = ("name", "kind", "host", "transport", "risk_tier", "make",
             "capacity")
_OPTIONAL = ("health_probe", "escalation_path", "op", "proves", "requires",
             "risk_note", "notes")
_PROBE_KEYS = ("health_url", "port")


def _validate(decl) -> dict:
    """Validate one organ declaration; return the normalized stored copy."""
    if not isinstance(decl, dict):
        raise ValueError("organ declaration must be a dict, got %s"
                         % type(decl).__name__)
    unknown = sorted(set(decl) - set(_REQUIRED) - set(_OPTIONAL))
    if unknown:
        raise ValueError("unknown declaration keys %s — allowed: %s"
                         % (unknown, ", ".join(sorted(_REQUIRED + _OPTIONAL))))
    for key in _REQUIRED:
        if decl.get(key) is None:
            raise ValueError("organ declaration missing required key %r" % key)

    name = decl["name"]
    if not isinstance(name, str) or not name:
        raise ValueError("organ name must be a non-empty string")
    if decl["kind"] not in KINDS:
        raise ValueError("organ %r: unknown kind %r — expected one of %s"
                         % (name, decl["kind"], ", ".join(KINDS)))
    if decl["host"] not in HOSTS:
        raise ValueError("organ %r: unknown host %r — expected one of %s"
                         % (name, decl["host"], ", ".join(HOSTS)))
    if decl["transport"] not in TRANSPORTS:
        raise ValueError("organ %r: unknown transport %r — expected one of %s"
                         % (name, decl["transport"], ", ".join(TRANSPORTS)))
    tier = decl["risk_tier"]
    if tier not in TIERS:
        raise ValueError("organ %r: unknown risk_tier %r — expected one of %s"
                         % (name, tier, ", ".join(TIERS)))
    if tier == UNREGISTRABLE_TIER:
        raise ValueError("organ %r: risk_tier R3 is unregistrable by design "
                         "(destructive) — the registry refuses it, like "
                         "get_op refuses unknown names" % name)
    if not callable(decl["make"]):
        raise ValueError("organ %r: make must be a callable returning the "
                         "organ instance" % name)
    if not isinstance(decl["capacity"], dict):
        raise ValueError("organ %r: capacity must be a dict" % name)

    probe = decl.get("health_probe")
    if probe is not None:
        if (not isinstance(probe, dict) or not probe
                or set(probe) - set(_PROBE_KEYS)):
            raise ValueError("organ %r: health_probe must be None or a dict "
                             "with a non-empty subset of %s"
                             % (name, ", ".join(_PROBE_KEYS)))
        if "health_url" in probe and not isinstance(probe["health_url"], str):
            raise ValueError("organ %r: health_probe.health_url must be a "
                             "string" % name)
        port = probe.get("port")
        if "port" in probe and (isinstance(port, bool) or not isinstance(port,
                int) or port <= 0):
            raise ValueError("organ %r: health_probe.port must be a positive "
                             "int" % name)

    path = decl.get("escalation_path")
    if decl["kind"] == "actuator":
        if path not in ESCALATION_PATHS:
            raise ValueError("organ %r: actuators must declare escalation_path "
                             "as one of %s"
                             % (name, ", ".join(ESCALATION_PATHS)))
    elif path is not None:
        raise ValueError("organ %r: escalation_path is actuators-only; %s "
                         "organs must not carry one" % (name, decl["kind"]))

    op = decl.get("op")
    if op is not None:
        if decl["kind"] != "actuator":
            raise ValueError("organ %r: op is actuators-only" % name)
        if not isinstance(op, str) or op not in ops.OPS:
            raise ValueError("organ %r: op %r is not a registered op — "
                             "declare it in ops.OPS first" % (name, op))

    for key in ("proves", "requires"):
        val = decl.get(key)
        if val is not None and (not isinstance(val, list)
                                or not all(isinstance(x, str) for x in val)):
            raise ValueError("organ %r: %s must be a list of strings"
                             % (name, key))
    for key in ("risk_note", "notes"):
        val = decl.get(key)
        if val is not None and not isinstance(val, str):
            raise ValueError("organ %r: %s must be a string" % (name, key))

    stored = dict(decl)
    # copy the nested containers too: the registry owns its declarations,
    # a later mutation of the caller's dict must not reach the stored organ
    stored["capacity"] = dict(decl["capacity"])
    if stored.get("health_probe") is not None:
        stored["health_probe"] = dict(stored["health_probe"])
    for key in ("proves", "requires"):
        if isinstance(stored.get(key), list):
            stored[key] = list(stored[key])
    stored.setdefault("health_probe", None)
    stored.setdefault("escalation_path", None)
    return stored


# -------------------------------------------------------------- registry --

def register(decl: dict) -> dict:
    """Validate and store one organ declaration; refuse duplicates and R3.

    Deny-by-default: the registry IS the allowlist. A second declaration of
    an existing name is a refusal, and ANY R3 entry is refused outright —
    a destructive organ can never exist to be executed later.
    """
    stored = _validate(decl)
    name = stored["name"]
    if name in ORGANS:
        raise ValueError("organ already registered: %r — one declaration "
                         "per organ" % name)
    ORGANS[name] = stored
    return dict(stored)


def get_organ(name: str) -> dict:
    """The registered declaration for `name`; ValueError when not declared.

    Deny-by-default, mirroring ops.get_op: an unknown organ name is a
    refusal, never a lookup miss that falls through to something else.
    """
    try:
        return ORGANS[name]
    except KeyError:
        raise ValueError("organ not registered: %r" % (name,)) from None


def organs() -> dict:
    """{name: declaration copy} — a snapshot, safe to read, treat as
    read-only."""
    return {name: dict(decl) for name, decl in ORGANS.items()}


def organs_by_kind(kind: str) -> list:
    """Registered declarations of one kind, in REGISTRATION order.

    Insertion order matters: the loop's proposer scans actuator candidates
    in this order, mirroring ops.OPS insertion order so proposals match
    watchdog.match_op exactly.
    """
    if kind not in KINDS:
        raise ValueError("unknown organ kind %r — expected one of %s"
                         % (kind, ", ".join(KINDS)))
    return [dict(decl) for decl in ORGANS.values() if decl["kind"] == kind]


def instantiate(name: str):
    """Build the organ instance via its declaration's make(). The ONLY
    place make() is called — registration and lookup stay I/O-free."""
    return get_organ(name)["make"]()


# Seed the registry through the same validated path (pure data; no make()
# call, no I/O at import).
for _seed in _SEEDS:
    register(_seed)
del _seed
