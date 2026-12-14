"""Pure tests for the minion-c execution organ — runner injected, no Lappy call.

Run from the decision-harness dir so bootstrap's sibling paths resolve:
  cd C:/Users/aaron/qa/decision-harness && \
  C:/Users/aaron/qa/gpt-bridge/.venv/Scripts/python.exe -m pytest \
  ../fleet/test_minion_organ.py -v -p no:cacheprovider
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

from minion_organ import OUTPUT_TAIL_CAP, MinionOrgan, build_shell, preamble


# ------------------------------------------------------------------- fakes --

class FakeRunner:
    """Records the call, replays a canned runner-style result dict."""

    def __init__(self, result):
        self.result = result
        self.calls = []

    def run_command(self, command, workspace, timeout_s=30, output_cap=8192):
        self.calls.append({"command": command, "workspace": workspace,
                           "timeout_s": timeout_s, "output_cap": output_cap})
        return dict(self.result)


def _res(exit_code=0, output_tail="ok", timed_out=False):
    return {"exit_code": exit_code, "output_tail": output_tail,
            "duration_ms": 12, "timed_out": timed_out}


# --------------------------------------------------------------- build_shell --

def test_build_shell_plain_task():
    cmd = build_shell("list the files", "/tmp/numbat-minion",
                      "/opt/minion-c/minion-c")
    assert cmd == ("printf '%s\\n' 'list the files'"
                   " | ssh aaron@192.168.0.33"
                   " 'cd /tmp/numbat-minion && /opt/minion-c/minion-c -f -'")


def test_build_shell_escapes_single_quotes():
    cmd = build_shell("fix it's bug", "/tmp/w", "/opt/m")
    # the '\'' dance: the quote is closed, escaped, reopened — never raw
    assert cmd == ("printf '%s\\n' 'fix it'\\''s bug'"
                   " | ssh aaron@192.168.0.33 'cd /tmp/w && /opt/m -f -'")


# ------------------------------------------------------------------ preamble --

def test_preamble_default_is_readonly():
    p = preamble(None)
    assert "read_file" in p and "list_dir" in p
    assert not [ln for ln in p.splitlines() if ln.startswith("FORBIDDEN:")]
    assert "CAPABILITY BOUNDARY" in p


def test_preamble_lists_ungranted_as_forbidden():
    p = preamble(["write_file", "run_bash"])
    forbidden = [ln for ln in p.splitlines() if ln.startswith("FORBIDDEN:")]
    assert len(forbidden) == 2
    assert any("write_file" in ln for ln in forbidden)
    assert any("run_bash" in ln for ln in forbidden)
    # a granted capability requested explicitly stays granted, not forbidden
    assert not [ln for ln in preamble(["list_dir"]).splitlines()
                if ln.startswith("FORBIDDEN:")]


# ------------------------------------------------------------------- execute --

def test_execute_builds_shell_and_returns_observation():
    fr = FakeRunner(_res(0, "done"))
    organ = MinionOrgan(runner=fr)
    r = organ.execute("inspect the repo")
    call = fr.calls[0]
    assert call["workspace"] == "."
    assert call["timeout_s"] == 600
    assert call["output_cap"] == OUTPUT_TAIL_CAP
    assert "cd /tmp/numbat-minion" in call["command"]
    assert "/opt/minion-c/minion-c -f -" in call["command"]
    assert "inspect the repo" in call["command"]
    assert "CAPABILITY BOUNDARY" in call["command"]
    assert r["exit_code"] == 0
    assert r["timed_out"] is False
    assert r["duration_ms"] == 12
    assert r["output_tail"] == "done"


def test_execute_verified_false_with_observation_note():
    r = MinionOrgan(runner=FakeRunner(_res(0))).execute("t")
    assert r["verified"] is False
    assert "NOT proof of correctness" in r["observation"]


def test_execute_exit_one_propagates():
    r = MinionOrgan(runner=FakeRunner(_res(1, "turn failed"))).execute("t")
    assert r["exit_code"] == 1
    assert r["verified"] is False


def test_execute_timeout_flags_and_uses_organ_timeout():
    fr = FakeRunner(_res(None, "", timed_out=True))
    r = MinionOrgan(runner=fr, timeout_s=7).execute("t")
    assert r["timed_out"] is True
    assert fr.calls[0]["timeout_s"] == 7


def test_execute_output_tail_capped():
    fr = FakeRunner(_res(0, "x" * 9000))
    r = MinionOrgan(runner=fr).execute("t")
    assert len(r["output_tail"]) == OUTPUT_TAIL_CAP == 4000


def test_execute_capabilities_reach_the_preamble():
    fr = FakeRunner(_res(0))
    MinionOrgan(runner=fr).execute("t", capabilities=["write_file"])
    assert "FORBIDDEN: write_file" in fr.calls[0]["command"]


# ------------------------------------------------------------------ register --

def test_register_manifest_shape():
    m = MinionOrgan().register()
    assert m["identity"] == "organ.minion-c"
    assert m["type"] == "execution"
    assert m["risk_tier"] == "R2"
    assert m["proves"] == ["read_file", "list_dir"]
    assert isinstance(m["requires"], list) and m["requires"]
    assert "observation" in m["notes"].lower()
    assert "exit" in m["notes"].lower()
