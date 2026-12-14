"""gateway_filter.py — the Anthropic-protocol compat layer for the house
gateway (owner directive, "durable fix" 2026-12-15).

Claude Desktop (gateway mode) sends newer Anthropic content parts —
tool_reference and friends — that local llama.cpp chat templates cannot
render; the template's Jinja raises and the request 500s. This proxy sits
between caddy (:8443) and llama-swap (:8180), walks request JSON, and maps
any content part whose `type` the local templates do not support to a
plain-text placeholder. Responses pass through BYTE-UNTOUCHED (SSE
included — never buffered, never modified).

Scope law: only content-block ARRAYS are rewritten. A block is rewritten
iff it is a dict with a "type" key whose value is not in SUPPORTED_TYPES.
Nothing else is touched — no unknown-type field elsewhere, no @type, no
message objects. Fail-open: any body that is not parseable JSON forwards
unchanged.

Run:  python3 gateway_filter.py --listen 127.0.0.1:8181 --upstream 127.0.0.1:8180
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

SUPPORTED_TYPES = {"text", "image", "image_url", "video", "video_url",
                    "audio", "audio_url"}

PLACEHOLDER = "[unsupported content part: {t} — omitted by gateway filter]"


def sanitize(obj):
    """Recursively map unsupported content parts to text placeholders.

    Returns (new_obj, changed, mapped). SCOPE LAW: a dict is a content
    BLOCK candidate only as an ELEMENT OF A LIST assigned to a "content"
    key. A block is rewritten iff it has a "type" outside SUPPORTED_TYPES.
    Everything else — unknown types elsewhere, app envelopes, message
    objects — passes untouched.
    """
    changed = False
    mapped = 0
    if isinstance(obj, list):
        out = []
        for item in obj:
            new_item, c, m = sanitize(item)
            changed = changed or c
            mapped += m
            out.append(new_item)
        return (out if changed else obj), changed, mapped
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "content" and isinstance(v, list):
                new_list = []
                for block in v:
                    if (isinstance(block, dict)
                            and isinstance(block.get("type"), str)
                            and block["type"] not in SUPPORTED_TYPES):
                        new_list.append({"type": "text",
                                         "text": PLACEHOLDER.format(
                                             t=block["type"])})
                        changed = True
                        mapped += 1
                    else:
                        nb, c, m = sanitize(block)
                        changed = changed or c
                        mapped += m
                        new_list.append(nb)
                out[k] = (new_list if changed else v)
                continue
            new_v, c, m = sanitize(v)
            changed = changed or c
            mapped += m
            out[k] = new_v
        return (out if changed else obj), changed, mapped
    return obj, changed, mapped


def sanitize_body(body: bytes) -> tuple[bytes, int]:
    """Sanitize a request body; returns (new_body, parts_mapped)."""
    try:
        obj = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return body, 0
    new_obj, changed, mapped = sanitize(obj)
    if not changed:
        return body, 0
    return json.dumps(new_obj).encode("utf-8"), mapped


async def handle_client(reader: asyncio.StreamReader,
                        writer: asyncio.StreamWriter,
                        upstream: str, uport: int) -> None:
    try:
        # --- read the full request head + body (Content-Length only; the
        # gateway's clients are Desktop/curl, no chunked requests observed)
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = await reader.read(4096)
            if not chunk:
                return
            head += chunk
        head_part, _, rest = head.partition(b"\r\n\r\n")
        headers = {}
        for line in head_part.split(b"\r\n")[1:]:
            if b":" in line:
                hk, _, hv = line.partition(b":")
                headers[hk.strip().lower()] = hv.strip()
        body = rest
        clen = int(headers.get(b"content-length", b"0") or 0)
        while len(body) < clen:
            chunk = await reader.read(4096)
            if not chunk:
                break
            body += chunk

        mapped = 0
        if body and headers.get(b"content-type", b"").startswith(
                b"application/json"):
            body, mapped = sanitize_body(body)
        if mapped:
            sys.stderr.write("gateway_filter: mapped %d unsupported part(s)\n"
                             % mapped)
            sys.stderr.flush()

        # --- forward (host header rewritten for the upstream)
        ureader, uwriter = await asyncio.open_connection(upstream, uport)
        req_line = head_part.split(b"\r\n")[0]
        out_head = [req_line]
        for line in head_part.split(b"\r\n")[1:]:
            low = line.lower()
            if low.startswith(b"host:"):
                out_head.append(b"host: %s:%d" % (upstream.encode(), uport))
            elif low.startswith(b"content-length:"):
                out_head.append(b"content-length: %d" % len(body))
            else:
                out_head.append(line)
        uwriter.write(b"\r\n".join(out_head) + b"\r\n\r\n" + body)
        await uwriter.drain()

        # --- response: byte-for-byte SSE/JSON passthrough
        try:
            while True:
                chunk = await ureader.read(8192)
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()
        except (ConnectionResetError, BrokenPipeError):
            pass
        uwriter.close()
    except (ConnectionResetError, BrokenPipeError, asyncio.IncompleteReadError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def main_async(listen: str, upstream: str, uport: int) -> None:
    lhost, _, lport = listen.rpartition(":")
    server = await asyncio.start_server(
        lambda r, w: handle_client(r, w, upstream, uport), lhost, int(lport))
    sys.stderr.write("gateway_filter: %s -> %s:%d (types: %s)\n"
                     % (listen, upstream, uport, ",".join(
                         sorted(SUPPORTED_TYPES))))
    sys.stderr.flush()
    async with server:
        await server.serve_forever()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="house gateway content filter")
    ap.add_argument("--listen", default="127.0.0.1:8181")
    ap.add_argument("--upstream", default="127.0.0.1")
    ap.add_argument("--upstream-port", dest="uport", type=int, default=8180)
    args = ap.parse_args(argv)
    asyncio.run(main_async(args.listen, args.upstream, args.uport))
    return 0


if __name__ == "__main__":
    sys.exit(main())
