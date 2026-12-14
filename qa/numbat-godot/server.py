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
                              "span":{t0,t1}, "reconstructed_at_t":{...}}
                              missing file -> {"events":[],"span":null}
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
    """Digest the demo scene file: sha256 + an ASCII node tree parsed from the .tscn."""
    try:
        raw = SCENE_PATH.read_bytes()
    except OSError as e:
        return {"type": "state", "tree": "(scene unreadable: %s)" % e, "digest": "-", "nodes": 0}
    lines = raw.decode("utf-8", "replace").splitlines()
    entries = []
    for ln in lines:
        m = _NODE_RE.match(ln.strip())
        if not m:
            continue
        name, ntype, parent = m.group(1), m.group(2) or "", m.group(3)
        depth = 0 if parent is None else parent.count("/") + 1
        entries.append((depth, name, ntype))
    tree = "\n".join(
        "  " * d + "- %s%s" % (n, " (%s)" % t if t else "")
        for d, n, t in entries
    )
    return {
        "type": "state",
        "tree": tree,
        "digest": hashlib.sha256(raw).hexdigest()[:12],
        "nodes": len(entries),
    }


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

    A missing ledger file is an EMPTY REPLAY, not an error:
    {"events": [], "span": None, "reconstructed_at_t": None}.
    """
    try:
        mod = _load_jev_ledger()
    except Exception as e:  # noqa: BLE001
        return {"events": [], "span": None, "reconstructed_at_t": None,
                "error": "ledger reader unavailable: %s: %s" % (type(e).__name__, e)}
    if not path.exists():
        return {"events": [], "span": None, "reconstructed_at_t": None}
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
    span = None
    if events:
        span = {"t0": events[0]["ts"], "t1": events[-1]["ts"], "count": len(events)}

    chosen = at_t
    if chosen is None and span:
        chosen = span["t1"]
    recon = chronicle_state_at(records, float(chosen)) if chosen is not None else None

    return {"events": events, "span": span, "reconstructed_at_t": recon,
            "path": str(path)}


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
