# bridge-c

The C twin of `qa/gpt-bridge/ask.cmd` — **one fresh-process ask per
invocation**. It builds a shell command and runs the gpt-bridge Python CLI,
which does the real work (launches/attaches Chrome via playwright, types the
prompt, scrapes the answer). No dependencies beyond libc.

## Build

```
make          # needs gcc; produces ./bridge-c
make clean
```

## Usage

```
./bridge-c [--site gpt|claude|deepseek] [--timeout SECONDS] "prompt"

./bridge-c "Reply with exactly BRIDGE-C-OK and no other words."
./bridge-c --site claude --timeout 240 "What is 17 * 23?"
GPT_BRIDGE_PY=/home/aaron/qa/gpt-bridge/gpt_bridge.py ./bridge-c --site deepseek "hi"
```

- `prompt` is the single remaining positional arg and is **required** —
  missing/empty prompt prints usage and exits 2.
- On success the answer goes to stdout with a trailing newline, exit 0.
- If the Python bridge exits non-zero, the captured output is printed to
  stderr and bridge-c exits 1.

## Configuration

- `GPT_BRIDGE_PY` — path to `gpt_bridge.py`. Default:
  `/tmp/gpt-bridge/gpt_bridge.py`.
- The `python3` on `PATH` must have playwright installed — that is the
  interpreter the spawned command uses; point `PATH` at a venv if needed.

## Build host requirement

The host needs Python 3 with playwright (`pip3 install --user playwright`),
a Chrome/Chromium binary, and the gpt-bridge checkout (`gpt_bridge.py`)
present at the configured path, with its per-site `chrome-profile-*` login
state. bridge-c itself only needs libc.

**Linux-host note (as of 2026-12-14):** `gpt_bridge.py`'s `CHROME_CANDIDATES`
list is Windows-only. On a Linux host the deployed dir needs a shim: an
executable named literally `C:\Program Files\Google\Chrome\Application\chrome.exe`
(Linux keeps `\` as plain chars, and the bridge PATH-searches that bare name)
that execs the real chrome, e.g. `exec /usr/bin/google-chrome --no-sandbox "$@"`,
with that dir on `PATH` for the run. `--no-sandbox` was needed on Ubuntu 24.04
(Chrome's userns sandbox check failed there). A Linux `CHROME_CANDIDATES`
branch in the bridge would retire this shim — owner's call.

## v1 limits (by design)

- **argv-only**: there is no `-` / stdin prompt mode. The prompt must be one
  command-line argument (quotes and newlines inside it are fine — the
  POSIX single-quote dance handles them).
- **One prompt per call**: each invocation is a fresh process BY DESIGN. The
  Python bridge's in-process ask is single-shot per interpreter (playwright
  leaves asyncio loop state behind), so there is nothing to keep warm across
  calls — every ask pays one process startup.
- No `--` passthrough: a prompt beginning with `-` would be parsed as an
  option; avoid or extend v2.
