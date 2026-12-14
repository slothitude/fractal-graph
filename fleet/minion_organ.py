"""minion_organ.py — the Numbat OS execution organ wrapping minion-c.

minion-c (Lappy /opt/minion-c/minion-c) is a C coding agent with a headless
mode: the task arrives on stdin (`printf '%s\\n' '<task>' | ./minion-c -f -`),
it exits 0 (turn completed) / 1 (turn failed) / 2 (bad input), prints its
output on stdout, and persists its session. Its own README draws the line
this organ enforces: exit status and stdout are OBSERVATIONS, never proof
that a requested change is correct. So `execute` always answers
"verified": False and carries the observation note — checking the work is
the gate's job, not the organ's.

Bounded by construction: one task, one process, a hard timeout, and a
CAPABILITY BOUNDARY preamble pasted ahead of the task text — read-only by
default, anything requested beyond the grant is stated FORBIDDEN in plain
text the agent cannot miss. The runner is injectable so tests never touch
Lappy.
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

bootstrap.paths()  # idempotent; precedes the decision-harness bare imports

import runner as _default_runner  # noqa: E402

__all__ = ["MinionOrgan", "build_shell", "preamble", "DEFAULT_HOST_CMD",
           "DEFAULT_BINARY", "DEFAULT_WORKSPACE", "OUTPUT_TAIL_CAP",
           "OBSERVATION_NOTE", "GRANTED_CAPABILITIES"]

DEFAULT_HOST_CMD = "ssh aaron@192.168.0.33"
DEFAULT_BINARY = "/opt/minion-c/minion-c"
DEFAULT_WORKSPACE = "/tmp/numbat-minion"
DEFAULT_TIMEOUT_S = 600
OUTPUT_TAIL_CAP = 4000
OBSERVATION_NOTE = ("NOT proof of correctness — verify independently")

# The read-only grant: exactly what the agent MAY do by default.
GRANTED_CAPABILITIES = ("read_file", "list_dir")


def _sq(text: str) -> str:
    """POSIX single-quote wrap, using the '\\'' dance for embedded quotes."""
    return "'" + str(text).replace("'", "'\\''") + "'"


def preamble(capabilities=None) -> str:
    """The CAPABILITY BOUNDARY preamble (pure).

    MAY = exactly the read-only grant; every requested capability beyond
    it gets its own FORBIDDEN line. Nothing requested beyond the grant,
    nothing forbidden is printed — the grant simply stays read-only.
    """
    lines = [
        "CAPABILITY BOUNDARY (binding, enforced by the parent organ):",
        "You MAY: %s — read-only inspection, nothing else."
        % ", ".join(GRANTED_CAPABILITIES),
    ]
    for cap in (capabilities or []):
        if cap not in GRANTED_CAPABILITIES:
            lines.append("FORBIDDEN: %s — not granted for this run; "
                         "do not attempt it." % cap)
    lines.append("Anything not explicitly granted above is out of bounds.")
    return "\n".join(lines)


def build_shell(task: str, workspace: str = DEFAULT_WORKSPACE,
                binary: str = DEFAULT_BINARY,
                host_cmd: str = DEFAULT_HOST_CMD) -> str:
    """The full shell line (pure): task piped into the headless run.

    `printf '%s\\n' '<task>' | <host_cmd> 'cd <workspace> && <binary> -f -'`
    The task text is POSIX single-quote escaped (the '\\'' dance) so agent
    quotes can never break out of the pipe; workspace + binary are trusted
    organ config, not agent data.
    """
    return "printf '%%s\\n' %s | %s 'cd %s && %s -f -'" % (
        _sq(task), host_cmd, workspace, binary)


class MinionOrgan:
    """A registered execution organ: minion-c headless, bounded."""

    identity = "organ.minion-c"
    type = "execution"
    risk_tier = "R2"

    def __init__(self, host_cmd: str = DEFAULT_HOST_CMD,
                 binary: str = DEFAULT_BINARY,
                 workspace: str = DEFAULT_WORKSPACE,
                 timeout_s: float = DEFAULT_TIMEOUT_S,
                 runner=None):
        self.host_cmd = host_cmd
        self.binary = binary
        self.workspace = workspace
        self.timeout_s = timeout_s
        self._runner = _default_runner if runner is None else runner

    def execute(self, task: str, capabilities=None) -> dict:
        """One bounded run: boundary preamble + task -> minion-c headless.

        The result is an OBSERVATION bundle: exit_code and output_tail say
        what the agent DID, never whether the work is right — "verified"
        is False by construction and independent checking is the gate's
        job (minion-c's own README rule).
        """
        text = "%s\n\nTASK:\n%s" % (preamble(capabilities), task)
        command = build_shell(text, self.workspace, self.binary,
                              self.host_cmd)
        run = self._runner.run_command(command, workspace=".",
                                       timeout_s=self.timeout_s,
                                       output_cap=OUTPUT_TAIL_CAP)
        return {
            "exit_code": run.get("exit_code"),
            "output_tail": (run.get("output_tail") or "")[:OUTPUT_TAIL_CAP],
            "duration_ms": run.get("duration_ms"),
            "timed_out": bool(run.get("timed_out")),
            "observation": OBSERVATION_NOTE,
            "verified": False,
        }

    def register(self) -> dict:
        """The registry manifest: what the organ proves it has vs requires."""
        return {
            "identity": self.identity,
            "type": self.type,
            "proves": list(GRANTED_CAPABILITIES),
            "requires": ["ssh reachability to the organ host",
                         "%s present on the host" % self.binary,
                         "writable workspace %s on the host" % self.workspace],
            "risk_tier": self.risk_tier,
            "risk_note": ("bounded-mutation: one task, one process, a hard "
                          "%ss timeout, a read-only capability grant"
                          % int(self.timeout_s)),
            "notes": ("exit codes 0/1/2 and stdout are OBSERVATIONS, not "
                      "proof of correctness; verified stays False — the "
                      "parent/gate must verify the work independently"),
        }
