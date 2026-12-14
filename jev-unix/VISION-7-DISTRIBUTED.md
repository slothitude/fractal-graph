# Numbat OS — a distributed operating system for agents

*Owner-relayed architecture (consult), 2026-12-14. Extends VISION 1-6 and
the NORTH-STAR. Canon.*

**TDLib provides Numbat with a communications interface. Numbat provides
the agents with identity, coordination, memory, decision-making and
authority.**

The ambitious version: an operating system where agents live on different
machines, use different models, perform different jobs, communicate with
one another and move between servers — while remaining subject to one
consistent decision and permission system. Telegram is the first major
communications network Numbat operates through.

**The idea to build everything around: an agent can have autonomy without
having authority.**

## 1. Numbat as an actual operating system

| Conventional OS      | Numbat OS                                        |
| -------------------- | ------------------------------------------------ |
| Device drivers       | Telegram, TDLib and other communication adapters |
| Processes            | Agents                                           |
| Process supervisor   | Agent server                                     |
| Process scheduler    | Numbat scheduler                                 |
| CPU / accelerators   | Local and remote models                          |
| System calls         | Requests to perform actions                      |
| Permissions          | Numbat capabilities                              |
| Kernel               | Numbat decision and authority kernel             |
| Filesystem / journal | Numbat ledger and memory                         |
| User interface       | Telegram, CLI, web, Godot                        |

**TDLib is effectively a Telegram device driver for Numbat.** It deals
with the Telegram-specific details; Numbat consumes the events and decides
what they mean. Telegram doesn't become the OS itself — you can replace or
supplement it without rebuilding the agents, decision model, scheduler or
ledger.

## 2. The control plane and the authority kernel

**Control plane**: agent registry (identity and availability) · scheduler
(work allocation) · workflow engine (delegation and recovery) · node
manager (machines and servers).

**Authority kernel**: decision model (noul/choice/score) · risk engine
(policy and thresholds) · ensemble gate (independent assessment) · human
authority (escalation and approval).

**Distributed nodes**: Pi node (coordination and gateway) · Lappy node
(local inference and workers) · remote nodes (independent agent servers) ·
external agents (remote model services).

Every consequential event feeds the **Numbat Ledger** — hash-chained
decisions, actions, outcomes, provenance. The ledger is the persistent
record of what the entire system has done.

## 3. Numbat Agent Servers: `numbat-node`

A Numbat node is a long-running server hosting multiple independent
agents. Not necessarily a Telegram bot, not an LLM, not one-agent-per-box —
**a managed execution environment.**

Example — Numbat node: Lappy (online, one machine, multiple independent
agent identities): decision agent (typed decisions and routing, running) ·
coding agent (repo analysis, idle) · research agent (evidence, running) ·
review agent (validation, idle) · node supervisor (health, resources,
leases, isolation).

Each agent has: stable identity · role and operational instructions ·
model adapter · memory namespace · available tools · resource limits ·
work queue · reliability history · permitted capabilities.

**You can move the coding agent from Lappy to another server without
changing its identity. The agent's identity belongs to Numbat, not to the
computer it happens to run on.**

### Identity separation (three identities, deliberately)

1. **Numbat identity**: who the agent is within the OS.
2. **Node identity**: which machine currently hosts it.
3. **Telegram identity**: which Telegram account/bot represents it
   externally.

Related, not interchangeable. One Numbat Telegram interface can represent
dozens of Numbat identities; individual bots only where independent
public-facing identities are useful.

## 4. `numbat-telegramd` — the communications subsystem

TDLib lives OUTSIDE the decision kernel (a C++ library with a C JSON
interface; a separate bridge process preserves the Python and C kernel
contracts). A daemon with responsibilities: session manager · ingress ·
identity resolver (Telegram senders → Numbat principals) · message
normaliser (updates → Numbat events) · router · egress · recovery.

**Telegram is not the ledger.** It transports messages; it is not
authoritative memory (Bot API retains updates ≤24h; messages get edited,
deleted, duplicated, missed). Every inbound Telegram message generates a
Numbat event BEFORE it is dispatched.

## 5. Agent-to-agent communication: a typed protocol, not a group chat

Structured delegation requests, e.g.:

```json
{
  "type": "task.delegate",
  "task_id": "task-1042",
  "from": "agent.coder",
  "to": "agent.reviewer",
  "objective": "Review proposed patch",
  "input_digest": "sha256:...",
  "deadline": "2026-12-14T18:00:00+10:00",
  "budget": {"max_steps": 20, "max_tokens": 12000},
  "required_output": ["findings", "risk_score", "recommendation"]
}
```

Seven message classes: `task.offer` · `task.accept` · `task.progress` ·
`task.delegate` · `task.proposal` · `task.review` · `task.outcome`.
Control messages (pause, cancel, quarantine, revoke) are separate from
ordinary task messages — easier to secure and test.

The scheduler gets something measurable: which agents complete tasks,
which need corrections, which model types suit which jobs, which agents
make good independent reviewers, where delegation is overhead, which jobs
should not be delegated at all.

## 6. The decision model becomes the OS's intelligence

d1-2B provides the probability distributions for: accept? · which agent? ·
one agent or several? · review needed? · within risk allowance? · human
decision?

**The model recommends. The kernel decides. The executor acts.** A model's
confidence is never proof a task is safe. The three-LLM ensemble stays an
independent escalation mechanism — agents must never vote themselves
permission.

## 7. Capabilities: system calls, not unrestricted access

Tools become capabilities granted by Numbat: `repo.read` · `repo.diff` ·
`workspace.write` · `shell.execute` · `network.read` · `telegram.send` ·
`agent.delegate` · `system.modify`.

A grant binds to: exact agent identity · exact task · exact command digest
· permitted resources · maximum scope · expiry · policy version · one-time
nonce. A changed command requires a new decision — hash-bound authorization
taken into the distributed architecture.

Telegram buttons are an operator interface that SUBMITS an approval
request; Numbat verifies the operator, the original proposal and the
digest before issuing the grant. Risk levels R0-R3 come from the existing
gate policy, not hard-coded into agents.

## 8. The ledger becomes the shared memory of the network

Three layers: **local event journals** (every server, durable append-only,
keeps recording during disconnection) · **central Numbat ledger** (signed
events incorporated on contact with the authority service) · **ledger
checkpoints** (periodic hash commitments — tamper-evident).

Event fields: event_id · event_type · timestamp · actor_id · node_id ·
task_id · correlation_id · causation_id · input_digest · output_digest ·
model_identity · policy_version · decision_id · outcome · previous_hash ·
signature.

**Distributed-systems rule: don't let every disconnected machine append to
one globally ordered hash chain.** Each node keeps its own hash-chained
journal; the central ledger sequences and checkpoints events as they
arrive — local operation without pretending disconnected machines share a
clock.

Numbat learns operational intelligence from thousands of completed jobs:
which agent explores well but implements poorly, which is expensive but
excellent at verification, which jobs suit a small local model, which need
two independent reviewers, which run on Lappy's GPU vs the Pi. But
**reliability and authority are separate measurements** — accumulated
success never automatically increases permissions.

## 9. The distributed Numbat network

| Node          | Role                              |
| ------------- | --------------------------------- |
| Pi 5          | Control node (gateway, registry, scheduler, ledger, queues, monitoring) |
| Lappy         | Inference node (model serving, decision inference, coding/research agents) |
| ROG Ally      | Optional worker (portable testing, edge workloads) |
| Future nodes  | Remote computers, cloud agents, external Numbat servers |

| Component         | Pi 5                | Lappy             |
| ----------------- | -------------------- | ----------------- |
| TDLib gateway     | Primary              | Optional          |
| Scheduler         | Primary              | Worker-side       |
| Ledger            | Primary coordinator  | Local event spool |
| d1 decision model | Lightweight interface| Inference host    |
| Larger models     | Limited              | Primary           |
| Agent supervision | Primary              | Primary           |
| Action gating     | Central authority    | Local enforcement |

Agent-to-agent interactions use the Numbat protocol — an agent on Lappy
shouldn't know whether its counterpart is on the Pi or a remote server.
Remote nodes use authenticated node-to-node links over private network/VPN;
Telegram remains the operator-facing network and an available transport,
never the only one.

## 10. Telegram becomes the control room

One Numbat supergroup with topics: Control · Agents · Jobs · Approvals ·
Decisions · Incidents · Nodes · Experiments. Commands: /status /nodes
/agents /jobs /agent inspect /task assign /agent pause /agent quarantine
/approve <decision-id> /deny /trace <task-id> /ledger <event-id> and —
most interesting — **/why**, returning the actual decision chain (evidence,
not an LLM's after-the-fact story): candidate agents with probabilities,
constraints, selection, decision type, policy version, ledger event id.

## 11. Agents creating agents

Eventually: an agent requests creation of new agents. A planner proposes
identities; the agent server provisions runtimes; **Numbat assigns
identity, model, memory namespace, tool access, budget, risk ceiling,
expiry and parent task** — agents never define their own privileges.
On completion: retire or return to a pool. Creating agents is itself a
capability (budgets, max population, expiry, parent task) — no uncontrolled
recursive spawning.

Lifecycle: proposed → registered → provisioned → active →
suspended/quarantined → retired (history remains in the ledger).

## 12. Failure semantics

| Failure                     | Numbat behaviour                                        |
| --------------------------- | -------------------------------------------------------- |
| Telegram unavailable        | Local jobs continue within existing permissions          |
| TDLib restarts              | Resume + deduplicate message processing                  |
| Agent crashes               | Lease expires; task recoverable                          |
| Node disappears             | Scheduler finds another suitable node                    |
| Decision kernel unavailable | Deny new consequential actions                           |
| Ledger unavailable          | Stop unaudited side effects                              |
| Human unavailable           | Escalate or wait; never assume approval                  |
| Suspicious agent            | Quarantine + revoke outstanding capabilities             |

Delivered ≠ completed: leases, idempotency keys and action reconciliation
prevent double-execution of external actions.

## 13. The Numbat proposition

Ingredients have prior art. The system-level combination:

1. **Typed decisions** — no free-form text as the control interface.
2. **Independent authority** — the proposer is not the authority.
3. **Persistent evidence** — every consequential decision is inspectable.
4. **Distributed execution** — agents live anywhere, move freely.
5. **Outcome-driven improvement** — measured in practice.

The strong claim: models replaceable, agents portable, communications
replaceable, **the decision and authority contract remains stable.**

## 14. The build (smallest architecture first, then distribute)

1. **Stage 1 — `numbat-telegramd`** (TDLib JSON interface): receive
   updates, authenticate sender, normalise, submit to Numbat, ledger event
   per accepted command. Acceptance: restarting TDLib must not duplicate a
   command execution.
2. **Stage 2 — `numbat-node`**: supervisor registering itself, managing
   agent processes: identity, manifests, health, work queues, graceful
   shutdown. Acceptance: an agent restarts on the same node without losing
   identity or task history.
3. **Stage 3 — typed agent protocol**: offers, acceptance, progress,
   proposals, delegation, review, outcomes — schemas independent of
   Telegram format. Acceptance: two independently running agents complete
   a delegated task without a shared chat transcript as state.
4. **Stage 4 — authority boundary**: every tool action through the
   existing gate; grants bounded, single-use, hash-bound. Acceptance: an
   agent cannot change an approved action and still execute it.
5. **Stage 5 — multi-node**: gateway + control plane on the Pi, inference
   workers on Lappy: node registration, leases, heartbeats, signed events,
   recovery. Acceptance: killing one worker does not destroy the task or
   corrupt the ledger.
6. **Stage 6 — dynamic agent populations**: provisioning, retirement,
   resource allocation, concurrency budgets, per-task agent selection.
   Acceptance: a planner requests temporary specialists without granting
   unlimited permissions.
7. **Stage 7 — outcome learning**: ledger analysis of agents, models and
   delegation strategies per task category; explicit evaluation before
   deploying updated decision models. Acceptance: improvement demonstrated
   across held-out tasks and seeds.

## 15. The conceptual leap

Separate three things forever: **Identity** (persistent registered
entity) · **Capability** (currently permitted actions) · **Runtime** (the
process/model currently doing the work). One identity can have multiple
runtime instances, switch models without changing authority, move between
nodes, pause and resume. The agent is a managed entity, not a chatbot —
and the OS measures whether it contributes useful work.

## Foundation components

| Component          | Responsibility                                 |
| ------------------ | ----------------------------------------------- |
| `numbat-kernel`    | Typed decision and policy contract              |
| `numbat-gate`      | Authorization and capability grants             |
| `numbat-ledger`    | Hash-chained events and outcomes                |
| `numbat-scheduler` | Work allocation and agent selection             |
| `numbat-node`      | Agent server and runtime supervision            |
| `numbat-agent`     | Portable agent identity and execution contract  |
| `numbat-telegramd` | TDLib-based Telegram gateway                    |
| `numbat-protocol`  | Typed communication between components          |

Python and C kernels behind the identical decision contract; the TDLib
adapter independently replaceable; the ledger the source of truth; all
consequential actions behind the gate.

**Non-negotiable: no agent, server, model, Telegram account or collection
of agents can grant itself authority over Numbat.**

## Next practical move

Write the **Numbat Agent Server Protocol**: identity, registration,
message envelopes, task leases, capabilities, heartbeats, delegation,
event recording and recovery — the contract connecting TDLib, the Python
and C kernels, and every machine that ever joins Numbat.


## CAPACITY — the three numbers (owner addendum)

**Hundreds or thousands of Numbat agents. TDLib won't be the limiting
factor — model-serving hardware will.**

Three distinct numbers:

1. **TDLib capacity**: Telegram advertises 25,000+ active bots per TDLib
   instance (README: 43,000+) — communications performance, not agent count.
2. **Numbat agent capacity**: agents don't each need their own bot or model
   copy. One gateway serves a whole population; all agents submit to one
   shared model server that Numbat schedules and prioritises.
3. **Hardware**: Pi 5 16GB (coordination: gateway, registry, scheduler,
   ledger, lightweight workers, routing) · Lappy RTX 3060 6GB / 40GB RAM
   (inference: shared model servers, decision model, coding/review agents,
   heavy workloads).

**Initial targets** (proposed, not measured limits): hundreds of registered
identities · 10-20 lightweight running agents · 1-3 concurrent heavy model
jobs · 1 Telegram gateway · the decision kernel shared by all agents.

Example population: 10 coding · 20 research · 10 reviewers · 10 sysadmin ·
20 business · 30 dynamically created specialists — all coordinated by
Numbat, sharing a much smaller compute pool.

**Build for hundreds from the beginning; run 10-20 actual workers.
Measure inference throughput, RAM, queue latency and task completion
before increasing concurrency.**


## FLEET MANAGER — manage agents like processes, not employees (owner addendum)

The big mistake would be 100 individual Telegram conversations coordinated
manually. **Numbat manages agents as a fleet; you manage Numbat.**

### Separate agents from running processes

An agent is a persistent identity; it does not need to be running. When
work arrives, Numbat starts or assigns a runtime; when work finishes, the
runtime stops; identity and history remain. Fleet states: registered (100) ·
active runtimes (12) · waiting (73) · suspended/retired (15). This is how
you get scale without enormous hardware.

### Six management organs (OS services, NOT six more AI agents)

1. **Agent Registry** — every identity: role, model, location, memory,
   capabilities, history, current state.
2. **Scheduler** — suitability, availability, cost, past performance.
3. **Runtime Supervisor** — start/stop/restart/suspend/migrate runtimes.
4. **Resource Manager** — GPU slots, RAM, CPU, model access, context
   limits, token budgets, concurrency.
5. **Authority Manager** — tool permissions, approvals, delegation limits,
   risk tiers, quarantine.
6. **Performance Manager** — reliability, completed work, errors, latency,
   cost, real task outcomes.

Deterministic software for management; decision models only where learned
judgement helps.

### Agent classes, not individual configuration

Templates: Researcher · Analyst · Coder · Reviewer · Operator · Monitor ·
Coordinator. A manifest:

```yaml
agent_id: coder.python
template: coder
model:
  preferred: qwen-local
  fallback: remote-model
capabilities:
  - repo.read
  - repo.diff
  - workspace.write
limits:
  max_concurrent_tasks: 2
  max_tokens_per_task: 16000
  max_runtime_minutes: 30
authority:
  maximum_risk: R2
  requires_gate: true
memory:
  namespace: agents/coder/python
```

Ten coders from one template — distinct identities and work histories.

### Temporary teams

Teams form when work requires them (parent task: fix scheduler bug →
Researcher root-cause → Coder fix → Tester experiments → Reviewer check →
Numbat records outcomes) and dissolve after. **A parent task can coordinate
children but CANNOT transfer its permissions — each child's capabilities
are independently checked by Numbat.**

### The scheduler's feedback loop

Assignment → Execution → Outcome → Ledger → Performance estimate → Better
assignment. The scheduler respects hard resource and policy constraints,
not just the highest score.

### Hard population limits (configurable policy, not prompt suggestions)

Max fleet size · max active runtimes · max children per task · max
delegation depth · max tokens per task · max runtime · max retries · max
risk tier. An agent requesting another agent makes a provisioning request;
**Numbat decides whether it gets one.**

### Telegram = the management console

Fleet-level commands only: /status /fleet /nodes /agents /agents active
/agents unhealthy /jobs /queue /resources /costs /approvals + /pause
/resume /quarantine /retire /trace task-1042 /why decision-90182. You get
exceptions, approvals and summaries — never 100 agents telling you
they are alive.

### Distribution

Pi 5 = control plane (gateway, registry, scheduler, supervisor, ledger
coordination, lightweight agents) · Lappy = compute plane (shared model
servers, decision inference, coding/research agents, GPU scheduling) ·
others = worker plane. The Pi manages the fleet; it doesn't run the whole
fleet's intelligence.

### The priority feature: health AND usefulness

Track: task completion rate · verified success rate · rework rate ·
latency · resource consumption · review rejection rate · calibration ·
incident rate. Discover that a cheap local agent beats an expensive remote
model on a category — that should influence the scheduler. **It should
never automatically expand that agent's permissions.**

### The subsystem

```
numbat-fleet/
    registry/    identities · manifests · templates
    scheduler/   task-routing · resource-allocation · priority-queues
    supervisor/  runtime-lifecycle · heartbeats · leases · recovery
    teams/       task-graphs · delegation · coordination
    resources/   gpu · cpu · memory · inference-slots
    policy/      population-limits · delegation-limits · capability-ceilings
    telemetry/   performance · health · utilisation
    protocol/    agent-messages · node-messages · task-events
```

The gate and ledger remain independent authorities; the fleet manager
never bypasses them.

### The first experiment

Fleet of 10 logical agents on 3 shared model backends, 100 varied jobs.
Measure: correct completion · allocation quality · resource contention ·
whether delegation improves results · failed-node recovery without task
loss · permission/budget escape attempts. Then raise identities to 100
with bounded model executions.

**The bigger idea: Numbat shouldn't be a system in which you manage
agents — it should be a system that manages its own population of
workers, with you setting objectives, boundaries and priorities. That is
when it behaves like an operating system rather than a collection of AI
assistants.**
