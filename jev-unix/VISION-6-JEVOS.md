# JEV OS — A universal operating system

*Owner vision, part 6 — 2026-12-13. Supersedes the PWDH/JEV-UNIX distinction. Canon.*

**The fundamental correction: there is no separate harness that runs the OS. The OS itself is the universal harness.**

We are not building an AI operating system that happens to host agents. We are building an operating system whose fundamental purpose is to manage decisions, intelligence, resources, objectives and execution — anywhere it can establish an interface with the environment.

## 1. One OS. Any environment. Any capability.

Computers (CPU, memory, storage, applications) · Machines (robots, vehicles, sensors) · Intelligence (LLMs, decision models, agents, specialist tools) · Networks (servers, clusters) · Software (projects, repositories, builds, agents) · Organisations (resources, workflows, objectives). Six different environments the same OS can manage — not six different harnesses.

## 2. The architecture: JEV OS — universal decision and execution kernel

DECISION CORE (d1 · decision ensembles · confidence · arbitration) · WORLD (state and relationships) · LEDGER (history and experience) · NAVIGATION (future exploration) · OBJECTIVES (goals and constraints) · ROUTER (models and capabilities) · LEARNING (trajectory improvement) · AUTHORITY + RESOURCE MANAGEMENT (permissions, validation, commitments, scheduling) · UNIVERSAL EXECUTION (models, programs, APIs, hardware, networks, people). Everything returns observations and outcomes to the same OS.

## 3. Everything becomes a capability

A CPU core, a GPU, a model, a robot, a remote API, an application — all resources with capabilities. One universal capability contract:

```
CAPABILITY
  identity · provider · available_operations · input_schema · output_schema
  · resource_cost · latency · permissions · constraints · state · availability
```

JEV discovers capabilities, evaluates appropriateness, routes requests, coordinates several, verifies results. A model call = an OS operation. A remote computer = an OS resource. A robot = an OS-controlled execution endpoint. A human can be an authority or decision endpoint.

## 4. The router is as important as the decision model

"Investigate this machine fault and restore operation" → telemetry → specialist diagnostic model → documentation → simulate repairs → second model evaluates the repair → authority check → execute → verify the physical result → Ledger. The decision model doesn't need to know how to diagnose every machine — only that diagnosis is necessary, which capability provides it, and how to evaluate the result.

**The OS manages intelligence as a resource.**

## 5. Anywhere means different hardware, same OS

Phone · Raspberry Pi · Laptop · Workstation · Server · Cluster · Robot · Vessel. Same architecture; different hardware and capabilities (600M local on a phone, 2B + specialists on a workstation, remote reasoning on a server).

## 6. The most important design principle

The OS is independent of its own implementation: no assumption of Linux, Liquid models, a GPU, internet, one language, all-local capabilities, or forever-models. The trusted substrate provides the minimum mechanisms (boot, authority enforcement, operation execution). JEV manages everything above that boundary, progressively assuming more responsibility as capabilities are validated.

## 7. The project, defined

**JEV OS — the operating system for persistent decision-making entities.** It maintains a representation of its environment, remembers its history, explores possible futures, selects and coordinates intelligence, allocates resources and executes authorised actions — on a computer, across computers, or through computers into the physical world.

**Its intelligence is replaceable. Its world is persistent. Its capabilities are extensible. Its authority is explicit.**

## 8. The research now

One experiment above the 100-task scheduler: **build one JEV OS instance with multiple capability classes** —

| Environment              | Capabilities                 |
| ------------------------ | ----------------------------- |
| Virtual computer         | CPU, memory, storage, tasks   |
| Local AI environment     | d1, Qwen, GLM, vision, OCR    |
| Software environment     | Git, compiler, tests, agents  |
| External environment     | APIs and remote services      |
| Simulated physical world | Sensors, motors, equipment    |

Give it ONE objective requiring capabilities from all five environments. Measure whether the same decision engine and Ledger coordinate the entire operation without domain-specific harnesses. A stronger demonstration of universality than another isolated scheduler benchmark.

**The big idea is no longer an operating system with AI inside it — it is an operating system that treats intelligence, software, hardware, people and the physical world as things it can understand, coordinate and act upon.**
