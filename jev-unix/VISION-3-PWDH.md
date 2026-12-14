# PWDH: Persistent World Decision Harness

*Owner vision, part 3 — 2026-12-13. Continues VISION.md + VISION-2-NAV.md. Canon.*

Yes — the next generation of agent harnesses. Not another ReAct variant, not another tool-calling loop: a different way of organising the relationship between a model, its environment and its actions.

**Provisional name: PWDH (Persistent World Decision Harness).**

The central change: **the harness owns a world. The model makes decisions about that world.**

## 1. Harness generations

| Generation       | Operating principle                                         |
| ---------------- | ----------------------------------------------------------- |
| ReAct            | Think → act → observe                                       |
| Tool-use harness | Select tools → execute → return results                     |
| JevAgentHarness  | Typed decisions → confidence-gated control                  |
| **PWDH**         | Maintain world → explore futures → decide → execute → learn |

The first three organise model interactions and actions. The fourth organises a persistent environment.

## 2. The PWDH control loop

01 WORLD — persistent state, objects, relationships, objectives
02 PERCEPTION — new events, environment changes
03 NAVIGATION — explore available actions and possible futures
04 DECISION MODEL — noul · choice · score · probability
05 AUTHORITY — validate and approve the selected action
06 EXECUTION — change the actual environment
07 LEDGER — record decisions, predictions, outcomes

Updated world = next cycle's starting point. The model doesn't generate a thought process or write a plan — it receives a world representation and answers questions about possible decisions. Liquid's d1 models return typed probabilities in a forward pass rather than generating tokens; d1-Omni adds multimodal input.

## 3. The genuinely new idea: the harness owns time

- Ledger: actual past.
- World: current state.
- Navigation: possible futures.

The model navigates between them. It doesn't need to remember everything or simulate the environment internally — the harness supplies the context.

## 4. Not just an OS harness

Same harness, different worlds: **JEV-UNIX** (manage a computer) · **ANT WAR** (colonies and strategies) · **robotics** (physical agents and resources) · **software engineering** (projects, dependencies, work). Different world definitions, action spaces, constraints, decision models.

## 5. The most important architectural rule

**The harness is completely model-independent.** Not written for d1. The decision interface supports: d1-Omni-600M · d1-Omni-2B · other decision models · multiple competing models · a traditional algorithm as baseline · a human decision-maker. The harness owns the environment; models are replaceable decision organs. d1-Omni-600M is the experimental edge-sized option; the 2B is the larger alternative — both need benchmarking on OUR operating-system decisions, not assumed from general benchmarks.

## 6. What to build next — two parts

- **PWDH** — the general harness: persistent state, Ledger, navigation, simulation, decision protocol, arbitration, execution.
- **JEV-UNIX** — the first serious environment: 100-task virtual computer, CPU, memory, storage, networking, task relationships, system objectives.
- **d1-Omni** — the local decision organ.

Connection to That_guy: it was intended to evolve the ReAct loop into a new harness type — PWDH is the concrete candidate for that evolution. The fundamental change: **from an agent that repeatedly acts on observations to an entity that continuously manages a persistent world.**

The research question: *can a small decision model, using an external world model, Ledger and future navigation, exhibit sophisticated behaviour that would normally require a much larger generative agent?*
