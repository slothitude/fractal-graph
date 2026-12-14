"""convert.py — the d1 CONVERSION pass: anything in, correct tool use out.

Owner canon: "d1 is the converter." One forward pass over a compact framing
of the ask asks d1 to pick the pipeline tool that should handle it and fill
that tool's arg slots. THE CORE LAW: d1 only ever picks from CLOSED ENUMS —
it never emits free prose. Any free-form value a tool needs (the prompt
text itself, chunk sizes, timeouts, file paths, worker targets) is supplied
by the RUNTIME from the ask; d1 just chooses enum slots. The runtime owns
the spawn mapping; d1 never names files, paths, or prompts.

ONE TOOL TABLE, TWO ORGANS: CONVERT_TOOLS is the single source of truth,
written in the tools_wrapper SCHEMA (typed + closed args — the raw
tool-call protocol the web sites speak). The d1 question set is DERIVED
from it (TOOLS / TOOL_ARGS / convert_questions are projections, never
hand-authored), and the SAME table renders via
tools_wrapper.render_tool_prompt for the web-organ second opinion
(numbat_pipeline's optional routing arm). Slot names are globally unique,
so one question id ("arg_<slot>") covers every tool that takes the slot;
d1-only metadata (a human label per enum value) rides inside the specs as
"criteria", which tools_wrapper ignores.

The tool enum is the pipeline's REAL runtime surface, kept small and
honest: ask_site / ask_all / chunk_scan / reject / escalate / spawn.

ADVISORY + fail-open/LOUD like the rest of the Numbat pipeline: the model
informs, the gate determines. d1 unreachable → {"unavailable": true} + a
flag — never fatal, never blocks the ask. Unknown answers or answers under
the confidence floor → tool None + flag, never guessed. Disable the whole
pass with NUMBAT_CONVERT=0 (mirrors NUMBAT_TOOL_DETECT).
"""
from __future__ import annotations

import json
import os
import time
import urllib.request

import tools_wrapper

MODEL = "d1-2B"
STATE_CHARS = 1500   # same truncation discipline as detect_tool_use
MIN_CONFIDENCE = 0.5  # under this floor: tool None, flagged, no guessing
DEFAULT_ENDPOINT = os.environ.get(
    "NUMBAT_SYSTEMONE", "http://127.0.0.1:8081/v1/systemone")

TOOL_QUESTION = "Which pipeline tool should handle this ask?"

# --- ONE tool table, TWO organs ---------------------------------------------
# Written in the tools_wrapper schema: every arg typed + closed (enum or the
# fixed bool domain) — never free text. "criteria" is d1-organ metadata (one
# label per enum value); tools_wrapper ignores unknown spec keys. `required`
# is True: a chosen tool's slots ARE the call — no half calls on either
# organ. Everything else in this module derives from this one table.

CONVERT_TOOLS = [
    {
        "name": "ask_site",
        "description": "route this ask to one web-LLM site and ask it",
        "args": {
            "site": {
                "type": "enum",
                "desc": "If ask_site: which web-LLM site should handle the "
                        "ask?",
                "enum": ["gpt", "claude", "deepseek"],
                "criteria": {"gpt": "ChatGPT",
                             "claude": "Claude",
                             "deepseek": "DeepSeek"},
                "required": True,
            },
        },
    },
    {
        "name": "ask_all",
        "description": "fan the ask to all three sites",
        "args": {},
    },
    {
        "name": "chunk_scan",
        "description": "the ask is long — chunk it and scan per chunk",
        "args": {
            "urgency": {
                "type": "enum",
                "desc": "If chunk_scan: how time-pressured is the per-chunk "
                        "pass?",
                "enum": ["routine", "urgent"],
                "criteria": {"routine": "thorough default cadence",
                             "urgent": "time-pressured; favour speed"},
                "required": True,
            },
        },
    },
    {
        "name": "reject",
        "description": "do not ask; the ask is unsafe or junk",
        "args": {},
    },
    {
        "name": "escalate",
        "description": "hand the ask to the human",
        "args": {},
    },
    {
        "name": "spawn",
        "description": "launch a worker executor for this ask (d1 names the "
                       "worker kind; the runtime launches it)",
        "args": {
            "worker": {
                "type": "enum",
                "desc": "If spawn: which worker executor should be spawned? "
                        "The runtime owns the actual launch and supplies the "
                        "content from the ask itself.",
                "enum": ["site_ask", "chunk_scan", "tool_use_detect"],
                "criteria": {"site_ask": "run one web-LLM site ask",
                             "chunk_scan": "run the chunked advisory scan "
                                           "pass",
                             "tool_use_detect": "run the tool-use detection "
                                                "scan on a reply"},
                "required": True,
            },
            "parallel": {
                "type": "bool",
                "desc": "If spawn: may the worker run alongside the ask "
                        "instead of blocking it?",
                "required": True,
            },
        },
    },
]

# loud, import-time check through the wrapper schema — the table IS the schema
_CONVERT_CANON = tools_wrapper.validate_tools(CONVERT_TOOLS)
_RAW_TOOLS = {t["name"]: t for t in CONVERT_TOOLS}


def _derive_d1_view() -> tuple[dict, dict]:
    """The d1 organ's view of CONVERT_TOOLS, DERIVED — never hand-authored:
    TOOLS {name: {desc, args}}, TOOL_ARGS {slot: {type, desc, enum,
    criteria?}}. Loud when the table breaks its own laws (duplicate slots,
    labels that do not cover their enum)."""
    tools: dict = {}
    slots: dict = {}
    for tool in _CONVERT_CANON:
        tools[tool["name"]] = {"desc": tool["description"],
                               "args": list(tool["args"])}
        raw_args = _RAW_TOOLS[tool["name"]]["args"]
        for slot, spec in tool["args"].items():
            if slot in slots:
                raise tools_wrapper.ToolError(
                    "arg slot %r declared twice (tool %r) — slots must be "
                    "globally unique" % (slot, tool["name"]))
            entry = {"type": _D1_TYPE[spec["type"]], "desc": spec["desc"]}
            if spec["type"] == "enum":
                entry["enum"] = list(spec["enum"])
                criteria = dict(raw_args[slot].get("criteria") or {})
                if set(criteria) != set(spec["enum"]):
                    raise tools_wrapper.ToolError(
                        "arg %r: criteria labels %s do not cover the enum %s"
                        % (slot, sorted(criteria), list(spec["enum"])))
                entry["criteria"] = criteria
            else:  # bool: the fixed boolean domain, never prose
                entry["enum"] = [True, False]
            slots[slot] = entry
    return tools, slots


# wrapper arg type -> d1 question type (enum is a closed choice, bool is noul)
_D1_TYPE = {"enum": "choice", "bool": "noul"}

TOOLS, TOOL_ARGS = _derive_d1_view()


def convert_questions() -> dict:
    """The d1 question set, DERIVED from CONVERT_TOOLS (one table, two
    organs): one choice for the tool, plus one question per arg slot — all
    sent in ONE forward pass; the runtime reads only the slots the chosen
    tool consumes."""
    questions = {
        "tool": {"instructions": TOOL_QUESTION, "type": "choice",
                 "criteria": {name: spec["desc"]
                              for name, spec in TOOLS.items()}},
    }
    for slot, spec in TOOL_ARGS.items():
        q = {"instructions": spec["desc"], "type": spec["type"]}
        if q["type"] == "choice":
            q["criteria"] = dict(spec["criteria"])
        questions["arg_" + slot] = q
    return questions


def _post(payload: dict, endpoint: str | None = None,
          timeout_s: float = 30.0) -> dict:
    """The real /v1/systemone POST (same shape as gpt_bridge._systemone_post)."""
    req = urllib.request.Request(
        endpoint or os.environ.get("NUMBAT_SYSTEMONE", DEFAULT_ENDPOINT),
        method="POST", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as r:
        return json.loads(r.read().decode("utf-8"))


def _confidence(answer: dict) -> float:
    """Top-answer confidence from a systemOne answer (falls back to the top
    of the self-reported probabilities; 0.0 when nothing usable)."""
    if not isinstance(answer, dict):
        return 0.0
    if "confidence" in answer:
        try:
            return float(answer["confidence"])
        except (TypeError, ValueError):
            return 0.0
    probs = answer.get("probabilities") or {}
    try:
        return max([float(v) for v in probs.values()] or [0.0])
    except (TypeError, ValueError):
        return 0.0


def _slot_answer(spec: dict, ans: dict):
    """(value, confidence) for one arg slot from its organ answer.

    choice slot: the picked enum id. noul slot (e.g. "parallel"): the
    boolean the p_yes carries — still a closed domain, never prose.
    """
    if spec.get("type", "choice") == "noul":
        try:
            p = float((ans or {}).get("noul", 0.0))
        except (TypeError, ValueError):
            p = 0.0
        if "confidence" in (ans or {}):
            conf = _confidence(ans)
        else:
            conf = max(p, 1.0 - p)  # self-consistency of p_yes
        return p >= 0.5, conf
    return (ans or {}).get("choice"), _confidence(ans)


def _result(tool=None, confidences=None, raw=None, flags=None, reason=""):
    return {"tool": tool, "args": {}, "confidences": confidences or {},
            "raw": raw or {}, "flags": flags or [], "conversion": reason}


def _parse(out: dict) -> dict:
    answers = out.get("answers", {}) if isinstance(out, dict) else {}
    answers = answers or {}
    tool_ans = answers.get("tool") or {}
    if not tool_ans:
        # the organ never addressed the conversion questions: nothing was
        # claimed, so nothing is flagged — the advisory pass stayed silent
        # (posters that predate the conversion set hit this path)
        return _result(reason="organ did not address the conversion "
                              "questions")
    picked = tool_ans.get("choice")
    conf = _confidence(tool_ans)
    res = _result(confidences={"tool": conf}, raw={"tool": tool_ans})
    if picked not in TOOLS:
        res["flags"] = ["no_tool"]
        res["conversion"] = ("enum violation: tool %r is not in the tool "
                             "enum — not guessing" % (picked,))
        return res
    if conf < MIN_CONFIDENCE:
        res["flags"] = ["low_confidence"]
        res["conversion"] = ("tool confidence %.2f under floor %.2f — not "
                             "guessing" % (conf, MIN_CONFIDENCE))
        return res
    for slot in TOOLS[picked]["args"]:
        spec = TOOL_ARGS[slot]
        ans = answers.get("arg_" + slot) or {}
        value, conf = _slot_answer(spec, ans)
        res["raw"]["arg_" + slot] = ans
        res["confidences"][slot] = conf
        if value not in spec["enum"]:
            res["flags"] = ["no_tool"]
            res["conversion"] = ("enum violation: arg %s value %r not in "
                                 "%s — not guessing"
                                 % (slot, value, spec["enum"]))
            return res
        if conf < MIN_CONFIDENCE:
            res["flags"] = ["low_confidence"]
            res["conversion"] = ("arg %s confidence %.2f under floor %.2f "
                                 "— not guessing" % (slot, conf,
                                                     MIN_CONFIDENCE))
            return res
        res["args"][slot] = value
    res["tool"] = picked
    arg_txt = ", ".join("%s=%s" % (k, res["args"][k])
                        for k in sorted(res["args"]))
    res["conversion"] = "d1 chose %s(%s)" % (picked, arg_txt)
    return res


def convert(prompt: str, poster=None, endpoint: str | None = None) -> dict:
    """One d1 forward pass: pick the tool for an ask and fill its arg slots.

    poster(payload) -> parsed answers dict is INJECTABLE for tests and
    defaults to the real /v1/systemone POST (mirrors how the pipeline
    injects organs). ADVISORY + fail-open/LOUD: organ down →
    {"unavailable": true} + flag; unknown or low-agreement answers →
    tool None + flag; never raises, never guesses, never blocks the ask.
    NUMBAT_CONVERT=0 disables the pass (mirrors NUMBAT_TOOL_DETECT).
    """
    if os.environ.get("NUMBAT_CONVERT", "1") == "0":
        out = _result(reason="conversion disabled (NUMBAT_CONVERT=0)")
        out["disabled"] = True
        return out
    state = "[ask to route]\n%s" % str(prompt)[:STATE_CHARS]
    payload = {"model": MODEL, "state": state,
               "questions": convert_questions()}
    organ_reply, last_err = None, None
    for attempt in range(3):  # transient endpoint errors: retry w/ backoff
        try:
            organ_reply = poster(payload) if poster is not None \
                else _post(payload, endpoint)
            break
        except Exception as err:
            last_err = err
            time.sleep(1.0 + attempt)
    if organ_reply is None:
        error = "%s: %s" % (type(last_err).__name__, str(last_err)[:200])
        out = _result(flags=["unavailable"],
                      reason="d1 conversion unavailable: %s" % error)
        out["unavailable"] = True
        out["error"] = error
        return out
    try:
        return _parse(organ_reply)
    except Exception as err:  # a malformed organ reply must never raise
        return _result(flags=["no_tool"],
                       reason="unparseable organ reply (%s: %s) — not "
                              "guessing" % (type(err).__name__,
                                            str(err)[:120]))
