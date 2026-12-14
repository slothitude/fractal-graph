# JEV-OS Gym v0.2

A reproducible discrete-event virtual computer with 100 task entities, 4 CPU cores,
64 memory units, 2 disk channels, and 1 network channel. It compares:

- `traditional`: fixed-priority CPU/I/O scheduling and FIFO memory admission.
- `jev_cold`: a transparent JEV-style typed-choice scoring proxy using current state.
- `jev_warm`: the same proxy augmented with a persistent append-only event Ledger.
- `local`: an optional OpenAI-compatible local-model adapter that ranks permitted task IDs.

The default proxy is deliberately transparent. It is **not** a trained neural JEV model.

## Run the experiment

```bash
python jev_os_gym.py --controller all --episodes 5 --warmup-episodes 3 --reset-warm-ledger
```

This runs three unscored warm-up workloads to populate the shared warm Ledger, then
runs five scored seeds against all three controllers. The experiment writes JSONL
ledgers to `jev_ledger/` and aggregate results to `jev_os_results.json`.

To preserve the warm Ledger across separate invocations, omit `--reset-warm-ledger`.
To begin from a clean history, include that flag.

## Connect a local model

```bash
python jev_os_gym.py --controller local \
  --base-url http://127.0.0.1:8180/v1 \
  --model YOUR_SERVED_MODEL_ID --episodes 1
```

The endpoint must implement OpenAI-compatible `/chat/completions`. The adapter sends
a compact world snapshot and asks the model to return JSON rankings for `admit`,
`cpu`, `disk`, and `network`. Each ranking may contain only task IDs from the matching
candidate list. The simulator filters unknown IDs, fills missing candidates, and
falls back to a transparent heuristic controller on request or parsing errors.

The model never emits shell commands, source code or arbitrary system calls. It only
ranks actions already exposed by the simulator; the simulator enforces resource limits.

## Experiment design

- 100 task entities per scored episode.
- 4 CPU cores, 64 memory units, 2 disk channels, 1 network channel.
- Mixed interactive, network, compile, link, test, indexing, backup and maintenance tasks.
- Dependency graph between compile units, link tasks and the test task.
- Decision rankings refreshed every two simulation ticks by default.
- Append-only JSONL record of task creation, arrivals, admissions, decisions and outcomes.

## Important validity limits

- The default JEV controllers are explicit scoring policies, not trained neural JEV models.
- The local adapter was not invoked in the included sample experiment. It is included
  so the user can run the same workload against a model served on their own machine.
- The simulator models each task as one CPU burst followed by one I/O burst. It does
  not model instruction-level execution, page tables, paging, interrupts, locks,
  filesystem crash consistency or hard real-time guarantees.
- The baseline is a simple fixed-priority/FIFO controller, not a tuned Linux or BSD
  scheduler. Better baselines are required before broad performance claims.
- Run more seeds, workload sweeps, confidence intervals and invariant tests before
  treating results as research evidence about operating systems.
