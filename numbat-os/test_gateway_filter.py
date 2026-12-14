"""Pure tests for the gateway content filter — no network, no asyncio."""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gateway_filter as gf


def test_tool_reference_mapped_to_text():
    body = {"model": "bridge-gpt", "messages": [{"role": "user", "content": [
        {"type": "text", "text": "hello"},
        {"type": "tool_reference", "tool_name": "egm"},
    ]}]}
    out, changed = gf.sanitize_body(json.dumps(body).encode())
    assert changed
    o = json.loads(out)
    parts = o["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "hello"}
    assert parts[1]["type"] == "text"
    assert "tool_reference" in parts[1]["text"]


def test_supported_types_untouched():
    body = {"messages": [{"role": "user", "content": [
        {"type": "text", "text": "a"},
        {"type": "image_url", "image_url": {"url": "https://x/y.png"}},
        {"type": "audio", "audio": {"data": "zz"}},
    ]}]}
    raw = json.dumps(body).encode()
    out, changed = gf.sanitize_body(raw)
    assert not changed and out == raw


def test_nested_and_multi_message():
    body = {"messages": [
        {"role": "user", "content": [{"type": "tool_reference",
                                      "tool_name": "v"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
        {"role": "user", "content": [
            {"type": "document_block", "doc": 1},
            {"type": "text", "text": "b"},
        ]},
    ]}
    out, changed = gf.sanitize_body(json.dumps(body).encode())
    assert changed
    o = json.loads(out)
    assert o["messages"][0]["content"][0]["type"] == "text"
    assert o["messages"][1]["content"][0]["type"] == "text"  # untouched value
    assert o["messages"][2]["content"][1] == {"type": "text", "text": "b"}


def test_non_content_unknown_types_left_alone():
    """The scope law: unknown 'type' values OUTSIDE block context survive —
    e.g. a message-level type field or any app structure."""
    body = {"type": "some_envelope", "payload": {"type": "weird_thing",
                                                 "x": 1}}
    raw = json.dumps(body).encode()
    out, changed = gf.sanitize_body(raw)
    assert not changed and out == raw


def test_non_json_body_passes_through():
    raw = b"\x80\x81 not json"
    out, changed = gf.sanitize_body(raw)
    assert not changed and out == raw


def test_empty_and_scalar_bodies():
    assert gf.sanitize_body(b"") == (b"", 0)
    assert gf.sanitize_body(b"123") == (b"123", 0)
    assert gf.sanitize_body(b'"str"') == (b'"str"', 0)


def test_placeholder_counts():
    body = {"messages": [{"role": "user", "content": [
        {"type": "tool_reference", "tool_name": "a"},
        {"type": "document_block", "doc": 1},
    ]}]}
    out, mapped = gf.sanitize_body(json.dumps(body).encode())
    assert mapped == 2


def test_chat_completions_shape_round_trip():
    """The Desktop->gateway wire shape end to end: parseable, valid JSON
    after sanitize, and the template only sees supported types."""
    body = {"model": "bridge-gpt", "stream": True, "messages": [
        {"role": "system", "content": [{"type": "text", "text": "sys"}]},
        {"role": "user", "content": [
            {"type": "tool_reference", "tool_name": "t"},
            {"type": "text", "text": "go"},
        ]},
    ]}
    out, _ = gf.sanitize_body(json.dumps(body).encode())
    o = json.loads(out)
    for m in o["messages"]:
        c = m["content"]
        assert isinstance(c, list)
        assert all(p["type"] in gf.SUPPORTED_TYPES for p in c)
