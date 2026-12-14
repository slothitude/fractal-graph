"""Execution runner: run a shell command in a workspace, kill the tree on timeout."""
from __future__ import annotations

import os
import subprocess
import time


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Force-kill the process and (on win32) its whole tree.

    A shell child holds no browser cookie state, so a hard kill is correct
    here — the graceful-close law scopes to bridge Chrome windows only.
    """
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True
        )
    else:
        proc.kill()


def run_command(
    command: str,
    workspace: str,
    timeout_s: float = 30,
    output_cap: int = 8192,
) -> dict:
    """Run `command` with shell=True in `workspace`; return result dict.

    Returns {"exit_code": int|None, "output_tail": str, "duration_ms": int,
    "timed_out": bool}. stdout is concatenated ahead of stderr, decoded with
    errors="replace"; output_tail keeps only the last output_cap characters.
    """
    start = time.perf_counter()
    proc = subprocess.Popen(
        command,
        shell=True,
        cwd=workspace,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    timed_out = False
    exit_code = None
    stdout: str | None = ""
    stderr: str | None = ""
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
        exit_code = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass  # keep whatever partial output we hold (rare post-taskkill)
    duration_ms = int(round((time.perf_counter() - start) * 1000))
    combined = (stdout or "") + (stderr or "")
    output_tail = combined[-output_cap:] if output_cap > 0 else ""
    return {
        "exit_code": exit_code,
        "output_tail": output_tail,
        "duration_ms": duration_ms,
        "timed_out": timed_out,
    }
