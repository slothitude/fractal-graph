# THE NORTH STAR — Numbat OS

*Written 2026-12-14, from one day of building, six vision documents, seven
consult rounds with three frontier minds, and live experiments. This is the
defining document. Everything else — VISION*.md, SPEC.md, PLAN.md — is
source material.*

---

## WHAT NUMBAT OS IS

**Numbat OS is an operating system whose kernel mechanism is a decision
model.** It manages decisions the way a traditional OS manages processes:
every consequential action is denied by default, evaluated by typed
questions (noul / choice / score probabilities), gated by calibrated
thresholds, executed only on authority, and recorded — with its real
outcome — in an immutable hash-chained ledger.

Its intelligence is layered and replaceable: a tiny embeddings organ fed by
its own ledger; a 1.92B forward-pass decision model (d1-2B); a three-site
web ensemble; and the human, hash-bound and in the loop. **The model is an
organ. The OS is the body.**

Classification (three-way consult consensus): a confidence-gated, episodic
decision system with an outcome-grounded non-parametric learning layer —
case-based reasoning, selective prediction, and drift-aware continual
learning on a modern substrate. The components are old (CBR 1994, k-NN
1967, abstention 1957). **The candidate novelty is the integrated
lifecycle: attach → bootstrap → accumulate outcome-labelled experience →
learn locally → measure independence → re-escalate on drift** — with the
ledger as the single source of truth and "% decided locally" as a
first-class metric.

## THE EVIDENCE (what is proven, not promised)

| Claim | Evidence |
|---|---|
| A decision model can operate an OS scheduler | **CORRECTED 12-15**: the stored "live d1-2B" episodes (p95i 21–31) are byte-identical to the cold-fallback heuristic — the typed-choice heuristic scheduler genuinely beats traditional on shared seeds (p95i ~25 vs ~84, 4 seeds, flagship_table.md), and REAL d1 answered 94.7% of seed-4400's decisions while disagreeing with the heuristic 94.7% of the time. The live-d1 episode headline is RETIRED until a complete live episode lands (owner gate: endpoint residency). Details: jev_os_gym/flagship_table.md |
| Typed decisions beat forcing text through a generative model | d1-2B: 2–4× faster, zero generated tokens; qwen4 rankings needed 95 chat calls |
| Deny-by-default gating is enforceable | never-ALLOW invariant verified across both kernels; denylisted destructives refused with zero model calls |
| The system fails SAFE | first live drive: organ uncertain (0.561) → escalated to the human, not guessed |
| The kernel is implementation-independent | identical contract in Python and C; the C kernel passed the same live drive |
| The failure mode is known and contained | the embeddings organ's aliasing failure was contained by the cascade — it abstained upward, nothing unsafe executed |

**The negative result is part of the evidence**: a pure-embeddings organ
trained on surface text could not emulate d1-2B (similarity ≥ 0.7 on every
held-out decision, agreement 7.5%) — contained by abstention, and the
measured cause (state aliasing) defines the next research step.

## THE CORRECTED MATH PROGRAM

1. **State decomposition first** — expose decision-relevant dimensions
   (slack, waiting age, contention, blocking probability, service history).
   Flat text aliases states; similarity without relevance is noise.
2. **Linear probes as diagnostic** — can available features separate the
   decisions at all, before any metric learning.
3. **Metric learning on ledger triplets** — shape the ruler so distance
   reflects decision equivalence.
4. **Mahalanobis prototypes** — covariance-aware; the formal anti-merge
   guard for pruning safety.
5. **Conformal abstention** — distribution-free bounds on wrong-local-rate;
   safe autonomy becomes a theorem, not a threshold.
6. **Hysteresis geometry** — commitment margins against oscillation.
7. **Contextual bandits** — principled exploration; the ledger otherwise
   entrenches past behavior.
8. **Vector-arithmetic navigation** — action vectors compose; thousands of
   simulated futures at vector-add cost. The JEV-NAV engine.

**The central reframe** (ChatGPT, consult 6): *stop treating the embedding
as the organ — it is the organ's sensory substrate. The next breakthrough
is discovering what makes two states equivalent with respect to a
decision.*

## THE ARCHITECTURE (settled, three voices + two kernels agreeing)

- **Kernel**: decision core · world · ledger · navigation · objectives ·
  router · authority · universal execution. Everything is a registered
  capability (identity, operations, schemas, cost, latency, permissions).
- **The organs are replaceable**: d1-2B local (offline, the resident),
  web ensemble (research instrument), algorithmic baselines, humans
  (registered authority organs, approval hash-bound to state).
- **The interface is where the human lives**: CLI/TUI + API + the Godot
  editor as world-builder — dock, decision feed, hash-bound approval,
  verified by headless suites (2× green) before any mutation applies.
- **The fleet is the first live body**: the watchdog already detects a
  dead organ, judges through a properly-framed organ, heals, and verifies
  — fail-closed when ignorant, decisive when informed.

## THE LAWS (learned, not assumed)

1. **Similarity is not confidence.** Confidence = distance + independent
   observations + neighbor agreement + outcome variance + held-out
   calibration + drift indicators.
2. **Similarity-as-decision fails loudly** — measured: 7.5% agreement on
   aliased states. The cascade contained it. It will recur; the cascade
   must always contain it.
3. **No fine-tuning before examples, thresholds, and measured calibration.**
4. **Framing is part of the gate's duty** — the organ's judgment is only
   as good as the context the gate supplies (0.0 → 0.95 from one sentence
   of operational context).
5. **Measure safe autonomy, not % decided locally.**
6. **The ledger never prunes; the organ does — governed, shadow-evaluated,
   reversible.** The catastrophe is premature compression.
7. **The proposer never approves itself; the ensemble never executes.**
8. **Fail closed. Always. Everywhere.**

## THE FUTURES (consult synthesis)

- **~1 year — the calibrated cascade**: shell-gating with fitted
  thresholds, published falsifiable numbers, the Godot world-builder
  flowing gated content, the fleet self-healing organ set.
- **~3 years — the five-environment kernel**: one instance managing
  virtual computers, local AI, software projects, external APIs, and a
  simulated physical world through one capability contract — the
  universality proof.
- **~10 years — persistent decision infrastructure**: nested worlds
  (organization → project → machine), world-to-world protocol, deployment
  from phone to vessel, intelligence scheduled as a resource the way OS's
  schedule CPU. The OS for persistent decision-making entities.

## THE NEXT EXPERIMENT (the fork in the road)

**The 4-policy comparison** — permanent ensemble / fixed trained model /
embeddings-without-abstention / Numbat-with-abstention-and-pruning — on
identical workloads, with deliberate distribution shifts and pruning
cycles, measuring decision quality, calibration (ECE), escalation rate,
cost, and recovery. If Numbat wins *that* — especially after the shifts —
the architecture claim is earned.

Then: the five-environment universality test. Then real hardware.

---

## ARCHITECTURE AMENDMENT — interfaces and organs (owner, 2026-12-14)

**Telegram is not a bolted-on orchestration product. It is one of Numbat
OS's native interfaces and operating organs.** Numbat carries three
distinct responsibilities:

1. **Communication** — Telegram carries commands, messages, agent
   identities and responses (TDLib as the substrate).
2. **Execution** — agent servers host independent agents, models, memory
   and workloads.
3. **Decision authority** — Numbat decides what agents are permitted to
   do, records decisions and outcomes, and escalates uncertainty.

TDLib becomes the communications substrate, potentially managing multiple
Telegram-connected agent servers. **The design principle: agents can
communicate independently, but they cannot grant themselves authority.**

Therefore these are FIRST-CLASS NUMBAT CONCEPTS — never Telegram-specific
application logic: agent registration · identity · message routing ·
permissions · server health. Telegram is how Numbat talks to its agents
and its operator. Numbat remains the operating system.

---

**One line, no poetry budget needed:**

*The intelligence is replaceable. The world is persistent. The experience
is immutable. The authority is explicit. The failures are lessons. That is
Numbat OS.*

---

## ADDENDUM — the futures round (ChatGPT, 2026-12-14)

**2027 — Numbat runs a working port**: container terminal job queue —
scheduler (cranes, vehicles, priorities), safety organ (vetoes unsafe
movements), predictive organ (congestion/failure risk), learning organ
(decisions ↔ actual turnarounds), human organ. Proof: lower turnaround
times without more safety incidents or human overrides. The ensemble
bootstraps; the local model takes over routine scheduling.

**2029 — Numbat manages a microgrid**: forecast, dispatch, protection
(enforces electrical constraints), negotiation between connected grids,
learning (did dispatches produce expected outcomes). The ledger is at its
most important: every dispatch has a reason, authorisation and measurable
consequence. Proof: cost per MWh down, interruptions down, ZERO
unauthorised protection-boundary violations.

**2036 — autonomous industrial infrastructure**: mines, plants, transport
— each site its own Numbat kernel, sharing SIGNED DECISION EXPERIENCES,
not blind trust. Safety organs retain independent veto; governance organs
decide what may be delegated. Proof: % of consequential decisions safely
completed without external escalation, under independently verified
safety targets.

**Five surprising fits** — the common property is *repeated typed
decisions, observable outcomes, asymmetric consequences, and an
identifiable authority boundary*: maritime navigation (course/slow/divert/hold) ·
pathology labs (release/repeat/quarantine results) · water treatment
(adjust/isolate/stop) · insurance claims (approve/investigate/escalate) ·
wildlife conservation (open/close/modify interventions). These are not
conversational-AI applications. They are decision systems.

**What Numbat becomes**: general-purpose, auditable decision
infrastructure. Attach it to an operational system, define its decision
vocabulary, authority boundaries and outcome measurements, let it
accumulate experience. It borrows judgement, then validated local organs
assume responsibility at a rate set by measured calibration. It provides
*a disciplined way for existing systems to become progressively more
autonomous without losing accountability.*

**The corrected crown**: *The future isn't a machine that knows
everything. It's a machine that knows which decisions it has EARNED THE
RIGHT TO MAKE.*
