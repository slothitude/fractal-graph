"""tools_wrapper.py — the systemOne TOOL-CALL wrapper: web LLMs as raw tool callers.

Owner directive: "these guys can use tools if you treat them as raw tool
calls with examples." The bridge sends tool definitions + one worked
example per tool as PLAIN TEXT; the site replies with a single JSON tool
call; parse_tool_call turns that into a structured {"tool", "args"} pair.
Any web LLM thereby speaks the same typed tool-call protocol — a systemOne
wrapper for tools (d1 needs no examples; that is convert.py's job — the
raw-format-plus-examples law is for the web sites).

THE LAW (same as the rest of the Numbat pipeline): the model informs, the
gate determines. NOTHING EXECUTES HERE — ask_with_tools returns the parsed
call as DATA; the caller (runtime / gate) decides whether anything runs.

Schema law: every arg is typed + closed (str / int / float / bool / enum);
free prose is never a tool arg. If a caller needs free content the runtime
supplies it; a str arg (e.g. a message body on a "send" tool) is ALLOWED
but DISCOURAGED — the house law prefers enums. There is NO built-in
decline protocol: only DECLARED tools can ever parse ok=True, so a caller
that wants a first-class "no tool fits" path registers an explicit tool
(e.g. reject / escalate) — exactly the closed-enum law.

Parser hardening mirrors system_one: smart quotes straightened, fences
stripped, string-aware brace matching, then a schema-aware lenient scan
that recovers dropped braces/quotes. Any validation failure -> ok False +
the reason list; a half-valid call is not a call (tool/args come back
None) so the gate can never see one it might run. Multiple call blocks:
the FIRST is used, the rest are noted in errors while ok stays True.

CLI:
    python tools_wrapper.py --site gpt --tool-json tools.json -- "check fleet status"
Prints the structured call as JSON. Exit 0 even when ok is False (the
parse verdict is data); exit 1 on usage errors / unreadable tools file.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

ALL_SITES = ("gpt", "claude", "deepseek")
_ARG_TYPES = ("str", "int", "float", "bool", "enum")
_NAME_RE = re.compile(r"[a-z][a-z0-9_]*")
_INT_RE = re.compile(r"[+-]?\d+")
_FLOAT_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
_FENCE_RE = re.compile(r"```\w*\s*")
_SNIPPET = 300
# web LLMs sometimes reply with curly quotes; straighten before parsing
_SMART_QUOTES = {"“": '"', "”": '"', "‘": "'", "’": "'"}
_TEMPLATE_LINE = '{"tool": "<name>", "args": {"<arg>": <value>, ...}}'


class ToolError(ValueError):
    """Loud schema/usage fault (a ValueError, per the wrapper contract)."""


def _snippet(raw):
    return " ".join(str(raw).split())[:_SNIPPET]


def _normalize_quotes(text):
    for ch, straight in _SMART_QUOTES.items():
        text = text.replace(ch, straight)
    return text


def _strip_fences(text):
    """Drop markdown fence lines (``` / ```json) but keep a one-line fenced
    call (```{...}```) — the brace matcher wants that content."""
    return "\n".join(line for line in text.splitlines()
                     if not _FENCE_RE.fullmatch(line.strip()))


# --- the closed schema -----------------------------------------------------

def _validate_arg(tool_name, arg_name, spec):
    if not isinstance(spec, dict):
        raise ToolError("tool %r: arg %r must be a spec dict"
                        % (tool_name, arg_name))
    atype = spec.get("type")
    if atype not in _ARG_TYPES:
        raise ToolError("tool %r: arg %r needs type in %s"
                        % (tool_name, arg_name, list(_ARG_TYPES)))
    desc = spec.get("desc")
    if not isinstance(desc, str) or not desc.strip():
        raise ToolError("tool %r: arg %r needs a non-empty desc"
                        % (tool_name, arg_name))
    required = spec.get("required", False)
    if not isinstance(required, bool):
        raise ToolError("tool %r: arg %r 'required' must be a bool"
                        % (tool_name, arg_name))
    enum = spec.get("enum")
    if atype == "enum":
        if not isinstance(enum, list) or not enum:
            raise ToolError("tool %r: enum arg %r needs a non-empty enum list"
                            % (tool_name, arg_name))
        if not all(isinstance(v, str) and v.strip() for v in enum):
            raise ToolError("tool %r: enum arg %r values must be non-empty "
                            "strings" % (tool_name, arg_name))
        if len(set(enum)) != len(enum):
            raise ToolError("tool %r: enum arg %r has duplicate values"
                            % (tool_name, arg_name))
    elif enum is not None:
        raise ToolError("tool %r: arg %r is type %r — only enum args carry "
                        "an enum list" % (tool_name, arg_name, atype))
    out = {"type": atype, "desc": desc, "required": required}
    if atype == "enum":
        out["enum"] = list(enum)
    return out


def validate_tools(tools):
    """Validate a tool table LOUDLY (ToolError — a ValueError) and return the
    normalized canonical form: a list of {name, description, args} dicts in
    input order. Accepts a list of tool dicts ({"name", "description",
    "args"}) or a {name: {"description", "args"}} mapping — both normalize
    to the same list. Tool + arg names are snake_case identifiers; args may
    be empty (argless tools are first-class); 'required' defaults False."""
    if isinstance(tools, dict):
        items = []
        for name, spec in tools.items():
            if not isinstance(spec, dict):
                raise ToolError("tool %r: spec must be a dict" % (name,))
            items.append(dict(spec, name=name))
    elif isinstance(tools, list):
        items = tools
    else:
        raise ToolError("tools must be a list of tool dicts or a "
                        "{name: spec} mapping, got %s" % type(tools).__name__)
    if not items:
        raise ToolError("tools must not be empty")
    out, seen = [], set()
    for i, tool in enumerate(items):
        if not isinstance(tool, dict):
            raise ToolError("tool #%d must be a dict" % i)
        name = tool.get("name")
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise ToolError("tool #%d: name %r must be a snake_case "
                            "identifier (^[a-z][a-z0-9_]*$)" % (i, name))
        if name in seen:
            raise ToolError("duplicate tool name %r" % name)
        seen.add(name)
        desc = tool.get("description")
        if not isinstance(desc, str) or not desc.strip():
            raise ToolError("tool %r needs a non-empty description" % name)
        raw_args = tool.get("args", {})
        if not isinstance(raw_args, dict):
            raise ToolError("tool %r: args must be a {arg: spec} dict" % name)
        args = {}
        for arg_name, spec in raw_args.items():
            if not isinstance(arg_name, str) or not _NAME_RE.fullmatch(arg_name):
                raise ToolError("tool %r: arg name %r must be a snake_case "
                                "identifier" % (name, arg_name))
            args[arg_name] = _validate_arg(name, arg_name, spec)
        out.append({"name": name, "description": desc, "args": args})
    return out


# --- prompt rendering -------------------------------------------------------

# deterministic, plausible sample values for worked examples (cosmetic prompt
# hints only — nothing parses them back)
_STR_SAMPLES = (
    ("path", "C:/tmp/example.txt"), ("file", "C:/tmp/example.txt"),
    ("url", "https://example.com"),
    ("message", "hello from the bridge"), ("text", "hello from the bridge"),
    ("query", "what is 2+2"), ("question", "what is 2+2"),
    ("ask", "what is 2+2"), ("name", "example"), ("id", "example-1"),
)
_INT_SAMPLES = (("timeout", 300), ("port", 8080), ("count", 3),
                ("size", 1024))
_FLOAT_SAMPLES = (("confidence", 0.9), ("threshold", 0.5), ("rate", 0.25))


def _example_value(arg_name, spec):
    """One realistic placeholder per type: enums pick their first value,
    str/int/float come from small keyword tables over (arg name + desc)."""
    atype = spec["type"]
    if atype == "enum":
        return spec["enum"][0]
    hay = ("%s %s" % (arg_name, spec["desc"])).lower()
    if atype == "str":
        for key, sample in _STR_SAMPLES:
            if key in hay:
                return sample
        return "example"
    if atype == "int":
        for key, sample in _INT_SAMPLES:
            if key in hay:
                return sample
        return 3
    if atype == "float":
        for key, sample in _FLOAT_SAMPLES:
            if key in hay:
                return sample
        return 0.5
    return True  # bool


def render_tool_prompt(ask_text, tools, examples=True):
    """Render the raw tool-call protocol as one plain-text prompt: the closed
    tool table, the exact reply shape, one worked example per tool, the
    rules, then the ASK. Raw format + worked examples — web LLMs need them."""
    canon = validate_tools(tools)
    lines = ["You are acting as a TOOL CALLER. You have access to exactly "
             "these tools:", ""]
    for tool in canon:
        lines.append("## %s — %s" % (tool["name"], tool["description"]))
        if tool["args"]:
            lines.append("args:")
            for arg_name, spec in tool["args"].items():
                line = "- %s (%s, %s) — %s" % (
                    arg_name, spec["type"],
                    "required" if spec["required"] else "optional",
                    spec["desc"])
                if spec["type"] == "enum":
                    line += " [enum: %s]" % "|".join(spec["enum"])
                lines.append(line)
        else:
            lines.append("args: (none)")
        lines.append("")
    lines += [
        "To call a tool, reply with ONLY this block and nothing else —",
        "no prose, no markdown fences, straight quotes, exactly this shape:",
        _TEMPLATE_LINE,
    ]
    if examples:
        lines.append("")
        lines.append("WORKED EXAMPLES (one per tool — copy the shape exactly):")
        for tool in canon:
            args = {a: _example_value(a, s) for a, s in tool["args"].items()}
            lines.append("Example (%s):" % tool["name"])
            lines.append(json.dumps({"tool": tool["name"], "args": args}))
    lines += [
        "",
        "Rules:",
        "- Call exactly ONE of the listed tools, once — the best fit for "
        "the ASK below.",
        "- Use only the listed tools, only the listed args, only the "
        "listed enum values.",
        "- Never invent tools, args, or values; never add commentary "
        "around the block.",
        "",
        "ASK:",
        "<<<",
        str(ask_text),
        ">>>",
    ]
    return "\n".join(lines)


# --- parsing ----------------------------------------------------------------

def _brace_spans(text):
    """String-aware brace matching: the spans of every top-level {...} block
    (braces inside quoted strings do not count)."""
    spans, depth, start, in_str, esc = [], 0, None, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0:
                    spans.append((start, i + 1))
                    start = None
    return spans


_LENIENT_VALUE = {
    # quoted OR bare word (web LLMs drop quotes too)
    "str": r"(?:['\"]([^'\"]*)['\"]|([A-Za-z_][A-Za-z0-9_.\-]*))",
    "enum": r"(?:['\"]([^'\"]*)['\"]|([A-Za-z_][A-Za-z0-9_.\-]*))",
    "int": r"(-?\d+)",
    "float": r"(-?\d+(?:\.\d+)?)",
    "bool": r"(true|false)",
}


def _lenient_value(match):
    for group in match.groups():
        if group is not None:
            return group
    return None


def _lenient_scan(text, canon):
    """Schema-aware recovery for web-LLM sloppiness (dropped closing braces,
    dropped quotes): find the tool name, then each declared arg's value by
    regex — mirrors system_one._lenient_scan. Returns a {tool, args} block
    (string values; the normal coercion/enum path validates them) or None
    when the shape cannot be recovered."""
    m = re.search(r"['\"]tool['\"]\s*:\s*['\"]([^'\"]+)['\"]", text)
    if m is None:
        return None
    name = m.group(1).strip()
    tool = None
    for t in canon:
        if t["name"].lower() == name.lower():
            tool = t
            break
    if tool is None:
        # still return it — the normal path emits a proper unknown-tool error
        return {"tool": name, "args": {}}
    seg = text[m.end():]
    args = {}
    for arg_name, spec in tool["args"].items():
        m2 = re.search(r"['\"]%s['\"]\s*:\s*%s"
                       % (re.escape(arg_name), _LENIENT_VALUE[spec["type"]]),
                       seg, re.IGNORECASE)
        if m2 is None:
            if spec["required"]:
                return None  # a required arg is unrecoverable
            continue
        args[arg_name] = _lenient_value(m2)
    return {"tool": tool["name"], "args": args}


def _coerce_arg(arg_name, spec, value):
    """(value, error) — one arg's typed coercion. Never guesses: a value
    outside the arg's closed domain comes back as an error string."""
    atype = spec["type"]
    if atype == "str":
        if isinstance(value, str):
            return value, None
        return str(value), None  # numbers/bools coerced to their string form
    if atype == "enum":
        s = str(value).strip()
        for declared in spec["enum"]:
            if s.lower() == declared.lower():
                return declared, None  # canonicalized to the declared value
        return None, ("arg %r: value %r is not in the enum %s"
                      % (arg_name, value, spec["enum"]))
    if atype == "int":
        if isinstance(value, bool):
            return None, "arg %r: %r is not an int" % (arg_name, value)
        if isinstance(value, int):
            return value, None
        if isinstance(value, float) and float(value).is_integer():
            return int(value), None
        if isinstance(value, str) and _INT_RE.fullmatch(value.strip()):
            return int(value.strip()), None
        return None, "arg %r: %r is not an int" % (arg_name, value)
    if atype == "float":
        if isinstance(value, bool):
            return None, "arg %r: %r is not a float" % (arg_name, value)
        if isinstance(value, (int, float)):
            return float(value), None
        if isinstance(value, str) and _FLOAT_RE.fullmatch(value.strip()):
            return float(value.strip()), None
        return None, "arg %r: %r is not a float" % (arg_name, value)
    # bool
    if isinstance(value, bool):
        return value, None
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true", None
    return None, "arg %r: %r is not a bool (true|false)" % (arg_name, value)


def _result(ok, tool, args, errors, raw):
    return {"ok": ok, "tool": tool, "args": args,
            "errors": errors, "raw": raw}


def _validate_block(data, by_lower, errors):
    """Validate one parsed call block against the closed schema.
    Returns (tool, args, errors); on ANY hard fault tool/args come back
    (None, None) — a half-valid call is not a call, and the gate must never
    see one it might run."""
    if "tool" not in data:
        return None, None, errors + ['no "tool" key in the call block']
    name = data["tool"]
    if not isinstance(name, str):
        return None, None, errors + [
            "tool is %r, not a tool name — the model declined or went "
            "off-protocol (register an explicit decline tool if you need "
            "one)" % (name,)]
    tool = by_lower.get(name.strip().lower())
    if tool is None:
        return None, None, errors + [
            "unknown-tool: %r is not one of %s" % (name, sorted(by_lower))]
    args_raw = data.get("args", {})
    if args_raw is None:
        args_raw = {}
    if not isinstance(args_raw, dict):
        return None, None, errors + [
            '"args" must be an object, got %s' % type(args_raw).__name__]
    declared = tool["args"]
    for key in args_raw:
        if key not in declared:
            errors.append("unknown arg %r for tool %r (declared: %s)"
                          % (key, tool["name"], sorted(declared) or "none"))
    args = {}
    for arg_name, spec in declared.items():
        if arg_name not in args_raw:
            if spec["required"]:
                errors.append("missing required arg %r for tool %r"
                              % (arg_name, tool["name"]))
            continue
        value, err = _coerce_arg(arg_name, spec, args_raw[arg_name])
        if err is not None:
            errors.append(err)
        else:
            args[arg_name] = value
    if errors:
        return None, None, errors
    return tool, args, errors


def parse_tool_call(reply, tools):
    """Parse a web-LLM reply into a structured tool call — hardened like
    system_one: smart quotes straightened, fences stripped, string-aware
    brace matching, strict JSON per block, then a schema-aware lenient scan
    when the JSON itself is broken. ALL reasons collect into errors.

    Output: {"ok", "tool", "args", "errors", "raw"}.
      ok True   -> tool + args are the canonical call (the ONLY shapes that
                   ever validate are declared tools + declared enum values);
                   errors may still carry notes (multiple blocks: the FIRST
                   wins, the rest are noted; a lenient-scan recovery is noted).
      ok False  -> tool and args are None (never a half-call), errors list
                   every reason, raw keeps the untouched reply.
    """
    canon = validate_tools(tools)
    by_lower = {t["name"].lower(): t for t in canon}
    raw = str(reply)
    text = _strip_fences(_normalize_quotes(raw))
    notes, errors = [], []
    blocks = []
    spans = _brace_spans(text)
    for start, end in spans:
        try:
            blocks.append(json.loads(text[start:end]))
        except (ValueError, TypeError):
            pass
    if len(spans) > 1:
        notes.append("multiple call blocks (%d) in the reply — used the "
                     "first" % len(spans))
    data = None
    if blocks:
        first = blocks[0]
        if isinstance(first, dict):
            data = first
        else:
            errors.append("the first call block is not a JSON object")
    else:
        scanned = _lenient_scan(text, canon)
        if scanned is not None:
            data = scanned
            notes.append("recovered by lenient scan (the reply's JSON was "
                         "broken)")
        else:
            errors.append("could not parse a tool call from the reply. "
                          "Raw: %s" % _snippet(raw))
    tool, args = None, None
    if data is not None and "tool" not in data:
        # a bare block without its wrapper (web LLMs drop the outer braces,
        # leaving only an inner args object) — recover via lenient scan,
        # like system_one accepts a bare answers-object
        scanned = _lenient_scan(text, canon)
        if scanned is not None:
            data = scanned
            notes.append("recovered by lenient scan (the call block was "
                         "missing its braces)")
    if data is not None:
        tool, args, errors = _validate_block(data, by_lower, errors)
    ok = not errors
    if ok:
        return _result(True, tool["name"], args, notes + errors, raw)
    return _result(False, None, None, notes + errors, raw)


# --- the ask ----------------------------------------------------------------

def ask_with_tools(ask_text, tools, site="gpt", timeout=300, ask_fn=None):
    """Render the tool protocol, ask one site, parse the reply into a
    structured call. NOTHING EXECUTES HERE — the returned {"tool", "args"}
    is DATA for the caller (runtime / gate); the model informs, the gate
    determines.

    ask_fn(prompt, timeout=..., site_name=...) is injectable for tests;
    the default lazy-imports gpt_bridge.ask_subprocess (fresh process per
    ask — the consult-proven path; also keeps importing this module
    browser-free). Transport failures RAISE (the ask layer owns them); a
    parse failure is DATA: ok False + errors, never an exception.

    Output: {"ok", "tool", "args", "errors", "raw", "asked_site"}.
    """
    if site not in ALL_SITES:
        raise ToolError("site %r is not one of %s" % (site, list(ALL_SITES)))
    prompt = render_tool_prompt(ask_text, tools)
    if ask_fn is None:
        import gpt_bridge
        ask_fn = gpt_bridge.ask_subprocess
    raw = ask_fn(prompt, timeout=timeout, site_name=site)
    out = parse_tool_call(raw, tools)
    out["asked_site"] = site
    return out


# --- CLI --------------------------------------------------------------------

def main(argv=None, ask_fn=None):
    """CLI: load tools from a JSON file, run one ask_with_tools, print the
    structured call as JSON. Exit 0 even when ok is False (the parse verdict
    is data); exit 1 on usage errors / unreadable tools file / ask failure."""
    ap = argparse.ArgumentParser(
        prog="tools_wrapper",
        description="Ask a web LLM to call tools (raw tool-call protocol).")
    ap.add_argument("--site", default="gpt",
                    help="which web LLM site to ask (%s)" % "|".join(ALL_SITES))
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--tool-json",
                    help="JSON file with the tool table (list of tool dicts "
                         "or {name: spec} mapping)")
    ap.add_argument("ask_text", nargs="?",
                    help="the ask; put it after -- to be safe")
    args = ap.parse_args(argv)
    if not args.tool_json or args.ask_text is None:
        print("usage: python tools_wrapper.py --site gpt --tool-json "
              "tools.json -- \"check fleet status\"", file=sys.stderr)
        return 1
    if args.site not in ALL_SITES:
        print("bad site %r — use one of %s" % (args.site, list(ALL_SITES)),
              file=sys.stderr)
        return 1
    try:
        with open(args.tool_json, encoding="utf-8") as f:
            tools = json.load(f)
    except OSError as e:
        print("cannot read tools file %r: %s" % (args.tool_json, e),
              file=sys.stderr)
        return 1
    except ValueError as e:
        print("tools file %r is not valid JSON: %s" % (args.tool_json, e),
              file=sys.stderr)
        return 1
    try:
        out = ask_with_tools(args.ask_text, tools, site=args.site,
                             timeout=args.timeout, ask_fn=ask_fn)
    except ToolError as e:
        print("bad tool table: %s" % e, file=sys.stderr)
        return 1
    except Exception as e:  # transport/bridge failures: loud, exit 1
        print("ask failed: %s: %s" % (type(e).__name__, str(e)[:300]),
              file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
