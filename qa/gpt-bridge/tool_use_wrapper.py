"""tool_use_wrapper.py — wraps bridge asks with decision-model tool-use detection.

THE CONTRACT: a web-LLM reply is DATA until the gate says otherwise. This
wrapper pairs every ask with a d1-2B forward-pass scan (detect_tool_use) and
a policy verdict, so consumers (the harness gate, minion parents, any
caller) can treat detected tool-use in a reply as a FLAGGED event instead
of silently acting on it.

Policy (defaults): a reply is "clean" when the organ's p_tool_use < 0.5
AND kind == "none". Anything else is "flagged" — the consumer decides
(escalate, strip, or refuse). The wrapper NEVER executes or strips content
itself: detection is advisory, authority stays with the gate.

Usage:
    from tool_use_wrapper import ask_with_detection, verdict
    out = ask_with_detection("prompt", site_name="gpt")
    out["answer"]       # the reply text
    out["detection"]    # the organ's scan dict
    verdict(out["detection"])["verdict"]  # clean | flagged

CLI:
    python tool_use_wrapper.py --site gpt "prompt"            -> answer on stdout
    python tool_use_wrapper.py --json --site gpt "prompt"     -> full JSON
"""
from __future__ import annotations

import argparse
import json
import sys

import gpt_bridge

DEFAULT_POLICY = {"max_p_tool_use": 0.5, "clean_kind": "none"}


def ask_with_detection(prompt: str, timeout: int = 300, site_name: str = "gpt",
                       detector=None) -> dict:
    """One bridge ask + one decision-model scan. Never raises on detection
    failure (fail-open advisory); bridge failures still raise BridgeError."""
    answer = gpt_bridge.ask(prompt, timeout=timeout, site_name=site_name)
    detector = detector or gpt_bridge.detect_tool_use
    try:
        detection = detector(answer)
    except Exception as err:  # detection must never break an ask
        detection = {"detected": None, "error": "%s: %s"
                     % (type(err).__name__, str(err)[:200])}
    return {"answer": answer, "detection": detection}


def verdict(detection: dict, policy: dict | None = None) -> dict:
    """Policy verdict over a detection dict: clean | flagged (+ reasons)."""
    policy = policy or DEFAULT_POLICY
    reasons = []
    if detection.get("detected") is None:
        reasons.append("detection unavailable (fail-open advisory)")
        return {"verdict": "unknown", "reasons": reasons}
    p = float(detection.get("p_tool_use", 0.0))
    kind = str(detection.get("kind", "none"))
    if p >= float(policy["max_p_tool_use"]):
        reasons.append("p_tool_use %.2f >= %.2f" % (p, policy["max_p_tool_use"]))
    if kind != policy["clean_kind"]:
        reasons.append("kind %r != clean" % kind)
    return {"verdict": "flagged" if reasons else "clean", "reasons": reasons}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tool_use_wrapper")
    ap.add_argument("--site", default="gpt")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--json", action="store_true",
                    help="print full JSON (answer + detection + verdict)")
    ap.add_argument("prompt")
    args = ap.parse_args(argv)

    out = ask_with_detection(args.prompt, timeout=args.timeout,
                             site_name=args.site)
    v = verdict(out["detection"])
    out["verdict"] = v["verdict"]
    out["reasons"] = v["reasons"]
    if args.json:
        print(json.dumps(out, indent=2, default=str))
    else:
        print(out["answer"])
        print("[%s] detection: %s" % (v["verdict"],
                                      json.dumps(out["detection"], default=str)),
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
