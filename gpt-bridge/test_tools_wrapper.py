"""Pure tests for the raw tool-call wrapper — injected ask_fn, no browser,
no network. Mirrors the house test style (system_one / convert)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tools_wrapper as tw

TOOLS = [
    {"name": "check_fleet",
     "description": "check the status of one web-LLM site",
     "args": {
         "site": {"type": "enum", "desc": "which site to check",
                  "enum": ["gpt", "claude", "deepseek"], "required": True},
         "verbose": {"type": "bool", "desc": "include per-model detail"},
     }},
    {"name": "send_message",
     "description": "send a chat message to a channel",
     "args": {
         "channel": {"type": "enum", "desc": "destination channel",
                     "enum": ["ops", "alerts"], "required": True},
         "text": {"type": "str", "desc": "message body to send",
                  "required": True},
         "retries": {"type": "int", "desc": "send retries before giving up"},
         "min_score": {"type": "float", "desc": "confidence threshold"},
     }},
    {"name": "escalate",
     "description": "hand the ask to the human",
     "args": {}},
]


def _tool(**overrides):
    """One minimal valid tool with per-test overrides applied."""
    base = {"name": "ping", "description": "ping a host",
            "args": {"host": {"type": "str", "desc": "host to ping"}}}
    base.update(overrides)
    return base


# --- schema validation -------------------------------------------------------

def test_validate_accepts_list_and_normalizes():
    canon = tw.validate_tools(TOOLS)
    assert [t["name"] for t in canon] == ["check_fleet", "send_message",
                                          "escalate"]
    site = canon[0]["args"]["site"]
    assert site["enum"] == ["gpt", "claude", "deepseek"]
    assert site["required"] is True
    verbose = canon[0]["args"]["verbose"]
    assert verbose["required"] is False  # the documented default
    assert "enum" not in verbose  # only enum args carry an enum list
    assert canon[2]["args"] == {}


def test_validate_accepts_name_keyed_mapping():
    canon = tw.validate_tools({"ping": {"description": "ping a host",
                                        "args": {"count": {
                                            "type": "int",
                                            "desc": "pings to send"}}}})
    assert [t["name"] for t in canon] == ["ping"]
    assert canon[0]["args"]["count"]["type"] == "int"


def test_validate_rejects_structural_faults():
    for bad in (None, [], {}, "tools", 42,
                [_tool(name="Bad-Name")],       # bad tool identifier
                [_tool(name="1tool")],          # identifier must start a-z
                [_tool(description="")],        # empty description
                [_tool(description="   ")],     # whitespace description
                [_tool(args=["host"])],         # args is a list
                [_tool(args={"2bad": {"type": "str", "desc": "x"}})],
                [_tool(), _tool()],             # duplicate names
                [_tool(args={"host": {"type": "list", "desc": "x"}})],
                [_tool(args={"host": {"desc": "x"}})],  # missing type
                [_tool(args={"host": {"type": "str"}})],  # missing desc
                [_tool(args={"host": {"type": "str", "desc": "x",
                                      "required": "yes"}})],
                [{"name": "t", "description": "d",
                  "args": {"a": {"type": "enum", "desc": "x"}}}],
                [{"name": "t", "description": "d",
                  "args": {"a": {"type": "enum", "desc": "x", "enum": []}}}],
                [{"name": "t", "description": "d",
                  "args": {"a": {"type": "str", "desc": "x",
                                 "enum": ["a"]}}}],
                [{"name": "t", "description": "d",
                  "args": {"a": {"type": "enum", "desc": "x",
                                 "enum": ["a", "a"]}}}],
                [{"name": "t", "description": "d",
                  "args": {"a": {"type": "enum", "desc": "x",
                                 "enum": ["a", 2]}}}],
                [{"name": "t", "description": "d", "args": {"a": "str"}}]):
        with pytest.raises(tw.ToolError):
            tw.validate_tools(bad)


def test_validate_needs_a_nonempty_table():
    with pytest.raises(tw.ToolError):
        tw.validate_tools([])
    with pytest.raises(tw.ToolError):
        tw.validate_tools({})


def test_toolerror_is_a_valueerror():
    # the wrapper contract: loud ValueError on any schema fault
    assert issubclass(tw.ToolError, ValueError)


# --- prompt rendering --------------------------------------------------------

def test_prompt_contains_schemas_rules_and_ask():
    p = tw.render_tool_prompt("check fleet status", TOOLS)
    assert "You have access to exactly these tools" in p
    for name in ("check_fleet", "send_message", "escalate"):
        assert "## %s" % name in p
    assert "- site (enum, required)" in p
    assert "- verbose (bool, optional)" in p
    assert "[enum: gpt|claude|deepseek]" in p
    assert "args: (none)" in p  # the argless tool is explicit
    assert tw._TEMPLATE_LINE in p  # the exact reply shape is in the prompt
    assert "check fleet status" in p
    assert p.rstrip().endswith(">>>")  # the ASK closes the prompt


def test_prompt_has_one_worked_example_per_tool():
    p = tw.render_tool_prompt("check fleet status", TOOLS)
    for name in ("check_fleet", "send_message", "escalate"):
        assert "Example (%s):" % name in p
    assert '"channel": "ops"' in p       # enums pick their first value
    assert '"site": "gpt"' in p
    assert '"text": "hello from the bridge"' in p  # str sample from desc
    assert '"retries": 3' in p           # int fallback
    assert '"min_score": 0.9' in p       # float keyword sample
    assert '"verbose": true' in p        # JSON bool, lowercase
    assert '"args": {}' in p             # argless example


def test_prompt_omits_examples_when_disabled():
    p = tw.render_tool_prompt("check fleet status", TOOLS, examples=False)
    assert "WORKED EXAMPLES" not in p
    assert "Example (" not in p
    assert tw._TEMPLATE_LINE in p  # the contract itself stays
    assert "- site (enum, required)" in p  # the schemas stay


def test_prompt_renders_from_mapping_form_too():
    p = tw.render_tool_prompt("ask", {"ping": {"description": "ping a host",
                                               "args": {}}})
    assert "## ping" in p and "args: (none)" in p


# --- parser: happy paths -----------------------------------------------------

def test_parse_happy_path_all_types_with_fences_and_prose():
    raw = ("Sure — calling it now:\n```json\n"
           '{"tool": "send_message", "args": {"channel": "alerts", '
           '"text": "disk almost full", "retries": "2", "min_score": 1}}\n'
           "```\nHope that helps.")
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is True
    assert out["tool"] == "send_message"
    assert out["args"] == {"channel": "alerts", "text": "disk almost full",
                           "retries": 2, "min_score": 1.0}  # coercions applied
    assert out["raw"] == raw  # the untouched reply is carried


def test_parse_enum_canonicalizes_case_and_skips_optionals():
    raw = '{"tool": "check_fleet", "args": {"site": "GPT"}}'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is True
    assert out["args"] == {"site": "gpt"}  # canonical enum value, no verbose


def test_parse_argless_tool_and_absent_args_object():
    for raw in ('{"tool": "escalate", "args": {}}',
                '{"tool": "escalate"}'):  # absent args == {}
        out = tw.parse_tool_call(raw, TOOLS)
        assert out["ok"] is True
        assert out["tool"] == "escalate"
        assert out["args"] == {}


def test_parse_str_arg_coerces_numbers():
    raw = '{"tool": "send_message", "args": {"channel": "ops", "text": 42}}'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is True
    assert out["args"]["text"] == "42"


# --- parser: corruption table ------------------------------------------------

def test_parse_smart_quotes_normalized():
    raw = "{“tool”: “check_fleet”, “args”: {“site”: “GPT”}}"
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is True
    assert out["tool"] == "check_fleet"
    assert out["args"] == {"site": "gpt"}


def test_parse_bare_call_without_outer_braces_recovers():
    """The model drops the outer braces and only the inner args object
    parses — the lenient scan recovers the call shape (the system_one
    bare-object precedent)."""
    raw = '"tool": "check_fleet", "args": {"site": "claude"}'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is True
    assert out["tool"] == "check_fleet"
    assert out["args"] == {"site": "claude"}
    assert any("lenient scan" in e for e in out["errors"])


def test_parse_unknown_tool_fails():
    raw = '{"tool": "nuke_everything", "args": {}}'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is False
    assert out["tool"] is None and out["args"] is None
    assert any("unknown-tool" in e and "nuke_everything" in e
               for e in out["errors"])


def test_parse_missing_required_arg_fails():
    raw = '{"tool": "check_fleet", "args": {"verbose": true}}'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is False
    assert any("missing required arg 'site'" in e for e in out["errors"])


def test_parse_enum_violation_fails():
    raw = '{"tool": "check_fleet", "args": {"site": "bing"}}'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is False
    assert any("not in the enum" in e and "bing" in e
               for e in out["errors"])


def test_parse_unknown_arg_fails():
    raw = '{"tool": "check_fleet", "args": {"site": "gpt", "extra": 1}}'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is False
    assert any("unknown arg 'extra'" in e for e in out["errors"])


def test_parse_type_violations_fail_not_guess():
    for raw in ('{"tool": "send_message", "args": {"channel": "ops", '
                '"text": "x", "retries": "2.5"}}',   # str float for int
                '{"tool": "send_message", "args": {"channel": "ops", '
                '"text": "x", "retries": "many"}}',  # word for int
                '{"tool": "send_message", "args": {"channel": "ops", '
                '"text": "x", "min_score": "high"}}',  # word for float
                '{"tool": "check_fleet", "args": {"site": "gpt", '
                '"verbose": "yes"}}'):               # word for bool
        out = tw.parse_tool_call(raw, TOOLS)
        assert out["ok"] is False, raw
        assert out["tool"] is None and out["args"] is None


def test_parse_garbage_reply_fails_with_snippet():
    for raw in ("I cannot call tools, sorry.", "", "```json\n```"):
        out = tw.parse_tool_call(raw, TOOLS)
        assert out["ok"] is False
        assert out["tool"] is None and out["args"] is None
        assert any("could not parse a tool call" in e
                   for e in out["errors"])
    out = tw.parse_tool_call("the fleet is on fire", TOOLS)
    assert "the fleet is on fire" in out["errors"][-1]  # raw snippet carried


def test_parse_null_tool_is_decline_not_guess():
    raw = '{"tool": null, "args": {}}'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is False
    assert any("not a tool name" in e for e in out["errors"])


def test_parse_missing_tool_key_fails():
    out = tw.parse_tool_call('{"args": {}}', TOOLS)
    assert out["ok"] is False
    assert any('no "tool" key' in e for e in out["errors"])


def test_parse_two_call_blocks_uses_first_and_notes():
    raw = ('{"tool": "escalate", "args": {}}\n'
           '{"tool": "check_fleet", "args": {"site": "gpt"}}')
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is True
    assert out["tool"] == "escalate"  # the FIRST block is authoritative
    assert any("multiple call blocks (2)" in e for e in out["errors"])


def test_parse_call_array_uses_first():
    """A bare JSON array of calls: brace matching finds each object, the
    first-call-wins rule applies to it exactly like side-by-side blocks."""
    raw = ('[{"tool": "escalate", "args": {}},'
           '{"tool": "check_fleet", "args": {"site": "gpt"}}]')
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is True
    assert out["tool"] == "escalate"
    assert any("multiple call blocks (2)" in e for e in out["errors"])


def test_parse_lenient_recovers_dropped_braces_and_quotes():
    """Web LLMs drop closing braces/quotes; the schema-aware lenient scan
    recovers the call from the known tool/arg shape (like system_one)."""
    raw = '"tool": "send_message", "args": { "channel": alerts ' \
          '"text": "disk almost full", "retries": 2'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is True
    assert out["tool"] == "send_message"
    assert out["args"] == {"channel": "alerts", "text": "disk almost full",
                           "retries": 2}
    assert any("lenient scan" in e for e in out["errors"])  # recovery noted


def test_parse_lenient_needs_required_args():
    raw = '"tool": "check_fleet", "args": { "verbose": true'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is False  # required site unrecoverable -> no call


def test_parse_lenient_unknown_tool_still_errors_cleanly():
    raw = '"tool": "nuke_everything", "args": {'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is False
    assert any("unknown-tool" in e for e in out["errors"])


def test_parse_collects_all_reasons():
    raw = '{"tool": "check_fleet", "args": {"site": "bing", "extra": 1}}'
    out = tw.parse_tool_call(raw, TOOLS)
    assert out["ok"] is False
    joined = " ".join(out["errors"])
    assert "unknown-tool" not in joined
    assert "not in the enum" in joined and "unknown arg" in joined


# --- ask_with_tools wiring ----------------------------------------------------

def test_ask_with_tools_sends_rendered_prompt_and_parses():
    seen = {}

    def fake_ask(prompt, timeout=300, site_name="gpt"):
        seen["prompt"], seen["timeout"], seen["site"] = (prompt, timeout,
                                                         site_name)
        return '{"tool": "check_fleet", "args": {"site": "deepseek"}}'

    out = tw.ask_with_tools("check fleet status", TOOLS, site="deepseek",
                            timeout=42, ask_fn=fake_ask)
    assert out["asked_site"] == "deepseek"
    assert out["ok"] is True and out["tool"] == "check_fleet"
    assert out["args"] == {"site": "deepseek"}
    # the RENDERED protocol went out, with the ask and the closed schema
    assert seen["site"] == "deepseek" and seen["timeout"] == 42
    assert "check fleet status" in seen["prompt"]
    assert "## check_fleet" in seen["prompt"]
    assert "[enum: gpt|claude|deepseek]" in seen["prompt"]
    assert "Example (check_fleet):" in seen["prompt"]


def test_ask_with_tools_parse_failure_is_data_not_exception():
    out = tw.ask_with_tools("x", TOOLS,
                            ask_fn=lambda p, timeout=300, site_name="gpt":
                            "no tools for you")
    assert out["ok"] is False
    assert out["tool"] is None
    assert out["errors"]
    assert out["asked_site"] == "gpt"


def test_ask_with_tools_bad_site_raises():
    with pytest.raises(tw.ToolError):
        tw.ask_with_tools("x", TOOLS, site="perplexity",
                          ask_fn=lambda *a, **k: "")


def test_ask_with_tools_bridge_failure_raises():
    def boom(prompt, timeout=300, site_name="gpt"):
        raise RuntimeError("chrome died")
    with pytest.raises(RuntimeError):
        tw.ask_with_tools("x", TOOLS, ask_fn=boom)


def test_ask_with_tools_bad_table_raises_before_asking():
    calls = []

    def spy(prompt, timeout=300, site_name="gpt"):
        calls.append(prompt)
        return ""
    with pytest.raises(tw.ToolError):
        tw.ask_with_tools("x", [{"name": "Bad Name", "description": "d",
                                 "args": {}}], ask_fn=spy)
    assert calls == []  # never asked with an invalid tool table


# --- CLI ----------------------------------------------------------------------

def _write_tools(tmp_path):
    path = tmp_path / "tools.json"
    path.write_text(json.dumps(TOOLS), encoding="utf-8")
    return str(path)


def test_cli_ok_prints_json_exit_0(tmp_path, capsys):
    path = _write_tools(tmp_path)

    def fake_ask(prompt, timeout=300, site_name="gpt"):
        return '{"tool": "check_fleet", "args": {"site": "gpt", ' \
               '"verbose": true}}'
    rc = tw.main(["--site", "gpt", "--tool-json", path, "--",
                  "check fleet status"], ask_fn=fake_ask)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["ok"] is True and out["tool"] == "check_fleet"
    assert out["args"] == {"site": "gpt", "verbose": True}
    assert out["asked_site"] == "gpt"


def test_cli_parse_fail_still_exit_0(tmp_path, capsys):
    """The parse verdict is DATA: ok False is still a printed result."""
    path = _write_tools(tmp_path)
    rc = tw.main(["--tool-json", path, "--", "x"],
                 ask_fn=lambda p, timeout=300, site_name="gpt":
                 "refusing in prose")
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["ok"] is False and out["tool"] is None


def test_cli_missing_tools_file_exit_1(tmp_path, capsys):
    rc = tw.main(["--tool-json", str(tmp_path / "nope.json"), "--", "x"],
                 ask_fn=lambda *a, **k: "")
    assert rc == 1
    assert "cannot read" in capsys.readouterr().err


def test_cli_bad_tools_json_exit_1(tmp_path, capsys):
    path = tmp_path / "broken.json"
    path.write_text("{not json", encoding="utf-8")
    rc = tw.main(["--tool-json", str(path), "--", "x"],
                 ask_fn=lambda *a, **k: "")
    assert rc == 1
    assert "not valid JSON" in capsys.readouterr().err


def test_cli_invalid_tool_table_exit_1(tmp_path, capsys):
    path = tmp_path / "tools.json"
    path.write_text(json.dumps([{"name": "Bad Name", "description": "d",
                                 "args": {}}]), encoding="utf-8")
    rc = tw.main(["--tool-json", str(path), "--", "x"],
                 ask_fn=lambda *a, **k: "")
    assert rc == 1
    assert "bad tool table" in capsys.readouterr().err


def test_cli_usage_missing_args_exit_1(capsys):
    assert tw.main([], ask_fn=lambda *a, **k: "") == 1
    assert "usage" in capsys.readouterr().err.lower()


def test_cli_bad_site_exit_1(tmp_path, capsys):
    path = _write_tools(tmp_path)
    rc = tw.main(["--site", "perplexity", "--tool-json", path, "--", "x"],
                 ask_fn=lambda *a, **k: "")
    assert rc == 1
    assert "bad site" in capsys.readouterr().err
