# Numbat Control Deck — Godot as the cockpit of Numbat OS

*Owner-relayed design (consult), 2026-12-14. Extends VISION-7 and the
numbat-godot dock (which is this design's seed). Canon.*

**The architectural decision: Godot is not responsible for running
Telegram, managing agent processes, or making authorization decisions.**
It is the live visual interface to the whole Numbat system — the cockpit.

## 1. Overall architecture

```
Telegram (human operator · agents · groups · messages)
   ↓
numbat-telegramd (TDLib service: sessions · updates · auth · transport)
   ↓
Numbat OS (router · scheduler · decision kernel · ledger)
   ↓
Godot — Numbat Control Deck (visual interface · fleet · approvals ·
monitoring)
   ↓
Agent execution nodes (Pi 5 control/gateway · Lappy inference/workers)
```

Godot communicates through an authenticated API: **WebSocket for live
events and notifications; HTTP for queries, configuration and history.
Commands go through Numbat's authority kernel.** Godot 4's native
WebSocketPeer supports async connections and polling — a good fit for a
constantly updating control interface.

## 2. The interface: technical operations-console aesthetic

Spacecraft control room meets Linux system monitor. Five permanent areas:
header (NUMBAT OS / SYSTEM ONLINE / gateway status) · left navigation ·
central workspace · right-side inspector · bottom event stream.

## 3. The seven screens

**A. Overview** — the system at a glance: Telegram connection · nodes ·
active agents · queued jobs · running model workloads · pending approvals ·
recent ledger events · resource utilisation. *The screen you leave open.*

**B. Agent Fleet** — hundreds of agents, three views: fleet map (agents as
nodes grouped by machine/team/task) · fleet table (identity, runtime,
model, current task, performance) · agent inspector (identity, memory,
permissions, runtime, work, history). An agent doesn't have to be running
to appear — its identity stays registered.

**C. Telegram** — conversation list · message timeline · agent/identity
info · origin and routing info · related task and ledger references. Every
message displays its kind: HUMAN COMMAND / AGENT MESSAGE / SYSTEM EVENT /
APPROVAL REQUEST.

**D. Work Queue** — Kanban/graph: Waiting → Offered → Leased → Running →
Review → Blocked → Complete. Click a job for parent task, children,
allocated agents, progress, decision history.

**E. Approvals — the authority centre** (deliberately different from the
others). Every proposed action shows: who proposed · parent task · exact
operation/command digest · risk assessment · requested capabilities ·
decision and evidence · whether human intervention is required. Godot
submits the approval decision to Numbat; **Numbat verifies it and issues
the actual authorization. No Godot button directly executes a shell
command.**

**F. Ledger** — Numbat's distinctive character. Select an event and trace:
human request → Telegram message → task → agent assignment → model
decision → gate → execution → outcome. Visual causality graph, traceable
forwards and backwards.

**G. Nodes** — every Numbat machine: CPU/RAM · GPU + VRAM · model servers ·
agent runtimes · network · local journal status · health. Select Lappy, Pi
or any remote machine and inspect its workloads.

## 4. TDLib integration

**Never TDLib directly in GDScript.** TDLib is async and requires a single
receive loop preserving update order (dedicated thread per its docs).

| Approach | Recommendation |
|---|---|
| TDLib inside GDExtension | Later, optional |
| Separate TDLib daemon | **Start here** — Telegram must keep operating when Godot closes |

## 5. The communication contract — get this right before the interface

**Godot should never understand raw TDLib formats. It understands Numbat
events and commands.** The gateway converts:

```json
{"v": 1, "type": "telegram.message.received", "event_id": "evt-1042",
 "source": "telegram", "principal": "operator", "chat_id": "123456",
 "message_id": "789", "text": "Inspect scheduler experiment",
 "received_at": "2026-12-14T15:30:00+10:00"}
```

Godot receives the simplified UI event:

```json
{"type": "ui.notification", "category": "telegram",
 "title": "New operator request",
 "description": "Inspect scheduler experiment", "reference": "evt-1042"}
```

API: `GET /api/v1/fleet` · `GET /api/v1/nodes` · `GET /api/v1/tasks` ·
`GET /api/v1/ledger/events` · `WS /api/v1/events` · commands
(`command.agent.pause` · `command.agent.resume` · `command.task.cancel` ·
`command.telegram.send` · `command.approval.resolve`). Every command gets
a request ID; the response carries its decision ID and eventually the
resulting ledger event ID — **Godot can display the complete chain.**

## 6. Authorization flow

Telegram account setup is its own screen: gateway status (not
authenticated → connected), connection type (bot session for Numbat
orchestration first; user session only if needed). Credential entry is
handled by the trusted Numbat service and secret store — never retained in
the Godot project.

## 7. What to build first

Not all seven screens at once. Make a working slice from Telegram to
Godot: (1) TDLib daemon — start, authenticate one identity, receive a
message · (2) Numbat event adapter — typed event, recorded in the ledger ·
(3) Godot connection manager — WebSocketPeer, non-blocking · (4) Telegram
panel · (5) command round-trip — Godot → Numbat → TDLib → record · (6)
fleet integration. **First acceptance test**: send a Telegram message, see
it in Godot, create a Numbat task from it, assign an agent, receive its
result, inspect the complete history in the ledger — **all without Godot
ever communicating directly with an agent model.**

## 8. The name and the principle

**Numbat Control Deck — the human interface to Numbat OS.** Eventually it
shows the entire OS as a living network: messages entering, agents
appearing and disappearing, jobs splitting into subtasks, models allocated,
decisions assessed, permissions granted or denied, results flowing into
the ledger.

**The visual interface is not the source of truth. It is a live projection
of the actual Numbat state.** TDLib talks to Telegram. Numbat runs the
operating system. Godot lets you see and control it. The Pi 5 owns the
always-on Telegram gateway and control plane; Lappy is the primary
inference node.

Existing seed: `qa/numbat-godot/` (dock + HTTP seam + headless batch edits
+ verify suite) implements the first increment of this design.


---

# PART II — THE LIVING WORLD: from dashboard to operating environment

The future Deck shouldn't look like a Godot app displaying chats with
start/stop buttons. It should look like a **living, observable,
distributed operating environment**: you give Numbat an objective, it
organises work, assembles agents, allocates machines and models, evaluates
decisions, authorises actions, observes outcomes and learns. You see it
all through Godot.

> Humans define objectives and boundaries. Numbat organises the work.
> Agents perform the work. The authority kernel controls what may happen.
> The ledger records what actually happened.

**Design principle change**: Telegram is NOT the primary internal bus
(that would make Numbat dependent on Telegram's message model, limits,
identities, availability). TDLib becomes an external communications
adapter. Numbat gets its OWN internal event fabric: typed messages,
durable delivery, correlation, replay, routing. Six systems with defined
contracts, each independently replaceable: communication · event delivery
· agent coordination · decision/authority · distributed execution ·
evidence/learning.

## THE BIGGEST LEAP: Numbat manages MISSIONS, not chats

Ordinary frameworks start with an agent and give it a task. Numbat starts
with an OBJECTIVE and constructs the operation — a Mission: persistent,
decomposed into tasks (objective, provenance, outputs, completion
criteria, agent class, limits, permissions, dependencies, durable
outcome). Agents work tasks; tasks belong to missions; missions belong to
an operator. **The mission is durable. The agent is replaceable labour.**

## Agents: persistent identities, temporary bodies

Four separate objects: Agent (persistent identity+role) · Runtime
(executing instance) · Model (inference engine) · Capability (what
permitted). One agent can use different models per operation, have several
runtimes, suspend for months, or be NON-LLM (a Python process, a hardware
controller, a human-operated service). Numbat manages WORKERS, not
assuming every worker is an LLM.

Elastic populations: 200 identities · 25 eligible runtimes · 6 model
servers · 8 GPU slots. Mission arrives → workers instantiate. Mission
ends → runtimes disappear, identities remain.

## The event fabric: the OS nervous system

Typed events (agent.registered, mission.created, task.offered/accepted/
progress/proposal/reviewed/outcome, decision.requested/returned,
capability.requested/granted/revoked, node.connected/disconnected,
resource.changed) with ID, timestamp, source, schema version, causal
reference → whole-network reconstruction. Transport evaluation: NATS
JetStream (durable streams, acks, replay) as the fabric; Numbat's own
task/decision state machines on top; the hash-chained ledger stays the
authoritative evidence. Reliability rule: at-least-once ⇒ idempotency
keys, dedup, explicit acks. TDLib's ordered receive loop stays isolated
in the Telegram gateway.

## Godot: five views of the living system

01 System (whole network) · 02 Fleet (agents/runtimes/nodes/models/
capabilities/history) · 03 Mission (task graphs, dependencies, evidence,
failures) · 04 Authority (decisions, permissions, approvals, risk,
violations) · 05 Time (replay history — follow a decision from request to
real-world outcome).

## Operational zoom

Whole system → installation → machine → fleet → agent → runtime →
mission → task → decision → action → outcome+evidence. One navigable
information environment, not ten disconnected pages.

## Mission control without being a game

Manage hundreds of agents through mission planning, resource allocation,
dependencies, assignments, authority boundaries, live events,
performance. Drag a mission into a workspace, inspect the task graph,
allocate workers, watch execution. Suggested teams from measured
performance. **The agents do real work, costs are real, outcomes are
recorded — that's the difference from a strategy game.**

## Simulation laboratory

A virtual copy of the environment: different scheduler policies, smaller
contexts, model server loss, doubled fleet, unreliable workers, changed
authority thresholds, GPU contention. Run 100 simulated missions, compare
policies, visualise. Killer feature: actual historical behaviour vs
simulated alternative vs proposed policy vs eventual real performance —
the ledger already has the natural home for outcomes.

## Visual debugger for autonomous intelligence

Select a failed mission → reconstruct what the system knew, agents
involved, proposals, decision model output, gate permission, execution,
outcome. Navigate backwards. Select a decision: "what would have happened
with the second-best option?" — **a simulation branching from a
historical checkpoint, not a rewrite of the record.**

## Agent ecology (operational metaphor, not literal life)

Different agent classes with different visual identities; missions
attract suitable agents; workflows as food chains of dependencies;
contention as environmental pressure; specialisation as accumulated
performance; failed tasks as disrupted pathways; successful teams as
repeatable patterns.

## Ledger as navigable universe

Missions as regions · tasks as connected structures · decisions as
events · outcomes linked to their decisions · agents with historical
trajectories · events linked to cryptographic evidence. Navigate time AND
relationships. **The spatial representation is a projection of the
ledger; it never becomes the ledger itself.**

## Physical-world control room

Pi devices, servers, model hosts, cameras, industrial equipment, robots,
vehicles, installations — select a machine, inspect status/telemetry/
maintenance/permitted operations. For physical machinery: independent
hardware safety interlocks and certified controllers remain in charge of
safety-critical functions; the Numbat interface never becomes the safety
mechanism.

## Federation

Home / Workshop / Research / Business / Remote / Industrial Numbats —
separate territories in a larger network, exchanging signed task
contracts and evidence without surrendering local authority. See which
installation owns a task, where it executes, who approves its actions.

## The interface builds itself

Describe a view → Numbat resolves data requirements → the UI system
chooses permitted components → constructs layout from a validated schema
→ Godot renders → save as a reusable workspace. A visual query language
for the OS — no new screens programmed.

## THE BIGGEST IDEA: an operating environment for DECISIONS

Numbat organises objectives · tasks · decisions · authority ·
capabilities · resources · agents · evidence · outcomes. The operator
asks: what needs doing? what's happening? what's blocked? what needs my
authority? what resources exist? which strategy performs best? what did
the system learn? can I prove what happened?

## Five operating modes (same application)

COMMAND (operate the fleet) · WORLD (explore spatially) · LABORATORY
(test policies/strategies) · CHRONICLE (history, replay, evidence) ·
STUDIO (construct workspaces and tools).

## Three foundations to build

A. Visual engine (components, tweens, shaders, procedural renderer,
camera, inspectors) · B. Operational engine (API, event stream, fleet/
mission state, authority requests, ledger refs, snapshots) · C.
Experimental engine (historical replay, isolated simulation, policy
comparison, performance visualisation, workspace construction).

Progression: beautiful interface → live operating environment →
navigable world → time machine → laboratory → federation → general
control environment.

## OS identity

Boot sequence · system clock and operational calendar · persistent
command interface · multiple workspaces · window management · global
search · notification centre · task switcher · live/replay/simulation
modes · configurable workspaces · keyboard-driven navigation ·
multi-monitor. **The operator should feel like they're entering Numbat,
not visiting a web application.**

## THE NAME: NUMBAT DECK — the visual operating environment for Numbat OS

> A place where autonomous systems become visible, understandable,
> navigable and governable.

The novel part is not the graphics — it's the connection between a
decision model, an authority system, distributed execution, real outcomes
and an immutable evidence history, all in one navigable environment.

**Architectural decision NOW: build the Deck as a general-purpose
visualisation and interaction engine, not Numbat-specific screens.**
Then every future system — Mortar, AION, the agent fleet, local model
infrastructure, physical devices — becomes another world inside the same
interface.
