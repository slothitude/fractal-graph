# JEV-UNIX: an operating system made of decisions

*Founding vision — owner-authored 2026-12-13. Side project in the QA repo.*
*Status: vision only — nothing built yet. First milestone at the bottom.*

I think there's a much bigger idea here than simply replacing a UNIX kernel with an AI.

**What happens when we stop treating an operating system as a collection of programs and start treating it as a continuously operating decision system?**

The computer becomes an environment. Hardware, memory, processes, files, users and events become the world it observes. Its operating system is the model that determines what should happen next.

The 1975 UNIX V6 design gives us an extraordinary starting point: a relatively compact, understandable set of operating-system responsibilities. But instead of reproducing its procedural implementation, we use it as a specification of what an operating system must accomplish.

The goal:

> Build an operating system in which the primary mechanism of control is a trained decision model, not a conventional kernel full of hand-written policies.

I'm going to call the proposed architecture **JEV-UNIX** for now.

## 1. The fundamental inversion

Consider how a conventional OS works.

A program requests an operation. The kernel follows predetermined code paths, applies rules, selects resources and executes the operation.

In JEV-UNIX:

1. Something happens in the computer.
2. The OS reconstructs the current state.
3. It generates a set of possible decisions.
4. The decision model evaluates those choices.
5. The execution environment validates the result.
6. An action occurs.
7. The outcome enters the Ledger.
8. The next decision is made using the updated state.

That is the operating system's fundamental loop.

## The JEV operating loop

**WORLD** — Hardware · memory · devices · applications · users

**PERCEPTION** — Observe events and construct state

**DECISION MODEL** — *Which action should happen?* Typed questions · probabilities · confidence

**AUTHORITY AND EXECUTION** — Validate permissions, resources and action constraints

**LEDGER** — Record decision, action, outcome and provenance

Updated state becomes the next decision's input.

The important architectural point: execution is not eliminated. It becomes subordinate to decision-making. A decision model cannot directly perform a DMA transfer, change a page-table entry or execute a CPU instruction by expressing an intention. Those operations still need a small, deterministic execution substrate. But the model determines *which operations should occur, when, why and under what conditions*. That separation could be the defining characteristic of this OS.

## 2. What we take from UNIX

We should not throw away the lessons in UNIX V6. We reinterpret its responsibilities.

| UNIX V6 concept   | JEV-UNIX interpretation              |
| ----------------- | ------------------------------------ |
| Kernel            | Decision environment                 |
| Scheduler         | Resource allocation decisions        |
| Process           | Persistent task entity               |
| Fork              | Decision to create a task branch     |
| Exec              | Change task's execution objective    |
| Signals           | Events requiring decisions           |
| System calls      | Typed decision requests              |
| Filesystem        | Persistent knowledge and objects     |
| File descriptors  | Resource capabilities                |
| Memory management | Allocation and reclamation decisions |
| Permissions       | Authority and policy decisions       |
| Shell             | Human-to-OS decision interface       |
| Pipes             | Data and event relationships         |
| Device drivers    | Deterministic hardware adapters      |

This is more than renaming components. A conventional scheduler has a fixed algorithm deciding which process receives CPU time. A JEV scheduler can evaluate priorities, deadlines, dependencies, resource scarcity, previous outcomes and competing objectives. The decision space becomes explicit.

## 3. The decision model becomes the kernel

The JEV kernel doesn't need a large collection of hard-coded rules describing every situation. It needs a way to represent situations as states and possible actions as explicit alternatives.

For example, four runnable tasks:

| Task         | Priority | CPU demand | State    |
| ------------ | -------- | ---------- | -------- |
| Terminal     | 8        | Low        | Waiting  |
| File service | 6        | Medium     | Runnable |
| Compilation  | 4        | High       | Runnable |
| Backup       | 2        | Medium     | Runnable |

The OS presents the decision model with a question: *Which task should receive the next execution opportunity?*

```json
{
  "type": "choice",
  "options": ["terminal", "file_service", "compilation", "backup"]
}
```

The model returns a probability distribution. The harness chooses only from the permitted options.

But the model can also be asked: Is the terminal response overdue? Is the compilation task starving? Should backup be suspended? Is the current resource allocation still appropriate? Should a task be divided into smaller tasks?

### A decision vocabulary for the OS

| Type   | Purpose               | Example                       |
| ------ | --------------------- | ----------------------------- |
| Noul   | Binary decision       | Is this task safe to execute? |
| Choice | Select an alternative | Which task receives CPU?      |
| Score  | Ordered assessment    | How urgent is this request?   |

Output = probabilities, not generated instructions. The model doesn't get to invent a new system call or manufacture a hardware operation. The OS presents the available choices. That gives us the defining property:

**The model decides what to do; the execution environment determines what it is actually allowed to do.**

### Confidence is not optional

The JevAgentHarness research is particularly relevant here. It found that isolated decision accuracy does not reliably translate into successful control of a running agent. One tested model reached 69.5% task success, and delegating tool choices without fitted confidence thresholds reduced success by 19 percentage points. The research therefore calibrates decisions against actual trajectories and uses an LLM fallback when confidence is insufficient.

For an operating system:

- Every decision category gets its own calibration.
- Every decision records its confidence and alternatives.
- High-risk decisions require stronger evidence.
- Low-confidence decisions trigger an alternative policy.
- The system measures whether the decision actually achieved its objective.

The OS must learn when not to trust its decision model.

## 4. Reconstructing the entire operating system: eight organs

**01 — Perception** — Hardware events, task state, input, sensors, time, telemetry.
**02 — World model** — Processes, resources, objects, dependencies, relationships, current state.
**03 — Decision engine** — Noul, choice, score, confidence, arbitration, delegation.
**04 — Authority** — Capabilities, permissions, invariants, isolation, transaction approval.
**05 — Execution** — CPU, memory, devices, storage, networking, system operations.
**06 — Ledger** — Complete decision history, provenance, outcomes, reconstruction.
**07 — Learning** — Calibration, experience, policy changes, model updates, evaluation.
**08 — Interface** — Shell, applications, services, users, external environments.

Logical responsibilities — could emerge as decision services and deterministic mechanisms.

### Organ 01: Perception

Hardware interrupts, CPU availability, memory pressure, disk activity, network events, user requests, application state, task completion, failures, timeouts. Instead of every subsystem acting independently, events become observations of a shared environment.

### Organ 02: World model

A representation of the computer richer than a conventional process table:

```
WORLD
 +-- CPU      (available capacity, current execution)
 +-- MEMORY   (available regions, allocated regions, ownership)
 +-- TASKS    (task A, task B, task C)
 +-- STORAGE  (files, directories, open handles)
 +-- EVENTS   (pending, completed, failed)
```

Every object has state, relationships, ownership and history. The OS isn't just asking what should run next — it asks what should happen to the entire system.

### Organ 03: Decision engine

Not one enormous question — a hierarchy:

- Global decisions: What should the system accomplish?
- Domain decisions: What should happen to memory, CPU, storage, networking?
- Operational decisions: Which permitted operation should happen next?
- Recovery decisions: What should happen after failure?

A global decision might be "preserve interactive responsiveness"; the CPU organ then favours terminal work while the memory organ postpones a large compilation allocation. Engines need to coordinate — otherwise one optimises CPU while another creates a memory deadlock.

### Organ 04: Authority

Separate from the decision model. A model can recommend; it cannot grant itself permission. Every action has a capability requirement, resource constraint and validation procedure. This is the trust boundary.

### Organ 05: Execution

The decision model might select `ALLOCATE_MEMORY(task_17, 4096)`; the executor checks parameters, validates the reservation, calls the mechanism, reports the result. No free-form model-generated code runs inside the privileged kernel.

### Organ 06: Ledger

Not merely a log file — the trajectory of the operating system:

```
EVENT 000001  observation: task_17 requested memory
EVENT 000002  decision: approve allocation
EVENT 000003  authority: permitted
EVENT 000004  execution: allocation successful
EVENT 000005  result: memory pressure increased
EVENT 000006  subsequent decision: deprioritise backup
```

State reconstructs from events + verified snapshots. The future is not stored — it is evaluated through simulation. The present is reconstructed from the Ledger plus live observations. A temporal dimension conventional OS architectures don't make explicit.

## 5. Processes become goals: the task entity

```
TASK
 +-- Identity
 +-- Objective
 +-- Current state
 +-- Dependencies
 +-- Required resources
 +-- Available capabilities
 +-- Historical trajectory
 +-- Success criteria
 +-- Pending events
 +-- Current execution context
```

A task can be a running application, a file transfer, a maintenance operation, a compilation, a user request, an ongoing system objective.

**Fork becomes a decision about branching** — whether independent work should separate, whether dependencies permit parallelism, whether resources justify another task. The deterministic layer still creates the actual execution contexts.

**Exec becomes an objective transition** — the task's objective changes, context replaced, transition recorded.

**Signals become decision events** — `EVENT: RESOURCE_PRESSURE / SOURCE: MEMORY / SEVERITY: HIGH / AFFECTED_TASK: compilation` — the model evaluates suspend / reduce / terminate / preserve. Some events still need mandatory immediate responses (fatal hardware errors) — handled by the trusted substrate.

## 6. Memory becomes a managed resource economy

Allocation and reclamation become resource decisions. Inputs: current allocation, requested memory, expected duration, task importance, dependencies, recent behaviour, available memory. Decision space: Allocate / Defer / Reclaim / Swap / Compress / Suspend / Deny.

**Memory allocation could become predictive** — recognising a task will likely request another 500MB and preparing resources ahead. Prediction, not guarantee.

Essential limitation: page tables, address translation, fault handling and protection need deterministic implementations. The model decides allocation policy; it must never bypass the MMU or invent arbitrary mappings.

## 7. Filesystem becomes an object-and-relationship world

Keep the hierarchical namespace interface; represent the underlying environment as a graph of objects and relationships (SOURCE → generated-from → BUILD → produces → EXECUTABLE → launched-by → TASK).

"Remove the old build files" — the model identifies candidates, determines obsolete/referenced/needed, selects a permitted action; the storage engine validates and executes. Two views: traditional (files, paths, handles) and decision view (objects, dependencies, provenance, purpose). POSIX still works so conventional programs needn't know.

## 8. The CPU scheduler becomes a resource allocator

CPU allocation as a repeated decision problem. Compact snapshot in, choice out:

```json
{
  "event": "cpu_allocation",
  "runnable_tasks": [
    {"id": "terminal", "urgency": 9, "waiting_time": 12},
    {"id": "compile",  "urgency": 4, "waiting_time": 120},
    {"id": "backup",   "urgency": 2, "waiting_time": 300}
  ],
  "available_actions": ["run_terminal", "run_compile", "run_backup"]
}
```

The executor gives the selected task a bounded CPU allocation; the next scheduling point observes the result and decides again.

### The fundamental timing issue

Never call the model per instruction or per interrupt. Three timescales:

| Timescale                 | Control                                  |
| ------------------------- | ---------------------------------------- |
| Nanoseconds–microseconds  | CPU and hardware mechanisms              |
| Microseconds–milliseconds | Deterministic critical kernel operations |
| Milliseconds–seconds      | JEV resource and policy decisions        |

The model decides at meaningful scheduling boundaries. Hard real-time keeps guaranteed deadlines in the deterministic subsystem — a probabilistic decision is never the sole guarantee.

## 9. The authority model

A decision model is not a security boundary. Every action has an authority description:

```
ACTION: Action ID · Required capability · Resource requirements · Preconditions
        · Maximum permitted scope · Reversibility · Risk classification · Constraints
```

`DELETE_OBJECT(file_172)` → authority checks: delete permission? object exists? protected? depended on? reversible? state changed since decision? Then a four-step transaction:

1. **Propose** — JEV selects from the permitted action set.
2. **Validate** — authority, preconditions, invariants.
3. **Commit** — deterministic executor performs it.
4. **Verify** — resulting state observed, written to the Ledger.

Decisions link to the state version they were based on — otherwise competing decisions act on stale information. Essential for concurrency.

## 10. The Ledger becomes the OS's memory of itself

Six months in, JEV-UNIX maintains a continuous history of *why its current state exists*. Every transition has a provenance chain: OBSERVATION → STATE RECONSTRUCTION → DECISION QUESTION → ALTERNATIVES → PROBABILITIES → SELECTED DECISION → AUTHORITY CHECK → EXECUTION → OUTCOME.

The Ledger is immutable in its historical meaning: new events are appended; corrections are new events. Snapshots accelerate reconstruction. The system distinguishes: what was observed / inferred / predicted / what actually happened / what remains unknown — so a wrong prediction never becomes accepted truth.

## 11. Time and prediction

**Past** = Ledger (what happened?) · **Present** = World model (what is happening?) · **Future** = Simulation (what could happen?)

Memory pressure with three candidate responses (suspend compilation / reclaim cache / swap application) — evaluate expected consequences, score against objectives, choose. The model isn't simulating the computer; a simulator provides predicted outcomes and the model chooses among them. Monte-Carlo-style lookahead without expensive per-call simulation.

## 12. One decision model or many?

Start with one model interface, not necessarily one instance. A single global model sees everything — elegant, but state space explodes. Alternative: domain-specialised organs (CPU / MEMORY / STORAGE / TASKS / NETWORK / SECURITY) sharing one world model and Ledger, with a global authority resolving conflicts — e.g. CPU wants to run a compilation, memory wants to reclaim, storage wants to flush — individually reasonable, jointly disastrous. Implement domain-specialised questions first, then test whether one shared model handles them.

**One model is not one system**: weights hold learned decision behaviour; world model = present; Ledger = history; simulation = futures; executor changes the machine. The model never needs to be a giant database.

## 13. Could the OS operate with JEV alone?

Formal design requirement — two configurations:

- **Strict JEV mode**: all discretionary policy decisions go through the JEV engine. No generative LLM invents missing answers or writes execution instructions. Insufficient confidence → abstain → defer / reject / predefined safe action.
- **Hybrid research mode**: JEV + System 2 reasoning model for unusual situations, planning, diagnostics, decomposition.

Build strict JEV mode first. A pure decision model can't invent arbitrary programs — it chooses from an environment-defined action space. That restriction is the experimental strength: it defines exactly what "an OS built from decisions" means. The action space expands over time through new capabilities.

**The biggest technical problem: state explosion.** Never ask "which of 50,000 operations?" — navigate a decision graph: SYSTEM EVENT → WHICH DOMAIN? → WHICH OBJECT? → WHICH OPERATION? → WHICH PARAMETERS? → PERMITTED? → EXECUTE. Each question reduces the space; one decision's output feeds the next.

## 14. The bootstrapping problem

A model can't decide before its inference engine runs. Two environments:

**The substrate** (small, mostly deterministic): booting, loading the model, CPU/memory init, interrupts, address spaces, executing validated operations, restarting failed components.

**The JEV environment**: constructing state, operational decisions, resource management, coordination, failure handling, trajectory.

Not cheating — even a traditional OS depends on CPU instructions, MMUs, firmware. Eventually JEV could control nearly every meaningful policy while the substrate provides the irreducible mechanisms.

**Could the model live inside the OS?** Yes — a resident decision service: weights, runtime, state encoder, decision protocol, calibration data, action registry, ledger access. It must decide without internet connectivity. A remote Jev API is a research instrument, not an OS foundation.

## 15. What could go wrong?

| Failure              | Consequence               | Required defence                        |
| -------------------- | ------------------------- | --------------------------------------- |
| Incorrect decision   | Bad resource allocation   | Outcome verification                    |
| Low confidence       | Unreliable action         | Abstention                              |
| Model drift          | Degrading performance     | Frozen model versions and evaluation    |
| Starvation           | Tasks never execute       | Measured fairness constraints           |
| Decision oscillation | Repeatedly changing plans | Hysteresis and commitment windows       |
| Deadlock             | Tasks block each other    | Dependency graph and deadlock detection |
| Stale state          | Invalid operation         | State-version validation                |
| Malicious input      | Manipulated decisions     | Treat external data as untrusted        |
| Model crash          | Decision service stops    | Watchdog and safe mode                  |
| Ledger corruption    | Unreliable reconstruction | Checksums, snapshots and recovery       |

Subtle one: locally-optimal decisions compounding into a globally worsening machine (interactive task always looks urgent → maintenance starves forever). Evaluate whole trajectories, not just individual decisions — exactly the Jev research's isolated-decisions vs trajectories vs live-completion distinction.

## 16. The actual research project

Don't start with a bootloader. Start with a **virtual operating system** to determine whether JEV can run a computer — architecture evaluation independent of hardware.

**Phase A — Create UNIX as an environment.** V6 concepts in a deterministic simulator: processes/contexts, CPU allocation, memory, files/directories, pipes, events/interrupts, syscalls, permissions, devices, failure conditions. Conventional implementation = baseline behaviour. The simulator is the experimental computer.

**Phase B — Make JEV the scheduler.** Same workloads to conventional and JEV schedulers. Measure: completed tasks, CPU utilisation, average response time, tail latency, starvation, resource efficiency, decision latency, confidence calibration. JEV starts in **shadow mode** (recommends, doesn't control), then takes control in a controlled environment.

**Phase C — Give JEV control of the OS.** One decision domain at a time: (1) CPU scheduling, (2) memory allocation, (3) task creation/termination, (4) filesystem, (5) I/O scheduling, (6) resource arbitration, (7) system recovery, (8) multi-task coordination. Proceed on measured results, not apparent intelligence.

**Phase D — Bootable JEV OS.** x86-64 under QEMU first. POWER ON → BOOTLOADER → MINIMAL SUBSTRATE → LOAD JEV MODEL → INITIAL WORLD MODEL → DECISION ENGINE → TASK ENVIRONMENT → MOUNT STORAGE → JEV-UNIX. Progressively replace conventional policy with decision-driven alternatives, retaining UNIX-compatible interfaces.

## 17. How we use the 9,000 lines

Don't translate source lines into decisions. Functional decomposition per subsystem: what problem does it solve / information needed / state maintained / decisions made / actions possible / invariants / failure behaviour — then convert responsibilities into decision contracts.

| UNIX responsibility | JEV research question                                              |
| --------------------| ------------------------------------------------------------------ |
| Scheduling          | Can learned decisions outperform traditional policies?             |
| Fork                | Can the model coordinate task branching?                           |
| Memory allocation   | Can it manage competing resource demands?                          |
| Buffer cache        | Can it optimise cache decisions using workload history?            |
| Filesystem          | Can it coordinate object operations while preserving consistency?  |
| Pipes               | Can it manage asynchronous task relationships?                     |
| Signals             | Can it select appropriate responses to events?                     |
| System calls        | Can a typed decision protocol replace conventional policy routing? |

Original implementation = source of behaviours, requirements, test cases. It doesn't dictate the implementation.

## 18. How I'd benchmark the whole OS

Four configurations on identical workloads:

| Configuration  | Description                         |
| -------------- | ----------------------------------- |
| UNIX baseline  | Traditional deterministic policies  |
| JEV shadow     | Model recommends, baseline executes |
| JEV controlled | Model decides, executor validates   |
| JEV learned    | Model retrained on OS trajectories  |

The last matters most: the model must learn from states it actually encounters, **including states caused by its own mistakes** — collect visited states, label them with the decision model, train a smaller model, optimise inside the running loop.

**Dashboard**: decision quality vs reference outcomes · throughput · median + p99 response latency · fairness (no indefinite disadvantage) · reliability/invariant violations · resource efficiency · calibration · autonomy.

**Hard pass/fail gates**: zero unauthorised actions · zero memory-isolation violations · zero filesystem-consistency violations · no indefinite starvation under the declared policy · successful recovery from model and device failures · deterministic replay of the recorded trajectory. No good averages excuse violating an essential safety invariant.

## 19. The next generation

(A) **Self-optimising operation** — notices compilation starving interactivity, examines history, trials alternative policies in simulation, promotes only independently validated changes.
(B) **Applications as participants** — expose objectives, dependencies, resource expectations, completion criteria, permitted operations; the OS coordinates them in a shared task graph without breaking isolation.
(C) **Intent-based computing** — "build, test, leave the machine ready to run" decomposes into tasks, dependencies, registered capabilities. No generative LLM inventing shell commands per operation.
(D) **Predictive maintenance** — storage returning slower responses: history + errors + workload + data importance → reduce load / move data / request human intervention.
(E) **Multiple machines, one decision environment** — a global decision environment coordinating CPU, memory, storage, communication, replication, work distribution across machines.

## 20. The architecture I'd actually start building

**Core runtime**: `jev_kernel` · `jev_world` · `jev_decider` · `jev_authority` · `jev_executor` · `jev_ledger` · `jev_simulator` · `jev_watchdog`
**Organs**: cpu · memory · tasks · storage · filesystem · devices · network · security
**Research environment**: unix_v6_reference · decision_gym · workload_generator · trajectory_replay · policy_comparator · calibration_lab
**Interfaces**: UNIX compatibility layer · JEV system interface · terminal · application API

**The first decision ABI** — stable before organs:

```json
{
  "decision_id": "d_000001",
  "state_version": 42,
  "domain": "cpu",
  "event": "schedule",
  "state": {},
  "questions": [
    {"id": "q_001", "type": "choice", "options": ["task_01", "task_02", "task_03"]},
    {"id": "q_002", "type": "noul", "criteria": "will this decision violate a deadline?"}
  ],
  "constraints": [],
  "available_capabilities": []
}
```

Answer = probability distributions, confidence, selected options, model provenance. The executor never accepts arbitrary generated commands. Request + response stored in the Ledger. The typed noul/choice/score interface already exists as the natural starting point; per-site agreement measurements help evaluate disagreement between decision models.

## 21. My biggest recommendation: don't start with the filesystem

Start with the **CPU scheduler** — known inputs, finite action space, measurable outcomes, repeatable workloads, established comparison algorithms, easily detected starvation and deadline failures.

**First five experiments (JEV Operating System Gym)**:
1. Static scheduling — JEV picks among runnable processes vs round-robin and priority.
2. Changing workloads — new tasks, varying CPU demand, interactive requests.
3. Resource pressure — memory allocation, contention, competing objectives.
4. Recovery — failed operations, stuck tasks, model uncertainty.
5. Self-improvement — train a local decision model from its own trajectories, compare versions.

## 22. What we're really exploring

Two framings: *Can an AI replace the traditional kernel?* — or the far more interesting *Can an OS be a persistent decision-making entity, with hardware and mechanisms serving its decisions?*

The OS would have continuous identity, persistent history, a world model, an available action set, a decision mechanism, and the ability to measure its own consequences. It wouldn't just run applications — it would continuously decide how the computer should operate. Not a giant generative model writing instructions all day: a small, local decision model making thousands of bounded, typed decisions, with deterministic mechanisms enforcing operations.

**Final distinction**: published Jev research demonstrates decision-model control inside agent harnesses, not a decision-model OS. Nobody has demonstrated this architecture as a complete OS. That is the research opportunity — not an assumed result.

---

**MILESTONE 1**: a working JEV-UNIX virtual machine whose CPU scheduler is controlled exclusively by a decision model, with the traditional scheduler retained only as a benchmark. Once that works, we have evidence to justify building the rest.
