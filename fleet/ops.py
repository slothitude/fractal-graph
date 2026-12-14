"""ops.py — the fleet REGISTERED OPERATIONS registry (deny-by-default).

Only the ops declared below exist; anything else is unexecutable by
construction (`get_op` refuses). Restarts are TWO-STEP declarations:
`kill_port` names the port whose LISTENING PID dies, killed by PRECISE
PID (netstat -ano -> taskkill /F /PID <pid>) — never by image name,
because d1 and green-chicken are the SAME llama-server.exe and an /IM
kill takes down both siblings. `start_cmd` is the detached start
launched after the kill. No delete/format/disk ops are declared — the
registry's ceiling is service restart + temp-dir cleanup, and every
declared string stays denylist-clean (test-enforced). Each op carries
a `tier` and a `verify` definition (health URL + deadline) the
watchdog must satisfy before calling an execution a heal; ops with
`verify: None` are judged by a clean runner exit instead.

Tiers are the SPEC-36 §3.2 vocabulary: R1 = mutation on the declaring
host (all three ops — the Rog-local restarts were re-tiered from the old
R2 label to R1, same class as the temp cleanup; the direction is
tightening, since R2 now means cross-machine effect and never auto-runs).
"""
from __future__ import annotations

import os
import subprocess
import sys

# Path prologue (see observe.py): bare fleet imports + sibling qa/ projects.
_FLEET_DIR = os.path.dirname(os.path.abspath(__file__))
_DH_DIR = os.path.join(os.path.dirname(_FLEET_DIR), "decision-harness")
for _p in (_FLEET_DIR, _DH_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bootstrap

bootstrap.paths()  # idempotent; keeps module prologues uniform

__all__ = ["OPS", "get_op", "find_pid_by_port"]

OPS = {
    "restart_d1_rog": {
        "tier": "R1",   # Rog-local restart (was R2 pre-SPEC-36 §3.2 migration)
        "kill_port": 8081,
        "start_cmd": 'start "" /B C:/Users/aaron/llama-cpp/llama-server.exe '
                     '--model C:/Users/aaron/Downloads/d1-2B-Q4_K_M.gguf '
                     '--port 8081 --host 0.0.0.0 -c 4096 -ngl 0 --no-webui',
        "verify": {"health_url": "http://127.0.0.1:8081/health",
                   "within_s": 90},
    },
    "restart_green_chicken_rog": {
        "tier": "R1",   # Rog-local restart (was R2 pre-SPEC-36 §3.2 migration)
        "kill_port": 8082,
        "start_cmd": 'start "" /B C:/Users/aaron/llama-cpp/llama-server.exe '
                     '--model "C:/Users/aaron/.lmstudio/models/'
                     'lmstudio-community/green-chicken/'
                     'coder-ofl-q4km.gguf" '
                     '--port 8082 --host 0.0.0.0 -c 4096 -ngl 0 --no-webui',
        "verify": {"health_url": "http://127.0.0.1:8082/health",
                   "within_s": 90},
    },
    "cleanup_tmp_gym": {
        "tier": "R1",
        "cmd": 'python -c "import shutil,glob; '
               "[shutil.rmtree(p, ignore_errors=True) for p in "
               "glob.glob(r'C:/Users/aaron/AppData/Local/Temp/gym_typed*')]\"",
        "verify": None,
    },
}

NETSTAT_TIMEOUT_S = 15.0


def find_pid_by_port(port: int, output: str | None = None) -> int | None:
    """The PID LISTENING on local port `port` per `netstat -ano`, or None.

    Scans LISTENING lines whose LOCAL address ends with ":<port>" (the
    colon anchors the match, so :8081 never matches :18081) and returns
    that line's PID column — the precise-PID kill target. First LISTENING
    hit wins; non-LISTENING rows (ESTABLISHED etc.) never match. `output`
    injects pre-captured netstat text (tests); None runs the real netstat.
    No listener or a netstat failure answers None (fail closed).
    """
    if output is None:
        try:
            proc = subprocess.run(["netstat", "-ano"], capture_output=True,
                                  text=True, timeout=NETSTAT_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            return None
        output = proc.stdout or ""
    suffix = ":%d" % int(port)
    for line in output.splitlines():
        parts = line.split()
        if (len(parts) >= 5 and parts[0].upper() == "TCP"
                and parts[3].upper() == "LISTENING"
                and parts[1].lower().endswith(suffix)):
            try:
                return int(parts[-1])
            except ValueError:
                continue
    return None


def get_op(name: str) -> dict:
    """The registered op dict for `name`; ValueError when not registered.

    Deny-by-default: the registry IS the allowlist — an unknown op name is
    a refusal, never a lookup miss that falls through to something else.
    """
    try:
        return OPS[name]
    except KeyError:
        raise ValueError("op not registered: %r" % (name,)) from None
