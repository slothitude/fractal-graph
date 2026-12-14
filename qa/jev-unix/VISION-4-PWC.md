# Persistent World Computing

*Owner vision, part 4 — 2026-12-13. Continues VISION 1-3. Canon.*

The decision harness could become much bigger than an agent harness or an OS: **a new way of building autonomous machines, computers and organisations.**

> Instead of programming every action, define the world, the objectives, the available capabilities and the constraints. Let a persistent decision entity manage the changing environment.

## 1. From software that does things to systems that manage things

"Maintain my development environment, keep the services healthy, complete the outstanding builds, preserve my work and tell me when something needs my attention." The computer maintains those objectives — what's running, what needs to happen, dependencies, resources, history, possible futures, authorised actions. Continuous management, not repeated commands.

**The unit of computing changes from the command to the objective.**

## 2. Four modes of interaction

**Intent** — tell the system the outcome you want · **World view** — see state, relationships, dependencies, objectives · **Future exploration** — inspect possible outcomes before committing · **Intervention** — approve, reject, constrain, redirect.

The user becomes the source of objectives, values and authority boundaries; the system coordinates the work.

## 3. Eight application areas

A. **Personal computers as personal operating environments** — "Get my Ant War development environment ready": reconstruct state, identify unfinished work, prepare tools, run approved tests.
B. **Autonomous software engineering** — a persistent engineering entity: repo, architecture, issues, dependencies, test results, past failures; give it an objective, not a ticket.
C. **Robotics** — robot fleets: positions, batteries, obstacles, assignments; JEV makes supervisory decisions, certified low-level controllers keep motor/collision safety.
D. **Homes, buildings, infrastructure** — one operational model coordinating energy, occupancy, equipment, maintenance against prices.
E. **Marine and remote operations** — vessel model + simulate operating plans ("safely complete passage preserving fuel reserve"); navigation/propulsion/emergency keep independent authoritative controls.
F. **Hospitals (administrative/infrastructure only)** — equipment, rooms, logistics, staffing coordination; never an autonomous medical authority.
G. **Distributed computing as one managed world** — a global resource graph across hundreds of machines; machines become execution organs.
H. **Autonomous research environments** — objectives, hypotheses, experiments, contradictions, reproducibility, value-of-next-experiment.

## 4. One harness, many worlds

Do NOT build one harness per domain. **One general-purpose harness with interchangeable world environments**:

DECISION ENGINE (small local models: typed decisions, confidence, arbitration) · WORLD (objects, state, relationships) · LEDGER (history, decisions, outcomes) · NAVIGATION (possible futures) · OBJECTIVES (goals, priorities, constraints) · AUTHORITY AND EXECUTION (capabilities, validation, transactions) · **ENVIRONMENT ADAPTER** (OS · robotics · software · buildings · research · networks).

The adapter translates any environment into a common representation: what the object is, its state, relations, capabilities, needs, available actions, consequences. Far more general than an agent that calls tools.

## 5. Specialised decision organs

| Organ       | Responsibility              |
| ----------- | ---------------------------- |
| Navigator   | Explore possible futures     |
| Allocator   | Distribute resources         |
| Coordinator | Organise tasks               |
| Predictor   | Estimate outcomes            |
| Evaluator   | Assess progress              |
| Guardian    | Check constraints and risks  |
| Recovery    | Respond to failures          |
| Learner     | Improve decision behaviour   |

Different models, action spaces, decision frequencies per organ; the coordinator resolves competing priorities. **Models are replaceable organs** — swap the navigation organ's model without touching the rest; 2B for hard decisions, 600M for routine ones. The system's identity lives in the world, the Ledger, the objectives and validated decision history — not the weights. Upgrade intelligence without rebuilding the environment.

## 6. JEV-NAV evolves: decisions about decisions

Beyond exploring consequences: **which questions are worth investigating before deciding?** "Which additional observation would reduce uncertainty enough to change my decision?" — active information gathering; the system chooses what to observe, when, and how it affects subsequent decisions.

## 7. The Ledger becomes experience

Four kinds of memory:

| Memory            | Preserves                              |
| ----------------- | --------------------------------------- |
| Event memory      | What actually happened                  |
| Decision memory   | Why an action was selected              |
| Prediction memory | What the system expected                |
| Experience memory | Which behaviours worked under which conditions |

Experience example: CONDITION (memory pressure rising, interactive active, compile running) → ACTION (defer compilation) → OUTCOME (interactive latency improved) → REUSE in similar states.

The cycle: EXPERIENCE → LEDGER → TRAJECTORY DATA → MODEL TRAINING → NEW MODEL → VALIDATION → DEPLOYMENT. New models are tested against predecessors before receiving authority. Learning = collect experience, train offline, promote validated versions — never mutating weights while operating.

## 8. Worlds contain worlds

A development organisation contains projects, environments, agents, repositories, people — each project its own world; the organisation a larger world containing them. Child worlds expose controlled state, objectives, capabilities to the parent. Hierarchical decision-making: children decide locally; the parent handles cross-world decisions (two projects need the same GPU → parent allocates). A foundation for autonomous organisations.

## 9. World-to-World Protocol

Independently operating environments expose structured descriptions (WORLD: FACTORY_01 — objectives, capabilities, resources, constraints, requests). Others evaluate whether they can fulfil requests without sharing internal architectures. Needs standard representations for: identity · objects · state · relationships · objectives · capabilities · authority · events · predictions · resource commitments.

## 10. The future user experience

The interface becomes a view into the world, not the primary way of operating it: MY WORLD — operating normally · 18 active objectives · 42 completed today · 3 decisions awaiting approval · 7 predicted risks. Ask: "What is happening?" "Why did you decide that?" "What if we do nothing?" "Show the alternatives." "Preserve battery even if slower." The user describes intentions and priorities; the harness manages consequences.

## 11. Why small models make it economically viable

Most decisions are constrained: allocator picks among a few options; coordinator evaluates few dependencies; recovery selects known procedures; navigation ranks trajectories — ideal for small decision models. Hierarchy: **local specialist models** (100s of M params, frequent/cheap/bounded) · **coordinator model** (cross-domain, larger or ensemble) · **reasoning delegate** (rare/novel/ambiguous, optional generative LLM). Expensive reasoning not needed per routine action → brings persistent autonomy to desktops, embedded, vehicles, industrial controllers, remote installations, offline devices. Local loop; distributed optional.

## 12. The difficult problems

| Problem                | Response                                   |
| ---------------------- | ------------------------------------------- |
| Inaccurate world model | Provenance and observation verification     |
| Bad predictions        | Prediction calibration                      |
| Conflicting objectives | Explicit priorities and arbitration         |
| Decision instability   | Commitment windows and hysteresis           |
| Model failure          | Watchdog and safe mode                      |
| Resource overhead      | Compact state, local models, caching        |
| Compromised authority  | Capability enforcement outside the model    |
| Learning degradation   | Versioning, replay, promotion gates         |
| World complexity       | Hierarchical worlds and abstraction         |

The philosophical one: **who decides what the system optimises?** A machine can be superb at a goal while damaging what was never in the goal. Objectives, constraints and authority stay explicit; the system distinguishes asked-to-achieve from forbidden-to-sacrifice, and must recognise when an objective is no longer appropriate and request human direction rather than silently redefining its own authority.

## 13. A decade of stages (proposed, not predicted)

1. **Decision environments** — small models manage simulated worlds. Prove decision-driven coordination works.
2. **Persistent autonomous systems** — real software environments, Ledger, navigation, bounded authority. Prove objective maintenance over long periods.
3. **Physical environments** — robots, machinery, infrastructure via validated execution. Prove safe real-world uncertainty handling.
4. **Interconnected worlds** — harnesses exchange objectives, commitments, capabilities. Prove coordination.
5. **Persistent world infrastructure** — computing organised around continuously operating entities. The harness as general-purpose foundation for autonomous computing.

## 14. What this means for That_guy

That_guy's research direction, now concrete: **build a general-purpose runtime for persistent decision-making entities.** Not an assistant framework, not an agent framework, not a tool router — a runtime providing persistent worlds, decision interfaces, state reconstruction, event processing, future navigation, objective management, authority and execution, trajectory-based learning, nested environments. JEV-UNIX = one application; ANT WAR, software engineering, robotics = others. Same control architecture, different worlds.

## 15. PWDH-1 — the experiment that would change everything

Bigger than the 100-task OS: **one persistent entity. Three different worlds.**

1. **Computer** — 100 tasks, CPU, memory, storage.
2. **Ant colony** — workers, soldiers, food, threats.
3. **Software project** — code, dependencies, tests, agents.

Shared: one decision protocol · one Ledger format · one future-navigation engine · one authority model · three independent world adapters · replaceable decision models.

**The crucial test**: can the same harness architecture manage all three environments WITHOUT embedding their domain-specific policies in the harness? If every environment needs a harness rewrite → three specialised systems. If changing the world description, actions, objectives and model preserves the runtime → a genuinely reusable computing architecture. Test with held-out environments, not just our own three adapters.

**Final view**: today's research asks how to make models more intelligent. This asks **how to build an environment in which a relatively small decision model can exercise persistent, useful, increasingly sophisticated intelligence.** The intelligence is distributed: model evaluates · world provides context · Ledger provides experience · Navigation explores · executor changes reality · feedback measures consequences.

**Division of labour**: PWDH/That_guy = the general harness project · JEV = the decision architecture · JEV-UNIX = the first major demonstration. The ambition: a general-purpose foundation on which persistent decision-making entities operate computers, software projects, physical machines and eventually interconnected environments.
