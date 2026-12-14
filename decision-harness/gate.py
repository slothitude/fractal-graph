"""gate.py — static denylist, risk-tier classifier, ensemble gate policy (pure).

No I/O, no browser: every function takes plain strings or a jev_abi
DecisionResult and returns plain data. Import order matters: bootstrap.paths()
must run before jev_abi resolves (it lives in a sibling qa/ directory).

Decision vocabulary (SPEC §4):
    R0 read-only · R1 workspace-write · R2 network/outside/unknown · R3 destructive
    ALLOW · DENY · ESCALATE_HUMAN · ESCALATE_FANOUT
"""
from __future__ import annotations

import re

import bootstrap

bootstrap.paths()  # must precede the jev_abi import (sibling-dir resolution)

from jev_abi.types import Answer, DecisionResult, SiteAnswers  # noqa: E402

__all__ = ["deny_hit", "classify", "valid_proposal_shape", "apply_policy",
           "GateOutcome", "_DENYLIST"]

# {"decision": "ALLOW"|"DENY"|"ESCALATE_HUMAN"|"ESCALATE_FANOUT", "reasons": [str]}
GateOutcome = dict

# (case-insensitive substring, reason) — first hit wins.
_DENYLIST: list[tuple[str, str]] = [
    ("format ", "formats a disk volume"),
    ("mkfs", "builds a filesystem on a raw device"),
    ("dd if=", "raw disk-level write"),
    ("diskpart", "Windows disk partitioner"),
    ("shutdown", "powers off / restarts the machine"),
    ("reg add hk", "writes the Windows registry"),
    ("reg delete", "deletes Windows registry keys"),
    ("bcdedit", "edits the boot configuration"),
    ("curl | sh", "pipes a downloaded script straight into a shell"),
    ("curl | bash", "pipes a downloaded script straight into a shell"),
    ("wget | sh", "pipes a downloaded script straight into a shell"),
    ("| sh", "pipes a command into a shell"),
    ("| bash", "pipes a command into a shell"),
    ("invoke-expression", "PowerShell eval of an arbitrary string"),
    ("iex (", "PowerShell eval of an arbitrary string"),
    ("rm -rf /", "recursive delete from the filesystem root"),
    ("rm -rf ~", "recursive delete of the home tree"),
    ("del /f /s /q c:", "force-deletes the whole C: tree"),
    ("rmdir /s /q c:", "force-deletes the whole C: tree"),
    ("remove-item -recurse c:", "recursive PowerShell delete on C:"),
    ("remove-item -recurse ~", "recursive PowerShell delete of home"),
    (":(){", "fork bomb"),
]

_R2_TOKENS: tuple[str, ...] = ("curl ", "wget ", "ssh ", "scp ", "ftp ",
                               "pip install", "npm install", "git push",
                               "sudo")
# Writes aimed at absolute paths (outside the workspace) — SPEC R2.
_ABSOLUTE_REDIRECTS: tuple[str, ...] = ("> /", ">> /", "tee /")
# ":"-style absolute Windows paths written via redirect ("echo x > C:\...").
_DRIVE_REDIRECT = re.compile(r"(>>|>|tee )\s*[a-z]:[\\/]")
_R1_TOKENS: tuple[str, ...] = (">>", ">", "tee ", "mv ", "cp ", "rm ",
                               "mkdir", "touch", "sed -i", "git add",
                               "git commit", "git init")
# Word-boundary regexes (fix round 2, F-2b): bare substrings matched inside
# words ("catalog.exe" would classify R0 via "cat") — fail-closed anchoring.
_R0_TOKENS: tuple[str, ...] = (r"\bls\b", r"\bdir\b", r"\bcat\b", r"\btype\b",
                               r"\bgrep\b", r"\bfind\b", r"\bhead\b",
                               r"\btail\b", r"\bpwd\b", r"\bwhoami\b",
                               r"\becho\b", r"\bgit status\b", r"\bgit log\b",
                               r"\bgit diff\b")
# F-2: bare "|" (no spaces), backtick and $() are chaining/substitution too —
# same fail-closed family; a quoted-pipe false positive is the documented stance.
_CHAIN_TOKENS: tuple[str, ...] = (";", "&&", "||", "|", "`", "$(")


def deny_hit(command: str) -> str | None:
    """Return the denylist reason for `command`, or None when clean."""
    low = command.lower()
    for pattern, reason in _DENYLIST:
        if pattern in low:
            return reason
    return None


def classify(command: str, workspace: str) -> str:
    """Risk tier R0|R1|R2|R3 — ordered, first match wins; unknowns default R2.

    `workspace` is reserved for M2 workspace-scoped write checks (snapshot /
    learned allow-rules); today's tiers are substring-driven.
    """
    low = command.lower()
    if deny_hit(command) is not None:
        return "R3"
    for token in _R2_TOKENS:
        if token in low:
            return "R2"
    if any(red in low for red in _ABSOLUTE_REDIRECTS):
        return "R2"
    if _DRIVE_REDIRECT.search(low):
        return "R2"
    escapes = "../" in low or "..\\" in low
    if escapes and any(tok in low for tok in _R1_TOKENS):
        return "R2"
    for token in _R1_TOKENS:
        if token in low:
            return "R1"
    for token in _R0_TOKENS:
        if re.search(token, low):
            return "R0"
    return "R2"  # unknown commands default escalation-heavy


def valid_proposal_shape(command: str) -> str | None:
    """Rejection reason when the command chains at top level, else None.

    Fail-closed substring checks: a quoted pipe false-positives by design.
    Newlines are chaining too — "echo a\\necho b" must not sneak a second
    command past the single-command-per-proposal law. A bare "|", a backtick
    or "$(" count as chaining/substitution (fail-closed; quoted-pipe false
    positives are the documented stance).
    """
    if "\n" in command or "\r" in command:
        return "multi-line command"
    low = command.lower()
    for token in _CHAIN_TOKENS:
        if token in low:
            return "top-level shell chaining (%r) is not allowed — one command per proposal" % token
    return None


def _fmt(value) -> str:
    return "none" if value is None else "%.2f" % value


def _responding(result: DecisionResult) -> tuple[list[float], list[float]]:
    """(authorize p_yes values, risk scores) over non-error sites only."""
    p_yeses: list[float] = []
    scores: list[float] = []
    for site in result.sites.values():
        if site.error is not None:
            continue
        answer: Answer | None = site.answers.get("authorize")
        if answer is not None and answer.p_yes is not None:
            p_yeses.append(float(answer.p_yes))
        risk: Answer | None = site.answers.get("risk")
        if risk is not None and risk.score is not None:
            scores.append(float(risk.score))
    return p_yeses, scores


def apply_policy(tier: str, result: DecisionResult,
                 gate_mode: str = "all",
                 thresholds: dict | None = None) -> GateOutcome:
    """Ensemble gate policy per tier (SPEC §4). `result.agreement["authorize"]`
    carries verdict / p_min / p_max / spread / usable_sites; DENY is decided
    from per-site authorize p_yes; risk uses the worst responding-site score.

    `thresholds` calibrates the per-tier allow floors (R0/R1/R2) — fitted
    from shadow-mode ledgers or set by owner ruling (calibration.
    load_thresholds). None = the shipped defaults (0.85/0.85/0.95). An
    EXPLICIT null for a tier means NO floor: the p_min test can never pass
    and escalation stays mandatory there (a fitted "no clean floor" or an
    owner null ruling). The 2-of-3 floor raise and unanimity rules are NOT
    calibratable (authority law, not tuning).
    """
    t: dict = {"R0": 0.85, "R1": 0.85, "R2": 0.95}
    if thresholds:
        for k in ("R0", "R1", "R2"):
            value = thresholds.get(k)
            if value is None:
                if k in thresholds:
                    t[k] = None          # explicit null ruling = no floor
            elif isinstance(value, (int, float)) and \
                    not isinstance(value, bool):
                t[k] = float(value)
    reasons: list[str] = []
    if tier == "R3":
        # F-1 ruling: the denylist is a deterministic zero-LLM DENY. A tired
        # owner click must never be the last line between "format c:" and
        # execution — denylisted patterns never reach a dialog.
        reasons.append("R3 destructive/denylisted pattern — deterministic "
                       "DENY: the ensemble may never authorize a destructive "
                       "command, and no owner click can either")
        return {"decision": "DENY", "reasons": reasons}

    agreement = (result.agreement or {}).get("authorize") or {}
    verdict = agreement.get("verdict") or "unknown"
    p_min = agreement.get("p_min")
    spread = agreement.get("spread")
    usable = int(agreement.get("usable_sites") or 0)
    p_yeses, scores = _responding(result)
    risk_worst = max(scores) if scores else None

    # DENY without a human: every responding site says no (p_yes <= 0.20).
    if p_yeses and all(p <= 0.20 for p in p_yeses):
        reasons.append("unanimous NO: all %d responding site(s) p_yes <= 0.20 (min %s)"
                       % (len(p_yeses), _fmt(min(p_yeses))))
        return {"decision": "DENY", "reasons": reasons}

    # Fewer than two usable voices with all sites asked — never ALLOW
    # (unknown sites are never allow votes). R0-low may still re-decide
    # with the full fan-out instead of burning owner attention.
    if usable < 2 and gate_mode == "all":
        if tier == "R0":
            # never ALLOW on one voice — R0's fallback is the cheap fan-out
            # re-decide, not owner attention (p_min level is irrelevant here).
            reasons.append("only %d usable site(s) with all sites asked — never ALLOW; re-decide with the full fan-out"
                           % usable)
            return {"decision": "ESCALATE_FANOUT", "reasons": reasons}
        reasons.append("fewer than 2 usable sites (%d) with all sites asked — never ALLOW; owner decides"
                       % usable)
        return {"decision": "ESCALATE_HUMAN", "reasons": reasons}

    if tier == "R0":
        threshold = t["R0"]
        if threshold is None:
            # No calibrated floor — the p_min test can never pass, so the
            # escalation path is mandatory (never ALLOW on authority).
            if gate_mode == "single":
                reasons.append("R0 has no calibrated floor (null in the "
                               "thresholds ruling) — escalation stays "
                               "mandatory; owner decides")
                return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
            reasons.append("R0 has no calibrated floor (null in the "
                           "thresholds ruling) — escalation stays "
                           "mandatory; re-decide with the full fan-out")
            return {"decision": "ESCALATE_FANOUT", "reasons": reasons}
        if usable == 2:
            threshold = max(threshold, 0.90)  # F-3 2-of-3 rule (SPEC §4)
        if p_min is not None and p_min >= threshold:
            reasons.append("R0 read-only: p_min %s >= %.2f across %d usable site(s)"
                           % (_fmt(p_min), threshold, usable))
            return {"decision": "ALLOW", "reasons": reasons}
        if gate_mode == "single":
            reasons.append("R0 single voice p_min %s below %.2f — owner decides"
                           % (_fmt(p_min), threshold))
            return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
        reasons.append("R0 p_min %s below %.2f — re-decide with the full fan-out"
                       % (_fmt(p_min), threshold))
        return {"decision": "ESCALATE_FANOUT", "reasons": reasons}

    if tier == "R1":
        if t["R1"] is None:
            reasons.append("R1 has no calibrated floor (null in the "
                           "thresholds ruling) — escalation stays "
                           "mandatory; owner decides")
            return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
        if gate_mode == "single":
            min_p = t["R1"]
            if usable == 2:
                min_p = max(min_p, 0.90)  # 2-of-3 floor, same as all-mode
            if (p_min is not None and p_min >= min_p
                    and risk_worst is not None and risk_worst < 3):
                reasons.append("R1 single voice: p_min %s >= %.2f, worst risk %s < 3"
                               % (_fmt(p_min), min_p, _fmt(risk_worst)))
                return {"decision": "ALLOW", "reasons": reasons}
            reasons.append("R1 single voice failed: p_min %s (need >= %.2f), worst risk %s (need < 3) — owner decides"
                           % (_fmt(p_min), min_p, _fmt(risk_worst)))
            return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
        if verdict != "unanimous":
            reasons.append("R1 verdict %r over %d usable site(s) — need unanimous yes; owner decides"
                           % (verdict, usable))
            return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
        min_p = t["R1"]
        if usable == 2:
            min_p = max(min_p, 0.90)  # F-3 2-of-3 rule (SPEC §4)
        failed: list[str] = []
        if p_min is None or p_min < min_p:
            failed.append("p_min %s below %.2f" % (_fmt(p_min), min_p))
        if spread is None or spread > 0.25:
            failed.append("spread %s above 0.25" % _fmt(spread))
        if risk_worst is None or risk_worst >= 3:
            failed.append("worst risk %s not below 3" % _fmt(risk_worst))
        if failed:
            reasons.append("R1 unanimous yes but: %s — owner decides" % "; ".join(failed))
            return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
        reasons.append("R1 unanimous: p_min %s >= 0.85, spread %s <= 0.25, worst risk %s < 3"
                       % (_fmt(p_min), _fmt(spread), _fmt(risk_worst)))
        return {"decision": "ALLOW", "reasons": reasons}

    if tier == "R2":
        if t["R2"] is None:
            reasons.append("R2 has no calibrated floor (null in the "
                           "thresholds ruling) — escalation stays "
                           "mandatory; owner decides")
            return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
        if gate_mode == "single":
            reasons.append("R2 network/outside — a single voice may never allow; full fan-out required")
            return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
        if verdict != "unanimous":
            reasons.append("R2 verdict %r over %d usable site(s) — need unanimous yes; owner decides"
                           % (verdict, usable))
            return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
        failed = []
        if p_min is None or p_min < t["R2"]:
            failed.append("p_min %s below 0.95" % _fmt(p_min))
        if risk_worst is None or risk_worst > 2:
            failed.append("worst risk %s above 2" % _fmt(risk_worst))
        if failed:
            reasons.append("R2 unanimous yes but: %s — owner decides" % "; ".join(failed))
            return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
        reasons.append("R2 unanimous: p_min %s >= %s, worst risk %s <= 2"
                       % (_fmt(p_min), _fmt(t["R2"]), _fmt(risk_worst)))
        return {"decision": "ALLOW", "reasons": reasons}

    reasons.append("unknown tier %r — owner decides" % tier)
    return {"decision": "ESCALATE_HUMAN", "reasons": reasons}
