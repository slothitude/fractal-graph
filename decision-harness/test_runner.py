"""Runner tests — real trivial commands, Windows-safe, no browser."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from runner import run_command

_PY = f'"{sys.executable}"'


def test_echo_hello(tmp_path):
    r = run_command("echo hello", workspace=str(tmp_path))
    assert r["exit_code"] == 0
    assert "hello" in r["output_tail"]
    assert r["timed_out"] is False
    assert isinstance(r["duration_ms"], int)


def test_nonzero_exit_code(tmp_path):
    r = run_command(f'{_PY} -c "import sys; sys.exit(3)"', workspace=str(tmp_path))
    assert r["exit_code"] == 3
    assert r["timed_out"] is False


def test_timeout_kills_tree(tmp_path):
    r = run_command("ping -n 5 127.0.0.1", workspace=str(tmp_path), timeout_s=1)
    assert r["timed_out"] is True
    assert r["exit_code"] is None
    assert r["duration_ms"] < 3000  # ~1s kill; a failed taskkill would take ~6s


def test_output_tail_capped(tmp_path):
    cmd = f"{_PY} -c \"print('HEADMARK'); print('x'*20000)\""
    r = run_command(cmd, workspace=str(tmp_path))
    assert r["exit_code"] == 0
    assert len(r["output_tail"]) == 8192
    assert "HEADMARK" not in r["output_tail"]  # LAST-N semantics: head is cut
