"""egm.py — the Elephant-Goldfish review organ (Google's EGM pattern).

"Design with an elephant. Review with a goldfish."
Upstream: https://github.com/google/elephant-goldfish-model

The ELEPHANT is the persistent-context side: assembling one compact brief
from the design doc plus its referenced material (build_brief). The
GOLDFISH is the review side: every reviewer ask is a FRESH chat — the
bridge is fresh-by-construction (new chat per ask, zero history), which is
exactly the goldfish law. Reviewers see only the stage instructions, the
brief, and (only if the CALLER passes it explicitly) a prior-findings
block. Nothing else crosses, and no stage ever auto-runs the next one.

FRESHNESS HONESTY: fresh chats are not a purity guarantee — site-side
cross-chat memory (e.g. ChatGPT memory) may exist and is not detectable
from here. Every report carries the fixed DISCLOSURE line rather than
faking purity (EGM's halt-rather-than-fake-it law).

HUMAN GATE: one stage per invocation; the report ends with a HUMAN GATE
footer — the owner (or harness) resolves/approves before the next stage.

Fail-open in the organ paths (a site erroring is recorded and the stage
continues; ALL sites failing marks the stage unavailable, never raises),
loud on bad usage (missing doc raises FileNotFoundError, unknown stage or
site returns exit 1 from the CLI).
"""
from __future__ import annotations

import argparse
import os
import sys
import time

STAGES = ("zoom_out", "correctness", "completeness")
DEFAULT_SITES = ("gpt", "claude", "deepseek")
MAX_CHARS = 24000

DISCLOSURE = (
    "DISCLOSURE (freshness honesty): each goldfish review chat is fresh by "
    "construction — the bridge opens a NEW chat per ask, so no conversation "
    "history carries over. That is not a purity guarantee: site-side "
    "cross-chat memory (e.g. ChatGPT memory) may exist and is not detectable "
    "from here. We disclose rather than fake purity — EGM's "
    "halt-rather-than-fake-it law."
)

STAGE_INSTRUCTIONS = {
    "zoom_out": "Review from the highest altitude: find UNSTATED ASSUMPTIONS "
                "and BLIND SPOTS in the brief. Do not read or audit code — "
                "reason from the brief alone.",
    "correctness": "Check the brief's claims against the referenced material "
                   "it contains: find CONTRADICTIONS between what the "
                   "document says and what the referenced files actually "
                   "support.",
    "completeness": "Find UNSTATED REQUIREMENTS and UNANSWERED QUESTIONS: "
                    "what must be true, decided, or specified that the brief "
                    "never addresses?",
}

OUTPUT_LAW = ("Output findings as a numbered list, each tagged with severity "
              "(blocker/major/minor). End with a one-line verdict.")

GATE_FOOTER = "HUMAN GATE: resolve or approve before running the next stage."


# --- the ELEPHANT: brief assembly (the only stateful, on-disk side) ---

def build_brief(doc_path, context_paths=(), max_chars=MAX_CHARS):
    """ELEPHANT: one compact brief — the doc first, then each context file
    under a clear header, hard-truncated to max_chars with a [truncated]
    marker. Missing doc -> FileNotFoundError (loud). Missing CONTEXT file
    -> skipped with a note in the brief (fail-open there)."""
    doc_path = str(doc_path)
    with open(doc_path, "r", encoding="utf-8", errors="replace") as f:
        doc_text = f.read()
    parts = ["[DOCUMENT] %s\n%s" % (doc_path, doc_text)]
    for i, path in enumerate(context_paths):
        path = str(path)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            parts.append("[CONTEXT SKIPPED] %s (not found — continuing)" % path)
            continue
        parts.append("[CONTEXT %d/%d] %s\n%s"
                     % (i + 1, len(context_paths), path, text))
    brief = "\n\n".join(parts)
    if len(brief) > max_chars:
        brief = brief[:max_chars] + "\n[truncated]"
    return brief


# --- the GOLDFISH: fresh reviewers (no history, nothing else in the ask) ---

def build_prompt(brief, stage, prior_findings=None):
    """The goldfish prompt: stage instructions + the brief + NOTHING else.
    The one permitted extra is a prior-findings block the CALLER passed
    explicitly — labeled as input, never implicit memory."""
    lines = [
        "You are a fresh reviewer with no memory of any prior conversation. "
        "You see ONLY the material below.",
        "",
        "REVIEW STAGE: %s" % stage,
        STAGE_INSTRUCTIONS[stage],
        OUTPUT_LAW,
        "",
        "=== BRIEF (the only material you may review) ===",
        brief,
    ]
    if prior_findings:
        lines += [
            "",
            "=== PRIOR STAGE FINDINGS (passed explicitly by the caller; "
            "input, not memory) ===",
            str(prior_findings),
        ]
    return "\n".join(lines)


def review_stage(brief, stage, ask_fn=None, sites=DEFAULT_SITES,
                 prior_findings=None, timeout=300):
    """GOLDFISH: one FRESH ask per site, IN ORDER (sequential — house
    dispatch law). Each ask carries the stage instructions + the brief and
    nothing else. Per-site failure fails OPEN: recorded as
    {"site": ..., "error": ...} and the remaining sites still run; ALL
    sites failing marks the stage unavailable — never raises.

    ask_fn(prompt, timeout, site_name) -> str. Defaults (lazy) to
    gpt_bridge.ask_subprocess so importing this module never opens a
    browser; injectable for tests.
    """
    if stage not in STAGES:
        raise ValueError("unknown stage: %s (choose from %s)"
                         % (stage, ", ".join(STAGES)))
    if ask_fn is None:
        import gpt_bridge  # lazy: keeps module import browser-free
        ask_fn = gpt_bridge.ask_subprocess
    prompt = build_prompt(brief, stage, prior_findings)
    findings, errors = {}, []
    for site in sites:
        try:
            findings[site] = ask_fn(prompt, timeout=timeout, site_name=site)
        except Exception as err:  # fail open: one bad site never kills the stage
            errors.append({"site": site,
                           "error": "%s: %s" % (type(err).__name__,
                                                str(err)[:200])})
    return {
        "stage": stage,
        "sites": list(sites),
        "sites_ok": len(findings),
        "sites_failed": len(errors),
        "findings": findings,   # findings text per site, verbatim
        "errors": errors,       # [{"site", "error"}] per failed site
        "unavailable": not findings,
    }


# --- the report + the HUMAN GATE ---

def write_report(result, brief_chars, out_dir="egm_reports"):
    """Write one stage report (header, per-site findings verbatim, per-site
    errors if any, the DISCLOSURE, the HUMAN GATE footer) and return its
    path: <out_dir>/YYYY-MM-DD_<stage>_report.md."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir,
                        "%s_%s_report.md" % (time.strftime("%Y-%m-%d"),
                                             result["stage"]))
    lines = [
        "# EGM review — %s" % result["stage"],
        "",
        "- date: %s" % time.strftime("%Y-%m-%d"),
        "- sites asked: %s" % ", ".join(result["sites"]),
        "- sites ok: %d / sites failed: %d"
        % (result["sites_ok"], result["sites_failed"]),
        "- brief chars: %d" % brief_chars,
        "",
    ]
    for site in result["sites"]:
        lines.append("## Findings — %s" % site)
        lines.append("")
        lines.append(result["findings"].get(site,
                                            "(no findings — site failed)"))
        lines.append("")
    if result["errors"]:
        lines.append("## Site errors")
        lines.append("")
        for entry in result["errors"]:
            lines.append("- %s: %s" % (entry["site"], entry["error"]))
        lines.append("")
    lines += ["## Disclosure", "", DISCLOSURE, "", "---", "", GATE_FOOTER, ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


def run_stage(doc_path, stage, context_paths=(), prior_findings=None,
              ask_fn=None, sites=DEFAULT_SITES, out_dir="egm_reports",
              timeout=300):
    """ONE stage: elephant (build the brief) -> goldfish (fresh per-site
    asks) -> report. NEVER runs the next stage — the report's HUMAN GATE
    is the decision point; the owner/harness decides. Returns
    {stage, brief_chars, sites_ok, sites_failed, report_path, findings
    (text per site), errors, unavailable}."""
    brief = build_brief(doc_path, context_paths)
    result = review_stage(brief, stage, ask_fn=ask_fn, sites=sites,
                          prior_findings=prior_findings, timeout=timeout)
    result["brief_chars"] = len(brief)
    result["report_path"] = write_report(result, len(brief), out_dir)
    return result


# --- CLI: exactly ONE stage per invocation ---

def main(argv=None):
    """Run one EGM stage through the real bridge. Exit 0 even when sites
    fail (the report is still written); exit 1 only on bad usage or a
    missing doc."""
    p = argparse.ArgumentParser(
        description="EGM review organ — one elephant-goldfish review stage "
                    "over a design/spec doc.")
    p.add_argument("--doc", required=True,
                   help="the design/spec document to review")
    p.add_argument("--context", action="append", default=[],
                   help="referenced file to include in the brief (repeatable)")
    p.add_argument("--stage", default="zoom_out",
                   help="one of: %s (default: zoom_out)" % ", ".join(STAGES))
    p.add_argument("--sites", default=",".join(DEFAULT_SITES),
                   help="comma-separated sites, asked in order (default: %s)"
                        % ",".join(DEFAULT_SITES))
    p.add_argument("--out", default="egm_reports", help="report directory")
    p.add_argument("--timeout", type=int, default=300)
    args = p.parse_args(argv)

    if args.stage not in STAGES:
        print("bad usage: unknown stage %r (choose from %s)"
              % (args.stage, ", ".join(STAGES)), file=sys.stderr)
        return 1
    sites = tuple(s.strip() for s in args.sites.split(",") if s.strip())
    bad = [s for s in sites if s not in DEFAULT_SITES]
    if not sites or bad:
        print("bad usage: unknown site(s) %r (choose from %s)"
              % (",".join(bad) or "(none)", ", ".join(DEFAULT_SITES)),
              file=sys.stderr)
        return 1
    try:
        result = run_stage(args.doc, args.stage, context_paths=args.context,
                           sites=sites, out_dir=args.out, timeout=args.timeout)
    except FileNotFoundError as err:
        print("missing doc: %s" % (err.filename or err), file=sys.stderr)
        return 1

    print("report: %s" % result["report_path"])
    print("stage: %s | sites ok %d / failed %d | brief %d chars"
          % (result["stage"], result["sites_ok"], result["sites_failed"],
             result["brief_chars"]))
    for site in result["sites"]:
        text = result["findings"].get(site)
        if text is None:
            entry = next((e for e in result["errors"] if e["site"] == site),
                         None)
            print("  %s: FAILED (%s)"
                  % (site, entry["error"] if entry else "unknown error"))
        else:
            stripped = text.strip()
            first = stripped.splitlines()[0][:200] if stripped else "(empty)"
            print("  %s: %s" % (site, first))
    if result["unavailable"]:
        print("ALL SITES FAILED — stage unavailable "
              "(report written anyway, fail-open)")
    print(GATE_FOOTER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
