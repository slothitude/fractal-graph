# Numbat OS — from an agent dashboard to an operating system for an artificial workforce

*Owner-relayed architecture (consult), 2026-12-14. Extends VISION 1-8.
Canon.*

The future Numbat shouldn't look like a Godot application displaying
Telegram chats with buttons to start and stop agents. It should look like
a **living, observable, distributed operating environment**.

You give Numbat an objective. Numbat organises the work, assembles agents,
allocates machines and models, evaluates decisions, authorises actions,
observes outcomes and learns. You see the whole operation through Godot.
Telegram is one way to communicate with it. TDLib connects that world to
Telegram. Neither defines the operating system.

> **Humans define objectives and boundaries. Numbat organises the work.
> Agents perform the work. The authority kernel controls what may happen.
> The ledger records what actually happened.**

## 1. The future architecture — six systems, one principle

**Do not make Telegram the primary internal communication bus between
agents** — that would make Numbat dependent on Telegram's message model,
rate limits, identities and availability. TDLib becomes an external
communications adapter.

Human interfaces (Godot · Telegram · CLI · Web · Voice) → TDLib gateway +
other adapters → **Numbat event fabric** (typed messages · durable
delivery · correlation · replay · routing) → **control plane** (agent
registry · mission scheduler · node supervisor · resource allocator) →
**authority kernel** (decision model · policy · permissions · human
escalation) → **distributed execution fabric** (agent servers · models ·
tools · devices · external services) → **evidence ledger** (decisions ·
actions · provenance · outcomes · checkpoints).

Six systems, each with a defined contract, each independently replaceable:
communication · event delivery · agent coordination · decision and
authority · distributed execution · evidence and learning. That is how you
avoid one enormous application nobody can safely modify.

## 2. The biggest leap: Numbat manages MISSIONS, not chats

An ordinary agent framework starts with an agent and gives it a task.
Numbat starts with an objective and constructs an operation — a
**Mission**.

> "Investigate the scheduler, identify why interactive latency has
> deteriorated, propose a fix, test it and report the results."

**MISSION M-00142 (Running)**: 01 Investigation (complete) → 02
Hypotheses (complete) → 03 Implementation (running) → 04 Independent
testing (waiting) → 05 Review and decision (waiting).

Each step is a task with: objective · input data and provenance · required
outputs · completion criteria · allocated agent or worker class · resource
limits · permissions · dependencies · a durable outcome.

Agents work on tasks. Tasks belong to missions. Missions belong to an
operator or authorised parent process. **An agent can disappear, get
replaced or move machines without destroying the mission. The mission is
the durable thing. The agent is replaceable labour.**

## 3. Agents: persistent identities with temporary bodies

An agent is not a running LLM — it is a registered Numbat entity with a
persistent identity and defined purpose. Its runtime is whatever currently
performs the work. Four separate objects:

| Object     | Meaning                                        |
| ---------- | ---------------------------------------------- |
| Agent      | Persistent identity and role                   |
| Runtime    | A particular executing instance                |
| Model      | The inference engine being used                |
| Capability | What the runtime is permitted to do            |

One agent could use different models per operation, have several runtime
instances, suspend for months with history intact, or have a NON-LLM
implementation: a Python process, a local neural model, a remote service,
a hardware controller, or a human-operated service. **Numbat manages
workers, not assuming every worker is an LLM.**

Elastic populations: 200 registered identities · 25 eligible runtimes · 6
model servers · 8 GPU slots · a resource-aware scheduler. A mission
arrives, workers instantiate; the mission ends, unnecessary runtimes
disappear while identities remain.

## 4. The event fabric: the OS's nervous system

TDLib solves Telegram; it doesn't solve distributed coordination. A proper
internal event fabric for: agent.registered · agent.runtime.started/stopped ·
mission.created/planned/completed · task.offered/accepted/progress/
proposal/reviewed/outcome · decision.requested/returned ·
capability.requested/granted/revoked · node.connected/disconnected ·
resource.changed.

Each event: ID · timestamp · source · schema version · causal reference.
This enables whole-network reconstruction.

**Technology decision**: NATS JetStream (durable streams, acks, replay,
work-queue distribution) is worth evaluating as the transport. Temporal
shows long-running operations resuming across failures via recorded
histories. **Preference: Numbat's own task/decision state machines with a
durable event transport underneath; the hash-chained ledger stays the
authoritative evidence record.**

Reliability rule: at-least-once delivery means an event can arrive twice —
every operation needs an idempotency key, deduplication and explicit
completion acknowledgement. Never assume exactly-once because the bus is
durable. TDLib's ordered receive loop stays isolated in the Telegram
gateway, never inside Godot.

## 5. Godot: a window into the living system

Beyond seven dashboard screens: a **navigable operational world** where
the geometry represents Numbat's actual state. Not a game, not a pretend
spaceship — a serious interface.

**Five views**: 01 System (whole network: nodes, pools, missions,
communications, health) · 02 Fleet (every agent, runtime, node, model,
capability, history) · 03 Mission (task graphs, dependencies, assignments,
evidence, failures) · 04 Authority (decisions, proposed actions,
permissions, approvals, risk, violations) · 05 Time (replay the system's
history — follow a decision from request to real-world outcome).

**Hybrid interface**: 2D for dense tables/forms/queues/approvals ·
interactive graphs for relationships and mission dependencies · 3D for
node topology, physical environments, large-scale exploration · a timeline
for event history and replay. Godot manages the visualisation while
staying backend-independent (native WebSocket client, threading
constraints — keep network work off unsafe scene-tree operations).

## 6. A network of independent nodes

Design as though Numbat will eventually span hundreds of machines. Every
machine runs a node supervisor: cryptographic identity + trust domain +
node certificate · local supervisor (lifecycle, recovery) · resource
manager · local event journal (offline capture) · execution adapters ·
the Numbat node protocol (heartbeats, leases, task requests, signed
events).

```yaml
node_id: node.lappy
resources: {cpu: available, ram: 40GB, gpu: {type: RTX_3060, vram: 6GB}}
services: [model_server, decision_inference, coding_runtime, image_processing]
capabilities: [repository_access, local_inference, bounded_execution]
limits: {concurrent_model_jobs: 3, maximum_agent_runtimes: 20}
```

The scheduler sees what each node can actually do, not manually assigned
labels.

**Nodes survive disconnection**: Lappy loses the network → continues
permitted local work · records events locally · finishes tasks under valid
execution leases · stops requesting new authority · reconnects and
reconciles. **Offline autonomy is bounded by previously granted
authority.**

**Then federation**: another person runs their own Numbat — own agents,
models, machines, kernel, ledger, operator, policies. Yours and theirs
exchange task contracts without becoming one system: signed task
contracts · scoped data · evidence exchange. Neither trusts the other's
agents blindly — they trust specific contracts, identities and evidence
within an agreed scope.

## 7. Beyond software agents

The same identity/scheduling/authority infrastructure could eventually
manage software development, research systems, local AI inference,
industrial monitoring, robotics, sensors, autonomous vehicles, external
human contractors, other autonomous systems. For dangerous physical
machinery, conventional safety interlocks and certified control systems
remain independently responsible — **an AI model must never override
those controls.**

## 8. Measurable agent histories

An operational record per identity: tasks completed · verified successful ·
rejected · incomplete · specialities · reliability by category ·
calibration by decision type · cost · review acceptance · authority (R0,
R1-with-scoped-grants) · last evaluation. Keep separate: how good the agent
is · how confident · what permissions · whether independently verified.
**An excellent coding agent does not automatically become an authorised
system administrator.**

## 9. Numbat improves its own organisation

With millions of decision/outcome records: which model suits which
category · when delegation helps · how many reviewers are worthwhile ·
what runs on the Pi · which decisions are miscalibrated · local vs remote
balance · which workflows produce waste · which agents to retire.

The controlled improvement loop: **Ledger evidence → performance analysis
→ candidate model/policy (trained OUTSIDE the live authority path) →
evaluation (replay, adversarial, held-out) → controlled rollout (shadow →
limited → monitored → rollback)**. Improvement does not grant authority: a
new decision model could improve scheduling while remaining unable to
change the gate's permission rules. *The model proposes. Policy
determines. The ledger provides evidence.*

## 10. The Control Deck feel

Four persistent regions: left (system navigation: system/missions/fleet/
nodes/communications/authority/ledger/experiments) · centre (the current
operational world: network map, mission graph, resource map, timeline) ·
right (selected object: agent, machine, mission, decision) · bottom (live
event stream). Navigate whole system → node → agent → runtime → task →
decision → action → outcome; every level traceable.

**Operational zoom**: zoom changes the LEVEL OF INFORMATION, not camera
distance. Highest: whole network. Zoom into Lappy → workloads. Into an
agent → runtime and assignment. Into a task → operations. Select an
operation → the exact decision, authorisation and evidence. The visual
hierarchy represents actual object relationships.

**Simulation mode**: two modes — Live (the real OS) and Simulation (a
proposed change on a recorded/synthetic environment: hypothetical GPU
capacity, node availability, agent population → observe the scheduler).
Compare 10 vs 100 identities, one large vs multiple specialised models,
fixed vs decision-model scheduling, one vs independent reviewers, local
vs remote placement. **Simulation must never be mistaken for live
execution** — data source and mode unmistakable. Godot becomes an
experimental laboratory, not merely a control panel.

## 11. The committed technical architecture

| Service            | Owns                                     |
| ------------------ | ----------------------------------------- |
| `numbat-kernel`    | Typed decisions and policy contract       |
| `numbat-gate`      | Capability grants and action enforcement  |
| `numbat-ledger`    | Immutable evidence and outcomes           |
| `numbat-fabric`    | Internal event transport                  |
| `numbat-missions`  | Durable mission and task state            |
| `numbat-fleet`     | Agent identity, population and scheduling |
| `numbat-node`      | Local runtime supervision                 |
| `numbat-modeld`    | Model access and inference scheduling     |
| `numbat-telegramd` | TDLib integration                         |
| `numbat-api`       | Authenticated external interface          |
| `numbat-deck`      | Godot control and visualisation           |

Deliberate separation: the fleet manager doesn't execute agent tasks; the
model server doesn't decide permitted actions; the Telegram service
doesn't own mission state; Godot doesn't own system state; the gate
doesn't depend on the UI being online; the ledger doesn't depend on
Telegram remaining available.

**The six contracts to define before adding functionality**: Identity ·
Task · Event · Decision · Capability · Evidence. These survive changes to
languages, model providers, Telegram, Godot and hardware.

## 12. Six generations, each ending with a working product

1. **Control Deck** (build next): one installation — TDLib gateway,
   authenticated API, Godot cockpit, live events, Telegram, agent status,
   task view, approvals. Proof: a Telegram request becomes a
   ledger-recorded task, executed by an agent, visible in Godot.
2. **Fleet**: real identities, templates, supervisors, task leases, shared
   model servers. Proof: 100 identities managed with bounded runtimes.
3. **Distributed**: Pi control + Lappy inference, signed messages, local
   journals, recovery. Proof: disconnect/reconnect without losing mission
   state or duplicating consequential work.
4. **Self-organising missions**: dynamic task graphs, temporary
   specialists, independent review, outcome-driven scheduling. Proof:
   allocation demonstrably improves measured outcomes.
5. **Federated**: independent installations exchange signed work contracts
   and evidence. Proof: two installations complete a delegated mission
   with separate identities, ledgers, boundaries.
6. **Beyond the desktop**: mobile, sensors, robotics, devices. Proof: a
   real-world workflow observed, coordinated, audited, physical safety
   protected by independent controls.

## 13. The constitution — five principles protected at all costs

1. **The OS must outlive its interface.** Godot crashes, Telegram
   disconnects — Numbat continues permitted operations and preserves state.
2. **An agent is never its own authority.** No model, agent, team or node
   grants itself permissions.
3. **Every consequential action is traceable** — why it happened, who
   proposed, which policy allowed, what resulted.
4. **No component owns the whole system.** Telegram, Godot, the model
   server, scheduler, agents — all replaceable.
5. **Numbat improves without silently changing its rules.** Models,
   schedules, strategies evolve; the authority boundary remains
   independently controlled.

## The destination

**NUMBAT OS — a distributed operating system for autonomous work. One
operating system. Many machines. Many models. Many agents. One coherent
authority and evidence system.**

Strongest recommendation: the next major milestone is **Mission + Fleet +
Godot** — not a more sophisticated Telegram interface. The first major
demonstration: open Godot, describe an objective, Numbat creates a
mission, assembles a temporary workforce from registered agents, allocates
resources across machines, coordinates execution, obtains independent
reviews, gates consequential actions, records results. Inspect the entire
operation afterwards.

**Numbat becomes the thing that manages the workforce, rather than being
another member of the workforce.**
