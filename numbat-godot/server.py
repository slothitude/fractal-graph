#!/usr/bin/env python3
"""Numbat seam server — the loopback bus between the Godot dock and the harness.

The seam is OWNED BY THE PYTHON SIDE. The Godot dock is a dumb HTTP client
polling this loop; it never gates and never mutates the scene live.

Endpoints (127.0.0.1:8123, stdlib only):
  GET  /health              -> liveness
  GET  /events?since=<n>    -> {"events":[...], "last":n, "pending":{...}}
  GET  /state               -> {"type":"state","tree":...,"digest":...}  (demo.tscn digest)
  GET  /weaning             -> wean_report() over the harness ledger
                              (env NUMBAT_LEDGER, default decision-harness
                              workspace/rounds.jsonl; missing file -> empty
                              ledger; import/report failure -> {"error":...})
  GET  /chronicle           -> time-replay feed over the ledger (READ-ONLY):
                              ?path=<ledger>&window_s=<sec>&at_t=<epoch>
                              {"events":[{ts,round,decision,command,
                              output_tail}...] (ts-ascending, last 500),
                              "span":{t0,t1}, "reconstructed_at_t":{...},
                              "replay_digest":"<sha256 of the canonical
                              events JSON>"}
                              missing file -> {"events":[],"span":null,
                              "reconstructed_at_t":null,"replay_digest":...}
  GET  /ledger-events       -> recent-ledger tail for the OVERVIEW view
                              (READ-ONLY): ?path=<ledger>&limit=<n>
                              {"records":[{ts,round,decision,command,hash}...]
                              (ledger order, last n), "path":..., "exists":...,
                              "note":...}  missing file -> {"records":[],
                              "exists":false,"note":"no ledger yet"}
  GET  /forecast            -> JEV-NAV forecast feed for the NAV view (READ-ONLY):
                              ?path=<forecast_ledger>&controller=<name>&seed=<n>&tasks=<n>
                              {"path":..., "exists":..., "prediction":{...},
                              "calibration":{count,per_metric,mean_mape},
                              "history":[...] (ledger order, last 50),
                              "pending":n, "replay_digest":"<sha256>"}
                              missing file -> exists:false, empty history —
                              never an error, never a 500
  GET  /nodes               -> NODES feed for the NODES view (SPEC-35 §3.2,
                              READ-ONLY): ?fixture=<path>
                              {"local":{live Rog telemetry: cpu count/load,
                              RAM via ctypes GlobalMemoryStatusEx, disk free,
                              plus the fixture's DECLARED capacity/organs},
                              "hosts":[Lappy/Pi/Ryan as declared-unreachable],
                              "fixture":{path,exists,note}, "source":...}
                              v1 is Rog-local and stdlib-only; GPU/SSH probes
                              are v2 (owner-gated, SPEC-35 §5.2). A missing or
                              corrupt fixture degrades honestly and the
                              endpoint never 500s.
  GET  /telegram            -> TELEGRAM feed for the TELEGRAM view (SPEC-35
                              §3.5 M5, READ-ONLY): ?path=<tg-ledger>&now=<epoch>
                              projects numbat-telegramd's tg-ledger.jsonl
                              (SPEC-37 §3.2 — chat-bind / esc-open /
                              esc-response / esc-resolved / notify-sent /
                              proposal-in / digest-sent / refused): the
                              binding state, open escalations (hash8 + expiry
                              math done server-side), recent responses (how +
                              the escalation's decision), refusal count, a
                              tagged timeline. The live ledger lives on Lappy
                              with the daemon, NOT here — the path comes from
                              env NUMBAT_TG_LEDGER with a committed FIXTURE
                              (tests/telegram_fixture.jsonl) for offline, and
                              the payload names its source. missing file ->
                              the honest empty state; corrupt lines are
                              skipped; never an error, never a 500
  POST /objective {goal}    -> emits {"type":"objective","goal":...}
  POST /approval {id,approved} -> consumes the pending approval_request, emits {"type":"approval",...}
  POST /propose {command,tier,p,edit[,round]} -> emits {"type":"approval_request",...}, arms pending
  POST /apply               -> emits {"type":"applied","digest":...} (editor may reload the scene)
  POST /push {...}          -> internal: harness injects a raw event (e.g. a decision)

The event queue is bounded to the last 200 events. With no harness attached a
demo feed thread seeds the ledger so the dock shows the same behavior.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOST = "127.0.0.1"
PORT = 8123
QUEUE_MAX = 200
SCENE_PATH = Path(__file__).resolve().parent / "demo" / "demo.tscn"

_lock = threading.Lock()
_events = deque(maxlen=QUEUE_MAX)   # each: {id, ts, type, ...}
_next_id = 1
_pending = None                     # dict: id, command, tier, p, edit
_round = 0

# Node header in a .tscn: [node name="X" type="Y" parent="P" ...extra attrs (e.g. unique_id)]
_NODE_RE = re.compile(r'^\[node name="([^"]+)"(?:\s+type="([^"]+)")?(?:\s+parent="([^"]*)")?')


# --------------------------------------------------------------------- events

def _emit(ev):
    """Append an event; returns its id."""
    global _next_id
    with _lock:
        stored = dict(ev)
        stored["id"] = _next_id
        stored["ts"] = round(time.time(), 3)
        _next_id += 1
        _events.append(stored)
        return stored["id"]


def _events_since(since):
    with _lock:
        evs = [e for e in _events if e["id"] > since]
        last = _next_id - 1
        pend = dict(_pending) if _pending else {}
        if pend:
            pend.pop("edit", None)
    return evs, last, pend


# ---------------------------------------------------------------------- state

def scene_state():
    """Digest the demo scene file: sha256 + an ASCII node tree parsed from the .tscn.

    Also carries `node_list` for the OVERVIEW view: {name, type, position,
    depth} per node — position parsed from the node's Transform3D origin
    (defaults to 0,0,0 when the header has no transform line).
    """
    try:
        raw = SCENE_PATH.read_bytes()
    except OSError as e:
        return {"type": "state", "tree": "(scene unreadable: %s)" % e,
                "digest": "-", "nodes": 0, "node_list": []}
    lines = raw.decode("utf-8", "replace").splitlines()
    entries = []
    for ln in lines:
        stripped = ln.strip()
        m = _NODE_RE.match(stripped)
        if m:
            name, ntype, parent = m.group(1), m.group(2) or "", m.group(3)
            depth = 0 if parent is None else parent.count("/") + 1
            entries.append({"name": name, "type": ntype, "depth": depth,
                            "position": [0.0, 0.0, 0.0]})
            continue
        pos = _transform_origin(stripped)
        if pos is not None and entries:
            entries[-1]["position"] = pos
    tree = "\n".join(
        "  " * e["depth"] + "- %s%s" % (e["name"], " (%s)" % e["type"] if e["type"] else "")
        for e in entries
    )
    return {
        "type": "state",
        "tree": tree,
        "digest": hashlib.sha256(raw).hexdigest()[:12],
        "nodes": len(entries),
        "node_list": entries,
    }


# Property line in a .tscn: transform = Transform3D(basis 9 floats, origin 3 floats)
_TRANSFORM_RE = re.compile(r'^transform\s*=\s*Transform3D\s*\(([^)]*)\)')


def _transform_origin(stripped):
    """The origin (last 3 floats) of a Transform3D(...) line, or None."""
    m = _TRANSFORM_RE.match(stripped)
    if not m:
        return None
    try:
        nums = [float(x) for x in m.group(1).split(",")]
    except ValueError:
        return None
    if len(nums) != 12:
        return None
    return [round(v, 4) for v in nums[9:]]


# ------------------------------------------------------------------- weaning

WEAN_BUCKET_S = 3600.0
HARNESS_DIR = Path("C:/Users/aaron/qa/decision-harness")
LEDGER_DEFAULT = HARNESS_DIR / "workspace" / "rounds.jsonl"
JEV_ABI_DIR = Path("C:/Users/aaron/qa/jev_abi")
CHRONICLE_MAX = 500          # the replay feed is capped at the last 500 events
_weaning_mod = None
_ledger_mod = None


def _ledger_path() -> Path:
    """The harness ledger path (env NUMBAT_LEDGER, else the default)."""
    return Path(os.environ.get("NUMBAT_LEDGER") or LEDGER_DEFAULT)


def _load_weaning():
    """Import the harness weaning module (sys.path insert, cached once)."""
    global _weaning_mod
    if _weaning_mod is None:
        d = str(HARNESS_DIR)
        if d not in sys.path:
            sys.path.insert(0, d)
        import weaning
        _weaning_mod = weaning
    return _weaning_mod


def _load_ledger():
    """Harness ledger record dicts (env NUMBAT_LEDGER).

    A missing file is an EMPTY LEDGER, not an error (wean_report([]) then
    reports the attached verdict). Malformed / non-dict lines are skipped;
    finish rounds (decision None) are filtered by weaning.py itself.
    """
    path = _ledger_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return []
    records = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records


def weaning_report():
    """wean_report(records, bucket_s=3600) over the harness ledger.

    Never raises: an unusable weaning module (import error) or a failing
    report comes back as {"error": ...} JSON for the dock to render.
    """
    try:
        mod = _load_weaning()
        return mod.wean_report(_load_ledger(), bucket_s=WEAN_BUCKET_S)
    except Exception as e:  # noqa: BLE001 — the seam must never crash on this
        return {"error": "weaning report failed: %s: %s" % (type(e).__name__, e)}


# ----------------------------------------------------------------- chronicle

def _load_jev_ledger():
    """Import jev_abi's ledger module (sys.path insert, cached once)."""
    global _ledger_mod
    if _ledger_mod is None:
        d = str(JEV_ABI_DIR)
        if d not in sys.path:
            sys.path.insert(0, d)
        import ledger as ledger_mod  # jev_abi/ledger.py — not the harness one
        _ledger_mod = ledger_mod
    return _ledger_mod


def chronicle_report(path, window_s=0.0, at_t=None):
    """The time-replay feed over a ledger — READ-ONLY, never raises.

    events  : the ledger's decision records as {ts, round, decision, command,
              output_tail}, ts-ascending, capped to the last CHRONICLE_MAX.
    span    : {t0, t1, count} over the returned events (after the optional
              trailing window_s filter), or None when there is nothing to span.
    reconstructed_at_t : chronicle_state_at(records, at_t) — the fleet as it
              stood at a chosen moment (at_t defaults to the newest event).
    replay_digest : sha256 of the canonical events JSON — equal digests mean
              two replays saw the same frozen ledger (SPEC-34 §3.4); a ledger
              that grows between polls changes it, so drift is one comparison.

    A missing ledger file is an EMPTY REPLAY, not an error:
    {"events": [], "span": None, "reconstructed_at_t": None, "replay_digest":
    <digest of the empty replay>}.
    """
    try:
        mod = _load_jev_ledger()
    except Exception as e:  # noqa: BLE001
        return {"events": [], "span": None, "reconstructed_at_t": None,
                "error": "ledger reader unavailable: %s: %s" % (type(e).__name__, e)}
    if not path.exists():
        return _chronicle_report(path, [])

    # jev_abi Ledger.iter_records: skips corrupt lines and non-dict records,
    # and yields nothing for a missing file — exactly the tolerance we want.
    records = list(mod.Ledger(str(path)).iter_records())

    timed = sorted((r for r in records if isinstance(r.get("ts"), (int, float))),
                   key=lambda r: float(r["ts"]))
    window_s = max(0.0, float(window_s or 0.0))
    if window_s > 0.0 and timed:
        t_last = float(timed[-1]["ts"])
        timed = [r for r in timed if float(r["ts"]) >= t_last - window_s]

    events = [_chronicle_event(r) for r in timed[-CHRONICLE_MAX:]]
    return _chronicle_report(path, events, records, at_t)


def _chronicle_report(path, events, records=None, at_t=None):
    """Shape a replay payload — the one place the /chronicle body is built.

    Deterministic by construction (SPEC-34 §3.4): no wall clock anywhere,
    stable ts sort upstream, fixed rounding in _chronicle_event, fixed caps,
    and a digest over the canonical events JSON so any two replays compare
    in one string. Byte-stable for a frozen ledger on one CPython engine.
    """
    span = None
    if events:
        span = {"t0": events[0]["ts"], "t1": events[-1]["ts"], "count": len(events)}

    chosen = at_t
    if chosen is None and span:
        chosen = span["t1"]
    recon = chronicle_state_at(records or [], float(chosen)) if chosen is not None else None

    digest = hashlib.sha256(
        json.dumps(events, sort_keys=True).encode("utf-8")).hexdigest()
    return {"events": events, "span": span, "reconstructed_at_t": recon,
            "replay_digest": digest, "path": str(path)}


def _chronicle_event(rec):
    """One replay event — exactly the fields the chronicle view renders."""
    return {
        "ts": round(float(rec["ts"]), 6),
        "round": rec.get("round"),
        "decision": rec.get("decision"),
        "command": rec.get("command"),
        "output_tail": rec.get("output_tail"),
    }


def chronicle_state_at(records, at_t):
    """The fleet's last-known state at epoch ts — the honest v1 reconstruction.

    Everything the ledger recorded up to at_t: counts by decision, plus the
    last command seen for each round. Later records (ts > at_t) do not exist
    yet at that moment, so they are excluded — that is the whole point.
    """
    counts = {}
    last_by_round = {}
    for rec in records:
        ts = rec.get("ts")
        if not isinstance(ts, (int, float)) or float(ts) > at_t:
            continue
        dec = rec.get("decision")
        if isinstance(dec, str) and dec:
            counts[dec] = counts.get(dec, 0) + 1
        rnd = rec.get("round")
        cmd = rec.get("command")
        if rnd is not None and isinstance(cmd, str) and cmd:
            last_by_round[str(rnd)] = {"command": cmd, "decision": dec,
                                       "ts": round(float(ts), 6)}
    return {
        "at_t": round(float(at_t), 6),
        "counts": counts,
        "decisions_total": sum(counts.values()),
        "rounds": len(last_by_round),
        "last_command_per_round": last_by_round,
    }


# --------------------------------------------------------------- ledger tail

LEDGER_TAIL_MAX = 500        # ?limit= is clamped to 1..LEDGER_TAIL_MAX


def _ledger_event(rec):
    """One recent-ledger record — exactly the fields the overview renders."""
    h = rec.get("record_hash")
    ts = rec.get("ts")
    return {
        "ts": round(float(ts), 6) if isinstance(ts, (int, float)) else None,
        "round": rec.get("round"),
        "decision": rec.get("decision"),
        "command": rec.get("command"),
        "hash": h[:12] if isinstance(h, str) else "",
    }


def ledger_tail(path, limit=20):
    """The harness ledger's last `limit` records — READ-ONLY, never raises.

    Tolerant by law: corrupt lines and non-dict records are skipped, and a
    missing file is "no ledger yet", not an error. Records come back in
    ledger order (oldest first); the view renders the tail newest-first.
    """
    if not path.exists():
        return {"records": [], "path": str(path), "exists": False,
                "count": 0, "note": "no ledger yet"}
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return {"records": [], "path": str(path), "exists": True,
                "count": 0, "note": "ledger unreadable: %s" % e}
    records = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if isinstance(rec, dict):
            records.append(_ledger_event(rec))
    limit = max(1, min(LEDGER_TAIL_MAX, int(limit)))
    tail = records[-limit:]
    return {"records": tail, "path": str(path), "exists": True,
            "count": len(records), "note": ""}


# ------------------------------------------------------------------ forecast

FORECAST_GYM_DIR = Path("C:/Users/aaron/qa/jev-unix/jev_os_gym")
FORECAST_LEDGER_DEFAULT = FORECAST_GYM_DIR / "forecast_ledger.jsonl"
FORECAST_TAIL_MAX = 50       # history is capped at the last 50 forecast records
PREDICTION_BASIS = "v1 linear baseline scaling, seed-blind"
_forecast_mod = None


def _forecast_ledger_path() -> Path:
    """The forecast ledger path (env NUMBAT_FORECAST_LEDGER, else the default)."""
    return Path(os.environ.get("NUMBAT_FORECAST_LEDGER") or FORECAST_LEDGER_DEFAULT)


def _load_forecast():
    """Import the gym's forecast module (sys.path insert, cached once)."""
    global _forecast_mod
    if _forecast_mod is None:
        d = str(FORECAST_GYM_DIR)
        if d not in sys.path:
            sys.path.insert(0, d)
        import forecast
        _forecast_mod = forecast
    return _forecast_mod


def forecast_report(path=None, controller="jev_typed", seed=0, tasks=100):
    """The JEV-NAV forecast feed — READ-ONLY, never raises (the endpoint never 500s).

    prediction  : EpisodePredictor().predict(controller, seed, tasks) — the
                  next-episode forecast the NAV view overlays on the replay.
    calibration : ForecastLedger.score() — scored-forecast count, per-metric
                  mean % error and mean MAPE (None until outcomes exist; the
                  view renders UNCALIBRATED at count 0).
    history     : the forecast records in ledger order (last FORECAST_TAIL_MAX),
                  each joined at read time with its outcome record — status
                  pending|scored, outcome and error (last outcome wins).
    replay_digest: sha256 of the canonical history JSON — equal digests mean
                  two replays saw the same frozen ledger (SPEC-34 §3.4).

    A missing ledger file is an EMPTY HISTORY, not an error:
    exists:false, history:[]. An unusable forecast module (import error) or a
    failing report comes back as {"error": ...} exactly like /weaning.
    """
    try:
        return _forecast_report(path, controller, seed, tasks)
    except Exception as e:  # noqa: BLE001 — the forecast feed must never crash the seam
        return {"error": "forecast report failed: %s: %s" % (type(e).__name__, e)}


def _forecast_report(path, controller, seed, tasks):
    mod = _load_forecast()
    if path is None:
        path = _forecast_ledger_path()
    path = Path(path)
    # ForecastLedger tolerates corrupt lines (skips them) and a missing file
    # (empty records) — exactly the read-only tolerance we want; it never
    # creates the file, so GET /forecast never writes.
    ledger = mod.ForecastLedger(path)
    exists = path.exists()

    forecasts = [r for r in ledger.records if r.get("record") == "forecast"]
    outcomes = {}
    for rec in ledger.records:
        if rec.get("record") == "outcome":
            outcomes[rec.get("forecast_id")] = rec   # last outcome wins

    history = []
    for rec in forecasts[-FORECAST_TAIL_MAX:]:
        out = outcomes.get(rec.get("forecast_id"))
        history.append({
            "forecast_id": rec.get("forecast_id"),
            "created_ts": rec.get("created_ts"),
            "controller": rec.get("controller"),
            "seed": rec.get("seed"),
            "confidence": rec.get("confidence"),
            "prediction": rec.get("prediction", {}),
            "status": "scored" if out is not None else "pending",
            "outcome": out.get("outcome") if out is not None else None,
            "error": out.get("error") if out is not None else None,
        })
    pending = sum(1 for rec in forecasts if rec.get("forecast_id") not in outcomes)

    score = ledger.score()
    prediction = mod.EpisodePredictor().predict(controller, seed, tasks)
    digest = hashlib.sha256(
        json.dumps(history, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "path": str(path),
        "exists": exists,
        "prediction": {
            "controller": controller, "seed": int(seed), "tasks": int(tasks),
            "metrics": prediction,
            "basis": PREDICTION_BASIS,
            "kind": "forecast",
        },
        "calibration": {"count": score["count"],
                        "per_metric": score["per_metric"],
                        "mean_mape": score["mean_mape"]},
        "history": history,
        "pending": pending,
        "replay_digest": digest,
    }


# --------------------------------------------------------------------- nodes
# SPEC-35 §3.2 — the NODES feed. v1 is Rog-local and STDLIB-ONLY (the seam
# has no third-party deps; psutil stays an owner gate, §5.5): CPU count/load,
# RAM via ctypes GlobalMemoryStatusEx, disk free — plus a static inventory
# fixture (tests/nodes_fixture.json) declaring Lappy/Pi/Ryan as `unreachable`
# until remote telemetry is gated in (§5.2). The fixture PROJECTS SPEC-36's
# registry and capacity table (§3.1, §3.4) — the declared source of truth for
# what each host runs; /nodes never re-declares it. GPU/VRAM telemetry is v2
# (owner-gated) and is honestly reported as unprobed, never as zeros.

NODES_FIXTURE_DEFAULT = Path(__file__).resolve().parent / "tests" / "nodes_fixture.json"
NODES_UNREACHABLE_REASON = ("remote telemetry is owner-gated (SPEC-35 §5.2) "
                            "— v1 ships local-only")
NODES_GPU = {"probed": False,
             "reason": "v1 is local-only — GPU/VRAM probes are v2 "
                       "(owner-gated, SPEC-35 §5.2)"}
_cpu_sample = None      # last GetSystemTimes FILETIMEs (Windows) / (None)


def nodes_fixture_path() -> Path:
    """The inventory fixture path (env NUMBAT_NODES_FIXTURE, else the default)."""
    return Path(os.environ.get("NUMBAT_NODES_FIXTURE") or NODES_FIXTURE_DEFAULT)


def _filetime(ft) -> int:
    """A Windows FILETIME (100ns ticks since 1601) as one int."""
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def _cpu_load_pct():
    """(load_pct, note) — % CPU busy since the PREVIOUS call, or (None, why).

    Windows: GetSystemTimes deltas (kernel time includes idle, so busy =
    (kernel - idle) + user). First call has no previous sample, so it answers
    honestly (None, "sampling...") instead of a made-up 0%. Elsewhere:
    os.getloadavg() over the core count, clamped to 100%. Never raises.
    """
    global _cpu_sample
    try:
        if sys.platform == "win32":
            import ctypes
            import ctypes.wintypes
            k32 = ctypes.windll.kernel32
            idle, kernel, user = (ctypes.wintypes.FILETIME() for _ in range(3))
            if not k32.GetSystemTimes(
                    ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return None, "cpu load unavailable: GetSystemTimes failed"
            sample = (_filetime(idle), _filetime(kernel), _filetime(user))
            if _cpu_sample is None:
                _cpu_sample = sample
                return None, "sampling — % busy needs two polls"
            di = sample[0] - _cpu_sample[0]
            dk = sample[1] - _cpu_sample[1]
            du = sample[2] - _cpu_sample[2]
            _cpu_sample = sample
            total = di + dk + du
            if total <= 0:
                return None, "sampling — no elapsed system time yet"
            busy = (dk - di) + du
            return round(max(0.0, min(100.0, 100.0 * busy / float(total))), 1), ""
        count = max(1, os.cpu_count() or 1)
        load1 = os.getloadavg()[0]
        return round(max(0.0, min(100.0, 100.0 * load1 / count)), 1), ""
    except Exception as e:  # noqa: BLE001 — telemetry fails open, never up
        return None, "cpu load unavailable: %s: %s" % (type(e).__name__, e)


def _ram_telemetry():
    """(ram_dict_or_None, note) — total/used/free bytes + used_pct.

    Windows: ctypes GlobalMemoryStatusEx (the spec's named mechanism). Else
    /proc/meminfo MemTotal/MemAvailable. Never raises.
    """
    try:
        if sys.platform == "win32":
            import ctypes

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return None, "ram unavailable: GlobalMemoryStatusEx failed"
            total = int(stat.ullTotalPhys)
            free = int(stat.ullAvailPhys)
        else:
            mem = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for ln in fh:
                    parts = ln.split(":")
                    if len(parts) == 2 and parts[0].strip() in ("MemTotal", "MemAvailable"):
                        mem[parts[0].strip()] = int(parts[1].strip().split()[0]) * 1024
            total = mem.get("MemTotal", 0)
            free = mem.get("MemAvailable", 0)
        if total <= 0:
            return None, "ram unavailable: the OS reported no total"
        used = max(0, total - free)
        return {"total_bytes": total, "used_bytes": used, "free_bytes": free,
                "used_pct": round(100.0 * used / float(total), 1)}, ""
    except Exception as e:  # noqa: BLE001
        return None, "ram unavailable: %s: %s" % (type(e).__name__, e)


def _disk_telemetry():
    """Disk free for the drives the seam actually lives on — never raises.

    Probes the repo drive and the home drive (deduped), skipping any the OS
    refuses; an empty list means nothing could be probed — the view renders
    the honest dash, never a zero.
    """
    drives = []
    for p in (Path(__file__).resolve().anchor, Path.home().anchor):
        if p and p not in drives:
            drives.append(p)
    disks = []
    for d in drives:
        try:
            du = shutil.disk_usage(d)
        except OSError:
            continue
        total = int(du.total)
        if total <= 0:
            continue
        disks.append({"path": d, "total_bytes": total,
                      "free_bytes": int(du.free),
                      "free_pct": round(100.0 * du.free / float(total), 1)})
    return disks


def local_telemetry():
    """One live local telemetry gather — the DEFAULT of the injectable probe.

    Each part fails open independently (None/[] + a note), so a broken
    mechanism degrades one field, never the feed. Injectable: tests pass a
    replacement so they never touch real hardware.
    """
    load_pct, load_note = _cpu_load_pct()
    ram, ram_note = _ram_telemetry()
    notes = [n for n in (load_note, ram_note) if n]
    return {"cpu": {"count": os.cpu_count() or 0, "load_pct": load_pct,
                    "load_note": load_note},
            "ram": ram,
            "disks": _disk_telemetry(),
            "gpu": dict(NODES_GPU),
            "notes": notes}


def _load_nodes_fixture(path):
    """(decl_dict_or_None, exists, note) — tolerant by law, never raises.

    A missing file is an empty inventory, not an error; a corrupt one degrades
    with a note so the local row still carries live telemetry.
    """
    if not path.exists():
        return None, False, "no inventory fixture — remote hosts unknown"
    try:
        decl = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, True, "fixture unreadable: %s: %s" % (type(e).__name__, e)
    if not isinstance(decl, dict) or not isinstance(decl.get("hosts"), list):
        return None, True, "fixture has no hosts list — inventory ignored"
    return decl, True, ""


def _norm_host(name):
    """Lower-cased host name for the loose local-host match ('ROG' == 'rog')."""
    return str(name or "").strip().lower()


def nodes_report(fixture_path=None, telemetry=None, hostname=None):
    """The /nodes feed — READ-ONLY, never raises (the endpoint never 500s).

    local  : THIS machine's live telemetry (injectable `telemetry`, default
             local_telemetry) merged with the fixture's DECLARED capacity and
             organs for the local host — telemetry is measured, declarations
             are cited, and the two never blur.
    hosts  : every other fixture host as declared-unreachable (v1 ships
             local-only; remote probes are owner-gated, §5.2), with its
             declared capacity/organs and the reason.
    fixture: {path, exists, note} — a missing/corrupt fixture degrades the
             declarations honestly while the live local row keeps flowing.
    source : the one-line provenance sentence.

    `hostname` is injectable so tests can prove the guard: when the fixture's
    local_host does not match the machine the seam runs on, the declarations
    are NOT projected onto the live row (no borrowed identity).
    """
    try:
        return _nodes_report(fixture_path, telemetry, hostname)
    except Exception as e:  # noqa: BLE001 — the nodes feed must never crash the seam
        return {"error": "nodes report failed: %s: %s" % (type(e).__name__, e)}


def _nodes_report(fixture_path, telemetry, hostname):
    path = Path(fixture_path) if fixture_path is not None else nodes_fixture_path()
    decl, exists, note = _load_nodes_fixture(path)

    hosts_decl = []
    if decl:
        for h in decl.get("hosts", []):
            if isinstance(h, dict) and str(h.get("name", "")).strip():
                hosts_decl.append(h)
    local_name_decl = _norm_host(decl.get("local_host")) if decl else ""
    host = _norm_host(hostname if hostname is not None else socket.gethostname())

    # Local row: live telemetry, and the fixture's declarations ONLY when this
    # really is the machine the fixture names — declarations never travel.
    capacity = None
    organs = []
    local_note = note
    local_decl = None
    for h in hosts_decl:
        if _norm_host(h.get("name")) == local_name_decl:
            local_decl = h
            break
    if local_decl is not None and host.startswith(local_name_decl):
        capacity = local_decl.get("capacity")
        organs = [o for o in local_decl.get("organs", []) if isinstance(o, dict)]
    elif local_decl is not None:
        local_note = ("fixture names local host %r but this machine is %r — "
                      "its declarations are not projected"
                      % (local_name_decl, host))

    if telemetry is None:
        telemetry = local_telemetry
    try:
        tel = telemetry()
    except Exception as e:  # noqa: BLE001 — telemetry fails open
        tel, note2 = {}, "telemetry gather failed: %s: %s" % (type(e).__name__, e)
        local_note = "%s%s" % (local_note, ("; " if local_note else "") + note2)
    tel = tel if isinstance(tel, dict) else {}

    local = {
        "name": local_decl.get("name") if local_decl is not None else (hostname if hostname else socket.gethostname()),
        "reach": "live",
        "capacity": capacity,
        "organs": organs,
        "cpu": tel.get("cpu"),
        "ram": tel.get("ram"),
        "disks": tel.get("disks") if isinstance(tel.get("disks"), list) else [],
        "gpu": tel.get("gpu") if isinstance(tel.get("gpu"), dict) else dict(NODES_GPU),
        "notes": tel.get("notes") if isinstance(tel.get("notes"), list) else [],
    }

    hosts = []
    for h in hosts_decl:
        name = _norm_host(h.get("name"))
        if local_decl is not None and name == _norm_host(local_decl.get("name")):
            continue                     # the local row above, already merged
        hosts.append({
            "name": str(h.get("name")).strip(),
            "reach": "unreachable",
            "reason": str(h.get("unreachable_reason") or NODES_UNREACHABLE_REASON),
            "capacity": h.get("capacity"),
            "organs": [o for o in h.get("organs", []) if isinstance(o, dict)],
        })

    if local_note:
        local["notes"] = list(local["notes"]) + [local_note]
    return {
        "local": local,
        "hosts": hosts,
        "fixture": {"path": str(path), "exists": exists, "note": note},
        "source": "live local telemetry: stdlib ctypes/os/shutil · declared "
                  "inventory: %s (SPEC-36 §3.1 §3.4, projected not re-declared)"
                  % path.name,
    }


# ----------------------------------------------------------------- telegram
# SPEC-35 §3.5 (M5) + SPEC-37 §3.2 — the TELEGRAM feed. The daemon
# (numbat-telegramd) owns Telegram; its tg-ledger.jsonl is the binding/audit
# plane: one self-hashed JSON line per record (ledger.c law), kinds verified
# from the daemon's own writers (tgdaemon.c): chat-bind / chat-unbind /
# esc-open / esc-response / esc-resolved / notify-sent / proposal-in /
# digest-sent / refused. Command TEXT never appears here — only command_hash
# + hash8 (SPEC-37 §3.2); free text is hash-only (proposal-in).
#
# The LIVE ledger lives on Lappy with the daemon, NOT on Rog, so the endpoint
# reads a path (env NUMBAT_TG_LEDGER, or ?path= which wins) and ships a
# committed FIXTURE (tests/telegram_fixture.jsonl) as the offline default —
# the /nodes v1 shape exactly: a frozen snapshot, honestly labeled as
# fixture-vs-ledger, never presented as live. READ-ONLY, stdlib-only, never
# 500s. Expiry math is done SERVER-side (`expired` + `expires_in_s` against
# `now`, injectable for determinism) so the view computes no time of its own
# (BIBLE 12: Godot is not the source of truth).

TG_LEDGER_DEFAULT = Path(__file__).resolve().parent / "tests" / "telegram_fixture.jsonl"
TG_TAIL_MAX = 50            # responses/timeline kept to the last 50 records
TG_KINDS = ("chat-bind", "chat-unbind", "esc-open", "esc-response",
            "esc-resolved", "notify-sent", "proposal-in", "digest-sent",
            "refused")
# VISION-8 §3C's message taxonomy — every timeline line is tagged in WORDS
# (the view renders tag + colour, never colour alone, BIBLE 17).
TG_TAGS = {"esc-open": "APPROVAL REQUEST",       # the ask with its hash8
           "esc-response": "HUMAN COMMAND",      # the tap / typed act (incl. rejections)
           "notify-sent": "AGENT MESSAGE",       # the reply leg
           "digest-sent": "AGENT MESSAGE",
           "proposal-in": "HUMAN COMMAND",       # owner free text — never executed
           "esc-resolved": "SYSTEM EVENT",
           "refused": "SYSTEM EVENT",
           "chat-bind": "SYSTEM EVENT",
           "chat-unbind": "SYSTEM EVENT"}
TG_FIXTURE_NOTE = ("fixture snapshot — the live tg-ledger.jsonl lives on "
                   "Lappy with numbat-telegramd (SPEC-37); point "
                   "NUMBAT_TG_LEDGER at a synced copy for live")


def tg_ledger_path() -> Path:
    """The tg-ledger path (env NUMBAT_TG_LEDGER, else the committed fixture)."""
    return Path(os.environ.get("NUMBAT_TG_LEDGER") or TG_LEDGER_DEFAULT)


def _load_tg_records(path):
    """(records, skipped, exists, note) — tolerant by law, never raises.

    Blank and corrupt lines are skipped; non-dict records and unknown kinds
    are COUNTED, not projected (the daemon may add kinds forward — the screen
    stays honest about what it did not understand via records_skipped).
    """
    if not path.exists():
        return [], 0, False, "no telegram ledger yet"
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return [], 0, True, "telegram ledger unreadable: %s" % e
    records = []
    skipped = 0
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rec = json.loads(ln)
        except ValueError:
            skipped += 1
            continue
        if isinstance(rec, dict) and rec.get("kind") in TG_KINDS:
            records.append(rec)
        else:
            skipped += 1
    return records, skipped, True, ""


def _tg_int(rec, key):
    """An int field as int, or None (typed tolerance — never a guess)."""
    v = rec.get(key)
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _tg_str(rec, key):
    """A str field as str, or None."""
    v = rec.get(key)
    return str(v) if isinstance(v, str) and v else None


def telegram_report(path=None, now=None):
    """The /telegram feed — READ-ONLY, never raises (the endpoint never 500s).

    binding   : the CURRENT console binding — {chat_id, owner_user_id,
                bound_at, bound_by, state:"bound"}, or {state:"none"}/
                {state:"unbound", ...} after a chat-unbind. Ledger is truth:
                replayed from the bind/unbind records, never ambient state
                (SPEC-37 §3.2).
    chats     : one row per chat ever bound: {chat_id, owner_user_id,
                bound_at, bound_by, state} — bound | unbound.
    open      : escalations whose esc_id has NO esc-resolved yet, each
                {esc_id, chat_id, hash8, tier, opened_ts, expires_at,
                expired, expires_in_s} — a rejection (esc-response
                rejected-*) does NOT close one; only esc-resolved does.
                `expired` is honest wall-clock math against `now`, not a
                guess: an expired-but-unresolved escalation really can sit
                in the file between the daemon's sweeps.
    responses : the last TG_TAIL_MAX esc-response records in ledger order:
                {ts, esc_id, how, nonce_spent, decision} — decision is the
                escalation's LAST esc-resolved verdict (approved|denied|
                expired) or None while unresolved (rejections never resolve
                one; the view renders the word, never colour alone).
    refusals  : {count, last_reason, last_ts} over `refused` records.
    proposals : {count, last:{proposal_id, chat_id, text_hash, ts}} — the
                text itself is NEVER ledgered, only its hash (SPEC-37 §3.2).
    timeline  : the last TG_TAIL_MAX records of any known kind, ledger
                order, each {ts, kind, tag, ...leg fields} — tag from
                VISION-8 §3C's taxonomy (text; the view adds colour).
    counts    : per-kind record counts; records_seen/records_skipped wrap it.

    `now` is injectable: None -> wall clock (the one live-ticking field,
    like /nodes' telemetry); a frozen value makes the whole payload
    byte-stable across calls.
    """
    try:
        return _tg_report(path, now)
    except Exception as e:  # noqa: BLE001 — the telegram feed must never crash the seam
        return {"error": "telegram report failed: %s: %s" % (type(e).__name__, e)}


def _tg_report(path, now):
    p = Path(path) if path is not None else tg_ledger_path()
    records, skipped, exists, note = _load_tg_records(p)
    if now is None:
        now = time.time()
    now = float(now)

    counts = {k: 0 for k in TG_KINDS}
    for rec in records:
        counts[str(rec.get("kind"))] += 1

    # -- binding: replay the bind/unbind records — the ledger is the truth ---
    chats = {}          # chat_id -> row
    order = []
    for rec in records:
        kind = rec.get("kind")
        cid = _tg_int(rec, "chat_id")
        if kind == "chat-bind" and cid is not None:
            if cid not in chats:
                order.append(cid)
            chats[cid] = {"chat_id": cid,
                          "owner_user_id": _tg_int(rec, "owner_user_id"),
                          "bound_at": _tg_int(rec, "bound_at"),
                          "bound_by": _tg_str(rec, "bound_by"),
                          "state": "bound"}
        elif kind == "chat-unbind" and cid is not None:
            if cid in chats:
                chats[cid]["state"] = "unbound"
            else:
                order.append(cid)
                chats[cid] = {"chat_id": cid, "owner_user_id": None,
                              "bound_at": None, "bound_by": _tg_str(rec, "bound_by"),
                              "state": "unbound"}
    chat_rows = [chats[c] for c in order]
    bound = [c for c in chat_rows if c["state"] == "bound"]
    binding = dict(bound[-1]) if bound else \
        (dict(chat_rows[-1]) if chat_rows else {"state": "none"})

    # -- escalations: open = esc-open with no esc-resolved --------------------
    decisions = {}      # esc_id -> last esc-resolved decision
    for rec in records:
        if rec.get("kind") == "esc-resolved":
            eid = _tg_int(rec, "esc_id")
            if eid is not None:
                decisions[eid] = _tg_str(rec, "decision")
    opened = {}         # esc_id -> esc-open record (last wins, replay law)
    open_order = []
    for rec in records:
        if rec.get("kind") == "esc-open":
            eid = _tg_int(rec, "esc_id")
            if eid is not None:
                if eid not in opened:
                    open_order.append(eid)
                opened[eid] = rec
    open_escalations = []
    for eid in open_order:
        if eid in decisions:
            continue    # a resolved escalation is no longer open
        rec = opened[eid]
        expires = _tg_int(rec, "expires_at")
        expired = expires is not None and now > float(expires)
        open_escalations.append({
            "esc_id": eid,
            "chat_id": _tg_int(rec, "chat_id"),
            "hash8": _tg_str(rec, "hash8") or "",
            "tier": _tg_str(rec, "tier") or "?",
            "opened_ts": _tg_int(rec, "ts"),
            "expires_at": expires,
            "expired": expired,
            "expires_in_s": int(round(float(expires) - now)) if expires is not None else None,
        })
    open_escalations = open_escalations[-TG_TAIL_MAX:]

    # -- responses: the human legs, joined with the escalation's verdict ------
    responses = []
    for rec in records:
        if rec.get("kind") != "esc-response":
            continue
        eid = _tg_int(rec, "esc_id")
        responses.append({
            "ts": _tg_int(rec, "ts"),
            "esc_id": eid,
            "how": _tg_str(rec, "how") or "?",
            "nonce_spent": bool(_tg_str(rec, "nonce_used")),
            "decision": decisions.get(eid),
        })
    responses = responses[-TG_TAIL_MAX:]

    # -- refusals + proposals -------------------------------------------------
    refusals = [r for r in records if r.get("kind") == "refused"]
    refusal_out = {
        "count": len(refusals),
        "last_reason": _tg_str(refusals[-1], "reason") if refusals else None,
        "last_ts": _tg_int(refusals[-1], "ts") if refusals else None,
    }
    proposals = [r for r in records if r.get("kind") == "proposal-in"]
    proposal_out = {"count": len(proposals), "last": None}
    if proposals:
        last = proposals[-1]
        proposal_out["last"] = {"proposal_id": _tg_int(last, "proposal_id"),
                                "chat_id": _tg_int(last, "chat_id"),
                                "text_hash": _tg_str(last, "text_hash"),
                                "ts": _tg_int(last, "ts")}

    # -- timeline: the tagged leg stream (VISION-8 §3C taxonomy) --------------
    timeline = []
    for rec in records[-TG_TAIL_MAX:]:
        kind = str(rec.get("kind"))
        line = {"ts": _tg_int(rec, "ts"), "kind": kind,
                "tag": TG_TAGS.get(kind, "SYSTEM EVENT"),
                "chat_id": _tg_int(rec, "chat_id")}
        if kind in ("esc-open", "esc-response", "esc-resolved", "notify-sent"):
            eid = _tg_int(rec, "esc_id")
            line["esc_id"] = eid
            line["hash8"] = _tg_str(rec, "hash8")
            line["tier"] = _tg_str(rec, "tier")
            line["how"] = _tg_str(rec, "how")
            line["decision"] = _tg_str(rec, "decision") if "decision" in rec else \
                (decisions.get(eid) if kind == "esc-response" else None)
        elif kind == "refused":
            line["reason"] = _tg_str(rec, "reason")
        elif kind == "proposal-in":
            line["proposal_id"] = _tg_int(rec, "proposal_id")
            line["text_hash"] = _tg_str(rec, "text_hash")
        elif kind in ("chat-bind", "chat-unbind"):
            line["bound_by"] = _tg_str(rec, "bound_by")
        timeline.append(line)

    is_fixture = p.resolve() == TG_LEDGER_DEFAULT.resolve()
    return {
        "path": str(p),
        "exists": exists,
        "source": "fixture" if is_fixture else "ledger",
        "note": TG_FIXTURE_NOTE if is_fixture else note,
        "now": round(now, 3),
        "records_seen": len(records),
        "records_skipped": skipped,
        "counts": counts,
        "binding": binding,
        "chats": chat_rows,
        "open": open_escalations,
        "responses": responses,
        "refusals": refusal_out,
        "proposals": proposal_out,
        "timeline": timeline,
    }


# ------------------------------------------------------------------- handler

class SeamHandler(BaseHTTPRequestHandler):
    server_version = "NumbatSeam/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quieter, one line
        sys.stdout.write("[seam] %s\n" % (fmt % args))
        sys.stdout.flush()

    # -- helpers ---------------------------------------------------------

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # -- GET -------------------------------------------------------------

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/events":
            try:
                since = int(parse_qs(u.query).get("since", ["0"])[0])
            except ValueError:
                since = 0
            evs, last, pend = _events_since(since)
            self._json({"events": evs, "last": last, "pending": pend})
        elif u.path == "/state":
            self._json(scene_state())
        elif u.path == "/weaning":
            self._json(weaning_report())
        elif u.path == "/chronicle":
            q = parse_qs(u.query)
            p = (q.get("path", [""])[0] or "").strip()
            path = Path(p) if p else _ledger_path()
            try:
                window_s = float(q.get("window_s", ["0"])[0])
            except ValueError:
                window_s = 0.0
            at_t = None
            if q.get("at_t"):
                try:
                    at_t = float(q["at_t"][0])
                except ValueError:
                    at_t = None
            try:
                self._json(chronicle_report(path, window_s, at_t))
            except Exception as e:  # noqa: BLE001 — the replay never 500s
                self._json({"events": [], "span": None, "reconstructed_at_t": None,
                            "error": "chronicle failed: %s: %s" % (type(e).__name__, e)})
        elif u.path == "/ledger-events":
            q = parse_qs(u.query)
            p = (q.get("path", [""])[0] or "").strip()
            path = Path(p) if p else _ledger_path()
            try:
                limit = int(q.get("limit", ["20"])[0])
            except ValueError:
                limit = 20
            try:
                self._json(ledger_tail(path, limit))
            except Exception as e:  # noqa: BLE001 — the tail never 500s
                self._json({"records": [], "path": str(path), "exists": False,
                            "count": 0,
                            "note": "ledger-events failed: %s: %s"
                                    % (type(e).__name__, e)})
        elif u.path == "/forecast":
            q = parse_qs(u.query)
            p = (q.get("path", [""])[0] or "").strip()
            path = Path(p) if p else None
            controller = (q.get("controller", ["jev_typed"])[0] or "jev_typed").strip()
            try:
                seed = int(q.get("seed", ["0"])[0])
            except ValueError:
                seed = 0
            try:
                tasks = int(q.get("tasks", ["100"])[0])
            except ValueError:
                tasks = 100
            self._json(forecast_report(path, controller, seed, tasks))
        elif u.path == "/nodes":
            q = parse_qs(u.query)
            p = (q.get("fixture", [""])[0] or "").strip()
            try:
                self._json(nodes_report(Path(p) if p else None))
            except Exception as e:  # noqa: BLE001 — the nodes feed never 500s
                self._json({"error": "nodes failed: %s: %s"
                                    % (type(e).__name__, e)})
        elif u.path == "/telegram":
            q = parse_qs(u.query)
            p = (q.get("path", [""])[0] or "").strip()
            now = None
            if q.get("now"):
                try:
                    now = float(q["now"][0])
                except ValueError:
                    now = None        # a bad clock is ignored, not an error
            try:
                self._json(telegram_report(Path(p) if p else None, now))
            except Exception as e:  # noqa: BLE001 — the telegram feed never 500s
                self._json({"error": "telegram failed: %s: %s"
                                    % (type(e).__name__, e)})
        elif u.path == "/health":
            with _lock:
                self._json({"ok": True, "events": len(_events), "pending": _pending is not None,
                            "round": _round})
        else:
            self._json({"error": "not found", "path": u.path}, 404)

    # -- POST ------------------------------------------------------------

    def do_POST(self):
        global _pending, _round
        u = urlparse(self.path)
        body = self._body()
        if u.path == "/objective":
            goal = str(body.get("goal", "")).strip()
            if not goal:
                return self._json({"ok": False, "error": "empty goal"}, 400)
            eid = _emit({"type": "objective", "goal": goal})
            self._json({"ok": True, "event_id": eid})
        elif u.path == "/approval":
            try:
                aid = int(body.get("id"))
            except (TypeError, ValueError):
                return self._json({"ok": False, "error": "id must be an int"}, 400)
            approved = bool(body.get("approved", False))
            with _lock:
                pend = _pending
                if pend is None or pend.get("id") != aid:
                    return self._json(
                        {"ok": False, "error": "no such pending approval", "id": aid}, 409)
                _pending = None
            _emit({"type": "approval", "id": aid, "approved": approved,
                   "command": pend.get("command", ""), "round": pend.get("round")})
            self._json({"ok": True, "id": aid, "approved": approved})
        elif u.path == "/propose":
            command = str(body.get("command", "")).strip()
            if not command:
                return self._json({"ok": False, "error": "empty command"}, 400)
            with _lock:
                _round += 1
                rnd = body.get("round", _round)
            eid = _emit({
                "type": "approval_request",
                "round": rnd,
                "command": command,
                "tier": str(body.get("tier", "R0")),
                "p": body.get("p", 0.0),
            })
            with _lock:
                _pending = {"id": eid, "round": rnd, "command": command,
                            "tier": str(body.get("tier", "R0")),
                            "p": body.get("p", 0.0), "edit": body.get("edit")}
            self._json({"ok": True, "id": eid, "round": rnd, "pending": True})
        elif u.path == "/apply":
            st = scene_state()
            _emit({"type": "applied", "digest": st["digest"], "nodes": st["nodes"]})
            self._json({"ok": True, "digest": st["digest"], "nodes": st["nodes"]})
        elif u.path == "/push":
            ev = body.get("event") if isinstance(body.get("event"), dict) else body
            if not isinstance(ev, dict) or not str(ev.get("type", "")):
                return self._json({"ok": False, "error": "event needs a type"}, 400)
            eid = _emit(ev)
            self._json({"ok": True, "event_id": eid})
        else:
            self._json({"error": "not found", "path": u.path}, 404)


# ---------------------------------------------------------------- demo feed

_DEMO_DECISIONS = [
    ("ALLOW", "demo heartbeat: seam alive", 0.93),
    ("ALLOW", "demo heartbeat: suite green x2", 0.95),
    ("DENY",  "demo heartbeat: tier cap exceeded", 0.41),
]


def demo_feed(stop, enabled=True):
    # Backfill so the ledger tail is never empty, then a slow heartbeat.
    _emit({"type": "decision", "round": 1, "decision": "ALLOW",
           "command": "seed: numbat seam booted", "p": 0.99})
    _emit({"type": "decision", "round": 2, "decision": "ALLOW",
           "command": "seed: demo scene loaded", "p": 0.97})
    if not enabled:
        return
    i = 0
    while not stop.wait(10.0):
        dec, cmd, p = _DEMO_DECISIONS[i % len(_DEMO_DECISIONS)]
        _emit({"type": "decision", "round": 1000 + i, "decision": dec,
               "command": cmd, "p": p, "source": "demo"})
        i += 1


# --------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="Numbat seam server (loopback event bus)")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-feed", action="store_true",
                    help="disable the demo heartbeat (backfill seeds stay)")
    args = ap.parse_args()

    httpd = ThreadingHTTPServer((args.host, args.port), SeamHandler)
    httpd.daemon_threads = True

    stop = threading.Event()
    threading.Thread(target=demo_feed, args=(stop, not args.no_feed), daemon=True).start()

    print("numbat seam on http://%s:%d  (queue last %d events, scene=%s)"
          % (args.host, args.port, QUEUE_MAX, SCENE_PATH))
    print("endpoints: GET /events?since=<n> | GET /state | GET /weaning | "
          "GET /chronicle?path=&window_s=&at_t= | "
          "GET /ledger-events?path=&limit= | "
          "GET /forecast?path=&controller=&seed=&tasks= | "
          "GET /nodes?fixture= | "
          "GET /telegram?path=&now= | "
          "POST /objective | POST /approval | POST /propose | POST /apply | POST /push")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
        print("numbat seam stopped")


if __name__ == "__main__":
    main()
