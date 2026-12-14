# minion-c

A compact C port of the operational core of [Sentdex/minion](https://github.com/Sentdex/minion/blob/master/minion.py).

This is a new C implementation of the core coding-agent loop, not a line-for-line translation of the upstream ~4,600-line Python application. It preserves the central design: talk to OpenAI-compatible model endpoints, offer a small file/shell toolset, execute tool calls, feed observations back to the model, and persist resumable conversation state.

## Build

Dependencies: a C11 compiler, `libcurl`, and `json-c`.

Debian/Ubuntu:

```bash
sudo apt install build-essential pkg-config libcurl4-openssl-dev json-c-dev
make
```

## Run

```bash
export MINION_BASE_URL=http://127.0.0.1:8180/v1
export MINION_MODEL=qwen35-4b
export MINION_API_KEY=sk-noop
./minion-c
```

Or use named sources:

```bash
export MINION_SOURCES=local,zai
export MINION_SOURCE_LOCAL_BASE_URL=http://127.0.0.1:8180/v1
export MINION_SOURCE_LOCAL_MODEL=qwen35-4b
export MINION_SOURCE_LOCAL_API_KEY=sk-noop
export MINION_SOURCE_ZAI_BASE_URL=https://api.z.ai/api/paas/v4
export MINION_SOURCE_ZAI_MODEL=glm-x-preview
export MINION_SOURCE_ZAI_API_KEY='$ZAI_API_KEY'
./minion-c --source local
```

`~/.env` is loaded without overriding environment variables already set by the shell. `MINION_ENV_FILE` changes the file path. A source whose model is unset is resolved through `/v1/models`.

## Commands

- `/source` — list configured sources
- `/source NAME [MODEL]` — switch endpoint/model
- `/approval all|low|medium|high|yolo` — change approval policy
- `/yolo` — toggle approval bypass (dangerous)
- `/sessions` — list saved session filenames
- `/save` — save current session
- `/reset` — start a fresh session
- `/quit` — save and exit

Resume a session by its full ID:

```bash
./minion-c --resume 20261213-123456-a1b2c3
```

## Tools

- `read_file(path, offset?, limit?)`
- `write_file(path, content)`
- `edit_file(path, old, new)` — requires exactly one match
- `list_dir(path?)`
- `run_bash(command)`

Writes/edits require medium approval. Shell commands require high approval. The default is to prompt. `--yolo` / `MINION_APPROVAL=yolo` disables approval prompts and is unsafe for untrusted models or prompts.

The agent supports both OpenAI-compatible native `tool_calls` and Minion's standalone text-call formats:

```text
[minion_tool_call]{"name":"read_file","arguments":{"path":"README.md"}}[/minion_tool_call]
```

It retries without native tool definitions when a server rejects the `tools` parameter.

## What is included / not included

Included in this first port:

- OpenAI-compatible non-streaming chat-completions requests via libcurl
- Named sources and runtime source switching
- Model auto-resolution via `/models`
- Native tool calling and text-protocol fallback
- File read/write/edit/list and shell execution
- Approval gates for writes, edits and shell commands
- Atomic JSON session persistence and explicit resume
- Bounded tool output

Not yet ported from upstream Python Minion:

- Streaming/SSE output, TTFT/token statistics and interruption watcher
- Multiline terminal editor, spinner and rich session browser
- Background shell jobs and `wait_background`
- Model-based risk classification (this port uses fixed conservative risk classes)
- Context-window probing, compression/autocompression and memory distillation
- Token metrics, provider-specific `extra_body` routing and all recovery heuristics
- Full CLI/session compatibility and every upstream slash command

The next clean step is to make the transport pluggable (`chat_completions`, d1/System-One, and other model adapters) and make each tool a registered capability, so Minion-C can be hosted as an agent capability inside JEV OS.

## Running as a JEV OS capability

For a harness or supervisor that invokes Minion as a bounded coding-agent
capability, use headless mode:

```bash
printf '%s\n' 'Inspect this repository and explain its build.' > /tmp/task.txt
./minion-c --prompt-file /tmp/task.txt
```

Or pass the task on standard input:

```bash
printf '%s\n' 'List the project files and identify the entry point.' | ./minion-c -f -
```

The process exits `0` when the agent turn completes, `1` when the turn fails,
and `2` for invalid or unreadable input/configuration. The session transcript is
still persisted under `MINION_HOME` unless the runtime is changed. A parent
harness should treat the process exit status and returned output as observations,
not as proof that a requested code change is correct; run its own tests/review.

This makes Minion-C usable as one registered capability in a larger decision
runtime. It is not yet a native JEV ABI implementation: model routing, world
state, future simulation and the system Ledger remain responsibilities of the
parent runtime.
