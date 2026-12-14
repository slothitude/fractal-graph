#!/usr/bin/env python3
"""Numbat demo gate -- drives the whole seam end-to-end with canned organs.

The real decision organs (d1 models) are a later task; this stub proves the
plumbing: goal in -> canned edit + verdict -> approval_request -> auto-approve
(stub mode) -> headless batch edit x2 -> headless suite green x2 (the 2x law)
-> POST /apply (editor may reload the scene) -> decision events on the ledger.

Usage:
  python gate_stub.py --goal "add a marker box in the world"
"""

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib import request as urlreq

VERDICT = {"p": 0.92, "tier": "R1", "decision": "ALLOW"}


def http(method, url, payload=None, timeout=10):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urlreq.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    with urlreq.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def find_godot(explicit=None):
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return p
        sys.exit("GATE BLOCKED: --godot path not found: %s" % explicit)
    roots = [Path("C:/Users/aaron/Tools/godot"),
             Path(os.path.expanduser("~")) / "AppData/Local/Godot"]
    for root in roots:
        if not root.is_dir():
            continue
        console = sorted(root.glob("*console.exe"))
        if console:
            return console[-1]
        plain = sorted(root.glob("Godot*.exe"))
        if plain:
            return plain[-1]
    return None


def run_godot(godot, project, script, env_extra, timeout=180):
    env = os.environ.copy()
    env.update(env_extra)
    cmd = [str(godot), "--headless", "--path", str(project),
           "--script", "res://%s" % script]
    t0 = time.time()
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout)
    dt = time.time() - t0
    return proc, dt


def step(msg):
    print("\n== %s" % msg)
    sys.stdout.flush()


def main():
    ap = argparse.ArgumentParser(description="Numbat demo gate (canned organs)")
    ap.add_argument("--goal", required=True, help="the objective handed to the harness")
    ap.add_argument("--server", default="http://127.0.0.1:8123")
    ap.add_argument("--godot", default=None, help="path to a Godot console exe")
    ap.add_argument("--project", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--name", default="GateBox", help="node the canned edit adds")
    args = ap.parse_args()

    godot = find_godot(args.godot)
    if godot is None:
        sys.exit("GATE BLOCKED: no Godot exe under Tools/godot or AppData/Local/Godot; "
                 "pass --godot explicitly.")
    print("godot : %s" % godot)
    print("seam  : %s" % args.server)
    print("goal  : %r" % args.goal)

    # 0. server must be up
    step("ping seam")
    try:
        health = http("GET", args.server + "/health")
    except Exception as e:
        sys.exit("GATE BLOCKED: seam server not reachable (%s) -- run: python server.py" % e)
    print("health: %s" % health)

    # 1. next ledger round
    feed = http("GET", args.server + "/events?since=0")
    rounds = [int(e.get("round", 0)) for e in feed.get("events", [])
              if e.get("type") in ("decision", "approval_request")]
    rnd = (max(rounds) + 1) if rounds else 1

    # 2. objective
    step("POST /objective (round %d)" % rnd)
    http("POST", args.server + "/objective", {"type": "objective", "goal": args.goal})

    # 3. canned edit + verdict
    pos = [round(random.uniform(-3.0, 3.0), 2), 0.5, round(random.uniform(-3.0, 3.0), 2)]
    edit = {"ops": [{"op": "add_node", "parent": "World", "name": args.name,
                     "type": "Node3D", "position": pos}]}
    command = "add_node %s (Node3D) under World at %s" % (args.name, pos)
    print("edit  : %s" % json.dumps(edit))
    print("claim : %s" % json.dumps(VERDICT))

    # 4. propose -> approval_request event (buttons light up in the dock)
    step("POST /propose -> approval_request")
    prop = http("POST", args.server + "/propose",
                {"round": rnd, "command": command, "tier": VERDICT["tier"],
                 "p": VERDICT["p"], "edit": edit})
    aid = prop["id"]
    print("approval_request id=%d" % aid)

    # 5. stub-mode auto-approval (attention organ is canned here)
    step("POST /approval (stub auto-approve)")
    http("POST", args.server + "/approval", {"id": aid, "approved": True})

    # 6. headless batch edit x2 -- never live mutation from the socket
    edit_file = Path(tempfile.gettempdir()) / ("numbat_edit_%d.json" % int(time.time()))
    edit_file.write_text(json.dumps(edit), encoding="utf-8")
    step("run batch_edit.gd x2 (NUMBAT_EDIT=%s)" % edit_file)
    for i in (1, 2):
        proc, dt = run_godot(godot, args.project, "batch_edit.gd",
                             {"NUMBAT_EDIT": str(edit_file)})
        print("-- batch_edit run %d: exit=%d (%.1fs)" % (i, proc.returncode, dt))
        if proc.stdout.strip():
            print(proc.stdout.strip())
        if proc.returncode != 0:
            if proc.stderr.strip():
                print(proc.stderr.strip(), file=sys.stderr)
            http("POST", args.server + "/push",
                 {"type": "decision", "round": rnd, "decision": "DENY",
                  "command": command, "p": VERDICT["p"], "reason": "batch_edit run %d failed" % i})
            sys.exit("GATE FAIL: batch_edit run %d exited %d" % (i, proc.returncode))

    # 7. verification organ x2 -- the 2x law
    step("run verify_suite.gd x2")
    for i in (1, 2):
        proc, dt = run_godot(godot, args.project, "verify_suite.gd", {})
        ok = proc.returncode == 0 and "SUITE PASS" in proc.stdout
        print("-- verify run %d: exit=%d (%.1fs) %s" % (i, proc.returncode, dt,
                                                       "SUITE PASS" if ok else proc.stdout.strip()))
        if not ok:
            http("POST", args.server + "/push",
                 {"type": "decision", "round": rnd, "decision": "DENY",
                  "command": command, "p": VERDICT["p"], "reason": "suite run %d not green" % i})
            sys.exit("GATE FAIL: verify_suite run %d not green" % i)

    # 8. green -> apply (editor reloads the scene file; never live mutation)
    step("POST /apply")
    applied = http("POST", args.server + "/apply")
    print("applied digest=%s nodes=%s" % (applied.get("digest"), applied.get("nodes")))

    # 9. decision onto the ledger
    step("push decision ALLOW")
    http("POST", args.server + "/push",
         {"type": "decision", "round": rnd, "decision": VERDICT["decision"],
          "command": command, "p": VERDICT["p"], "tier": VERDICT["tier"]})

    # 10. confirm the edit really landed in the scene digest
    step("confirm /state shows %s" % args.name)
    st = http("GET", args.server + "/state")
    if args.name in str(st.get("tree", "")):
        print("state digest=%s -- %s present:\n%s" % (st.get("digest"), args.name, st.get("tree")))
    else:
        http("POST", args.server + "/push",
             {"type": "decision", "round": rnd, "decision": "DENY",
              "command": command, "p": VERDICT["p"], "reason": "node missing from digest"})
        sys.exit("GATE FAIL: %s not visible in /state digest" % args.name)

    tail = http("GET", args.server + "/events?since=0")["events"][-8:]
    step("ledger tail (last %d)" % len(tail))
    for e in tail:
        print("  #%s %-16s %s" % (e.get("id"), e.get("type"), json.dumps(
            {k: v for k, v in e.items() if k not in ("id", "ts", "type", "edit")}))[:200])

    print("\nSEAM GREEN -- goal %r: batch edit applied twice, suite green twice, ledger updated." % args.goal)


if __name__ == "__main__":
    main()
