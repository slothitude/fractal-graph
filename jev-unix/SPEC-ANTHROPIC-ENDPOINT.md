# SPEC-ANTHROPIC-ENDPOINT — our own Anthropic-compatible API endpoint

Build spec for a faithful self-hosted /v1/messages on the house hardware
(retromonkey edge auth + Lappy llama-swap backend + gateway_filter for
unknown content parts). Source: DeepSeek consult 2026-12-15, requested by
the owner ("ask the three how to make our own anthropic api endpoint").
Attribution + status: DeepSeek delivered the full spec; gpt's leg reused
a stale resident conversation and claude returned a page-state artifact
(bridge bugs filed: silent new-chat failure in resident windows, extractor
search-stall blindness). Status: SPEC CANON — implementation pending.

## Context this spec sits on

- Auth layer (being built): retromonkey Telegram-login gate -> issued
  per-user keys -> caddy guard (see the retromonkey lane's LLM-PROVIDER.md).
- Shape layer (BUILT): gateway_filter.py maps unknown content parts
  (tool_reference etc.) to text — DeepSeek bonus-pitfall-10's fix, live.
- Inference: llama-swap :8180 (dual-format, various gguf templates).

---

Self-Hosted Anthropic /v1/messages Build Spec

Ordered by what breaks Claude clients hardest if missing. This is the checklist; implement top-down.

1. Request Surface (Hardest Breakers First)

1.1 system is top-level, never a message role. Anthropic has no {"role":"system"}. The system prompt is a top-level system field, accepting either a string or an array of TextBlockParam objects ({"type":"text","text":"..."}) . If you fold system into messages, Claude clients will either reject the request or silently lose the system prompt.-
1

9

1.2 content is string-or-block-array, and you must accept both. {"role":"user","content":"Hello"} is shorthand for [{"type":"text","text":"Hello"}] . A naive shim that only handles arrays will 400 on bare strings; one that only handles strings will crash on tool results, images, and thinking blocks.-
1

10

1.3 Multi-turn roles and turn merging. Models operate on alternating user/assistant turns. Consecutive same-role messages in a request are combined into a single turn by the API . Your proxy must not reject consecutive roles; it must normalize them. Also: a request ending with an assistant message is a prefill; on models that don't support prefill, return 400 . llama.cpp backends vary here—decide explicitly whether you support prefill or reject it.-
1

9

1.4 Headers: x-api-key + anthropic-version are mandatory in practice. Browser Anthropic SDKs send x-api-key and anthropic-version on every Messages request, plus anthropic-beta when applicable . Your auth layer may accept Authorization: Bearer, but your CORS preflight and header validation must accept x-api-key and anthropic-version or browser clients fail before your handler runs.-
7

1.5 max_tokens is required and semantically load-bearing. It caps generation; output_tokens can exceed max_tokens when server tools cause multiple model calls . max_tokens: 0 is legal and means “populate prompt cache without generating” . Do not treat 0 as invalid.-
1

1.6 stop_sequences → stop_reason: "stop_sequence". If matched, the response must set stop_reason to "stop_sequence" and populate stop_sequence with the matched string . Clients use this to distinguish natural completion from truncation.-
1

9

1.7 Sampling params. temperature, top_p, top_k are Anthropic-native. llama.cpp supports these, but chat-template handling varies. Pass them through; do not silently drop top_k (OpenAI has no equivalent, so a pure OpenAI-translation path will lose it).

1.8 metadata.user_id. Opaque identifier, max 512 chars, for abuse detection . You don’t need to act on it, but you must accept and ignore it rather than 400 on unknown fields.-
1

2. Response Shape

2.1 content is an array of typed blocks. Non-streaming responses must return content: [{"type":"text","text":"..."}, ...], not a string. A bare string will break SDK deserialization.

2.2 stop_reason values and when they fire.

Value	When
end_turn	Natural completion
max_tokens	Hit the max_tokens cap
stop_sequence	Matched a custom stop sequence
tool_use	Model invoked one or more tools
refusal	Model declined (safety)
pause_turn	Long server-tool turn paused; resend to continue

Sources: . In streaming, stop_reason is null in message_start and arrives in message_delta . Never emit a final stop_reason only at message_stop.-
10

12

2.3 usage fields are cumulative and billing-load-bearing.

input_tokens, output_tokens are required in practice.

Total input = input_tokens + cache_creation_input_tokens + cache_read_input_tokens .-
2

10

output_tokens is non-zero even for an empty string response .-
2

10

In streaming, message_start carries initial usage; message_delta carries cumulative usage .-
12

What breaks if wrong/missing: Claude Code and SDKs use usage for context-window tracking and cost accounting. Missing input_tokens can cause clients to miscalculate remaining context; wrong output_tokens breaks billing/quota logic. If you cannot compute cache fields, emit 0—do not omit the fields or emit null where a number is expected.

3. Streaming SSE (The #1 Source of Subtle Breakage)

3.1 The event sequence is strict.

text
Download
message_start
  content_block_start (index 0)
    content_block_delta* (text_delta or input_json_delta)
  content_block_stop (index 0)
  content_block_start (index 1) ...

message_delta (stop_reason + cumulative usage)
message_stop

ping events may appear anywhere .-
3

11

3.2 Delta payload shapes are typed, not generic.

Text: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hello"}}

Tool args: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\"location\": \"San Fra"}}

Thinking: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"..."}}

Sources: .-
2

3

11

3.3 Why naive OpenAI line-forwarding breaks Claude clients. OpenAI streams choices[0].delta.content (a string) and choices[0].delta.tool_calls[].function.arguments (string fragments). Anthropic clients expect typed event names (event: content_block_delta) plus typed delta objects. If you forward OpenAI chunks as-is:

Claude SDK’s event parser sees no content_block_start, so it never opens a block; text deltas are dropped or crash.

Tool arguments arrive as function.arguments strings, not input_json_delta.partial_json; the client never buffers them per index, so tool calls assemble as empty or malformed.

finish_reason: "tool_calls" never becomes stop_reason: "tool_use" in message_delta; the client thinks the turn ended normally and never executes the tool.

3.4 Correct translation from OpenAI chunk semantics.

OpenAI chunk	Anthropic event
First chunk with role: "assistant"	message_start (with content: [], stop_reason: null)
delta.content non-empty	content_block_start (text, if first) then content_block_delta (text_delta)
delta.tool_calls[i].function.name first appears	content_block_start with content_block: {"type":"tool_use","id":...,"name":...,"input":{}}
delta.tool_calls[i].function.arguments fragment	content_block_delta with input_json_delta.partial_json
finish_reason: "stop"	message_delta with stop_reason: "end_turn"
finish_reason: "tool_calls"	message_delta with stop_reason: "tool_use"
finish_reason: "length"	message_delta with stop_reason: "max_tokens"
Stream end	message_stop

Buffer partial_json per index; finalize at content_block_stop. Mid-stream fragments are not valid JSON on their own .-
12

4. Tool Use

4.1 Tool definitions use input_schema, not parameters. Anthropic tools: {"name":"...","description":"...","input_schema":{...}}. OpenAI uses {"type":"function","function":{"name":...,"parameters":...}} . Translate parameters → input_schema; drop the type: "function" wrapper.-
8

12

4.2 tool_use blocks in assistant responses. Shape: {"type":"tool_use","id":"toolu_...","name":"...","input":{...}}. input is an object, not a string—do not JSON.parse it in non-streaming responses . Only streaming partial_json fragments are strings.-
12

4.3 tool_result blocks in user follow-ups. Shape: {"type":"tool_result","tool_use_id":"toolu_...","content":"..."} (content can be string or block array). Critical ordering rules :-
12

tool_result blocks must be first in their user message.

They must immediately follow the assistant tool_use message.

Every tool_use.id needs a matching tool_result.tool_use_id, or you get HTTP 400.

4.4 stop_reason: "tool_use" in streaming. Arrives in message_delta, not message_stop . If you emit end_turn when tools were called, Claude Code will not execute the tool and the loop stalls.-
12

4.5 What Claude Code sends that naive proxies mangle. Claude Code runs an agent loop: prompt → assistant (possibly text + tool_use) → tool execution → user message containing tool_result → repeat until no tool calls . A naive proxy that:-
5

Rejects a user message containing only tool_result blocks (Anthropic allows this; it’s not a “normal” user turn).

Fails to merge consecutive tool_result messages.

Drops tool_use blocks from assistant history when translating to OpenAI format, so the follow-up tool_result has no matching tool_call_id.

Returns end_turn instead of tool_use on tool-calling responses.

Any of these breaks Claude Code’s loop silently—the agent just stops mid-task.

5. count_tokens, Model Aliasing, Errors, CORS

5.1 /v1/messages/count_tokens. Clients (especially Claude Code) call this to estimate context usage before sending. If unimplemented, return a 404 or a reasonable estimate; do not return a 200 with {"input_tokens": 0}—that causes clients to think context is empty. A tokenizer-based estimate using llama.cpp’s token count is acceptable.

5.2 Model aliasing. Claude clients send model names like claude-sonnet-4-5-20250929 or claude-opus-5-5 . Your proxy must map these to backend GGUF model names. Do not 400 on unknown model names; alias them to a default or a configured mapping. Claude Code may also send model: "default" or omit it—handle that.-
3

5.3 Error shapes. Anthropic errors are always JSON with a top-level error object containing type and message, plus request_id .-
6

14

HTTP	error.type	Notes
400	invalid_request_error	Malformed request
429	rate_limit_error	May include Retry-After
529	overloaded_error	Temporary overload
503	overloaded_error	SDK treats as 5xx -
6

retry-after header on 429: include it when you can; SDKs retry up to 2 times by default . If you return a 429 without retry-after for a spend-cap-like condition, clients may retry aggressively—cap your own retry logic.-
14

5.4 CORS preflight for browser clients. This is a known real-world breaker . The allow-list must include, at minimum:-
7

15

text
Download
authorization, content-type, x-api-key, anthropic-version, anthropic-beta,
anthropic-dangerous-direct-browser-access,
x-stainless-arch, x-stainless-lang, x-stainless-os, x-stainless-package-version,
x-stainless-runtime, x-stainless-runtime-version, x-stainless-timeout,
x-stainless-retry-count

A preflight that only allows authorization, content-type will reject every browser Anthropic SDK request before your handler sees it . Node-based Claude Code skips CORS, so this only surfaces on SPA/PWA clients—test with a browser SDK explicitly.-
7

6. Top 10 Pitfalls in Naive OpenAI→Anthropic Shims

1. Folding system into messages. Anthropic system is top-level. Fix: extract system before translating; never emit a role: "system" message to the Anthropic side.

2. Treating content as always-string. Anthropic uses block arrays for tool results, images, thinking. Fix: accept both; normalize strings to [{"type":"text","text":...}] internally, but emit blocks in responses.

3. Emitting finish_reason: "tool_calls" as stop_reason: "end_turn". Fix: map tool_calls → tool_use in message_delta. If you miss this, Claude Code never executes tools.

4. Forwarding OpenAI SSE chunks without event typing. Fix: translate every chunk into named SSE events with content_block_start/delta/stop framing. Never forward raw data: {...} lines.

5. Streaming tool arguments as a single JSON string. Fix: emit input_json_delta.partial_json fragments per index; clients buffer and parse at content_block_stop. Mid-stream fragments are intentionally invalid JSON .-
12

6. Rejecting user messages that contain only tool_result blocks. Fix: accept them. Anthropic’s tool loop uses user role for tool results . A naive “user message must have text” validation breaks the loop.-
12

7. Dropping tool_use blocks when translating assistant history. Fix: preserve tool_use blocks with their id and name; when translating to OpenAI for the backend, emit tool_calls with matching tool_call_id so the follow-up tool_result can be linked.

8. Omitting usage or emitting null for cache fields. Fix: always emit numeric input_tokens and output_tokens; emit 0 for cache fields if unsupported. Clients use these for context tracking .-
2

9. CORS allow-list missing x-api-key / anthropic-version / x-stainless-*. Fix: include the full list above . Test with a browser Anthropic SDK, not just curl.-
7

15

10. 400 on unknown content block types (e.g., tool_reference, thinking, redacted_thinking). Fix: for request parsing, ignore unknown block types gracefully rather than rejecting. For response generation, you may not emit thinking blocks, but you must not crash when a client sends them back in history (Claude Code does carry thinking blocks). If your Jinja chat template chokes on unknown parts, pre-filter them before template rendering and log the drop.

Bonus pitfall you already hit: Jinja template exceptions on unknown content parts. llama.cpp chat templates often assume a specific message schema. Fix: normalize Anthropic blocks into the template’s expected shape before rendering; strip or map tool_result, thinking, and tool_reference blocks to text equivalents if the template cannot handle them natively. Never let a template exception surface as a 500—catch it and return invalid_request_error with a clear message.
