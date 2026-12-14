"""observe.py — fleet_snapshot: pure-read health rows for the Numbat host.

The watchdog's only input. Reads only: an HTTP GET on each service's
health URL (3s timeout, 2xx counts as up when the body parses as JSON or
mentions "ok"/"status"), a TCP connect fallback on its port (1s), and one
free-disk read for C:. Nothing here writes, kills, or restarts — and all
I/O sits behind the injectable `probe` so tests run fully offline.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import urllib.request

# Path prologue: head-insert this dir (bare fleet imports) and the
# decision-harness dir, then bootstrap the sibling qa/ projects — the
# established convention, so any fleet module is importable in any order.
_FLEET_DIR = os.path.dirname(os.path.abspath(__file__))
_DH_DIR = os.path.join(os.path.dirname(_FLEET_DIR), "decision-harness")
for _p in (_FLEET_DIR, _DH_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bootstrap

bootstrap.paths()  # idempotent; keeps module prologues uniform

__all__ = ["HOST_ROW", "LOW_DISK_BYTES", "default_probe", "fleet_snapshot"]

HOST_ROW = "host"                 # name of the synthetic host row
LOW_DISK_BYTES = 5 * 1024 ** 3    # < 5GB free on C: reads as "low disk"
HTTP_TIMEOUT_S = 3.0
TCP_TIMEOUT_S = 1.0
_BODY_CAP = 65536


def _probe_http(url: str) -> tuple[bool, str]:
    """GET `url`; up = 2xx AND (body parses as JSON or mentions ok/status)."""
    try:
        with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_S) as resp:
            status = int(getattr(resp, "status", 0) or resp.getcode() or 0)
            body = resp.read(_BODY_CAP).decode("utf-8", "replace")
    except Exception as err:
        return False, "http %s: %s" % (url, err)
    if not 200 <= status < 300:
        return False, "http status %s" % status
    low = body.strip().lower()
    try:
        json.loads(low)
    except ValueError:
        if "ok" not in low and "status" not in low:
            return False, "http %s but body unrecognized" % status
    return True, "http %s ok" % status


def _probe_port(port: int) -> tuple[bool, str]:
    """TCP connect to 127.0.0.1:<port>; open socket == up."""
    try:
        with socket.create_connection(("127.0.0.1", int(port)),
                                      timeout=TCP_TIMEOUT_S):
            return True, "tcp 127.0.0.1:%s open" % port
    except OSError as err:
        return False, "tcp 127.0.0.1:%s: %s" % (port, err)


def default_probe(entry: dict) -> tuple[bool, str]:
    """The only real-I/O function in the package: probe one fleet entry.

    `entry` is {"name", "health_url", "port"} for a service (health URL
    first, TCP port fallback) or {"name": "host", ...} for the host row,
    which is up=True with the C: free-disk detail ("low disk" below 5GB).
    An entry with neither URL nor port is down ("no probe defined") —
    a service we cannot see is a service we cannot trust.
    """
    name = entry.get("name")
    url = entry.get("health_url")
    port = entry.get("port")
    if name == HOST_ROW:
        free = shutil.disk_usage("C:/").free
        if free < LOW_DISK_BYTES:
            return True, "low disk"
        return True, "disk free %.1fGB" % (free / 1024 ** 3)
    if url:
        return _probe_http(url)
    if port:
        return _probe_port(port)
    return False, "no probe defined"


def fleet_snapshot(services: dict, probe=None) -> list:
    """One row per service plus the host row: {"name", "up", "detail"}.

    `services` is {name: {"health_url": url|None, "port": int|None}}.
    `probe(entry) -> (up, detail)` defaults to default_probe; tests inject
    a fake so the snapshot computes with zero I/O.
    """
    probe = probe or default_probe
    rows = []
    for name, spec in (services or {}).items():
        spec = spec or {}
        up, detail = probe({"name": name,
                            "health_url": spec.get("health_url"),
                            "port": spec.get("port")})
        rows.append({"name": name, "up": bool(up), "detail": str(detail)})
    up, detail = probe({"name": HOST_ROW, "health_url": None, "port": None})
    rows.append({"name": HOST_ROW, "up": bool(up), "detail": str(detail)})
    return rows
