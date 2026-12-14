"""Proposal contract + proposers for the decision harness.

The proposer proposes ONE shell command per round; it never approves itself.
Parsing is deliberately tolerant of web-LLM output (markdown fences, curly
quotes, prose around the object) and strict about the contract shape.
"""
from __future__ import annotations

import json

ASK_TIMEOUT = 300

PROPOSAL_KEYS = {
    "command",
    "rationale",
    "expected_effect",
    "risk_hint",
    "finish",
    "summary",
}
REQUIRED_KEYS = ("command", "finish")
RISK_HINTS = ("low", "med", "high")
FIELD_MAX_CHARS = 200
OBS_MAX_CHARS = 400
OBS_MAX_COUNT = 3


class ProposalError(RuntimeError):
    """Malformed proposal — fail loudly; the loop handles escalation."""


# ---------------------------------------------------------------- contract --


def _repair(raw: str) -> str:
    """Strip markdown fences and straighten smart quotes."""
    text = raw.strip()
    lines = text.splitlines()
    while lines and lines[0].lstrip().startswith("```"):
        lines = lines[1:]
    while lines and lines[-1].lstrip().startswith("```"):
        lines = lines[:-1]
    text = "\n".join(lines)
    for curly, straight in (("“", '"'), ("”", '"'),
                            ("‘", "'"), ("’", "'")):
        text = text.replace(curly, straight)
    return text.strip()


def _load_object(text: str):
    """json.loads the text; on failure fall back to first { .. last }."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise ProposalError(
            "no JSON object found in reply: %r" % text[:160]
        )
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ProposalError("reply is not valid JSON: %s" % exc) from exc


def parse_proposal(raw: str) -> dict:
    """Extract and validate one proposal dict, or raise ProposalError."""
    if not isinstance(raw, str) or not raw.strip():
        raise ProposalError("proposal reply is empty or not a string")
    data = _load_object(_repair(raw))
    if not isinstance(data, dict):
        raise ProposalError("proposal must be a JSON object, got %s"
                            % type(data).__name__)

    unknown = sorted(set(data) - PROPOSAL_KEYS)
    if unknown:
        raise ProposalError("unknown key(s) in proposal: %s"
                            % ", ".join(unknown))
    missing = [key for key in REQUIRED_KEYS if key not in data]
    if missing:
        raise ProposalError("missing required key(s): %s"
                            % ", ".join(missing))

    if not isinstance(data["command"], str) or not data["command"].strip():
        raise ProposalError('"command" must be a non-empty string')
    if not isinstance(data["finish"], bool):
        raise ProposalError('"finish" must be a boolean')

    for field in ("rationale", "expected_effect"):
        if field in data:
            value = data[field]
            if not isinstance(value, str):
                raise ProposalError('"%s" must be a string' % field)
            if len(value) > FIELD_MAX_CHARS:
                raise ProposalError(
                    '"%s" is %d chars, max %d'
                    % (field, len(value), FIELD_MAX_CHARS)
                )
    if "risk_hint" in data and data["risk_hint"] not in RISK_HINTS:
        raise ProposalError('"risk_hint" must be one of %s, got %r'
                            % ("|".join(RISK_HINTS), data["risk_hint"]))

    if data["finish"]:
        summary = data.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise ProposalError('finish=true requires a non-empty "summary"')
    return data


# ------------------------------------------------------------------ prompt --


def _observation_block(observation_tail: list[str]) -> str:
    recent = list(observation_tail)[-OBS_MAX_COUNT:]
    if not recent:
        return "RECENT OBSERVATIONS: (none yet — this is the first round)"
    labels = ("OLDEST", str(len(recent) - 1), "NEWEST") if len(recent) > 1 \
        else ("ONLY",)
    lines = ["RECENT OBSERVATIONS (oldest to newest):"]
    for label, obs in zip(labels, recent):
        text = obs[:OBS_MAX_CHARS]
        suffix = " …[truncated]" if len(obs) > OBS_MAX_CHARS else ""
        lines.append("  [%s] %s%s" % (label, text, suffix))
    return "\n".join(lines)


def build_prompt(goal: str, observation_tail: list[str], round_no: int,
                 max_rounds: int) -> str:
    """Build the proposer prompt: role, goal, observations, budget, contract."""
    return "\n".join([
        "You are the command proposer for a gated shell agent.",
        "You propose exactly ONE shell command per round; you never execute it.",
        "",
        "GOAL: %s" % goal,
        "",
        _observation_block(observation_tail),
        "",
        "PROGRESS: round %d of %d." % (round_no, max_rounds),
        "",
        "REPLY FORMAT — reply with ONLY this JSON object, no other text:",
        "  {\"command\": \"one shell command, no ; && || | chaining\","
        " \"rationale\": \"<=200 chars\","
        " \"expected_effect\": \"<=200 chars\","
        " \"risk_hint\": \"low|med|high\","
        " \"finish\": false,"
        " \"summary\": \"only when finish=true\"}",
        "",
        "RULES:",
        "- Reply with ONLY the JSON object.",
        "- Propose exactly one command (no ; && || | chaining).",
        "- To finish, set \"finish\" to true and give a non-empty \"summary\".",
    ])


# --------------------------------------------------------------- proposers --


class WebProposer:
    """Asks a gpt-bridge site for the next proposal; one retry on malformed."""

    def __init__(self, site: str, ask=None):
        self.site = site
        self._ask = ask

    def _resolve_ask(self):
        # Live default: resolve the bridge lazily and only when needed.
        # ask_subprocess (fresh process per ask) — the harness asks repeatedly
        # across rounds; in-process ask() is single-shot per interpreter.
        if self._ask is None:
            import bootstrap
            bootstrap.paths()
            import gpt_bridge
            self._ask = gpt_bridge.ask_subprocess
        return self._ask

    def _call(self, ask, prompt: str) -> str:
        return ask(prompt, timeout=ASK_TIMEOUT, site_name=self.site)

    def propose(self, goal: str, observation_tail: list[str], round_no: int,
                max_rounds: int) -> dict:
        prompt = build_prompt(goal, observation_tail, round_no, max_rounds)
        ask = self._resolve_ask()
        try:
            return parse_proposal(self._call(ask, prompt))
        except ProposalError as err:
            # Retry must carry the full context: resend the original prompt
            # with the error appended, not a context-free error line.
            retry = self._call(
                ask,
                prompt
                + "\n\nYour previous reply was invalid: "
                + str(err)
                + "\nReply again with ONLY the corrected JSON object.",
            )
            return parse_proposal(retry)


class HumanProposer:
    """The owner proposes from the terminal; malformed input raises."""

    def propose(self, goal: str, observation_tail: list[str], round_no: int,
                max_rounds: int) -> dict:
        print(build_prompt(goal, observation_tail, round_no, max_rounds))
        print()
        print("Your proposal (single line of JSON): ", end="")
        return parse_proposal(input())
